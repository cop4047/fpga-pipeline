"""Every path between two clocks of mdp_itch_top with two receive lines and a core clock (AB = 1, ASYNC_CORE = 1: four clocks), in the netlist that Yosys makes of it:  make cross | faults
Written before the first run, for the RTL of 2227c28.  Its message says that no simulation can find what it repairs: a flop without an enable that looks at the memory of a crossing FIFO, which moves
with the other clock.  report_cdc found that one.  Here the same question is asked of every flop, without Vivado:

  memory   what comes out of a memory written with another clock only reaches the D pin of flops that have an enable, or data and address of a memory port with a write enable; never an enable, a
           reset or an output.  The enable must be 0 whenever the FIFO says that it is empty (constants are carried through the gates from rempty = 1).  The output register inside the
           FIFO (REG_OUT = 1) has its own condition, which is proved in tests/track: for it only the first half is asked
  gated    added after the first run, which found three registers whose enable can be 1 while the FIFO is empty: such a place is listed, not passed over.  It breaks the rule above as it was
           written, and it is only accepted if, for every state of the flops in front of the enable that opens it, no bit of the memory gets through the gates in front of D
  flop     what comes out of a flop of another clock only reaches the first flop of a synchroniser (mdp_sync2), without a gate in between
  sync     the first flop of a synchroniser only feeds the second one
  input    a live input (all but cfg_* and rst) is only looked at with one clock.  rst only reaches the asynchronous reset pins of mdp_rst_sync
Any path that breaks a rule is a finding.  5846ea0, the RTL before the commit, has to break the first rule at rl_v and nowhere else.

What this is not: Vivado's netlist.  Which flops get a clock enable pin, and which a gate in front of D that holds the value, is up to Vivado; and timing between the bits of a pointer is a matter of constraints."""
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import product

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ["SRC"]
CLOCKS = ("clk", "clk_core", "clk_a", "clk_b")
F = [                                                                            # file, old, new, name, what has to be reported
    ("mdp_itch_book", "rl_v <= rel_valid && !rst;", "rl_v <= rel_valid && rel_ep != '1 && !rst;", "the flop that the commit repairs", r"rl_v"),
    ("mdp_itch_book", "if (rel_valid) begin\n            rl_sym", "if (1'b1) begin\n            rl_sym", "the registers of a release load in every cycle", r"rl_(sym|ep|sh)"),
    ("mdp_itch_top", ".REG_OUT(1)) u_ord_fifo", ".REG_OUT(0)) u_ord_fifo", "the order queue without its register", r"u_ord_fifo"),
    ("mdp_rx_cdc", ".REG_OUT(1)) u_fifo", ".REG_OUT(0)) u_fifo", "the receive line without its register", r"u_rx_[ab]"),
    ("mdp_async_fifo", ".d(wgray), .q(wgray_r)", ".d(wgray_n), .q(wgray_r)", "the write pointer crosses in front of its flop", r"u_w2r"),
    ("mdp_async_fifo", ".d(rgray_r), .q(rgray_w)", ".d(b2g(rbin)), .q(rgray_w)", "the read pointer crosses through gates", r"u_r2w"),
    ("mdp_sync2", "s2 <= s1;\n    end\n    assign q = s2;\n`endif", "s2 <= s1;\n    end\n    assign q = s1;\n`endif", "a synchroniser with one flop", r"^sync"),
    ("mdp_itch_top", "mdp_sync2 #(.W(1 + N_SYM)) u_risk (.clk(clk_core), .d({kill_n, clr_n}), .q({kill_c, clr_c}));", "assign clr_c = clr_n;\n        mdp_sync2 #(.W(1)) u_risk (.clk(clk_core), .d(kill_n), .q(kill_c));", "the clears cross without a synchroniser", r"exp_clr|exposure|ep_q|exp_ok|last_q"),
    ("mdp_itch_top", ".wclk(clk), .wrst(rst_n), .wr_en(nrel_v", ".wclk(clk), .wrst(rst_c), .wr_en(nrel_v", "the write side of the releases takes the reset of the core", r"u_rel_fifo"),
    ("mdp_itch_book", "= dx_first ? r_ref2[ORD_AW-1:0] : in_idx;", "= in_idx;", "the second step of a replace reads the table with what is at the input", r"q_ent .*nothing else keeps"),
    ("mdp_itch_top", ".kill(kill_c), .exp_clr(clr_c)", ".kill(risk_kill), .exp_clr(clr_c)", "the kill switch goes to the core as it comes in", r"risk_kill"),
]


def netlist(name, src):
    out = os.path.join(HERE, "build", name)
    os.makedirs(out, exist_ok=True)
    names = re.search(r"^NAMES := ((?:.*\\\n)*.*)", open(os.path.join(HERE, "Makefile")).read(), re.M).group(1).replace("\\\n", " ").split()
    files = [src.get(n, os.path.join(src[""], "rtl", n + ".sv")) for n in names if n in src or os.path.exists(os.path.join(src[""], "rtl", n + ".sv"))]             # mdp_ab_trust is newer than some; a module that is needed and missing stops Yosys
    script = (f"read_slang --unroll-limit=100000 -DSYNTHESIS -G ASYNC_CORE=1 -G AB=1 --top mdp_itch_top {' '.join(files)}; hierarchy -check -top mdp_itch_top; proc; flatten; opt_expr; opt_clean; "
              f"memory_collect; opt_dff; opt_clean; techmap; simplemap; opt_expr; opt_clean; write_json {out}/net.json")
    with open(f"{out}/yosys.txt", "w") as f:
        if subprocess.run(["yosys", "-q", "-p", script], stdout=f, stderr=subprocess.STDOUT, cwd=HERE).returncode:
            raise SystemExit(f"{name}: yosys failed, see {out}/yosys.txt")
    return json.load(open(f"{out}/net.json"))["modules"]["mdp_itch_top"]


GATE = {"$_NOT_": (("A",), lambda a: None if a is None else 1 - a), "$_BUF_": (("A",), lambda a: a),
        "$_AND_": (("A", "B"), lambda a, b: 0 if 0 in (a, b) else 1 if a == b == 1 else None), "$_OR_": (("A", "B"), lambda a, b: 1 if 1 in (a, b) else 0 if a == b == 0 else None),
        "$_XOR_": (("A", "B"), lambda a, b: None if None in (a, b) else a ^ b), "$_XNOR_": (("A", "B"), lambda a, b: None if None in (a, b) else 1 - (a ^ b)),
        "$_NAND_": (("A", "B"), lambda a, b: 1 if 0 in (a, b) else 0 if a == b == 1 else None), "$_NOR_": (("A", "B"), lambda a, b: 0 if 1 in (a, b) else 1 if a == b == 0 else None),
        "$_ANDNOT_": (("A", "B"), lambda a, b: 0 if a == 0 or b == 1 else 1 if a == 1 and b == 0 else None), "$_ORNOT_": (("A", "B"), lambda a, b: 1 if a == 1 or b == 0 else 0 if a == 0 and b == 1 else None),
        "$_MUX_": (("A", "B", "S"), lambda a, b, s: (a if s == 0 else b if s == 1 else a if a == b else None))}


class Net:
    def __init__(self, m):
        self.name = {}
        for n, v in sorted(m["netnames"].items(), key=lambda x: (x[1].get("hide_name", 0), len(x[0]))):
            for i, b in enumerate(v["bits"]):
                self.name.setdefault(b, f"{n}[{i}]" if len(v["bits"]) > 1 else n)
        self.names = m["netnames"]
        self.gate, self.ffs, self.mems = {}, [], []
        for cn, c in m["cells"].items():
            t, k = c["type"], c["connections"]
            if t in GATE:
                self.gate[k["Y"][0]] = (t, [k[p][0] for p in GATE[t][0]])
            elif re.match(r"\$_S?DFF|\$_ALDFF|\$_DLATCH", t):
                if not re.match(r"\$_S?DFFC?E?_[PN01]+_$", t):
                    raise SystemExit(f"a cell that this script does not know: {t}")
                self.ffs.append((t, {p: b[0] for p, b in k.items()}))
            elif t == "$mem_v2":
                self.mems.append((cn, c))
            elif t not in ("$scopeinfo", "$print", "$check"):
                raise SystemExit(f"a cell that this script does not know: {t}")
        self.clock = {m["ports"][c]["bits"][0]: c for c in CLOCKS}
        self.src, self.tags, self.through = {}, {}, {}                            # net bit -> set of (kind, name or clock); net bit read from a memory -> the address bits it depends on
        self.ff_of = {}
        for t, p in self.ffs:
            self.src[p["Q"]] = {("flop", self.clock[p["C"]])}
            self.ff_of[p["Q"]] = p
        self.inputs = {}
        for n, p in m["ports"].items():
            if p["direction"] == "input" and n not in CLOCKS:
                for b in p["bits"]:
                    self.src[b] = {("input", n)}
        self.outputs = [(n, b) for n, p in m["ports"].items() if p["direction"] == "output" for b in p["bits"]]
        self.wclk = {}
        for cn, c in self.mems:
            par, k = {x: (int(y, 2) if set(y) <= {"0", "1"} else y) for x, y in c["parameters"].items() if isinstance(y, str)}, c["connections"]
            name = c["parameters"]["MEMID"].lstrip("\\") if isinstance(c["parameters"]["MEMID"], str) else cn
            wc = {self.clock[b] for b in k["WR_CLK"] if b in self.clock}
            if par["RD_CLK_ENABLE"] or (k["WR_CLK"] and len(wc) != 1 and any(b not in ("0", "1", "x") for b in k["WR_EN"])):
                raise SystemExit(f"memory {name}: a clocked read port or more than one write clock")
            self.wclk[name] = next(iter(wc), None)
            w, a = par["WIDTH"], par["ABITS"]
            for i, b in enumerate(k["RD_DATA"]):
                self.src[b] = {("memory", name)} if self.wclk[name] else set()
                self.through[b] = k["RD_ADDR"][i // w * a:(i // w + 1) * a]
        self.mem_ports = []
        for (cn, c), name in zip(self.mems, self.wclk):
            k, a = c["connections"], int(c["parameters"]["ABITS"], 2)
            w = int(c["parameters"]["WIDTH"], 2)
            for i, b in enumerate(k["WR_DATA"]):
                self.mem_ports.append((name, k["WR_EN"][i], [b] + k["WR_ADDR"][i // w * a:(i // w + 1) * a]))

    def cone(self, bit):
        """Sources that a net bit depends on without a flop in between."""
        stack = [bit]
        while stack:
            b = stack[-1]
            if b in self.tags or not isinstance(b, int):
                stack.pop(); continue
            ins = self.gate[b][1] if b in self.gate else self.through.get(b, [])
            todo = [x for x in ins if isinstance(x, int) and x not in self.tags]
            if todo:
                stack += todo; continue
            self.tags[b] = frozenset(self.src.get(b, ())).union(*(self.tags[x] for x in ins if isinstance(x, int)))
            stack.pop()
        return self.tags.get(bit, frozenset())

    def seen(self, bit, given, mem):
        """Can this net bit depend on `mem` with the net bits in `given` fixed?"""
        val, vis, stack = {}, set(), [bit]
        const = lambda b: val.setdefault(b, self.value(b, given))
        while stack:
            b = stack.pop()
            if b in vis or not isinstance(b, int) or ("memory", mem) not in self.cone(b) or const(b) is not None:
                continue
            vis.add(b)
            if ("memory", mem) in self.src.get(b, ()):
                return True
            t, ins = self.gate[b] if b in self.gate else ("", self.through.get(b, []))
            if t == "$_MUX_" and const(ins[2]) is not None:
                ins = [ins[const(ins[2])]]
            stack += ins
        return False

    def leaves(self, bit):
        got, vis, stack = [], set(), [bit]
        while stack:
            b = stack.pop()
            if b in vis or not isinstance(b, int):
                continue
            vis.add(b)
            if b in self.gate:
                stack += self.gate[b][1]
            else:
                got.append(b)
        return got

    def value(self, bit, given):
        """0, 1 or None (not settled) with the net bits in `given` fixed."""
        val, stack = dict(given), [bit]
        while stack:
            b = stack[-1]
            if b in val or not isinstance(b, int):
                stack.pop(); continue
            if b not in self.gate:
                val[b] = None; stack.pop(); continue
            t, ins = self.gate[b]
            todo = [x for x in ins if isinstance(x, int) and x not in val]
            if todo:
                stack += todo; continue
            val[b] = GATE[t][1](*(val[x] if isinstance(x, int) else {"0": 0, "1": 1}.get(x) for x in ins))
            stack.pop()
        return val.get(bit) if isinstance(bit, int) else {"0": 0, "1": 1}.get(bit)


def check(m):
    """(broken rules, counts, places where only gates keep the memory out)"""
    n, bad, num, gated = Net(m), set(), defaultdict(int), defaultdict(int)
    say = lambda rule, to, what: bad.add((rule, re.sub(r"\[\d+\]$", "", n.name.get(to, str(to))), what))
    first = {b for x, v in n.names.items() if x.endswith(".s1") for b in v["bits"]}
    second = {b for x, v in n.names.items() if x.endswith(".s2") for b in v["bits"]}

    def empty(mem, en, to, data):
        flag = n.names.get(mem[:-len("mem")] + "rempty")
        if not flag:
            return say("memory", to, f"{mem} crosses, but is no crossing FIFO")
        flag = flag["bits"][0]
        if n.value(en, {flag: 1}) == 0:
            return
        front = [b for b in n.leaves(en) if b != flag]
        if len(front) > 12:
            return say("memory", to, f"its enable can be 1 while {mem} is empty")
        for given in product((0, 1), repeat=len(front)):
            given = {flag: 1, **dict(zip(front, given))}
            if n.value(en, given) != 0 and n.seen(data, given, mem):
                return say("memory", to, f"its enable can be 1 while {mem} is empty, and nothing else keeps the memory out")
        gated[(re.sub(r"\[\d+\]$", "", n.name.get(to, str(to))), mem)] += 1

    inside = {b for x, v in n.names.items() if x.endswith(".out_q") for b in v["bits"]}             # the output registers of the crossings
    where = defaultdict(set)
    for t, p in n.ffs:
        q, clk = p["Q"], n.clock[p["C"]]
        areset = re.match(r"\$_DFFE?_[PN]{2}[01]", t) is not None
        for pin, b in p.items():
            if pin in "CQ":
                continue
            for kind, x in n.cone(b):
                if kind == "input":
                    if x == "rst":
                        num["reset pins that see rst"] += 1
                        if not (areset and pin == "R" and b not in n.gate):
                            say("input", q, "rst reaches a flop that is not in mdp_rst_sync")
                    elif not x.startswith("cfg_"):
                        where[x].add(clk)
                elif kind == "flop" and x != clk:
                    num["bits through a synchroniser"] += 1
                    if pin != "D" or q not in first or b in n.gate or b not in n.ff_of:
                        say("flop", q, f"{pin} sees a flop of {x} with {clk}")
                elif kind == "memory" and n.wclk[x] != clk:
                    num[f"bits out of {x}"] += 1
                    if pin != "D":
                        say("memory", q, f"{pin} sees {x}")
                    elif "E" not in p:
                        say("memory", q, f"no enable, and sees {x}")
                    elif not (b in n.through and q in inside):
                        empty(x, p["E"], q, b)
            if b in first and not (pin == "D" and q in second):
                say("sync", q, "sees the first flop of a synchroniser")
    for g, (t, ins) in n.gate.items():
        if any(b in first for b in ins):
            say("sync", g, "a gate sees the first flop of a synchroniser")
    for name, en, pins in n.mem_ports:
        clk = n.wclk[name]
        for b in [en] + pins:
            for kind, x in n.cone(b):
                if kind == "input" and not x.startswith("cfg_"):
                    where[x].add(clk)
                    if x == "rst":
                        say("input", b, f"rst reaches {name}")
                elif kind == "flop" and x != clk:
                    say("flop", b, f"{name} sees a flop of {x} with {clk}")
                elif kind == "memory" and n.wclk[x] != clk:
                    num[f"bits out of {x}"] += 1
                    if b == en:
                        say("memory", b, f"the write enable of {name} sees {x}")
                    else:
                        empty(x, en, b, b)
    for o, b in n.outputs:
        for kind, x in n.cone(b):
            if kind == "memory" and x[:-len("mem")] + "rempty" in n.names:
                say("memory", b, f"output {o} sees {x}")
    for x, c in where.items():
        if len(c) > 1:
            bad.add(("input", x, f"looked at with {' and '.join(sorted(c))}"))
    num["flops"], num["gates"], num["memories"], num["live inputs"] = len(n.ffs), len(n.gate), len(n.mems), len(where)
    return sorted(bad), dict(num), dict(gated)


def fault(k):
    file, old, new, what, want = F[k]
    text = open(os.path.join(SRC, "rtl", file + ".sv"), encoding="utf-8").read()
    assert text.count(old) == 1, (what, text.count(old))
    copy = os.path.join(HERE, "build", f"cross_{k}", file + ".sv")
    os.makedirs(os.path.dirname(copy), exist_ok=True)
    open(copy, "w", encoding="utf-8").write(text.replace(old, new))
    bad, *_ = check(netlist(f"cross_{k}", {"": SRC, file: copy}))
    return what, any(re.search(want, " ".join(b)) for b in bad), bad


def main():
    if sys.argv[1] == "check":
        ok = True
        for name, src, want in (("2227c28", SRC, set()), ("5846ea0", os.environ["OLD"], {"rl_v"})):
            bad, num, gated = check(netlist("net_" + name, {"": src}))
            got = {b[1].split(".")[-1] for b in bad}
            ok &= got == want
            print(f"{'ok  ' if got == want else 'FAIL'} {'the design' if not want else name}: {len(bad)} broken rules, {num}")
            for b in bad:
                print("     ", *b, sep="  ")
            for (to, mem), bits in gated.items():
                print(f"      gated: {to}, {bits} bits of {mem}")
        return 0 if ok else 1
    ok = True
    with ProcessPoolExecutor(int(os.environ.get("J", 4))) as pool:
        for what, good, bad in pool.map(fault, range(len(F))):
            ok &= good
            print(f"{'ok  ' if good else 'FAIL'} {what}: {len(bad)} broken rules{', for instance ' + ' '.join(bad[0]) if bad else ''}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

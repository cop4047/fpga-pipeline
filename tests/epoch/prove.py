"""Proof of the exposure gate of mdp_itch_book against the ledger in gate_props.sv:  make check | old | faults
base: it holds in the first cycles after any start.  step: if it holds, it holds one cycle later.  cover: the situations it is about can come up."""
import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ["SRC"]
BOOK = os.path.join(SRC, "rtl/mdp_itch_book.sv")
BUILT, SMALL = dict(SYM_W=3, LVL_W=6, ORD_AW=12, EP_W=13), dict(SYM_W=1, LVL_W=5, ORD_AW=7, EP_W=2)
CUT = "c_px c_sig z_neg fin w_sym w_col n_ask_lvl".split()                        # everything the gate looks at besides its own registers
RUNS = {f"built {i}": dict(BUILT, STOCK=i) for i in range(8)} | {f"small {i}": dict(SMALL, STOCK=i) for i in range(2)}
PARTS = [("base", 5), ("step", 2)]                                               # an induction over two cycles needs a base of two; five for a margin
F = [
    ("back = rl_v && !last_q &&", "back = rl_v &&", "orders of the last epoch give their shares back"),
    ("rl_ep == ep_q && !clr;", "!clr;", "shares of any epoch come back"),
    ("rl_ep == ep_q && !clr;", "rl_ep == ep_q;", "a release in the cycle of a clear comes off the new count"),
    ("rl_sym == SYM_W'(i) && rl_ep", "rl_ep", "a release counts for every stock"),
    ("EP_W'(clr && !last_q);", "EP_W'(clr);", "the number comes round (finding 22)"),
    ("assign ep_now[i] = ep_q + EP_W'(clr && !last_q);", "assign ep_now[i] = ep_q;", "a clear starts no epoch"),
    ("assign ord_ep = ep_now[ord_sym[SYM_W-1:0]];", "assign ord_ep = ep_now[0];", "the epoch of stock 0 for all"),
    ("last_q <= !rst && ep_now[i] == '1;", "last_q <= !rst && ep_q == '1;", "the last epoch is noticed one cycle late"),
    ("last_q <= !rst && ep_now[i] == '1;", "last_q <= ep_now[i] == '1;", "the flag of the last epoch outlives the reset by a cycle"),
    ("ep_q   <= rst ? '0 : ep_now[i];", "ep_q   <= ep_now[i];", "the epoch outlives the reset"),
    ("rl_v <= rel_valid && !rst;", "rl_v <= rel_valid;", "a release outlives the reset"),
    ("if (rel_valid) begin\n            rl_sym", "if (1'b1) begin\n            rl_sym", "SAME: the registers also load without a release"),
    ("base = clr  ? 32'd0   : exposure[i];", "base = exposure[i];", "a clear clears nothing"),
    ("base = clr  ? 32'd0   : exposure[i];", "base = exp_clr[i] ? 32'd0 : exposure[i];", "a clear works as long as it is high"),
    ("wire [31:0] inc  = sent ? cfg_qty : 32'd0;", "wire [31:0] inc  = (sent && !clr) ? cfg_qty : 32'd0;", "an order in the cycle of a clear is not counted"),
    ("$signed({2'b00, inc}) <= exp_room);", "34'sd0 <= exp_room);", "the test does not see the order that is being added"),
    ("$signed({2'b00, inc}) <= exp_room);", "$signed({2'b00, inc}) < exp_room);", "the last order that fits is refused"),
    ("exposure[i] <= base + inc - dec;", "exposure[i] <= base + inc;", "nothing comes back"),
    ("dec  = back ? 32'(rl_sh)", "dec  = back ? 32'(rl_sh[18:0])", "one bit of the shares is missing"),
    ("wire armed = fin && !fired[w_sym];", "wire armed = fin;", "a stock fires in cycles that follow each other"),
    ("(cfg_qty == 32'd0) || (cfg_qty > cfg_max_qty)", "(cfg_qty > cfg_max_qty)", "an order of 0 shares"),
]


def sh(cmd, limit, log):
    """Exit code, or None if there was no answer in time.  The whole process group goes with it, solvers included."""
    with open(log, "w") as f:
        q = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, cwd=HERE, start_new_session=True)
        try:
            return q.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            return None
        finally:
            try:
                os.killpg(q.pid, 9)
            except ProcessLookupError:
                pass


def build(name, par, opt="", file=BOOK):
    out = os.path.join(HERE, "build", name)
    os.makedirs(out, exist_ok=True)
    cut = "".join(f"select -assert-min 1 w:dut.{c}; cutpoint w:dut.{c}; " for c in CUT)
    script = (f"read_slang --unroll-limit=100000 -DSYNTHESIS {opt} {' '.join(f'-G {k}={v}' for k, v in par.items())} --top gate_props {file} gate_props.sv; "
              f"prep -top gate_props; flatten; {cut}opt_clean -purge; opt -full; async2sync; dffunmap; opt_clean; write_smt2 -wires {out}/m.smt2")
    if sh(["yosys", "-q", "-p", script], 900, f"{out}/yosys.txt") != 0:
        raise SystemExit(f"{name}: yosys failed, see {out}/yosys.txt")
    return out


def part(out, kind, steps, limit=3600):
    """(verdict, text): True proved or all reached, False refuted or not reached, None no answer."""
    log = f"{out}/{kind}.txt"
    rc = sh(["yosys-smtbmc", "--noprogress", "-s", "yices", "-t", str(steps), *{"base": [], "step": ["-i"], "cover": ["-c"]}[kind], "--dump-vcd", f"{out}/{kind}.vcd", f"{out}/m.smt2"], limit, log)
    text = open(log).read()
    if rc is None or "Status: " not in text:
        return None, "no answer"
    n = len(set(re.findall(r"Reached cover statement in step \d+ at \S+ (\S+)", text)))
    bad = sorted(set(re.findall(r"(?:Assert failed in|Unreached cover statement at) \S+ (\S+)", text)))
    return "Status: PASSED" in text, " ".join([f"{n} situations reached"] * (kind == "cover") + bad[:6])


def prove(opt, jobs):
    def one(job):
        name, kind, steps = job
        t = time.time()
        v, text = part(outs[name], kind, steps)
        print(f"{ {True: 'ok       ', False: 'FAILED   ', None: 'NO ANSWER'}[v]} {name:8} {kind:5} {time.time() - t:5.0f} s  {text}", flush=True)
        return v is True
    with ThreadPoolExecutor(jobs) as pool:
        outs = dict(zip(RUNS, pool.map(lambda n: build(n.replace(" ", "_"), RUNS[n], opt), RUNS)))
        return all(list(pool.map(one, [(n, *p) for n in RUNS for p in PARTS] + [("small 0", "cover", 30), ("small 1", "cover", 30)])))


def fault(k):
    """Noticed only if a promise at the ports (a_...) fails in the first cycles after a reset.  SAME: it changes nothing, and that takes the whole proof."""
    old, new, what = F[k]
    text = open(BOOK, encoding="utf-8").read()
    if text.count(old) != 1:
        return what, False, f"cannot be planted: {text.count(old)} places"
    d = os.path.join(HERE, "build", f"fault_{k}")
    os.makedirs(d, exist_ok=True)
    copy = os.path.join(d, "mdp_itch_book.sv")
    open(copy, "w", encoding="utf-8").write(text.replace(old, new))
    same = what.startswith("SAME")
    out = build(f"fault_{k}", dict(SMALL, STOCK=1), "" if same else "-DPORTS", copy)
    if same:
        got = [part(out, *p) for p in PARTS]
        return what, all(v is True for v, _ in got), "proved the same " + " ".join(t for _, t in got)
    v, text = part(out, "base", 16)
    return what, v is False and all(p.startswith("a_") for p in text.split()), text or "NOT NOTICED"


def main():
    a = argparse.ArgumentParser()
    a.add_argument("what", choices=("check", "faults"))
    a.add_argument("-j", type=int, default=4)
    a = a.parse_args()
    if a.what == "check":
        ok = prove(os.environ.get("OPT", ""), a.j)
        print("all proved" if ok else "NOT ALL PROVED")
    else:
        ok = True
        with ThreadPoolExecutor(a.j) as pool:
            for what, good, text in pool.map(fault, range(len(F))):
                ok &= good
                print(f"{'ok  ' if good else 'FAIL'} {what}: {text}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

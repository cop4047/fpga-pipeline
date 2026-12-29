"""The number of an order that never left, in the real top level (promises: head of cut_props.sv).  Started by the Makefile.

    prove.py check       every promise, for any length of time, with one clock, two clocks and two receive lines (Yosys, Bitwuzla)
    prove.py sim         the same checker in simulation, with random modules in place of those that are cut out: no promise fails, and every situation comes up (Verilator)
    prove.py faults      faults planted in the top level, the TX FIFO and the transmitter, one at a time, in that simulation: does a promise (a_...) fail?
Base: everything holds in the first 4 cycles.  Step: if everything holds in one cycle, each statement holds in the next one, asked one by one because the solver does not finish with all at once.
SRC: folder with rtl/.  Needs yosys, yosys-smtbmc and bitwuzla (OSS CAD Suite) and Verilator 5 in PATH, Verilator's own first.
"""
import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(HERE, "build")
SRC = os.environ["SRC"]
CUT = "mdp_itch_book mdp_itch_unit mdp_itch_frame mdp_pkt_fifo mdp_ouch_rx mdp_lat_hist mdp_ptp_rtc mdp_rst_sync mdp_sync2 mdp_async_fifo mdp_rx_cdc mdp_ab_trust mdp_ab_arb".split()      # cut out: their outputs are free
REAL = "mdp_itch_top mdp_ouch_tx mdp_tx_fifo mdp_fifo".split()
TOP, TX, TXQ = "mdp_itch_top", "mdp_ouch_tx", "mdp_tx_fifo"
SIZES = {"one": (0, 0), "two": (1, 0), "lines": (0, 1)}                          # ASYNC_CORE, AB
CYCLES, SEEDS = int(os.environ.get("CYCLES", "6000000")), int(os.environ.get("SEEDS", "16"))
NEVER = {"two": {"c_beg", "c_through", "c_end"}}                                 # with two clocks no frame begins while the kill is on, so what is cut has always waited in the FIFO: i_two is the proof

SAME = "SAME"
F = [                                                                            # file, old, new, what
    (TOP, "out_id <= 32'd1;", "out_id <= 32'd0;", "the count begins at 0"),
    (TOP, "if (rst_n)                       out_id <= 32'd1;\n        else if", "if", "the count goes on behind a reset"),
    (TOP, "else if (tx_first || tx_dropped) out_id", "else if (tx_first) out_id", "orders that were cut are not counted"),
    (TOP, "else if (tx_first || tx_dropped) out_id", "else if (tx_dropped) out_id", "orders that left are not counted"),
    (TOP, "else if (tx_first || tx_dropped) out_id", "else if ((m_tvalid && m_tready && m_tlast) || tx_dropped) out_id", "SAME: orders that left are counted at the end of their frame"),
    (TOP, "else if (tx_first || tx_dropped) out_id", "else if ((tx_first && m_tready && !kill_n) || tx_dropped) out_id", "an order that leaves while the kill switch is on is not counted"),
    (TOP, ".cut_v(tx_dropped), .cut_id(out_id)", ".cut_v(tx_dropped), .cut_id(tx_id)", "the newest order is named, not the one that was cut"),
    (TOP, ".cut_v(tx_dropped), .cut_id(out_id)", ".cut_v(tx_dropped), .cut_id(out_id + 32'd1)", "the order behind it is named"),
    (TOP, ".cut_v(tx_dropped), .cut_id(out_id)", ".cut_v(tx_dropped && kill_n), .cut_id(out_id)", "a cut behind the end of the kill is not told"),
    (TOP, ".tx_v(tx_take), .tx_id(tx_id)", ".tx_v(tx_first), .tx_id(tx_id)", "the tracker is told when the frame leaves, not when it begins"),
    (TOP, ".tx_sym(tx_req_word[64 +: SYM_W])", ".tx_sym(tx_req_word[65 +: SYM_W])", "the stock is read one bit too high"),
    (TOP, ".tx_qty(tx_req_word[19:0])", ".tx_qty({1'b0, tx_req_word[18:0]})", "one bit of the shares is missing"),
    (TOP, "kill_n <= risk_kill || (kill_n && (tx_req_valid || dbg_txq_count != '0));", "kill_n <= risk_kill;", "the kill does not hold itself"),
    (TOP, "(kill_n && (tx_req_valid || dbg_txq_count != '0))", "(kill_n && tx_req_valid)", "the kill does not wait for the TX FIFO"),
    (TOP, "(kill_n && (tx_req_valid || dbg_txq_count != '0))", "(kill_n && (tx_req_valid || dbg_txq_count > (TXQ_AW+1)'(12)))", "the kill lets the last frame go"),
    (TOP, ".s_first(tx_take)", ".s_first(tx_tvalid)", "every beat counts as the first one of a frame"),
    (TOP, ".lat(ts_prev - tx_stamp)", ".lat(ts_now - tx_stamp)", "the clock is read one cycle later"),
    (TOP, ".valid(tx_first), .lat", ".valid(tx_first || tx_dropped), .lat", "an order that was cut has a latency"),
    (TOP, ".start(tx_req_valid && !kill_n && tx_room)", ".start(tx_req_valid && !kill_n)", "an order begins without room for it"),
    (TXQ, "wire between = !any || (go && last);", "wire between = !any || go;", "a frame that is leaving is cut in the middle"),
    (TXQ, "wire between = !any || (go && last);", "wire between = (go && last);", "a kill while nothing waits is not seen"),
    (TXQ, "wire between = !any || (go && last);", "wire between = !any || last;", "a kill while the last beat waits for the MAC cuts it off"),
    (TXQ, "assign m_first  = m_tvalid && m_tready && first;", "assign m_first  = m_tvalid && first;", "the first beat counts in every cycle in which it waits"),
    (TXQ, "assign dropped  = any && dump_q && last;", "assign dropped  = any && dump_q && first;", "a cut is told with the first beat"),
    (TXQ, "assign dropped  = any && dump_q && last;", "assign dropped  = !empty && dump_q && last;", "a cut is not told if the last beat comes from the transmitter"),
    (TXQ, "wire go   = any && (m_tready || dump_q);", "wire go   = any && m_tready;", "the MAC sets the pace at which frames are taken out"),
    (TXQ, "(1 << AW) - FRAME - 2", "(1 << AW) - FRAME + 2", "a frame begins with four places too few"),
    (TXQ, "(1 << AW) - FRAME - 2", "(1 << AW) - FRAME - 3", "SAME: one place more is kept free"),
    (TX, "if (cnt == LAST) seq <= seq + 32'd1;", "if (take) seq <= seq + 32'd1;", "the number goes up while its digits are still needed"),
    (TX, "seq_hex[8*i +: 8] <= hex(seq[4*i +: 4]);", "if (take) seq_hex[8*i +: 8] <= hex(seq[4*i +: 4]);", "SAME: the digits are made once, when the order is taken"),
]


def sh(cmd, limit, log):
    """Exit code, or None if there was no answer in time."""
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


def files(swap=None, mods=REAL + CUT):
    return [(swap or {}).get(m, os.path.join(SRC, "rtl", m + ".sv")) for m in mods]


# ---- the proof
def build(size):
    out = os.path.join(BUILD, size)
    os.makedirs(out, exist_ok=True)
    a, ab = SIZES[size]
    script = (f"read_slang -DSYNTHESIS -G ASYNC_CORE={a} -G AB={ab} {' '.join('--blackboxed-module ' + m for m in CUT)} --top cut_props {' '.join(files())} cut_props.sv; "
              f"hierarchy -top cut_props; proc; flatten; cutpoint -blackbox; opt_clean; prep -top cut_props; memory_map; opt -full; async2sync; dffunmap; opt_clean; stat; write_smt2 -wires {out}/m.smt2")
    if sh(["yosys", "-p", script], 600, f"{out}/yosys.txt") != 0:
        raise SystemExit(f"{size}: yosys failed, see {out}/yosys.txt")
    return out


def base(out):
    rc = sh(["yosys-smtbmc", "--noprogress", "-s", "bitwuzla", "-t", "4", f"{out}/m.smt2"], 3600, f"{out}/base.txt")
    return rc == 0 and "Status: PASSED" in open(f"{out}/base.txt").read()


def step(out, k):
    """Statement number k one cycle behind any cycle in which all of them hold.  k = None: can there be such a cycle at all, behind a reset and with order x cut and beats waiting?"""
    f, m = f"{out}/step_{k}.smt2", "cut_props"
    goal = f"(assert (|{m}_n ok| s0)) (assert (|{m}_n cut| s0)) (assert (|{m}_n m_tvalid| s1)) (assert (|{m}_a| s1))" if k is None else f"(assert (not (|{m}_a {k}| s1)))"
    with open(f, "w") as o:
        o.write("(set-logic ALL)\n" + open(f"{out}/m.smt2").read() + f"""
(declare-const s0 |{m}_s|) (declare-const s1 |{m}_s|)
(assert (|{m}_h| s0)) (assert (|{m}_h| s1)) (assert (|{m}_u| s0)) (assert (|{m}_u| s1)) (assert (|{m}_t| s0 s1)) (assert (|{m}_a| s0))
{goal}
(check-sat)
""")
    sh(["bitwuzla", "--lang", "smt2", f], 3600, f + ".txt")
    os.remove(f)
    answer = open(f + ".txt").read().strip()
    return {"unsat": k is not None, "sat": k is None}.get(answer)                 # None: no answer, or an error


def check(jobs):
    ok = True
    with ThreadPoolExecutor(jobs) as pool:
        outs = dict(zip(SIZES, pool.map(build, SIZES)))
        text = {s: re.findall(r"^; yosys-smt2-assert (\d+) (\S+)", open(f"{o}/m.smt2").read(), re.M) for s, o in outs.items()}
        t = time.time()
        first = {s: pool.submit(base, o) for s, o in outs.items()}
        steps = {(s, None, "possible"): pool.submit(step, outs[s], None) for s in SIZES}
        steps |= {(s, int(k), name): pool.submit(step, outs[s], int(k)) for s in SIZES for k, name in text[s]}
        for s in SIZES:
            got = {(k, name): q.result() for (z, k, name), q in steps.items() if z == s}
            bad = [f"{name}: {'no answer' if v is None else 'does not hold'}" for (k, name), v in got.items() if v is not True]
            promises = {name for _, name in got if name.startswith("a_")}
            good = first[s].result() and not bad and len(promises) == 11
            ok &= good
            print(f"{'ok    ' if good else 'FAILED'} {s:6} base {'holds' if first[s].result() else 'FAILS'}, step: {len(got) - 1 - len(bad)} of {len(got) - 1} statements, {len(promises)} promises among them"
                  f"  ({time.time() - t:.0f} s)  {' '.join(bad)}", flush=True)
    print("all proved" if ok else "NOT ALL PROVED")
    return ok


# ---- the simulation
def stub(m, out):
    """A module with the ports of m whose outputs are random in every cycle.  Single bits have a rate that changes now and then."""
    text = re.sub(r"//.*|/\*.*?\*/", "", open(os.path.join(SRC, "rtl", m + ".sv"), encoding="utf-8").read())
    head = text[text.index("module " + m):]
    head = head[:head.index(");") + 2]
    if m == "mdp_rst_sync":
        body = "assign rst_o = arst;"
    else:
        clk = "rclk" if re.search(r"\brclk\b", head) and m == "mdp_async_fifo" else "clk"
        outs, one, bit = [], False, False
        for p in head[head.rindex(") (") if ") (" in head else head.index("("):].strip("();\n ").split(","):
            q = re.match(r"\s*(input|output)\s+logic\s*(.*?)\s*(\w+)\s*\)?\s*$", p, re.S)
            if q:
                one, bit = q[1] == "output", q[2] == ""
                outs += [(q[3], bit)] * one
            elif one:
                outs.append((p.strip(" \n)"), bit))
        body = "int rate = 50; always @(posedge " + clk + ") begin if ($urandom_range(150) == 0) case ($urandom_range(3)) 0: rate <= 0; 1: rate <= 6; 2: rate <= 50; default: rate <= 100; endcase\n"
        for name, bit in outs:
            wide = f"for (int i = 0; i < $bits({name}); i++) {name}[i] <= " + ("!(i >= 20 && i < 32) && " if name in ("ord_qty", "rd_data") else "") + "1'($urandom);"      # e_qty
            body += f"  {name} <= $urandom_range(99) < rate;\n" if bit else f"  {wide}\n"
        body += "end"
    path = os.path.join(out, m + ".sv")
    open(path, "w", encoding="utf-8").write(head + "\n" + body + "\nendmodule\n")
    return path


def binary(name, size, swap=None):
    out = os.path.join(BUILD, "sim_" + name)
    os.makedirs(out, exist_ok=True)
    a, ab = SIZES[size]
    src = files(swap, REAL) + [stub(m, out) for m in CUT if m != "mdp_itch_unit"]
    if sh(["verilator", "--cc", "--exe", "--build", "-j", "2", "-O3", "--assert", "--coverage-user", "+define+SYNTHESIS", "+define+SIM", "+define+PORTS", "-Wno-fatal", "-Wno-lint", "-Wno-style", "--top-module", "cut_props",
           f"-GASYNC_CORE={a}", f"-GAB={ab}", "-CFLAGS", "-O2 -std=c++20", "--Mdir", out, "-o", "cut", *src, "cut_props.sv", os.path.join(HERE, "cut.cpp")], 900, f"{out}/build.txt") != 0:
        raise SystemExit(f"{name}: verilator failed, see {out}/build.txt")
    return out


def run(out, seed):
    """(promise that failed or None, situations and how often)"""
    log = f"{out}/{seed}.txt"
    rc = sh([f"{out}/cut", str(seed), str(CYCLES), f"{out}/{seed}.cov"], 3600, log)
    text = open(log).read()
    bad = re.search(r"Assertion failed in \S*?(a_\w+)", text)
    if bad:
        return bad[1], {}
    if rc != 0 or "RESULT" not in text:
        return "no result: " + text[-200:], {}
    lines = open(os.path.join(HERE, "cut_props.sv"), encoding="utf-8").read().split("\n")
    seen = {}
    for x in re.findall(r"^C '(.*)' (\d+)$", open(f"{out}/{seed}.cov").read(), re.M):
        at = re.search(r"\x01l\x02(\d+)", x[0])
        name = re.match(r"\s*(c_\w+):", lines[int(at[1]) - 1])
        if name:
            seen[name[1]] = seen.get(name[1], 0) + int(x[1])
    return None, seen


def sim(jobs):
    ok = True
    with ThreadPoolExecutor(jobs) as pool:
        outs = dict(zip(SIZES, pool.map(lambda s: binary(s, s), SIZES)))
        for s in SIZES:
            got = list(pool.map(lambda seed: run(outs[s], seed), range(1, SEEDS + 1)))
            bad = [b for b, _ in got if b]
            total = {}
            for _, seen in got:
                for k, v in seen.items():
                    total[k] = total.get(k, 0) + v
            never = NEVER.get(s, set())
            good = not bad and len(total) == 10 and all(v == 0 if k in never else v >= 100 for k, v in total.items())
            ok &= good
            print(f"{'ok    ' if good else 'FAILED'} {s:6} {SEEDS} x {CYCLES} cycles, failed: {bad or 'nothing'}, situations: {total}", flush=True)
    return ok


def fault(k):
    file, old, new, what = F[k]
    text = open(os.path.join(SRC, "rtl", file + ".sv"), encoding="utf-8").read()
    if text.count(old) != 1:
        return False, what, f"cannot be planted: {text.count(old)} places"
    d = os.path.join(BUILD, f"fault_{k}")
    os.makedirs(d, exist_ok=True)
    copy = os.path.join(d, file + ".sv")
    open(copy, "w", encoding="utf-8").write(text.replace(old, new))
    out = binary(f"fault_{k}", "one", {file: copy})
    got = [b for b, _ in (run(out, seed) for seed in range(1, SEEDS + 1)) if b]
    if what.startswith(SAME):
        return not got, what, f"no promise fails in {SEEDS * CYCLES} cycles" if not got else " ".join(got)
    return bool(got) and all(b.startswith("a_") for b in got), what, f"{len(got)} of {SEEDS} runs: {' '.join(sorted(set(got)))}" if got else "NOT NOTICED"


def main():
    a = argparse.ArgumentParser()
    a.add_argument("what", choices=("check", "sim", "faults"))
    a.add_argument("-j", type=int, default=4)
    a = a.parse_args()
    if a.what != "faults":
        return 0 if {"check": check, "sim": sim}[a.what](a.j) else 1
    good = 0
    with ThreadPoolExecutor(a.j) as pool:
        for ok, what, text in pool.map(fault, range(len(F))):
            good += ok
            print(f"{'ok  ' if ok else 'FAIL'} {what}: {text}", flush=True)
    print(f"{good} of {len(F)} as expected")
    return 0 if good == len(F) else 1


if __name__ == "__main__":
    sys.exit(main())

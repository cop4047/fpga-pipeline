"""The number of an order that never left, in the real top level (promises: head of cut_props.sv).  Started by the Makefile.

    prove.py check       every promise, for any length of time, with one clock, two clocks and two receive lines; and the situations that have to come up
    prove.py faults      faults planted in the top level, the TX FIFO and the transmitter, one at a time: does a promise at the ports (a_...) fail in the first cycles behind a reset?
SRC: folder with rtl/.  Needs yosys and yosys-smtbmc 0.72 with bitwuzla and yices in PATH.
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
CUT = "mdp_itch_book mdp_itch_frame mdp_pkt_fifo mdp_ouch_rx mdp_lat_hist mdp_ptp_rtc mdp_rst_sync mdp_sync2 mdp_async_fifo mdp_rx_cdc mdp_ab_arb".split()      # cut out: their outputs are free
REAL = "mdp_itch_top mdp_ouch_tx mdp_tx_fifo mdp_fifo".split()
TOP, TX, TXQ = "mdp_itch_top", "mdp_ouch_tx", "mdp_tx_fifo"
SIZES = {"one": (0, 0), "two": (1, 0), "lines": (0, 1)}                          # ASYNC_CORE, AB
DEPTH = 52                                                                       # cycles in which a planted fault has to show, and a situation has to come up
NEVER = {"two": {"c_beg"}}                                                       # with two clocks no frame begins while kill_n is up (there is no start on the bare decision), so this one cannot come up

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
    (TXQ, "wire go   = any && (m_tready || dump_q);", "wire go   = any && m_tready;", "SLOW: the MAC sets the pace at which frames are taken out"),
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


def build(name, size, swap=None, opt=""):
    out = os.path.join(BUILD, name)
    os.makedirs(out, exist_ok=True)
    files = [(swap or {}).get(m, os.path.join(SRC, "rtl", m + ".sv")) for m in REAL + CUT]
    a, ab = SIZES[size]
    script = (f"read_slang -DSYNTHESIS {opt} -G ASYNC_CORE={a} -G AB={ab} {' '.join('--blackboxed-module ' + m for m in CUT)} --top cut_props {' '.join(files)} cut_props.sv; "
              f"hierarchy -top cut_props; proc; flatten; cutpoint -blackbox; opt_clean; prep -top cut_props; async2sync; dffunmap; opt_clean; stat; write_smt2 -wires {out}/m.smt2")
    if sh(["yosys", "-p", script], 600, f"{out}/yosys.txt") != 0:
        raise SystemExit(f"{name}: yosys failed, see {out}/yosys.txt")
    return out


def part(out, kind, solver, steps, limit=3600):
    """(verdict, text): True proved or all reached, False refuted or not reached, None no answer."""
    log = f"{out}/{kind}.txt"
    rc = sh(["yosys-smtbmc", "--noprogress", "-s", solver, "-t", str(steps), *{"base": [], "step": ["-i"], "cover": ["-c"]}[kind], "--dump-vcd", f"{out}/{kind}.vcd", f"{out}/m.smt2"], limit, log)
    text = open(log).read()
    if rc is None or "Status: " not in text:
        return None, "no answer"
    hit = set(re.findall(r"Reached cover statement in step \d+ at \S+ (\S+)", text))
    bad = sorted(set(re.findall(r"(?:Assert failed in|Unreached cover statement at) \S+ (\S+)", text)))
    return "Status: PASSED" in text, " ".join([f"{len(hit)} situations reached"] * (kind == "cover") + bad)


def check(jobs):
    runs = [(s, k, v, n) for s in SIZES for k, v, n in (("base", "bitwuzla", 4), ("step", "bitwuzla", 2), ("cover", "bitwuzla", DEPTH))]
    with ThreadPoolExecutor(jobs) as pool:
        outs = dict(zip(SIZES, pool.map(lambda s: build(s, s), SIZES)))

        def one(job):
            size, kind, solver, steps = job
            t = time.time()
            v, text = part(outs[size], kind, solver, steps)
            if kind == "cover" and v is False:
                v = set(re.findall(r"c_\w+", text)) == NEVER.get(size, set())
            print(f"{ {True: 'ok       ', False: 'FAILED   ', None: 'NO ANSWER'}[v]} {size:6} {kind:5} {time.time() - t:5.0f} s  {text}", flush=True)
            return v is True
        ok = all(list(pool.map(one, runs)))
    print("all proved" if ok else "NOT ALL PROVED")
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
    v, text = part(build(f"fault_{k}", "one", {file: copy}, "-DPORTS"), "base", "bitwuzla", DEPTH)
    if what.startswith(SAME):
        return v is True, what, f"no promise fails in {DEPTH} cycles" if v else text
    return v is False and all(p.startswith("a_") for p in text.split()), what, text or "NOT NOTICED"


def main():
    a = argparse.ArgumentParser()
    a.add_argument("what", choices=("check", "faults"))
    a.add_argument("-j", type=int, default=4)
    a = a.parse_args()
    if a.what == "check":
        return 0 if check(a.j) else 1
    good = 0
    with ThreadPoolExecutor(a.j) as pool:
        for ok, what, text in pool.map(fault, range(len(F))):
            good += ok
            print(f"{'ok  ' if ok else 'FAIL'} {what}: {text}", flush=True)
    print(f"{good} of {len(F)} as expected")
    return 0 if good == len(F) else 1


if __name__ == "__main__":
    sys.exit(main())

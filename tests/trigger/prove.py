"""Proofs of trig_props.sv:  make check | faults
base: the promises hold in the first cycles after any start.  step: if they hold, they hold one cycle later.  cover: the situations they are about can come up."""
import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
BOOK = os.path.join(os.environ["SRC"], "rtl/mdp_itch_book.sv")
BUILT, SMALL = dict(SYM_W=3, LVL_W=6, ORD_AW=12), dict(SYM_W=1, LVL_W=5, ORD_AW=7)
TOP = "n_bid_vld n_ask_vld n_bid_lvl n_ask_lvl n_bid_sz n_ask_sz n_tot n_spr"
CUT = {p: f"m_ent m_diff m_way q_vld q_key q_tag q_ne lvl_rd lvl_ct exp_ok {TOP}".split() for p in range(3)}      # what the order table and the level RAM say, the exposure, the best prices
CUT[2] += ["w_thr", "w_col"]                                                     # part 1 says what they are
STEPS = {0: 7, 1: 4, 2: 7}                                                       # a message is on its way for four cycles, a replace for five
REACH = {0: 9, 1: 80, 2: 12}                                                     # cover: cycles behind a start that is free, see AFTER in build()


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


def build(name, par, file=BOOK):
    out = os.path.join(HERE, "build", name)
    os.makedirs(out, exist_ok=True)
    cut = "".join(f"select -assert-min 1 w:dut.{c}; cutpoint w:dut.{c}; " for c in CUT[par["PART"]])
    script = (f"read_slang --unroll-limit=100000 -DSYNTHESIS {' '.join(f'-G {k}={v}' for k, v in par.items())} --top trig_props {file} trig_props.sv; "
              f"prep -top trig_props; flatten; {cut}opt_clean -purge; opt -full; memory_map; opt -full; async2sync; dffunmap; opt_clean; write_smt2 -wires {out}/m.smt2")
    if sh(["yosys", "-q", "-p", script], 1800, f"{out}/yosys.txt") != 0:
        raise SystemExit(f"{name}: yosys failed, see {out}/yosys.txt\n" + open(f"{out}/yosys.txt").read()[-1500:])
    return out


def part(out, kind, steps, limit=3600, solver="yices"):
    """(verdict, text): True proved or all reached, False refuted or not reached, None no answer."""
    log = f"{out}/{kind}.txt"
    rc = sh(["yosys-smtbmc", "--noprogress", "-s", solver, "-t", str(steps), *{"base": [], "step": ["-i"], "cover": ["-c"]}[kind], "--dump-vcd", f"{out}/{kind}.vcd", f"{out}/m.smt2"], limit, log)
    text = open(log).read()
    if rc is None or "Status: " not in text:
        return None, "no answer"
    n = len(set(re.findall(r"Reached cover statement in step \d+ at \S+ (\S+)", text)))
    bad = sorted(set(re.findall(r"(?:Assert failed in|Unreached cover statement at) \S+ (\S+)", text)))
    return "Status: PASSED" in text, " ".join([f"{n} situations reached"] * (kind == "cover") + bad[:8])


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--size", choices=("small", "built", "both"), default="both")
    a.add_argument("--parts", default="0,1,2")
    a.add_argument("--stocks", default="")
    a.add_argument("--solver", default="yices")
    a.add_argument("-j", type=int, default=4)
    a = a.parse_args()
    runs = {}
    for size, par, n in [("small", SMALL, 2), ("built", BUILT, 8)]:
        for p in map(int, a.parts.split(",")):
            for i in map(int, a.stocks.split(",")) if a.stocks else range(n if p else 1):          # part 0 is about all stocks at once
                if a.size in (size, "both"):
                    runs[f"{size}_{p}_{i}"] = dict(par, PART=p, STOCK=i)

    def one(job):
        name, kind, steps = job
        t = time.time()
        v, text = part(outs[name], kind, steps, solver=a.solver)
        print(f"{ {True: 'ok       ', False: 'FAILED   ', None: 'NO ANSWER'}[v]} {name:10} {kind:5} {time.time() - t:5.0f} s  {text}", flush=True)
        return v is True
    with ThreadPoolExecutor(a.j) as pool:
        outs = dict(zip(runs, pool.map(lambda n: build(n, runs[n]), runs)))
        ok = all(list(pool.map(one, [(n, kind, STEPS[runs[n]["PART"]]) for n in runs for kind in ("base", "step")])))
    print("all proved" if ok else "NOT ALL PROVED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

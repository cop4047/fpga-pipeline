"""Runs the proofs of this directory:  make -C formal          (what each one says is in its .sv file, what it means together in README.md)

    prove.py check          every proof; the book at the smallest size the design allows
    prove.py built          the book at the size mdp_itch_top builds
    prove.py faults         one fault at a time in a copy of the design: does the proof that is there for it still go through?
Options: -j solvers at a time, --only regex on the names.  Needs yosys and yosys-smtbmc 0.72 with bitwuzla and yices (OSS CAD Suite) in PATH.
Three parts to a proof: base (the facts hold in the first cycles after the start), step (if they hold, they hold one cycle later), cover (the situations it is about can come up).
"""
import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.environ.get("BUILD", os.path.join(HERE, "build"))
BOOK = "rtl/mdp_itch_book.sv"
SMALL = dict(SYM_W=1, LVL_W=5, ORD_AW=7, WAY_W=1)
BUILT = dict(SYM_W=3, LVL_W=6, ORD_AW=12, WAY_W=2)

# name: (top, design files, checker, parameters, [(part, solver, steps, limit in s)], options)
FIFO = ("fifo_props", ["rtl/mdp_fifo.sv"], "fifo.sv")
PKT = ("pkt_fifo_props", ["rtl/mdp_pkt_fifo.sv"], "pkt_fifo.sv")
ASYNC = ("async_fifo_props", ["rtl/mdp_async_fifo.sv"], "async_fifo.sv")
ARB = ("ab_arb_props", ["rtl/mdp_ab_arb.sv"], "ab_arb.sv")
RX = ("rx_cdc_props", ["rtl/mdp_rx_cdc.sv"], "rx_cdc.sv")
ORDERS, SUMS, ROWS = (("book_%s_props" % n, [BOOK], "book_%s.sv" % n) for n in ("orders", "sums", "rows"))
CHECK = {
    "fifo 120x128":      (*FIFO, dict(W=120, AW=7), [("base", "yices", 4, 100), ("step", "yices", 2, 100)]),
    "fifo 8x8":          (*FIFO, dict(W=8, AW=3), [("base", "yices", 24, 100), ("step", "yices", 2, 100), ("cover", "yices", 40, 100)]),
    "pkt_fifo 344x128":  (*PKT, dict(W=344, AW=7), [("base", "yices", 4, 100), ("step", "yices", 2, 300)]),
    "pkt_fifo 8x8":      (*PKT, dict(W=8, AW=3), [("base", "yices", 16, 100), ("step", "yices", 2, 100), ("cover", "yices", 30, 100)]),
    "frame_end":         ("frame_end_props", ["rtl/mdp_itch_unit.sv", "rtl/mdp_itch_frame.sv"], "frame_end.sv", {},
                          [("base", "yices", 4, 100), ("step", "yices", 5, 100), ("cover", "yices", 20, 100)]),
    "frame_end two lines": ("frame_end_props", ["rtl/mdp_itch_unit.sv", "rtl/mdp_itch_frame.sv"], "frame_end.sv", dict(WITNESS=1),
                          [("base", "yices", 6, 100), ("step", "yices", 5, 100)]),
    "async_fifo 344x32": (*ASYNC, dict(W=344, AW=5), [("base", "bitwuzla", 4, 300), ("step", "bitwuzla", 2, 900)]),
    "async_fifo 120x128": (*ASYNC, dict(W=120, AW=7), [("base", "bitwuzla", 4, 300), ("step", "bitwuzla", 2, 900)]),
    "async_fifo 4x4":    (*ASYNC, dict(W=4, AW=2), [("base", "yices", 18, 100), ("step", "yices", 3, 100), ("cover", "yices", 34, 100)]),
    "pkt_fifo 408x256":  (*PKT, dict(W=408, AW=8), [("base", "yices", 4, 100), ("step", "yices", 2, 600)]),            # the two lines of AB = 1
    "async_fifo 74x16":  (*ASYNC, dict(W=74, AW=4, REG_OUT=1), [("base", "bitwuzla", 4, 300), ("step", "bitwuzla", 2, 900)]),
    "ab_arb":            (*ARB, dict(W=344), [("base", "yices", 8, 300), ("step", "yices", 4, 300)]),
    "ab_arb small":      (*ARB, dict(W=4), [("cover", "yices", 24, 300)]),
    "rx_cdc":            (*RX, {}, [("base", "yices", 8, 100), ("step", "yices", 2, 100), ("cover", "yices", 14, 100)]),
    "book_orders small": (*ORDERS, SMALL, [("base", "bitwuzla", 4, 300), ("step", "bitwuzla", 3, 300)]),
    "book_sums small":   (*SUMS, SMALL, [("base", "bitwuzla", 4, 300), ("step", "bitwuzla", 3, 300)]),
    "book_rows small 0": (*ROWS, dict(SMALL, WATCH=0), [("base", "bitwuzla", 3, 300), ("split", "bitwuzla,yices", 1, 300)]),
    "book_rows small 1": (*ROWS, dict(SMALL, WATCH=1), [("base", "bitwuzla", 3, 300), ("split", "bitwuzla,yices", 1, 300)]),
    "book_orders cover": (*ORDERS, SMALL, [("cover", "bitwuzla", 12, 1200)], "-DAFTER_SWEEP"),
    "book_sums cover":   (*SUMS, SMALL, [("cover", "bitwuzla", 12, 600)], "-DAFTER_SWEEP"),
    "book_rows cover":   (*ROWS, SMALL, [("cover", "bitwuzla", 16, 600)], "-DAFTER_SWEEP"),
}
BUILT_SIZE = {
    "book_orders built": (*ORDERS, BUILT, [("base", "bitwuzla", 4, 1200), ("step", "bitwuzla", 3, 1200)]),
    "book_sums built":   (*SUMS, BUILT, [("base", "bitwuzla", 4, 1200), ("step", "bitwuzla", 3, 1200)]),
    **{f"book_rows built {i}": (*ROWS, dict(BUILT, WATCH=i), [("base", "bitwuzla", 3, 1200), ("split", "bitwuzla,yices", 1, 1800)]) for i in range(8)},
}


def sh(cmd, limit, log):
    """Exit code, or None if there was no answer in time.  The whole process group goes with it, solvers included."""
    with open(log, "w") as f:
        q = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, cwd=ROOT, start_new_session=True)
        try:
            return q.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            return None
        finally:
            try:
                os.killpg(q.pid, 9)
            except ProcessLookupError:
                pass


def build(name, proof, src=ROOT):
    """The design with its checker as an SMT-LIB model."""
    top, files, checker, par, _, *opt = proof
    out = os.path.join(BUILD, re.sub(r"\W+", "_", name))
    os.makedirs(out, exist_ok=True)
    files = " ".join([os.path.join(src, f) for f in files] + [os.path.join("formal", checker)])
    read = f"read_slang -I formal --unroll-limit 20000 -DSYNTHESIS {' '.join(opt)} {' '.join(f'-G {k}={v}' for k, v in par.items())} --top {top} {files}"
    if top == "async_fifo_props":                                             # two clocks: every flip-flop looks at its clock in each global step
        rest = "read_verilog -formal -sv formal/gstep.v; hierarchy -check -top {0}; proc; flatten; opt -full; memory -nordff -nomap; clk2fflogic; opt -full; dffunmap"
    else:
        rest = "prep -top {0}; flatten; opt -full; async2sync; dffunmap; opt_clean"
    script = f"{read}; {rest.format(top)}; write_smt2 -wires {out}/m.smt2"
    if sh(["yosys", "-q", "-p", script], 600, f"{out}/yosys.txt") != 0:
        raise SystemExit(f"{name}: yosys failed, see {out}/yosys.txt")
    return out


def part(out, kind, solver, steps, limit, jobs, stop=False):
    """(verdict, text): True proved or all reached, False refuted or not reached, None no answer."""
    log = f"{out}/{kind}.txt"
    if kind == "split":
        rc = sh([sys.executable, "-B", "formal/step.py", f"{out}/m.smt2", str(steps), "-s", solver, "-j", str(jobs), "--limit", str(limit)] + ["--stop"] * stop, None, log)
    else:
        rc = sh(["yosys-smtbmc", "--noprogress", "-s", solver, "-t", str(steps), *{"base": [], "step": ["-i"], "cover": ["-c"]}[kind], f"{out}/m.smt2"], limit, log)
    text = open(log).read()
    if kind == "split":
        return {0: True, 1: False}.get(rc), (text.strip().splitlines() or ["?"])[-1]
    if rc is None or "Status: " not in text:
        return None, "no answer"
    n = len(set(re.findall(r"Reached cover statement in step \d+ at \S+ (\S+)", text)))
    bad = re.findall(r"(?:Assert failed in|Unreached cover statement at) \S+ (\S+)", text)
    return "Status: PASSED" in text, " ".join([f"{n} situations reached"] * (kind == "cover") + bad[:4])


def prove(todo, jobs):
    with ThreadPoolExecutor(jobs) as pool:
        t0 = time.time()
        outs = dict(zip(todo, pool.map(lambda n: build(n, todo[n]), todo)))
        def one(job):
            name, (kind, solver, steps, limit) = job
            t = time.time()
            v, text = part(outs[name], kind, solver, steps, limit, jobs)
            print(f"{ {True: 'ok       ', False: 'FAILED   ', None: 'NO ANSWER'}[v]} {name:20} {'step' if kind == 'split' else kind:5} {time.time() - t:5.0f} s  {text}", flush=True)
            return v is True
        parts = [(n, p) for n in todo for p in todo[n][4]]
        res = list(pool.map(one, [p for p in parts if p[1][0] != "split"]))
    ok = all(res + [one(p) for p in parts if p[1][0] == "split"])                # these start `jobs` solvers on their own, so one after the other
    print(f"{'all proved' if ok else 'NOT ALL PROVED'}, {time.time() - t0:.0f} s")
    return ok


def main():
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=("check", "built", "faults"))
    p.add_argument("-j", type=int, default=max(2, (os.cpu_count() or 4) // 2))
    p.add_argument("--only", default="")
    a = p.parse_args()
    if a.what == "faults":
        import faults
        return faults.run(a.j, a.only)
    todo = {n: p for n, p in {"check": CHECK, "built": BUILT_SIZE}[a.what].items() if re.search(a.only, n)}
    if not todo:
        raise SystemExit("no proof of that name")
    return 0 if prove(todo, a.j) else 1


if __name__ == "__main__":
    sys.exit(main())

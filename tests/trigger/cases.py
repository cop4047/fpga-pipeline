"""The microprice inequality (a_micro of trig_props.sv), one question for each E and each value of the five low bits of the spread: 512 in all, which is every case there is.  One question for all is too
much for a solver, because it multiplies; with both numbers fixed it only adds.  One state is enough: the registers that it reads are those of i_switch, which part 3 proves on its own.
    cases.py model.smt2 [-s solver,solver] [-j jobs] [--limit seconds]"""
import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../formal"))
import step  # noqa: E402


def model(path):
    """The design in one state as plain SMT-LIB, with names for E, the spread and the facts."""
    sys.path.insert(0, step.SMTIO)
    from smtio import SmtIo, SmtOpts
    fs, top = step.facts(path)
    opts = SmtOpts()
    opts.solver, opts.timeinfo, opts.noincr = "bitwuzla", False, True
    with open(path + ".cases", "w") as opts.debug_file:
        smt = SmtIo(opts=opts)
        smt.setup()
        for line in open(path):
            smt.write(line)
        smt.write(f"(declare-fun s0 () |{top}_s|)")
        for x in (f"(|{top}_u| s0)", f"(|{top}_h| s0)", f"(not (|{top}_is| s0))"):
            smt.write(f"(assert {x})")
        for i in range(9):                                     # C8 to C5: E, C4 to C0: the spread
            smt.write(f"(declare-fun C{i} () Bool)")
            smt.write(f"(assert (= C{i} (= ((_ extract {i if i < 5 else i - 5} {i if i < 5 else i - 5}) (|{top}_n {'dut.n_spr' if i < 5 else 'cfg_sig_edge'}| s0)) #b1)))")
        for n, _ in fs:
            smt.write(f"(declare-fun Q{n} () Bool)")
            smt.write(f"(assert (= Q{n} (|{top}_a {n}| s0)))")
    os._exit(0)


def solve(path, solvers, jobs, limit, only=range(512)):
    """{answer: number of cases}, seconds of the slowest."""
    if os.path.exists(path + ".cases"):
        os.remove(path + ".cases")
    if os.spawnl(os.P_WAIT, sys.executable, sys.executable, "-B", os.path.abspath(__file__), path, "--translate") or not os.path.exists(path + ".cases"):
        raise SystemExit("translation failed")
    fs = step.facts(path)[0]
    known = [n for n, x in fs if x.split(".")[-1].startswith("i_")]
    goal = [n for n, x in fs if x.endswith("a_micro")]
    assert len(goal) == 1
    text = open(path + ".cases", "rb").read()

    def one(c):
        t = time.time()
        for s in solvers:
            if ans := step.ask(text + "".join(f"\n(assert {f'C{i}' if c >> i & 1 else f'(not C{i})'})" for i in range(9)).encode() + b"\n", s, goal, known, limit):
                break
        return ans, time.time() - t
    with ThreadPoolExecutor(jobs) as pool:
        r = list(pool.map(one, only))
    return {k: sum(a == k for a, _ in r) for k in {a for a, _ in r}}, max(t for _, t in r)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("model")
    p.add_argument("-s", default="bitwuzla,yices")
    p.add_argument("-j", type=int, default=6)
    p.add_argument("--limit", type=int, default=120)
    p.add_argument("--stride", type=int, default=1, help="every n-th case only; never a proof")
    p.add_argument("--translate", action="store_true", help="internal")
    a = p.parse_args()
    if a.translate:
        model(a.model)
    got, slow = solve(a.model, a.s.split(","), a.j, a.limit, range(13 % a.stride, 512, a.stride))
    print(got, f"slowest {slow:.1f} s")
    sys.exit(0 if set(got) == {"unsat"} and a.stride == 1 else 1)

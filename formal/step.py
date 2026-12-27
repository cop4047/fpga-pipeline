"""Induction step of a proof, one question per asserted fact, many solvers at a time.

`yosys-smtbmc -i -t K` asks once: K steps in which all facts hold, then one in which ANY of them fails, is that possible?  Here the last part is asked for each fact (or a few facts
of the same kind) on its own.  Together the answers say the same: "none of them can fail" is the and of "this one cannot fail".  The hypothesis, the assumptions and the design
are the same in every question.

Facts called i_* or j_* are what the induction rests on: they alone are taken to hold in the first K steps.  In the last step a j_* may use the i_*, and a_*, the statements about
the design, may use both: what holds there does so because its own question said so, and no fact uses one that uses it.  An a_* is therefore only proved if every i_* and j_* is,
and the exit code says whether all are.
Reading and writing SMT-LIB is left to smtio.py of Yosys.

    step.py model.smt2 K [-s solver,solver] [-j jobs] [--limit seconds] [--group facts]      exit 0: proved, 1: a fact can fail, 2: no answer for at least one
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

SMTIO = os.path.join(os.path.dirname(os.path.realpath(shutil.which("yosys") or "yosys")), "..", "share", "yosys", "python3")


def facts(path):
    """[(number, name)] of the assertions of the only module in the file, and its name."""
    out, top = [], None
    for line in open(path):
        if m := re.match(r"; yosys-smt2-assert (\d+) (\S+)", line):
            out.append((int(m[1]), m[2]))
        elif m := re.match(r"; yosys-smt2-topmod (\S+)", line):
            top = m[1]
    if not out or top is None:
        raise SystemExit(f"{path}: no assertion found")
    return out, top


def translate(path, top, k, lemmas, named, out):
    """In a process of its own.  Writes the K steps as plain SMT-LIB: the lemmas hold in the first K of them, and Qn stands for fact n in the last one."""
    sys.path.insert(0, SMTIO)
    from smtio import SmtIo, SmtOpts
    opts = SmtOpts()
    opts.solver, opts.timeinfo, opts.noincr = "bitwuzla", False, True              # noincr: it does not start a solver before it is asked something
    with open(out + ".tmp", "w") as opts.debug_file:
        smt = SmtIo(opts=opts)
        smt.setup()
        for line in open(path):
            smt.write(line)
        for i in range(k + 1):
            smt.write(f"(declare-fun s{i} () |{top}_s|)")
            smt.write(f"(assert (|{top}_u| s{i}))")
            smt.write(f"(assert (|{top}_h| s{i}))")
            smt.write(f"(assert (not (|{top}_is| s{i})))")
            if i:
                smt.write(f"(assert (|{top}_t| s{i - 1} s{i}))")
            for n in lemmas if i < k else []:
                smt.write(f"(assert (|{top}_a {n}| s{i}))")
        for n in named:
            smt.write(f"(declare-fun Q{n} () Bool)")
            smt.write(f"(assert (= Q{n} (|{top}_a {n}| s{k})))")
    os.rename(out + ".tmp", out)
    os._exit(0)


SOLVER = {"bitwuzla": ["bitwuzla", "--lang", "smt2"], "yices": ["yices-smt2"], "boolector": ["boolector", "--smt2"]}


def ask(model, solver, numbers, known, limit):
    """sat (one of the facts can fail), unsat or None."""
    text = [f"(assert Q{n})" for n in known] + ["(assert (or false " + " ".join(f"(not Q{n})" for n in numbers) + "))", "(check-sat)", ""]
    q = subprocess.Popen(SOLVER[solver], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        out = q.communicate(model + "\n".join(text).encode(), timeout=limit)[0].decode().split()
    except subprocess.TimeoutExpired:
        return None
    finally:
        try:
            os.killpg(q.pid, 9)
        except ProcessLookupError:
            pass
    if out[-1:] in (["sat"], ["unsat"]) and "error" not in " ".join(out):
        return out[-1]
    raise SystemExit(f"{solver}: {' '.join(out)[:500]}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("model")
    p.add_argument("k", type=int)
    p.add_argument("-s", default="bitwuzla")
    p.add_argument("-j", type=int, default=12)
    p.add_argument("--limit", type=int, default=600)
    p.add_argument("--group", type=int, default=8)
    p.add_argument("--only", default="", help="ask only for facts whose name matches; never a proof")
    p.add_argument("--stop", action="store_true", help="end with the first fact that can fail")
    p.add_argument("--translate", default="", help="internal")
    a = p.parse_args()
    lemmas = [n for n, name in facts(a.model)[0] if name.split(".")[-1].startswith(("i_", "j_"))]
    base = [n for n in lemmas if dict(facts(a.model)[0])[n].split(".")[-1].startswith("i_")]
    every = [n for n, _ in facts(a.model)[0]]
    if a.translate:                                                              # "<K>.<all or lemmas>"
        k, which = a.translate.split(".")
        return translate(a.model, facts(a.model)[1], int(k), lemmas, every if which == "all" else lemmas, f"{a.model}.{a.translate}")
    todo = [f"{a.k}.lemmas", "0.all"] + ([f"{a.k}.all"] if a.k else [])
    for q in [subprocess.Popen([sys.executable, "-B", os.path.abspath(__file__), a.model, str(a.k), "--translate", t]) for t in todo]:
        if q.wait():
            raise SystemExit("translation failed")
    model = {t: open(f"{a.model}.{t}", "rb").read() for t in todo}
    kinds = {}
    for n, name in facts(a.model)[0]:
        kinds.setdefault(name.split(".")[-1] if ".g_l[" in name else name, []).append((n, name))              # the copies of a fact in a generate loop
    if a.only:
        kinds = {k: v for k, v in kinds.items() if re.search(a.only, k)}
    jobs = [v[i:i + a.group] for v in kinds.values() for i in range(0, len(v), a.group)]

    def one(job):
        t, got = time.time(), "no answer"
        stage = 0 if job[0][0] in base else 1 if job[0][0] in lemmas else 2
        ways = [(k, s) for k in ([0] if stage else []) + [a.k] for s in a.s.split(",")]
        for k, solver in ways:                                                   # derived facts: first from the others in one state alone
            known = {0: [], 1: base, 2: lemmas}[stage]
            ans = ask(model[f"{k}.all" if stage == 2 or k < a.k else f"{k}.lemmas"], solver, [n for n, _ in job], known, min(a.limit, 60) if k < a.k else a.limit)
            if ans == "sat" and k < a.k:
                continue                                                         # one state is not enough, which says nothing yet
            if ans:
                got = ans
                break
        sec = time.time() - t
        if got != "unsat":
            print({"sat": "CAN FAIL ", "no answer": "NO ANSWER"}[got], f"{sec:5.0f} s ", " ".join(name for _, name in job[:3]), "..." if len(job) > 3 else "", flush=True)
        if got == "sat" and a.stop:
            sys.stdout.flush()
            os._exit(1)
        return got, sec, job

    with ThreadPoolExecutor(a.j) as pool:
        res = list(pool.map(one, jobs))
    bad = [r for r in res if r[0] != "unsat"]
    n, slow = sum(len(r[2]) for r in res), max(res, key=lambda r: r[1])
    print(f"step {a.k}: {n - sum(len(r[2]) for r in bad)} of {n} facts hold, {len(jobs)} questions, slowest {slow[1]:.0f} s ({slow[2][0][1]})")
    if a.only:
        return 2
    return 1 if any(r[0] == "sat" for r in bad) else 2 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

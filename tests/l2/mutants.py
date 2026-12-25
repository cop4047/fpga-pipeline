#!/usr/bin/env python3
"""Does l2.cpp notice a wrong book on its own?

One fault at a time in a temporary copy of rtl/mdp_itch_book.sv: the `hazard` suite of tb_itch/mutation_test.py (forwarding, cached levels, counts), its
`halt` suite (trading halts) and some in the search for the fifth level.  The assertions inside the RTL are compiled out, so only the comparison with the outside book can find it.

  python3 mutants.py [-j N] [-k text]        after `make build/l2`; exit code 0 only if every fault is found, or is listed in NOT_VISIBLE

Only the changed design and view.cpp are compiled for each fault; l2.cpp and Verilator's runtime come from build/.
"""
import argparse
import collections
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
BOOK = os.path.join(ROOT, "rtl", "mdp_itch_book.sv")
COMMON = ("build/l2.o", "build/verilated.o", "build/verilated_threads.o", "view.cpp", "view.h", "book.vlt")       # copied once: /mnt/c is slow

# faults that need more than four levels, or one special placement, to show
OWN = [
    ("for (int i = N_LVL-1; i >= 0; i--) if (m5_a[i]) c5_a = LVL_W'(i);", "for (int i = 0; i < N_LVL; i++) if (m5_a[i]) c5_a = LVL_W'(i);", "fifth ask: the farthest level instead of the nearest"),
    ("for (int i = 0; i < N_LVL; i++)    if (m5_b[i]) c5_b = LVL_W'(i);", "for (int i = N_LVL-1; i >= 0; i--) if (m5_b[i]) c5_b = LVL_W'(i);", "fifth bid: the farthest level instead of the nearest"),
    ("for (int i = N_LVL-1; i >= 0; i--) if (m5_a[i])", "for (int i = N_LVL-2; i >= 0; i--) if (m5_a[i])", "fifth ask: level 63 not searched"),
    ("(w_side ? (|m5_a) : (|m5_b));", "(w_side ? (|m5_a) : (|m5_b[N_LVL-1:1]));", "fifth bid: level 0 not searched"),
    ("(LVL_W'(i) > k4_lvl);", "(LVL_W'(i) > k4_lvl) && !(i == 47 && k4_lvl == 6'd12);", "fifth ask: missed for one pair of levels, 12 and 47"),
    ("(LVL_W'(i) < k4_lvl);", "(LVL_W'(i) < k4_lvl) && !(i == 3 && k4_lvl == 6'd58);", "fifth bid: missed for one pair of levels, 58 and 3"),
    ("(LVL_W'(i) < k4_lvl);", "(LVL_W'(i) <= k4_lvl);", "fifth bid: the fourth again"),
    ("c5_vld = k4_vld && (w_side ? (|m5_a) : (|m5_b));", "c5_vld = 1'b0;", "fifth level never found: a book that is four levels deep"),
    ("up4 ? c5_lvl : s4_lvl;", "(up4 && !up3) ? c5_lvl : s4_lvl;", "fifth level taken only when the fourth itself goes"),
]

# label -> why this harness cannot see it
LIMITS_OPEN = "every risk limit is open here; tb_itch/test_book.py tests them"
ONE_RESET = "every run here has one reset and eight different names; tb_itch/test_book.py tests the rest"
NOT_VISIBLE = {
    "halt: the last message counts again after a reset": ONE_RESET,
    "halt: a message outlives a reset of one cycle": ONE_RESET,
    "halt: only the first of two places with the same name": ONE_RESET,
    "risk: sent orders not added to the exposure": LIMITS_OPEN,
    "risk: exposure test one order late": LIMITS_OPEN,
}

# The first run that fails decides.  QUICK finds nearly all and is built without optimisation, which takes a third of the time; the rest is for what it misses.
QUICK = [("deep", "1", "60000"), ("deep", "2", "60000"), ("halts", "3", "1")]
REST = [("deep", "3", "400000"), ("deep", "4", "400000"), ("nearest", "ask", "1"), ("nearest", "bid", "2"), ("stack", "ask"), ("stack", "bid"),
        ("walk", "ask", "1", "3", "1"), ("walk", "bid", "1", "3", "2"), ("fives", "ask", "0", "48"), ("fives", "bid", "0", "48")]


def book_suites():
    spec = importlib.util.spec_from_file_location("mutation_test", os.path.join(ROOT, "tb_itch", "mutation_test.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert all(m[0] == "mdp_itch_book.sv" for m in mod.HAZARD_MUTANTS)
    return [(m[1], m[2], m[3]) for m in mod.HAZARD_MUTANTS + [m for m in mod.HALT_MUTANTS if m[0] == "mdp_itch_book.sv"]]


def one(common, label, text):
    """(label, the run that found it or None, message)"""
    with tempfile.TemporaryDirectory(prefix="l2mut_") as d:
        with open(os.path.join(d, "mdp_itch_book.sv"), "w", encoding="utf-8") as fh:
            fh.write(text)
        inc = subprocess.run(["verilator", "--getenv", "VERILATOR_ROOT"], stdout=subprocess.PIPE, text=True).stdout.strip() + "/include"
        call = lambda cmd: subprocess.run(cmd, cwd=d, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=300)
        p = call(["verilator", "--cc", "-O3", "--x-initial", "unique", "+define+SYNTHESIS", "--top-module", "mdp_itch_book", "--Mdir", "b", f"{common}/book.vlt", "mdp_itch_book.sv"])
        if p.returncode:
            return label, "ERROR", p.stdout[-600:]
        with open(os.path.join(d, "one.cpp"), "w") as fh:             # everything that depends on the changed design, in one compiler run
            fh.write("".join(f'#include "{f}"\n' for f in sorted(os.listdir(os.path.join(d, "b"))) if f.endswith(".cpp")) + '#include "view.cpp"\n')
        for opt, runs in (("-O0", QUICK), ("-O1", REST)):
            p = call(["g++", opt, "-w", "-std=c++20", "-DVERILATOR=1", "-DVM_COVERAGE=0", "-DVM_SC=0", "-DVM_TIMING=0", "-DVM_TRACE=0", "-DVM_TRACE_FST=0", "-DVM_TRACE_VCD=0", "-DVM_TRACE_SAIF=0",
                      "-Ib", f"-I{common}", f"-I{inc}", f"-I{inc}/vltstd", "one.cpp", f"{common}/l2.o", f"{common}/verilated.o", f"{common}/verilated_threads.o", "-o", "l2", "-lpthread"])
            if p.returncode:
                return label, "ERROR", p.stdout[-600:]
            for r in runs:
                p = call([os.path.join(d, "l2"), *r])
                if p.returncode == 1 and p.stdout.startswith("FAIL"):
                    return label, r[0], p.stdout.splitlines()[0]
                if p.returncode:
                    return label, "ERROR", f"{r}: exit code {p.returncode}\n{p.stdout[-600:]}"
    return label, None, ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-j", type=int, default=max(1, (os.cpu_count() or 4) // 2))
    ap.add_argument("-k", default="", help="only faults with this text in their name")
    a = ap.parse_args()
    src = open(BOOK, encoding="utf-8").read()
    jobs = [("unchanged design", src)]
    for old, new, label in book_suites() + OWN:
        if a.k not in label:
            continue
        text = src
        for x, y in old if isinstance(old, list) else [(old, new)]:
            if text.count(x) != 1:
                print(f"[ERROR] {label}: pattern found {text.count(x)} times: {x[:60]}")
                return 2
            text = text.replace(x, y)
        jobs.append((label, text))
    found, unseen, errors = collections.Counter(), [], 0
    with tempfile.TemporaryDirectory(prefix="l2common_") as common, ThreadPoolExecutor(max_workers=a.j) as pool:
        for f in COMMON:
            shutil.copy(os.path.join(HERE, f), common)
        for fut in as_completed([pool.submit(one, common, *j) for j in jobs]):
            label, by, msg = fut.result()
            if label == "unchanged design":
                if by:
                    print(f"[INVALID] the unchanged design fails: {msg}")
                    pool.shutdown(cancel_futures=True)
                    return 2
                print("[ok] the unchanged design passes every run", flush=True)
            elif by == "ERROR":
                errors += 1
                print(f"[ERROR] {label}: {msg}", flush=True)
            elif by:
                found[by] += 1
                print(f"[found by {by}] {label}: {msg}", flush=True)
            else:
                unseen.append(label)
                print(f"[not found] {label}" + (f"  (expected: {NOT_VISIBLE[label]})" if label in NOT_VISIBLE else ""), flush=True)
    total = sum(found.values())
    print(f"{total} of {total + len(unseen)} faults found, by the first of these runs that failed: " + ", ".join(f"{k} {v}" for k, v in found.most_common()))
    return 1 if errors or set(unseen) - set(NOT_VISIBLE) else 0


if __name__ == "__main__":
    sys.exit(main())

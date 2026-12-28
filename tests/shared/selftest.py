#!/usr/bin/env python3
"""Does the bit map notice when one of the three leaves out a bit, or looks at one more?  Plants one fault at a time and runs bits.py on it.

Every fault gets its own copy of the sources in build/fault_N, all of them at the same time.  A fault counts as found only if the map reports exactly the
fields it touches.
"""
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
FRAME, BOOK, CPP, MODEL = "rtl/mdp_itch_frame.sv", "rtl/mdp_itch_book.sv", "baseline/cpu_itch50.cpp", "model/itch50.py"
FAULTS = [                                                           # what, file, old, new, group of the map, fields it has to report
    ("RTL compares only 32 bits of the sequence number", FRAME, "ahead  = {1'b0, seq_q} - {1'b0, exp_q};", "ahead  = {33'b0, seq_q[31:0]} - {33'b0, exp_q[31:0]};",
     "packet", {"MoldUDP64 sequence number"}),
    ("RTL leaves out the top bit of the order reference", BOOK, "k_ref <= dx_first ? r_ref2 : in_data[199:136];", "k_ref <= dx_first ? r_ref2 : {1'b0, in_data[198:136]};",
     "D", {"order reference"}),
    ("C++ leaves out the top bit of the price of an Add", CPP, "px = be32(m + 32);", "px = be32(m + 32) & 0x7FFFFFFF;", "A", {"price"}),
    ("C++ reads 24 bits of the executed shares", CPP, "const uint32_t shs = be32(m + 19);", "const uint32_t shs = be32(m + 19) & 0xFFFFFF;", "E", {"executed shares"}),
    ("model compares 7 of the 8 letters of the stock", MODEL, "stock, px = m[24:32], be(m[32:36])", "stock, px = m[24:31] + b' ', be(m[32:36])", "A", {"stock"}),
    ("model checks the multicast group as well", MODEL, "and be(f[36:38]) == c.md_dport", "and f[30:34] == b'\\xef\\xc0\\x00\\x01' and be(f[36:38]) == c.md_dport",
     "packet", {"IP destination (multicast group)"}),
    ("RTL leaves out the last bit of the stock in a Trading Action", BOOK, "diff = {2'b00, k_ref ^ cfg_watch[64*i +: 64]};", "diff = {2'b00, (k_ref ^ cfg_watch[64*i +: 64]) & ~64'd1};", "H", {"stock"}),
    ("C++ takes a lower-case t for trading", CPP, "trading_[i] = m[19] == 'T';", "trading_[i] = (m[19] & 0xDF) == 'T';", "H", {"trading state"}),
]


def plant(i):
    what, path, old, new, group, fields = FAULTS[i]
    tree = os.path.join(HERE, "build", f"fault_{i}")
    shutil.rmtree(tree, ignore_errors=True)
    for d in ("rtl", "model"):
        shutil.copytree(os.path.join(ROOT, d), os.path.join(tree, d), ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(tree, "baseline"))
    shutil.copy(os.path.join(ROOT, CPP), os.path.join(tree, CPP))
    here = os.path.join(tree, "tests", "shared")
    os.makedirs(here)
    for f in ("Makefile", "trio.cpp", "trio.py", "bits.py"):
        shutil.copy(os.path.join(HERE, f), here)
    with open(os.path.join(tree, path), encoding="utf-8", newline="") as fh:
        text = fh.read()
    if text.count(old) != 1:
        return False, f"{what}: {path} has this line {text.count(old)} times, the fault list is out of date"
    with open(os.path.join(tree, path), "w", encoding="utf-8", newline="") as fh:
        fh.write(text.replace(old, new))
    env = dict(os.environ)
    env.pop("TRIO", None)
    env["JOBS"] = str(max(2, (os.cpu_count() or 2) // len(FAULTS)))
    b = subprocess.run(["make", "-C", here, "build/trio"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    if b.returncode:
        return False, f"{what}: does not build\n{b.stdout[-1500:]}"
    p = subprocess.run([sys.executable, "-B", "bits.py", "--check", group], cwd=here, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    found = set(re.findall(rf"^{group}, (.*?): RTL, C\+\+ and model differ", p.stdout, re.M))
    ok = p.returncode == 1 and found == fields
    return ok, f"{'found ' if ok else 'MISSED'}  {what}: map reports {sorted(found) or 'nothing'}" + ("" if ok else "\n" + p.stdout[-1500:])


def main():
    with ThreadPoolExecutor(len(FAULTS)) as pool:
        res = list(pool.map(plant, range(len(FAULTS))))
    for _, text in res:
        print(text)
    n = sum(ok for ok, _ in res)
    print(f"{n} of {len(res)} planted faults found")
    return 0 if n == len(res) else 1


if __name__ == "__main__":
    sys.exit(main())

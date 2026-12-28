"""Faults planted in the path of the two lines, one at a time: do the cases or the random traffic of lines.cpp notice them?   python3 faults.py   (after `make build`)
In the build that never doubts a number (FAR_W = 16), so that finding 16 does not hide anything.  The assertions of the RTL are compiled out: the comparison has to notice by itself."""
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
RTL = os.environ["RTL_DIR"]
FAULTS = [
    ("none", "mdp_ab_arb.sv", "", ""),
    ("does not wait for the other line", "mdp_ab_arb.sv", "wire         done   = (wait_q >= cfg_hold);", "wire         done   = 1'b1;"),
    ("a jump goes to the larger number", "mdp_ab_arb.sv", "(a_num < b_num));", "(a_num > b_num));"),
    ("line B's copy is thrown away while A is ahead", "mdp_ab_arb.sv", "assign b_rd    = b_old ||", "assign b_rd    = b_old || (a_ahead && b_hit) ||"),
    ("a copy just behind is handed over again", "mdp_ab_arb.sv", "wire b_hit = b_valid && (b_num == exp_q);", "wire b_hit = b_valid && (b_num == exp_q || (b_num + 64'd1 == exp_q && !a_valid));"),
    ("numbers compared with 8 bits", "mdp_ab_arb.sv", "wire a_old = a_valid && (a_num < exp_q);", "wire a_old = a_valid && (a_num[7:0] < exp_q[7:0]);"),
    ("the verdict on line B is ignored", "mdp_itch_top.sv", ".m_tvalid(b_tvalid), .m_tlast(b_tlast), .m_tuser(b_tuser)", ".m_tvalid(b_tvalid), .m_tlast(b_tlast), .m_tuser()"),
    ("the number of a message is one too high behind a gap", "mdp_itch_frame.sv", "num_q <= gap_q ? seq_q : exp_q;", "num_q <= gap_q ? seq_q + 64'd1 : exp_q;"),
]


def one(k):
    name, file, old, new = FAULTS[k]
    d = os.path.join(HERE, "build", "faults", str(k))
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(RTL, os.path.join(d, "rtl"))
    p = os.path.join(d, "rtl", file)
    text = open(p, encoding="utf-8").read()
    if old:
        assert text.count(old) == 1, (name, text.count(old))
        open(p, "w", encoding="utf-8").write(text.replace(old, new))
    src = [os.path.join(d, "rtl", os.path.basename(x)) for x in os.environ["RTL_FILES"].split()]
    b = subprocess.run(["verilator", "--cc", "--exe", "--build", "-j", "3", "-O3", "+define+SYNTHESIS", "--x-initial", "unique", "-Wno-fatal", "--top-module", "mdp_itch_top", "-GAB=1", "-GFAR_W=16",
                        "-CFLAGS", "-O1 -std=c++20 -DLINES=2", "--Mdir", d, "-o", "lines", os.path.join(HERE, "lines.vlt"), *src, os.path.join(HERE, "lines.cpp")], capture_output=True, text=True)
    if b.returncode:
        return name, None, b.stderr[-600:]
    seen = []
    for args in (["outage", "10", "13", "1"], ["random", "1", "1500"], ["random", "2", "1500"], ["random", "3", "1500"]):
        r = subprocess.run([os.path.join(d, "lines"), *args], capture_output=True, text=True, timeout=900).stdout
        m = re.search(r"missing=(\d+) wrong=(\d+)", r)
        if not m or m.groups() != ("0", "0"):
            seen.append(" ".join(args[:2]) + ": " + (m.group(0) if m else "no result"))
    return name, seen, ""


with ThreadPoolExecutor(int(os.environ.get("J", "4"))) as pool:
    bad = 0
    for k, (name, seen, err) in enumerate(pool.map(one, range(len(FAULTS)))):
        ok = seen is not None and bool(seen) == (k > 0)
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {err if seen is None else '; '.join(seen) or 'nothing noticed'}", flush=True)
sys.exit(bad > 0)

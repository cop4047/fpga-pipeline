"""Faults planted in the path of the two lines, one at a time: do the cases or the random traffic of lines.cpp notice them?   python3 faults.py   (after `make build`)
The first group in the build with FAR_W = 16, the second one with 7; since finding 16 is fixed that only changes a counter.  The assertions of the RTL are compiled out: the comparison has to notice by itself."""
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
RTL = os.environ["RTL_DIR"]
LOSSES = 16, [["outage", "10", "13", "1"], ["random", "1", "1500", "1"], ["random", "2", "1500", "1"], ["random", "3", "1500", "1"]]
BROKEN = 7, [["number", "128", "1000", "0"], ["number", "60", "1000", "1"], *(["number", k, g, "0"] for k in ("1", "3", "60", str(2**64 - 1), str(2**64 - 3)) for g in ("40", "1000")), *(["liar", str(s), "3000", "0"] for s in (12, 20, 27)), *(["clock", str(b), "0"] for b in (0, 1, 9, 20, 31)), ["endless", "40"], ["endless", "3000"],
             *(["fast", str(p)] for p in range(2130, 6400, 40))]      # test_broken.py: line A is broken, line B perfect
FAULTS = [
    ("none", "mdp_ab_arb.sv", "", ""),
    ("does not wait for the other line", "mdp_ab_arb.sv", "wire         done   = (wait_q >= cfg_hold);", "wire         done   = 1'b1;"),
    ("a jump goes to the larger number", "mdp_ab_arb.sv", "wire         to_a    = a_ahead && (!b_ahead || a_first);", "wire         to_a    = a_ahead && (!b_ahead || !a_first);"),
    ("line B's copy is thrown away while A is ahead", "mdp_ab_arb.sv", "assign b_rd    = b_old ||", "assign b_rd    = b_old || (a_ahead && b_hit) ||"),
    ("a copy just behind is handed over again", "mdp_ab_arb.sv", "wire b_hit = b_use && (b_num == exp_q);", "wire b_hit = b_use && (b_num == exp_q || (b_num + 64'd1 == exp_q && !a_valid));"),
    ("numbers compared with 8 bits", "mdp_ab_arb.sv", "wire a_old = a_valid && (a_dead || (a_num < exp_q));", "wire a_old = a_valid && (a_dead || (a_num[7:0] < exp_q[7:0]));"),
    ("the verdict on line B is ignored", "mdp_itch_top.sv", ".m_tvalid(b_tvalid), .m_tlast(b_tlast), .m_tuser(b_tuser)", ".m_tvalid(b_tvalid), .m_tlast(b_tlast), .m_tuser()"),
    ("the number of a message is one too high behind a gap", "mdp_itch_frame.sv", "num_q <= gap_q ? seq_q : exp_q;", "num_q <= gap_q ? seq_q + 64'd1 : exp_q;"),
    ("the verdict goes to the next packet", "mdp_ab_trust.sv", "last = tag - 1'b1,", "last = tag,"),
]
N = len(FAULTS)
FAULTS += [
    ("none", "mdp_ab_arb.sv", "", ""),
    ("a packet that was cut in the crossing passes for a good one", "mdp_rx_cdc.sv", "END_BAD = {1'b1, 1'b1,", "END_BAD = {1'b0, 1'b1,"),
    ("a packet with a hole from the crossing goes on as if nothing were missing", "mdp_rx_cdc.sv", "wire         lose  = s_tvalid &&", "wire         lose  = 1'b0 && s_tvalid &&"),
    ("messages are used before the MAC's verdict", "mdp_pkt_fifo.sv", "assign rd_valid = vis_q ||", "assign rd_valid = any_q ||"),
    ("line B's message is taken but not handed on while line A's queue is full", "mdp_ab_arb.sv", "assign o_valid = a_hit || b_hit;", "assign o_valid = a_hit || (b_hit && !a_press);"),
    ("a word in doubt is used at once", "mdp_ab_arb.sv", "wire a_use = a_valid && !a_pend && !a_dead;", "wire a_use = a_valid && !a_dead;"),
    ("a wrong number is used all the same", "mdp_ab_trust.sv", "good[i]  <= says_yes[i];", "good[i]  <= 1'b1;"),
    ("a number that is too low is not doubted", "mdp_itch_frame.sv", "wire         sure   = (ahead == '0) ||", "wire         sure   = (ahead == '0) || ahead[64] ||"),
    ("a packet behind one that is too low confirms it", "mdp_itch_frame.sv", "past_q && !low_cand_q && !old_q", "past_q && !old_q"),
    ("a number inside the packet in doubt is confirmed by any later one", "mdp_itch_frame.sv", "low_cand_q <= old_q || (cand_vld_q && !past_q);", "low_cand_q <= old_q;"),
    ("a packet in front of the end of the one in doubt confirms it", "mdp_itch_frame.sv", "agree  = cand_vld_q && past_q &&", "agree  = cand_vld_q &&"),
]


def one(k):
    name, file, old, new = FAULTS[k]
    far, cases = LOSSES if k < N else BROKEN
    d = os.path.join(HERE, "build", "faults", str(k))
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(RTL, os.path.join(d, "rtl"))
    p = os.path.join(d, "rtl", file)
    text = open(p, encoding="utf-8").read()
    if old:
        assert text.count(old) == 1, (name, text.count(old))
        open(p, "w", encoding="utf-8").write(text.replace(old, new))
    src = [os.path.join(d, "rtl", os.path.basename(x)) for x in os.environ["RTL_FILES"].split()]
    b = subprocess.run(["verilator", "--cc", "--exe", "--build", "-j", "3", "-O3", "+define+SYNTHESIS", "--x-initial", "unique", "-Wno-fatal", "--top-module", "mdp_itch_top", "-GAB=1", f"-GFAR_W={far}",
                        "-CFLAGS", "-O1 -std=c++20 -DLINES=2", "--Mdir", d, "-o", "lines", os.path.join(HERE, "lines.vlt"), *src, os.path.join(HERE, "lines.cpp")], capture_output=True, text=True)
    if b.returncode:
        return name, None, b.stderr[-600:]
    seen = []
    for args in cases:
        r = subprocess.run([os.path.join(d, "lines"), *args], capture_output=True, text=True, timeout=900).stdout
        m = re.search(r"missing=(\d+) wrong=(\d+)(?: altered=(\d+))?", r)
        if not m or m.groups("0") != ("0", "0", "0"):
            seen.append(" ".join(args[:2]) + ": " + (m.group(0) if m else "no result"))
    return name, seen, ""


with ThreadPoolExecutor(int(os.environ.get("J", "4"))) as pool:
    bad = 0
    for k, (name, seen, err) in enumerate(pool.map(one, range(len(FAULTS)))):
        ok = seen is not None and bool(seen) == bool(FAULTS[k][2])
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {err if seen is None else '; '.join(seen) or 'nothing noticed'}", flush=True)
sys.exit(bad > 0)

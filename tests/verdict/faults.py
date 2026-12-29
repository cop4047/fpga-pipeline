"""Faults planted in the rule for packets in doubt, one at a time: does the comparison with the reference notice them?   make faults
The assertions of the RTL are compiled out.  Noticed: a verdict, a message or a number differs, in every history of 3 packets or in the random ones of both sizes (60,000 of the small one: with 1,500 the fault "a later packet not counted" passed)."""
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = os.environ["RTL_FILES"].split()
F, T = "mdp_itch_frame.sv", "mdp_ab_trust.sv"
FAULTS = [
    ("none", F, "", ""),
    ("a number that is too low is not doubted", F, "wire         sure   = (ahead == '0 && !prev_vld_q) ||", "wire         sure   = (ahead == '0 && !prev_vld_q) || ahead[64] ||"),
    ("a number that is a little too high is not doubted", F, "wire         sure   = (ahead == '0 && !prev_vld_q) ||", "wire         sure   = (ahead == '0 && !prev_vld_q) || !far ||"),
    ("exactly behind one that waits is in doubt", F, "|| (prev_vld_q && seq_q == prev_q && !p_in);", ";"),
    ("any larger number is a witness (finding 37)", F, "if (agree && near_q) begin", "if (agree) begin"),
    ("near is one message shorter", F, "near_q  <= fits;", "near_q  <= fits && (after[FAR_W-1:0] != '1);"),
    ("near is twice as long", F, "near_q  <= fits;", "near_q  <= cand_vld_q && (after[63:FAR_W+1] == '0);"),
    ("near is one message shorter for those that wait", F, "pnear_q <= prev_vld_q && (after_p[63:FAR_W] == '0) && !p_in;", "pnear_q <= prev_vld_q && (after_p[63:FAR_W] == '0) && (after_p[FAR_W-1:0] != '1) && !p_in;"),
    ("too close: one message off, newest", F, "< wild_n_q);", "<= wild_n_q);"),
    ("too close: one message off, those that wait", F, "< since_q);", "<= since_q);"),
    ("messages in between say nothing about the newest", F, "< wild_n_q);", "< '0);"),
    ("messages in between say nothing about those that wait", F, "< since_q);", "< '0);"),
    ("messages of the packet that puts another off are not counted", F, "since_q <= more(hasm_q ? wild_n_q : since_q, n_all);", "since_q <= '0;"),
    ("the count is lost when a packet is put off", F, "more(hasm_q ? wild_n_q : since_q, n_all)", "more(hasm_q ? '0 : since_q, n_all)"),
    ("a later packet not counted", F, "if (front_q ? ppast_q : past_q) since_q <= more(since_q, n_all);", ""),
    ("a repeat counted", F, "if (front_q ? ppast_q : past_q) since_q <= more(since_q, n_all);", "since_q <= more(since_q, n_all);"),
    ("an impossible number not counted for those that wait", F, "                    since_q  <= more(since_q, n_all);\n", ""),
    ("the count goes on behind the next packet", F, "                    wild_n_q   <= '0;\n", ""),
    ("the count comes round", F, "return (s[FAR_W+16:FAR_W] != '0) ? {1'b1, FAR_W'(0)} : s[FAR_W:0];", "return s[FAR_W:0];"),
    ("a packet put off is thrown away", F, "w_keep <= hasm_q;", "w_no   <= hasm_q;"),
    ("the wrong end is kept for those that wait", F, "prev_q     <= cand_q;", "prev_q     <= seq_e;"),
    ("those that wait get no verdict if the newest is wrong", F, "if (pnear_q) begin", "if (1'b0) begin"),
    ("a packet in front of those that wait costs the newest one", F, "end else if (prev_vld_q && !ppast_q && !front_q) begin", "end else if (1'b0) begin"),
    ("two in front, and the first one waits with those behind it", F, "end else if (prev_vld_q && !ppast_q && !front_q) begin", "end else if (prev_vld_q && !ppast_q) begin"),
    ("nobody remembers that a packet stands in front", F, "                        front_q <= 1'b1;\n", ""),
    ("the count of the packet before is kept when the newest one begins to wait", F, "                            since_q <= wild_n_q;\n", ""),
    ("a packet behind those that wait still counts as in front", F, "front_q <= front_q && !ppast_q && !pnear_q;", "front_q <= front_q;"),
    ("any later packet confirms one in front of those that wait", F, "|| (prev_vld_q && !ppast_q);", ";"),
    ("messages in front of those that wait counted as behind them", F, "if (front_q ? ppast_q : past_q) since_q", "if (past_q) since_q"),
    ("where the line stood in front of its outages is not in doubt (finding 43)", F, "wire         sure   = (ahead == '0 && !prev_vld_q) ||", "wire         sure   = (ahead == '0) ||"),
    ("a packet there throws away all that wait (finding 43)", F, "if ((!old_q && !gap_q && !prev_vld_q) ||", "if ((!old_q && !gap_q) ||"),
    ("a packet there is not looked at", F, "|| (prev_vld_q && !old_q)) begin", ") begin"),
    ("the packet in front is right, and those that wait stay open", F, "w_all_no   <= prev_vld_q && front_q && !pat_q;", "w_all_no   <= 1'b0;"),
    ("a heartbeat for the second time does not help those that wait", F, "w_rep <= 1'b1;\n                    w_all_yes  <= prev_vld_q && !front_q;", "w_rep <= 1'b1;\n                    w_all_yes  <= 1'b0;"),
    ("a heartbeat for the second time in front of those that wait does not contradict them", F, "w_all_no   <= prev_vld_q && front_q;", "w_all_no   <= 1'b0;"),
    ("a number that is too low is confirmed by any later packet", F, "past_q && !low_cand_q && !old_q", "past_q && !old_q"),
    ("a number inside the packet in doubt is confirmed by any later one", F, "low_cand_q <= old_q || (cand_vld_q && !past_q) ||", "low_cand_q <= old_q ||"),
    ("the line does not go on behind a confirmed packet", F, "                        if (hasm_q)          exp_q <= cand_q;\n", "                        if (1'b0)            exp_q <= cand_q;\n"),
    ("a number of 2^63 decides", F, "wild_q  <= seq_q[63];", "wild_q  <= 1'b0;"),
    ("only one of those that wait gets the verdict", T, "chain[last] <= 1'b1;", "chain <= newest;"),
    ("those that wait never turn out right", T, "(w_all_yes ? chain : '0)", "'0"),
    ("those that wait never turn out wrong", T, "(w_all_no  ? chain : '0)", "'0"),
    ("the verdict goes to the next packet", T, "last = tag - 1'b1,", "last = tag,"),
    ("there is always a place", T, "assign full   = (next == first);", "assign full   = 1'b0;"),
]


def one(k):
    name, file, old, new = FAULTS[k]
    d = os.path.join(HERE, "build", "faults", str(k))
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    for f in FILES:
        text = open(f, encoding="utf-8").read()
        if os.path.basename(f) == file and old:
            if text.count(old) != 1:
                return name, f"{text.count(old)} places instead of 1"
            text = text.replace(old, new)
        open(os.path.join(d, os.path.basename(f)), "w", encoding="utf-8").write(text)
    seen = []
    for far in (2, 7):
        obj = os.path.join(d, f"obj{far}")
        b = subprocess.run(["verilator", "--cc", "--exe", "--build", "-j", "1", "-O3", "-MAKEFLAGS", "OPT_FAST=-O1", "-DSYNTHESIS", "+define+PUT_OFF", "--x-initial", "unique", "-Wno-fatal", "-Wno-lint", "-Wno-style", "--top-module", "wrap",
                            f"-GFAR_W={far}", "-CFLAGS", f"-O1 -std=c++20 -DFARW={far}", "--Mdir", obj, "-o", "verdict", *(os.path.join(d, os.path.basename(f)) for f in FILES), os.path.join(HERE, "wrap.sv"),
                            os.path.join(HERE, "verdict.cpp")], capture_output=True, text=True)
        if b.returncode:
            return name, "does not build: " + b.stderr[-300:]
        for case in ([("rule", 3, 14, 0, 1), ("random", 1, 60000)] if far == 2 else [("random", 1, 3000)]):
            p = subprocess.run([os.path.join(obj, "verdict"), *map(str, case)], capture_output=True, text=True, timeout=1500)
            if p.returncode or " differ=0" not in p.stdout:
                seen.append(f"{case[0]}, FAR_W = {far}")
    return name, seen


if __name__ == "__main__":
    bad = 0
    with ThreadPoolExecutor(int(os.environ.get("J", "8"))) as pool:
        for k, (name, seen) in enumerate(pool.map(one, range(len(FAULTS)))):
            ok = (seen == []) if k == 0 else (isinstance(seen, list) and seen != [])
            bad += not ok
            print("ok  " if ok else "BAD ", name, "|", "; ".join(seen) if isinstance(seen, list) else seen, flush=True)
    print(f"{len(FAULTS) - 1} faults, {bad} not as they should be")
    sys.exit(bad > 0)

"a_trust   <= use_a || (a_open && b_open && same && (a_data[CMP-1:0] == b_data[CMP-1:0]));", "a_trust   <= use_a || (a_open && b_open);""""Faults planted in the logic of the second witness, one at a time: do the histories of witness.cpp notice them?   make faults
The assertions of the RTL are compiled out: the comparison has to notice by itself.  Noticed is what breaks a promise that the design keeps (losses only: test_witness.py, P1; one lie: harm that no loss
next to it explains), or does more harm than the design as it is, or takes longer to believe two witnesses."""
import os
import shlex
import shutil
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = os.environ["RTL_FILES"].split()
FINE = {"histories", "due", "holes", "lost_on_both", "big_losses"}
CASES = [*(("loss", 4, 2, 0, i, 7) for i in (0, 3)), *(("wide", 5, 2, 130, i, 29) for i in (0, 3, 11)), *(("bits", i, 7) for i in (0, 2, 5)), *(("two", i, 47) for i in (0, 5, 9)), *(("lie", 4, 2, 0, i, 7) for i in (1, 4)), *(("random", s, 200, 0) for s in (101, 102, 103)), *(("random", s, 200, 1) for s in (101, 102)), *(("liar", s, 200) for s in (101, 102)), ("lie", 4, 2, 1, 2, 29),
         ("play", 600, 400, 20, ",".join("1" * 12), "1111.1111111", "1111.1111111"),
         ("play", 60, 40, 0, ",".join("1" * 12), "1.1.r1111111", "dead"),
         ("play", 600, 400, 20, ",".join("1" * 12), "111111111111", "11111111.111", "A:3:1000", "A:4:5000"),             # line A has to be of use again behind two lies
         *(("play", 600, 4, 30, ",".join("2" * 10), "1" * 10, "1" * 10, "A:4:1", f"A:5:{k}") for k in (2**62, 2**63 - 1)),                  # a small mistake and a large one
         ("play", 40, 4, -20, "2,2,2,2", "1111", "1.11", "A:1:2"), ("play", 60, 4, -50, "2,2,2,2,2", "11111", "1..11", "A:1:2")]     # 7: no choice of the enumeration has so many values
F, T, A, P = "mdp_itch_frame.sv", "mdp_ab_trust.sv", "mdp_ab_arb.sv", "mdp_itch_top.sv"
FAULTS = [
    ("none", F, "", ""),
    ("every number is believed at once", F, "wire         sure   = (ahead == '0) ||", "wire         sure   = 1'b1 ||"),
    ("a number that is too low is not doubted", F, "wire         sure   = (ahead == '0) ||", "wire         sure   = (ahead == '0) || ahead[64] ||"),
    ("only the end of the packet in doubt confirms it, not a later number", F, "agree  = cand_vld_q && past_q &&", "agree  = 1'b0 && past_q &&"),
    ("a packet in front of the end of the one in doubt confirms it", F, "agree  = cand_vld_q && past_q &&", "agree  = cand_vld_q &&"),
    ("a packet behind one that is too low confirms it", F, "past_q && !low_cand_q && !old_q", "past_q && !old_q"),
    ("a heartbeat does not confirm", F, "(at_q && (news || hasm_q))", "(at_q && news)"),
    ("a hole is counted again when the packet in doubt is confirmed", F, "ev_gap    <= gap_q && !wild_q && !(cand_vld_q && !past_q);", "ev_gap    <= gap_q && !wild_q;"),
    ("the line does not go on behind a confirmed packet", F, "                        if (hasm_q)          exp_q <= cand_q;\n                        else if (prev_vld_q) exp_q <= prev_q;\n", ""),
    ("any larger number is a witness (finding 37)", F, "if (agree && near_q) begin", "if (agree) begin"),
    ("a packet between two long outages is thrown away", F, "w_keep <= hasm_q;", "w_no   <= hasm_q;"),
    ("messages under a wrong number say nothing about a packet that waits", F, "< since_q);", "< '0);"),
    ("messages under an impossible number say nothing about the packet in doubt", F, "< wild_n_q);", "< '0);"),
    ("packets that were put off never turn out right", T, "(w_all_yes ? chain : '0)", "'0"),
    ("packets that were put off never turn out wrong", T, "(w_all_no  ? chain : '0)", "'0"),
    ("a heartbeat for the second time does not help those that wait", F, "w_rep <= 1'b1;\n                    w_all_yes  <= prev_vld_q;", "w_rep <= 1'b1;"),
    ("a wrong number is used all the same", T, "good[i]  <= says_yes[i];", "good[i]  <= 1'b1;"),
    ("a confirmed packet is thrown away", T, "good[i]  <= says_yes[i];", "good[i]  <= 1'b0;"),
    ("the verdict goes to the next packet", T, "last = tag - 1'b1,", "last = tag,"),
    ("a tag keeps its old verdict", T, "known[next] <= 1'b0;", ""),
    ("a word in doubt is used at once", A, "wire a_use = a_valid && !a_pend && !a_dead;", "wire a_use = a_valid && !a_dead;"),
    ("the other line is no witness", A, "a_trust   <= use_a || (a_open && b_open && same && (a_data[CMP-1:0] == b_data[CMP-1:0]));", "a_trust   <= use_a;"),
    ("the other line's word is a witness whatever it says", A, "a_trust   <= use_a || (a_open && b_open && same && (a_data[CMP-1:0] == b_data[CMP-1:0]));", "a_trust   <= use_a || (a_open && b_open);"),
    ("a line that is ahead does not wait for one in doubt", A, "(a_open && held_q && done)", "a_open"),
    ("a line that is ahead jumps over a word in doubt in front of its own", A, "wire         use_b   = a_tired && b_open && !a_first && !same;", "wire         use_b   = 1'b0;"),
    ("one heartbeat of one line is enough, without a wait", A, "(!solo_q || done)", "1'b1"),
    ("heartbeats of both lines do not count", A, "say_q     <= (both_s ||", "say_q     <= (1'b0 && both_s ||"),
    ("line B's heartbeat goes unheard", P, ".b_say_vld(fb_vld)", ".b_say_vld(1'b0)"),
]


def one(k):
    name, file, old, new = FAULTS[k]
    d = os.path.join(HERE, "build", "faults", str(k))
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(d, "rtl"))
    for f in FILES:
        shutil.copy(f, os.path.join(d, "rtl"))
    p = os.path.join(d, "rtl", file)
    text = open(p, encoding="utf-8", newline="").read().replace("\r\n", "\n")
    if old:
        if text.count(old) != 1:
            return name, None, f"found {text.count(old)} times"
        open(p, "w", encoding="utf-8").write(text.replace(old, new))
    b = subprocess.run([*shlex.split(os.environ["BUILD"]), "+define+SYNTHESIS", "-CFLAGS", "-O2 -std=c++20", "--Mdir", d, "-o", "witness", os.path.join(HERE, "witness.vlt"),
                        *(os.path.join(d, "rtl", os.path.basename(f)) for f in FILES), os.path.join(HERE, "witness.cpp")], capture_output=True, text=True)
    if b.returncode:
        return name, None, next((x for x in b.stderr.splitlines() if "rror" in x), "does not build")[:300]
    sums = {}
    for case in CASES:
        try:
            r = subprocess.run([os.path.join(d, "witness"), *map(str, case)], capture_output=True, text=True, timeout=1500)
            out = r.stdout if r.returncode == 0 else f"COUNT exit_code_{r.returncode}=1"
        except subprocess.TimeoutExpired:
            out = "COUNT does_not_end=1"
        kind = {("random", 1): "repeats", ("lie", 1): "both lines"}.get((case[0], case[3] if len(case) > 3 else 0), case[0])
        n = sums.setdefault(kind, Counter())
        if case[0] == "play" and r.returncode == 0:                              # how long the second witness takes, see two_witnesses in test_witness.py
            first, used, _, _, end_b = out.splitlines()
            if case[6] != "1111.1111111":                                        # one history: a late copy, or a lie while line B is in doubt as well
                n["missing"] += int(first.split("missing=")[1].split()[0])
                continue
            n["cycles"] = next((int(w[2:]) for w in used.split() if w.startswith("6@")), 0) - int(end_b.split()[6])
            continue
        for line in out.splitlines():
            what, v = line.removeprefix("COUNT ").partition(" | ")[0].split("=")
            n[what] += int(v)
    return name, sums, ""


def noticed(sums, base):
    seen = [f"{case}: {k} {v}" for case in ("loss", "random", "wide") for k, v in sums[case].items() if k not in FINE]
    n = sums["lie"]
    seen += [f"lie: {k} {n[k]}" for k in n if k == "harm_of_another_kind" or k.startswith(("exit", "does")) or k == "harm" and n[k] > base["lie"]["harm"]]
    n = sums["liar"]
    seen += [f"liar: {k} {n[k]}" for k in n if k in ("harm", "wrong_counted") or k.startswith(("exit", "does"))]
    for case, whats in (("repeats", ("missing_histories", "extra", "altered", "not_accounted")), ("both lines", ("harm",)), ("bits", ("harm",)), ("two", ("harm",)), ("play", ("cycles", "missing"))):
        seen += [f"{case}: {k} {sums[case][k]}, before {base[case][k]}" for k in whats if sums[case][k] > base[case][k] or any(x.startswith(("exit", "does")) for x in sums[case])]
    return seen


with ThreadPoolExecutor(int(os.environ.get("J", "8"))) as pool:
    base, bad, caught = None, 0, 0
    for k, (name, sums, err) in enumerate(pool.map(one, range(len(FAULTS)))):
        base = base or sums
        seen = noticed(sums, base) if sums else []
        ok = sums is not None and bool(seen) == bool(k)
        bad += not ok
        caught += ok and k > 0
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {err or '; '.join(seen[:4]) or 'nothing noticed'}", flush=True)
    print(f"{caught} of {len(FAULTS) - 1} planted faults noticed")
sys.exit(bad > 0)

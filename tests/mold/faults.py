#!/usr/bin/env python3
"""Would the MoldUDP64 tests notice a wrong design?  Faults planted one at a time:  make -C tests/mold faults

  faults.py [rtl] [top] [port] [model] [-j N] [-k REGEX]

rtl     the framer: the 38 faults of tb_itch/mutation_test.py and those below, through packets.cpp
top     counters and wiring in mdp_itch_top.sv, through line.cpp in its smallest size
port    the packet part of baseline/cpu_itch50.cpp, through packets.cpp
model   the packet part of model/itch50.py, on packets written by packets.cpp
The assertions inside the RTL are left out, so the comparison has to notice every fault by itself.  Exit code 0: it does, but for those in SAME.
"""
import argparse
import importlib.util
import os
import re
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
BUILD = os.path.join(HERE, "build")
F, U, TOP = "mdp_itch_frame.sv", "mdp_itch_unit.sv", "mdp_itch_top.sv"


def load(name, *path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, *path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


A3 = load("random_faults", "tests", "random", "faults.py")
call, planted = A3.call, A3.planted
# what finds nearly all, then everything that `run.py packets` runs
QUICK = [("numbers",), ("first", 0, 4), ("resets", 0, 2), ("noise", 1, 20000), ("pairs", 0, 40), ("single", 0, 40)]
ALL = [("single", 0, 1), ("first", 0, 1), ("resets", 0, 1), ("pairs", 0, 1), ("triples", 0, 1)] + [("noise", s, 100000) for s in range(2, 7)]
LINES = [("run", s, 30000) for s in range(1, 9)]

SAME = {"unit not cleared at frame end (equivalent)": "changes nothing, see tb_itch/mutation_test.py",
        "length read of which only the first byte is there": "changes nothing: the packet ends there and is counted as cut either way",
        "reset: a packet that ended right before it still counts": "changes nothing since the first number is 1: all that it would add up has been reset to 0"}

GT, LT = "gap_q  <= !ahead[64] && (ahead[63:0] != '0);", "old_q  <= ahead[64];"
MANY = "many_q <= (ahead[64:16] != '1);"
MOVE = "else        exp_q  <= seq_e;"
GAP = "ev_gap    <= gap_q && !unused;"
CUT = "ev_trunc <= !s_tuser && (trunc_done_q || dead || (in_blk && (left_nz_n || pend_set || infl_n)));"
FRAMER = [
    # the number of a packet
    (F, GT, "gap_q  <= !ahead[64];", "number: a packet in order is a gap"),
    (F, GT, "gap_q  <= !ahead[64] && (ahead[63:1] != '0);", "number: one lost message is no gap"),
    (F, GT, "gap_q  <= (seq_q[31:0] > exp_q[31:0]);", "gap: 32 bits compared"),
    (F, GT, "gap_q  <= (seq_q[47:0] > exp_q[47:0]);", "gap: 48 bits compared"),
    (F, LT, "old_q  <= (seq_q <= exp_q);", "number: the first message of a packet in order is old"),
    (F, LT, "old_q  <= (seq_q[31:0] < exp_q[31:0]);", "old: 32 bits compared"),
    (F, LT, "old_q  <= (seq_q[47:0] < exp_q[47:0]);", "old: 48 bits compared"),
    (F, MANY, "many_q <= 1'b0;", "old: a packet more than 131,071 behind can be new"),
    (F, MANY, "many_q <= (ahead[31:16] != '1);", "old: a packet more than 2^32 behind can be new"),
    (F, "low_q  <= ahead[16:0];", "low_q  <= {2'b11, ahead[14:0]};", "old: distance of 15 bits"),
    (F, MOVE, "else        exp_q  <= seq_e + 64'(n_dup_q);", "next number: old messages move it as well"),
    (F, MOVE, "else begin exp_q <= gap_q ? seq_q : exp_q; exp_q[31:0] <= seq_e[31:0]; end", "next number: no carry out of 32 bits"),
    (F, MOVE, "else        exp_q  <= seq_e - 64'({n_msg_q[15:8], 8'd0});", "next number: at most 255 messages in a packet"),
    (F, MOVE, "else if (!eos_q) exp_q <= seq_e;", "next number: not taken from an end of session"),
    (F, MOVE, "else        exp_q  <= hb_q ? seq_q : seq_e;", "next number: an old heartbeat moves it back"),
    (F, MOVE, "else if (n_msg_q != 16'd0 || hb_q || eos_q) exp_q <= seq_e;",
     "next number: not taken from a packet cut before its first message"),
    (F, "exp_q <= 64'd1; cand_q <= 64'd0;", "cand_q <= 64'd0;", "reset: next number kept"),
    (F, "fin_q <= 1'b0; fin_ok_q <= 1'b0;", "fin_q <= 1'b0;", "reset: a packet that ended right before it still counts"),
    (F, "n_msg_q <= 16'd0; n_dup_q <= 16'd0;\n", "n_dup_q <= 16'd0;\n", "reset: messages in front of it counted with the next packet"),
    (F, "bidx <= 4'd0; prv <= 64'd0;", "prv <= 64'd0;", "reset: place in the packet kept"),
    (F, "pend_q <= 1'b0; infl_q <= 1'b0;\n            nbc_q", "pend_q <= 1'b0;\n            nbc_q", "reset: a message that has begun goes on"),
    (F, "endu_q <= 1'b0; trunc_done_q <= 1'b0; hi_q", "trunc_done_q <= 1'b0; hi_q", "reset: the two units out of step"),
    (F, GAP, "ev_gap    <= gap_q && !unused && !eos_q;", "gap that an end of session shows not counted"),
    (F, GAP, "ev_gap    <= gap_q && !unused && n_msg_q != 16'd0;", "gap only counted with a message behind it"),
    (F, "fin_ok_q <= ev_good;", "fin_ok_q <= ev_good || ev_bad;", "a packet for somebody else counts"),
    (F, "sync1_q <= good7;", "sync1_q <= good7 && data7;", "number of a heartbeat not compared"),
    (F, "seq_hi_q <= {lane(s_tdata, 3'd4), ", "seq_hi_q <= {8'd0, ", "highest byte of the number not read"),
    # headers
    (F, "(s_tdata[47:32] == 16'h0008)", "(s_tdata[47:40] == 8'h00)", "header: half of the Ethernet type not compared"),
    (F, "(s_tdata[55:48] == 8'h45)", "(s_tdata[51:48] == 4'h5)", "header: IP version not compared"),
    (F, "(s_tdata[63:56] == 8'h11)", "(s_tdata[60:56] == 5'h11)", "header: three bits of the protocol not compared"),
    (F, "({s_tdata[39:32], s_tdata[47:40]} == cfg_dport)", "(s_tdata[47:40] == cfg_dport[7:0])", "header: half of the port not compared"),
    (F, "== cfg_session[79:32]);", "== cfg_session[79:32] || 1'b1);", "header: six characters of the session not compared"),
    (F, "bidx <= 4'd0; ok_q <= 1'b1; nb_q", "bidx <= 4'd0; nb_q", "header: one wrong packet spoils all later ones"),
    # the count
    (F, "data7   = (count_n != 16'd0) && (count_n != 16'hFFFF);", "data7   = (count_n != 16'd0);", "count: messages in an end of session"),
    (F, "data7   = (count_n != 16'd0) && (count_n != 16'hFFFF);", "data7   = (count_n != 16'hFFFF);", "count: messages in a heartbeat"),
    (F, "hb_q    <= (count_n == 16'd0);", "hb_q    <= (count_n[7:0] == 8'd0);", "count: 256 is a heartbeat"),
    (F, "eos_q   <= (count_n == 16'hFFFF);", "eos_q   <= (count_n[15:1] == '1);", "count: 65,534 is an end of session"),
    (F, "left_n = learn ? left_eff - 16'd1 : left_eff;", "left_n = learn ? {left_eff[15:8], left_eff[7:0] - 8'd1} : left_eff;", "count: no borrow from its upper byte"),
    (F, "kcnt_q <= kcnt_q + 16'd1;", "kcnt_q <= {8'd0, kcnt_q[7:0] + 8'd1};", "message 256 of a packet is number 0"),
    (U, "({1'b0, blk} < skip)", "(blk[7:0] < skip[7:0])", "old: number in the packet compared with 8 bits"),
    (F, "n_dup_q + 16'(d0_dup | d1_dup);", "n_dup_q + 16'(d0_dup);", "every second old message not counted"),
    # lengths
    (F, "nb_z_learn    = (len_n[15:5] == '0)", "nb_z_learn    = (len_n[10:5] == '0)", "length: 2,048 and more taken for a short one"),
    (F, "nb_z_learn    = (len_n[15:5] == '0)", "nb_z_learn    = (len_n[14:5] == '0)", "length: 32,768 and more taken for a short one"),
    (F, "(len_n[3:0] < {1'b0, lk})", "(len_n[3:0] <= {1'b0, lk})", "length: end one beat too early for one lane"),
    (F, "nb_z_step     = (nb_q[17:5] == '0)", "nb_z_step     = (nb_q[17:6] == '0)", "length: end 32 bytes too early"),
    (F, "if (s_tkeep[j] && s_tkeep[j + 3'd1]) begin", "if (s_tkeep[j]) begin", "length read of which only the first byte is there"),
    (F, "len_n < 16'(MIN_BLOCK)", "len_n < 16'(MIN_BLOCK - 1)", "length: 11 is enough"),
    (F, CUT, "ev_trunc <= !s_tuser && (trunc_done_q || dead || (in_blk && (pend_set || infl_n)));", "cut: too high a count not noticed"),
    (F, CUT, "ev_trunc <= !s_tuser && (dead || (in_blk && (left_nz_n || pend_set || infl_n)));", "cut: short message in the middle not counted"),
    (F, CUT, "ev_trunc <= !s_tuser && (trunc_done_q || (in_blk && (left_nz_n || pend_set || infl_n)));", "cut: short message in the last beat not counted"),
]
WIRES = [(TOP, old, new, label) for old, new, label in (
    ("if (ev_gap)         cnt_gap ", "if (ev_gap && !ev_hb) cnt_gap ", "cnt_gap: not for a heartbeat"),
    ("if (ev_far)         cnt_far ", "if (ev_far && !ev_gap && ev_trunc) cnt_far ", "cnt_far: never"),
    (".ev_gap(ev_gap), .ev_far(ev_far)", ".ev_gap(ev_far), .ev_far(ev_gap)", "gap and far ahead swapped"),
    ("if (ev_gap)         cnt_gap ", "if (ev_gap && ev_dup == 0 && ev_msg != 0) cnt_gap ", "cnt_gap: only with a message"),
    ("cnt_dup <= cnt_dup + 32'(ev_dup);", "cnt_dup <= cnt_dup + 32'(ev_dup != 16'd0);", "cnt_dup: packets, not messages"),
    ("cnt_dup <= cnt_dup + 32'(ev_dup);", "cnt_dup <= cnt_dup + 32'(ev_dup[4:0]);", "cnt_dup: at most 31 in a packet"),
    ("cnt_msg <= cnt_msg + 32'(ev_msg);", "cnt_msg <= cnt_msg + 32'(ev_msg) + 32'(ev_dup);", "cnt_msg: old ones, too"),
    ("if (ev_trunc)       cnt_trunc", "if (ev_trunc && !ev_good) cnt_trunc", "cnt_trunc: never"),
    ("if (ev_eos)         cnt_eos ", "if (ev_eos || ev_hb) cnt_eos ", "cnt_eos: heartbeats, too"),
    ("if (ev_bad)         cnt_frm_bad", "if (ev_bad || f_abort) cnt_frm_bad", "cnt_frm_bad: damaged ones, too"),
    (".ev_hb(ev_hb), .ev_eos(ev_eos)", ".ev_hb(ev_eos), .ev_eos(ev_hb)", "heartbeat and end of session swapped"),
    (".ev_far(ev_far), .ev_trunc(ev_trunc)", ".ev_far(ev_trunc), .ev_trunc(ev_far)", "far ahead and cut swapped"),
    (".s_tlast(s_tlast), .s_tuser(s_tuser),\n        .ts_now", ".s_tlast(s_tlast), .s_tuser(1'b0),\n        .ts_now", "damaged packets count as intact"),
)]
AHEAD = "if (seq != expected_) { k.gaps++; expected_ = seq; }"
CONFIRM = "if (!whole || !cand_vld_ || seq < cand_ || seq - cand_ >= FAR) {"
PORT = [
    (AHEAD, "{ k.gaps++; expected_ = seq; }", "a packet in order is a gap"),
    (AHEAD, "if (seq != expected_) { k.gaps++; if (no_msgs || f[BLOCKS_OFF + 1] >= MIN_BLOCK) expected_ = seq; }", "next number not taken from a packet cut before its first message"),
    (AHEAD, "if (seq != expected_) { k.gaps += !no_msgs; expected_ = seq; }", "gap that a heartbeat shows not counted"),
    (AHEAD, "if (seq != expected_) { k.gaps++; if (!no_msgs) expected_ = seq; }", "next number not taken from a heartbeat"),
    ("if (no_msgs) { (count", "if (no_msgs) { expected_ = seq; (count", "an old heartbeat moves the number back"),
    ("if (seq - expected_ >= FAR) {", "if (false) {", "any number is believed"),
    ("if (seq - expected_ >= FAR) {", "if (seq - expected_ > FAR) {", "far ahead: one message more allowed"),
    ("if (seq - expected_ >= FAR) {", "if (uint32_t(seq - expected_) >= FAR) {", "far ahead: 32 bits compared"),
    (CONFIRM, "if (!cand_vld_ || seq < cand_ || seq - cand_ >= FAR) {", "a heartbeat confirms"),
    (CONFIRM, "if (!whole || seq < cand_ || seq - cand_ >= FAR) {", "a number that has been forgotten still confirms"),
    (CONFIRM, "if (!whole || !cand_vld_ || seq != cand_) {", "second packet has to follow without a loss"),
    ("cand_ = seq + whole;", "cand_ = seq;", "a copy of the same packet confirms"),
    ("k.trunc += !no_msgs && whole < count;", "", "far ahead: cut packet not counted"),
    ("if (seq + i < expected_)", "if (seq < expected_)", "a packet that is partly old is old"),
    ("if (seq + i < expected_)", "if (seq + i + 1 < expected_)", "the last old message is new"),
    ("if (seq + i < expected_)", "if (uint32_t(seq + i) < uint32_t(expected_))", "old: 32 bits compared"),
    ("no_msgs = count == EOS_COUNT || count == 0;", "no_msgs = count == 0;", "messages in an end of session"),
    ("if (ln < MIN_BLOCK || pos + 2 + ln > n) {", "if (pos + 2 + ln > n) {", "short messages accepted"),
    ("if (ln < MIN_BLOCK || pos + 2 + ln > n) {", "if (ln < MIN_BLOCK || pos + 1 + ln > n) {", "last byte of a message may be missing"),
    ("if (ln < MIN_BLOCK || pos + 2 + ln > n) return i;", "if (pos + 2 + ln > n) return i;", "far ahead: short messages counted"),
    ("if (pos + 2 > n) { k.trunc++; return; }", "if (pos + 2 > n) return;", "too high a count not noticed"),
    ("if (n < BLOCKS_OFF)", "if (n < BLOCKS_OFF - 1)", "61 bytes are enough"),
    ("std::memcmp(f + 42, c_.session, 10)", "std::memcmp(f + 42, c_.session, 9)", "last character of the session not compared"),
    ("f[14] == 0x45", "(f[14] & 15) == 5", "IP version not compared"),
]
MODEL = [
    ("self.st[\"gaps\"] += ahead > 0", "self.st[\"gaps\"] += ahead > 0 and has_msgs", "gap that a heartbeat shows not counted"),
    ("(max(seq, self.expected) + len", "((max(seq, self.expected) if has_msgs else seq) + len", "an old heartbeat moves the number back"),
    ("(max(seq, self.expected) + len", "((max(seq, self.expected) if blocks or not has_msgs else self.expected) + len", "next number not taken from a packet cut before its first message"),
    ("used = max(-ahead, 0)", "used = max(-ahead - 1, 0)", "the last old message is new"),
    ("has_msgs = count not in (0, EOS_COUNT)", "has_msgs = count != 0", "messages in an end of session"),
    ("or ln < MIN_BLOCK or pos + 2 + ln > n:", "or pos + 2 + ln > n:", "short messages accepted"),
    ("or ln < MIN_BLOCK or pos + 2 + ln > n:", "or ln < MIN_BLOCK or pos + 1 + ln > n:", "last byte of a message may be missing"),
    ("                self.st[\"trunc\"] += 1\n                break", "                self.st[\"trunc\"] += pos + 2 <= n\n                break", "too high a count not noticed"),
    ("if ahead >= c.far and not confirmed:", "if False:", "any number is believed"),
    ("if ahead >= c.far and not confirmed:", "if ahead > c.far and not confirmed:", "far ahead: one message more allowed"),
    ("self.cand < c.far and len(blocks) > 0", "self.cand < c.far", "a heartbeat confirms"),
    ("self.cand = (seq + len(blocks)) % 2**64", "self.cand = seq", "a copy of the same packet confirms"),
    ("        if ahead >= 0:\n            self.cand = None\n", "", "never forgotten"),
    ("f[42:52] == c.session", "f[42:51] == c.session[:9]", "last character of the session not compared"),
]


def judge(runs, d):
    """What the first run that fails says; an empty string if none does."""
    for cmd in runs:
        p = call([str(x) for x in cmd], d, timeout=3600)
        if p.returncode == 1 and "FAIL" in p.stdout:
            return f"{' '.join(map(str, cmd[1:]))}: " + p.stdout[p.stdout.find("FAIL"):].splitlines()[0]
        if p.returncode or "no difference" not in p.stdout:
            return f"ERROR {' '.join(map(str, cmd))}: exit code {p.returncode} {p.stdout[-400:]}"
    return ""


def rtl(d, fault, inc):
    """The changed design linked to the test program, which does not depend on the change."""
    file, old, new, label = fault
    what, main, test, options = ("small", "line", LINES, A3.SMALL) if fault[0] == TOP else ("packets", "packets", QUICK + ALL, [])
    files = A3.RTL if file == TOP else [U, F]
    for f in files:
        shutil.copy(os.path.join(ROOT, "rtl", f), d)
    if old:
        path = os.path.join(d, file)
        text = planted(open(path, encoding="utf-8").read(), old if isinstance(old, list) else [(old, new)], label)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    p = call(["verilator", "--cc", "-O3", "-Wno-fatal", "--x-initial", "unique", "+define+SYNTHESIS", *options, "--top-module", files[-1][:-3], "--Mdir", "m", *files], d)
    if p.returncode:
        return "ERROR " + p.stdout[-600:]
    with open(os.path.join(d, "one.cpp"), "w") as fh:
        fh.write("".join(f'#include "{f}"\n' for f in sorted(os.listdir(os.path.join(d, "m"))) if f.endswith(".cpp")))
    objects = [os.path.join(BUILD, what, o) for o in (main + ".o", "verilated.o", "verilated_threads.o")]
    p = call(["g++", "-O1", "-w", "-std=c++20", "-DVERILATOR=1", "-DVM_COVERAGE=0", "-DVM_SC=0", "-DVM_TIMING=0", "-DVM_TRACE=0", "-DVM_TRACE_FST=0", "-DVM_TRACE_VCD=0", "-DVM_TRACE_SAIF=0",
              "-Im", f"-I{inc}", f"-I{inc}/vltstd", "one.cpp", *objects, "-o", "t", "-lpthread"], d)
    return "ERROR " + p.stdout[-600:] if p.returncode else judge([["./t", *r] for r in test], d)


def port(d, fault, inc):
    """packets.cpp takes the port in by its path, so it gets a tree of its own; the unchanged design comes from build/packets."""
    _, old, new, label = fault
    os.makedirs(os.path.join(d, "tests", "mold"))
    os.makedirs(os.path.join(d, "baseline"))
    for f in ("packets.cpp", "rx.h"):
        shutil.copy(os.path.join(HERE, f), os.path.join(d, "tests", "mold"))
    text = open(os.path.join(ROOT, "baseline", "cpu_itch50.cpp"), encoding="utf-8").read()
    with open(os.path.join(d, "baseline", "cpu_itch50.cpp"), "w", encoding="utf-8") as fh:
        fh.write(planted(text, [(old, new)], label) if old else text)
    m = os.path.join(BUILD, "packets")
    objects = [os.path.join(m, f) for f in ("Vmdp_itch_frame__ALL.a", "verilated.o", "verilated_threads.o")]
    p = call(["g++", "-O1", "-w", "-std=c++20", "-DVERILATOR=1", f"-I{m}", f"-I{inc}", "tests/mold/packets.cpp", *objects, "-o", "t", "-lpthread"], d)
    return "ERROR " + p.stdout[-600:] if p.returncode else judge([["./t", *r] for r in QUICK + ALL], d)


def model(d, fault, files):
    _, old, new, label = fault
    for f in os.listdir(os.path.join(ROOT, "model")):
        if f.endswith(".py"):
            shutil.copy(os.path.join(ROOT, "model", f), d)
    path = os.path.join(d, "itch50.py")
    text = open(path, encoding="utf-8").read()
    if old:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(planted(text, [(old, new)], label))
    for f in files:
        p = call([sys.executable, "-B", os.path.join(HERE, "run.py"), "--model", f], env=dict(os.environ, MODEL_DIR=d))
        if p.returncode:
            return p.stdout.strip()[:160] if "FAIL model" in p.stdout else "ERROR " + p.stdout[-600:]
    return ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("parts", nargs="*", default=["rtl", "top", "port", "model"])
    ap.add_argument("-j", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("-k", default="", help="only faults whose name matches this regular expression")
    a = ap.parse_args()
    inc = call(["verilator", "--getenv", "VERILATOR_ROOT"]).stdout.strip() + "/include"
    theirs = [(m[0], m[1], m[2], m[3]) for m in load("mutation_test", "tb_itch", "mutation_test.py").FRAMER_MUTANTS]
    lists = {"rtl": theirs + FRAMER, "top": WIRES, "port": [("", *m) for m in PORT], "model": [("", *m) for m in MODEL]}
    os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
    noise = [os.path.join(HERE, "out", f"faults{s}.bin") for s in range(4)]
    if "model" in a.parts:
        for s, f in enumerate(noise):
            if call([os.path.join(BUILD, "packets", "packets"), "noise", str(101 + s), "20000", f]).returncode:
                sys.exit("[ERROR] packets noise fails")

    def work(part, fault):
        with tempfile.TemporaryDirectory(prefix="mold_") as d:
            return {"rtl": rtl, "top": rtl, "port": port, "model": model}[part](d, fault, noise if part == "model" else inc)

    bad = 0
    for part in a.parts:
        control = ({"rtl": F, "top": TOP}.get(part, ""), "", "", "")
        found, unseen = 0, []
        with ThreadPoolExecutor(a.j) as pool:
            jobs = {pool.submit(work, part, f): f[3] for f in [control] + [f for f in lists[part] if re.search(a.k, f[3])]}
            for job in as_completed(jobs):
                label, msg = jobs[job], job.result()
                if msg.startswith("ERROR") or (not label and msg):
                    bad += 1
                    print(f"[ERROR] {part}, {label or 'unchanged'}: {msg}", flush=True)
                elif not label:
                    print(f"[ok] {part}, unchanged: no difference", flush=True)
                elif msg:
                    found += 1
                    print(f"[found] {part}, {label}: {msg}", flush=True)
                else:
                    unseen.append(label)
                    print(f"[not found] {part}, {label}" + (f"  ({SAME[label]})" if label in SAME else ""), flush=True)
        bad += len(set(unseen) - set(SAME))
        print(f"{part}: {found} of {found + len(unseen)} faults found")
    for f in noise:
        if os.path.exists(f):
            os.remove(f)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

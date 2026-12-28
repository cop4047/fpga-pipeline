"""Faults planted in the receiver of the answers and in its hold FIFO, one at a time: does the comparison of receiver.cpp notice them?   make faults
The assertions of the RTL are compiled out: the comparison has to notice by itself.  python3 faults.py <words>: only the lines with them."""
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = os.environ["RTL_FILES"].split()
RX, HOLD = "mdp_ouch_rx.sv", "mdp_pkt_fifo.sv"
FAULTS = [                                                                       # name, file, old, new
    ("none", RX, "", ""),
    ("none: half a length at the end is ignored, but its message is still missing in the count", RX, " && !pend_n && ok_q", " && ok_q"),
    ("one place less counts as full", RX, "(wr && count[AW])", "(wr && count >= (AW+1)'((1 << AW) - 1))"),
    ("a record without a place is not noticed", RX, "wire          good   = fin_q && fin_ok_q && !lost;", "wire          good   = fin_q && fin_ok_q;"),
    ("only the last record without a place is noticed", RX, "used_q <= used; lost_q <= lost;", "used_q <= used; lost_q <= 1'b0;"),
    ("the frame behind a full one is lost too", RX, "used_q <= '0; lost_q <= 1'b0;", "used_q <= '0;"),
    ("damage is ignored", RX, "fin_ok_q <= !s_tuser && ", "fin_ok_q <= "),
    ("a wrong length is ignored", RX, "!(bad_q || len_bad)", "1'b1"),
    ("a wrong length in the last beat is ignored", RX, "!(bad_q || len_bad)", "!bad_q"),
    ("missing messages are ignored", RX, " && left_n == '0", ""),
    ("a message cut off is ignored", RX, " && !infl_n", ""),
    ("the shortest message has 11 bytes", RX, "MIN_LEN = 16'd10", "MIN_LEN = 16'd11"),
    ("the shortest message has 9 bytes", RX, "MIN_LEN = 16'd10", "MIN_LEN = 16'd9"),
    ("the longest message has 1,464 bytes", RX, "MAX_LEN = 16'd1465", "MAX_LEN = 16'd1464"),
    ("the longest message has 1,466 bytes", RX, "MAX_LEN = 16'd1465", "MAX_LEN = 16'd1466"),
    ("a token is read from a message without one", RX, "r_len >= 16'd23 && ", ""),
    ("a token needs 24 bytes", RX, "r_len >= 16'd23", "r_len >= 16'd24"),
    ("a wrong hex digit is not noticed", RX, "hexbad == '0;", "hexbad[7:1] == '0;"),
    ("lower-case digits count", RX, "(tok_q[i] >= 8'h41 && tok_q[i] <= 8'h46)", "((tok_q[i] & 8'hDF) >= 8'h41 && (tok_q[i] & 8'hDF) <= 8'h46)"),
    ("an order from before a reset needs five characters", RX, "(tok_q[13:10] == cfg_tok_prefix[47:16])", "(tok_q[13:9] == cfg_tok_prefix[47:8])"),
    ("an order from before a reset needs three characters", RX, "(tok_q[13:10] == cfg_tok_prefix[47:16])", "(tok_q[13:11] == cfg_tok_prefix[47:24])"),
    ("our own orders count as old as well", RX, "cfg_tok_prefix[47:16]) && !ours;", "cfg_tok_prefix[47:16]);"),
    ("the shares of a cancel are one byte off", RX, "(r_type == 8'h41) ? sh_q[3:0]", "(r_type == 8'h41 || r_type == 8'h43) ? sh_q[3:0]"),
    ("the state of an accepted order is not read", RX, "(state_q == 8'h44) ? DEAD : ACC", "ACC"),
    ("G has 44 bytes", RX, "r_len == 16'd45", "r_len == 16'd44"),
    ("D is ignored", RX, "8'h44:   if (r_len == 16'd38) kind = CXL;", "8'hFF:   if (r_len == 16'd38) kind = CXL;"),
    ("a packet one too early is used", RX, "!away[32] && away != '0;", "!away[32] && away > 33'd1;"),
    ("a repeat skips one message too few", RX, "away[32] ? -away[31:0]", "away[32] ? -away[31:0] - 32'd1"),
    ("what is skipped is left over for the next frame", RX, "skip_q  <= away[32] ? -away[31:0] : '0;", "if (away[32]) skip_q <= -away[31:0];"),
    ("numbers have 16 bits", RX, "wire  [32:0] away = {1'b0, start_q} - {1'b0, nxt};", "wire  [32:0] away = {17'd0, start_q[15:0]} - {17'd0, nxt[15:0]};"),
    ("the end of the session says one less", RX, "start_q <= num_q + 32'(eos_q);", "start_q <= num_q;"),
    ("the count has 8 bits", RX, "{cnt_hi_q, lane(s_tdata, 3'd0)}", "{8'd0, lane(s_tdata, 3'd0)}"),
    ("fragments are read", RX, "16'hFF3F) == '0", "16'hFF1F) == '0"),
    ("the port of the sender is not compared", RX, "be32(s_tdata, 2) == {cfg_ex_port, cfg_my_port};", "be32(s_tdata, 2) >> 16 != 0 && 16'(be32(s_tdata, 2)) == cfg_my_port;"),
    ("one heartbeat takes a gap back", RX, "if (right_q && agree_q) seen_q", "if (right_q) seen_q"),
    ("a gap is never taken back", RX, "if (right_q && agree_q) seen_q <= far_q;", ""),
    ("used packets never count", RX, "if (right_q || (some_q && fits_q == '1)) agree_q", "if (right_q) agree_q"),
    ("one used packet is enough", RX, "if (right_q || (some_q && fits_q == '1)) agree_q", "if (right_q || some_q) agree_q"),
    ("any packet counts like a heartbeat", RX, "if (right_q || (some_q && fits_q == '1)) agree_q", "agree_q"),
    ("a second heartbeat does not count", RX, "if (right_q || (some_q && fits_q == '1)) agree_q", "if (some_q && fits_q == '1) agree_q"),
    ("15 used packets are enough", RX, "(some_q && fits_q == '1)", "(some_q && fits_q >= 4'd14)"),
    ("packets that were not used are counted", RX, "if (some_q && fits_q != '1)", "if (fits_q != '1)"),
    ("the count of used packets outlives a higher number", RX, "                    fits_q  <= '0;\n", ""),
    ("what has fitted before a higher number still counts", RX, "agree_q <= 1'b0;\n                    fits_q", "fits_q"),
    ("an old heartbeat counts as a right one", RX, "right_q  <= !ahead_q && skip_q == '0 && count_q == '0;", "right_q  <= !ahead_q && count_q == '0;"),
    ("a repeat counts as a heartbeat", RX, "right_q  <= !ahead_q && skip_q == '0 && count_q == '0;", "right_q  <= !ahead_q && skip_q == '0;"),
    ("only heartbeats show a gap", RX, "far_q    <= start_q + 32'(count_q);", "far_q    <= start_q;"),
    ("a reset leaves the rest of a message open", RX, "infl_q <= 1'b0; bad_q <= 1'b0; left_q <= '0; act_q <= 1'b0;\n            fin_ok_q", "bad_q <= 1'b0; left_q <= '0; act_q <= 1'b0;\n            fin_ok_q"),
    ("a reset leaves the place in the frame", RX, "bidx <= '0; ok_q <= 1'b1; eos_q", "ok_q <= 1'b1; eos_q"),
    ("a wrong frame spoils the next one", RX, "bidx <= '0; ok_q <= 1'b1; bad_q <= 1'b0; left_q", "bidx <= '0; ok_q <= 1'b1; left_q"),
    ("the hold FIFO keeps the records of a bad packet", HOLD, "wp    <= wr_abort ? cp : wp_n;", "wp    <= wp_n;"),
    ("the hold FIFO shows records before the verdict", HOLD, "assign rd_valid = vis_q || (wr_commit && (any_q || wr_en));", "assign rd_valid = any_q;"),
    ("the hold FIFO forgets the last record of a packet", HOLD, "if (wr_commit) cp <= wp_n;", "if (wr_commit) cp <= wp;"),
]
TRIES = [("seq", 3, 0, 1), ("shapes", 0, 24), ("shapes", 13, 24), ("random", 1, 20000), ("random", 2, 20000), ("random", 3, 60000), ("random", 6, 60000)]


def one(k):
    name, file, old, new = FAULTS[k]
    d = os.path.join(HERE, "build", "faults", str(k))
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    for f in FILES:
        text = open(f, encoding="utf-8").read()
        if os.path.basename(f) == file and old:
            if text.count(old) != 1:
                return name, None, f"cannot be planted: {text.count(old)} places"
            text = text.replace(old, new)
        open(os.path.join(d, os.path.basename(f)), "w", encoding="utf-8").write(text)
    b = subprocess.run(["verilator", "--cc", "--exe", "--build", "-j", "1", "-O3", "+define+SYNTHESIS", "--x-initial", "unique", "-Wno-fatal", "-Wno-lint", "-Wno-style", "--top-module", "mdp_ouch_rx",
                        "-CFLAGS", "-O1 -std=c++20 -DN_FITS=16", "--Mdir", os.path.join(d, "obj"), "-o", "../receiver", *[os.path.join(d, os.path.basename(f)) for f in FILES], os.path.join(HERE, "receiver.cpp")],
                       capture_output=True, text=True)
    if b.returncode:
        return name, None, b.stderr[-600:]
    seen, why = [], ""
    for t in TRIES:                                                              # up to the first one that notices
        r = subprocess.run([os.path.join(d, "receiver"), *map(str, t)], capture_output=True, text=True, timeout=600)
        if r.returncode:
            seen, why = [" ".join(map(str, t))], (r.stdout.strip() or r.stderr.strip())[:150]
            break
    return name, seen, why


with ThreadPoolExecutor(int(os.environ.get("J", "16"))) as pool:
    bad = 0
    todo = [k for k in range(len(FAULTS)) if all(x in FAULTS[k][0] for x in sys.argv[1:])]
    for k, (name, seen, why) in zip(todo, pool.map(one, todo)):
        ok = seen is not None and bool(seen) != name.startswith("none")
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {why if seen is None else f'{seen[0]}; {why}' if seen else 'nothing noticed' + (', as expected' if ok else '')}", flush=True)
print(f"{len(todo) - bad} of {len(todo)} as they should be")
sys.exit(bad > 0)

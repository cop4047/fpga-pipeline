"""Faults planted in the way back from the exchange, one at a time: does the random traffic of answers.cpp notice them?   make faults
The assertions of the RTL are compiled out: the comparison has to notice by itself.  python3 faults.py <words>: only the lines with them."""
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
RTL = os.environ["RTL_DIR"]
RX, TR, TOP, BOOK = "mdp_ouch_rx.sv", "mdp_order_track.sv", "mdp_itch_top.sv", "mdp_itch_book.sv"
FAULTS = [                                                                       # name, clocks, file, old, new
    ("none", 0, RX, "", ""),
    ("none, two clocks", 1, RX, "", ""),
    ("a fill gives its shares back", 0, TR, "EXE:       begin off = over ? e.live : sh_q[19:0]; bad = over; end", "EXE:       begin off = over ? e.live : sh_q[19:0]; rel = off; bad = over; end"),
    ("a cancel gives nothing back", 0, TR, "sh_q[19:0]; rel = off; bad = over; end", "sh_q[19:0]; bad = over; end"),
    ("an order accepted in part keeps all its shares", 0, TR, "if (!over) begin", "if (1'b0) begin"),
    ("a dead order counts as accepted", 0, RX, "(state_q == 8'h44) ? DEAD : ACC", "ACC"),
    ("an order that leaves waits for no answer", 0, TR, "t_v && st != 2'd2 && !fin_q;", "t_v && st != 2'd2;"),
    ("an order that never left stays open", 0, TOP, ".cut_v(tx_dropped)", ".cut_v(1'b0)"),
    ("the order behind the one that never left is closed", 0, TOP, ".cut_id(out_id)", ".cut_id(out_id + 32'd1)"),
    ("an order that never left gives its shares back", 0, TR, "CUT:       off = e.live;", "CUT:       begin off = e.live; rel = off; end"),
    ("an order forgotten is still looked up", 0, TR, " && ((sent_q - id_q) >> AW) == '0", ""),
    ("a broken trade gives no warning", 0, TR, "if ((mine && bad) ||", "if ((mine && bad && k_q != BRK) ||"),
    ("a fill of an unknown order gives no warning", 0, TR, "(k_q == EXE || k_q == BRK || k_q == ERR)", "(k_q == BRK || k_q == ERR)"),
    ("a fill of a foreign order gives a warning", 0, TR, "!known && (ours_q || old_q) && (k_q == EXE", "!known && (k_q == EXE"),
    ("releases ignore the clear", 0, BOOK, "rl_ep == ep_q && !clr", "!clr"),
    ("a release in the cycle of a clear counts", 0, BOOK, "rl_ep == ep_q && !clr", "rl_ep == ep_q"),
    ("an order in the cycle of a clear has the old number", 0, BOOK, "assign ord_ep = ep_now[ord_sym[SYM_W-1:0]];", "assign ord_ep = ep_now[ord_sym[SYM_W-1:0]] - 8'(exp_clr[ord_sym[SYM_W-1:0]] && !exp_clr_q[ord_sym[SYM_W-1:0]]);"),
    ("four bits for the number of clears", 0, BOOK, "rl_ep == ep_q &&", "rl_ep[3:0] == ep_q[3:0] &&"),
    ("a release goes to the stock of the order that leaves", 0, TR, "rel_sym <= e.sym;", "rel_sym <= tx_sym;"),
    ("a release is taken twice", 0, TOP, "assign rel_v = nrel_v && cfg_pos_en;", "logic again; always_ff @(posedge clk) again <= nrel_v; assign rel_v = (nrel_v || again) && cfg_pos_en;"),
    ("the number of clears is lost in the crossing", 1, TOP, ".wr_data({nrel_sym, nrel_ep, nrel_sh})", ".wr_data({nrel_sym, EP_W'(0), nrel_sh})"),
    ("a damaged packet is used", 0, RX, "fin_ok_q <= !s_tuser && ", "fin_ok_q <= "),
    ("a packet behind a gap is used", 0, RX, "ahead_q <= !away[32] && away != '0;", "ahead_q <= 1'b0;"),
    ("messages at the front of a repeat are used again", 0, RX, "skip_q  <= away[32] ? -away[31:0] : '0;", "skip_q  <= '0;"),
    ("a repeat is skipped one message short", 0, RX, "skip_q  <= away[32] ? -away[31:0] : '0;", "skip_q  <= away[32] ? -away[31:0] - 32'd1 : '0;"),
    ("the prefix of a token is not compared", 0, RX, "hexok && (tok_q[13:8] == cfg_tok_prefix);", "hexok;"),
    ("holes in a packet are taken for beats", 0, RX, "            if (s_tvalid) begin\n                if (bidx", "            if (s_tvalid || bidx != '0) begin\n                if (bidx"),
    ("eight places for a packet's answers", 0, TOP, "mdp_ouch_rx u_ox (", "mdp_ouch_rx #(.AW(3)) u_ox ("),
    ("a gap is not reported", 0, RX, "gap <= (seen_q > nxt);", "gap <= 1'b0;"),
    ("a full position counter: 16 bits", 0, TR, "pos_q  <= pos_q + fill;", "pos_q  <= 32'(16'(pos_q + fill));"),
]


def one(k):
    name, two, file, old, new = FAULTS[k]
    d = os.path.join(HERE, "build", "faults", str(k))
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(RTL, os.path.join(d, "rtl"))
    p = os.path.join(d, "rtl", file)
    text = open(p, encoding="utf-8").read()
    if old:
        if text.count(old) != 1:
            return name, None, f"cannot be planted: {text.count(old)} places"
        open(p, "w", encoding="utf-8").write(text.replace(old, new))
    src = [os.path.join(d, "rtl", os.path.basename(x)) for x in os.environ["RTL_FILES"].split()]
    b = subprocess.run(["verilator", "--cc", "--exe", "--build", "-j", "2", "-O3", "--unroll-count", "4", "+define+SYNTHESIS", "--x-initial", "unique", "-Wno-fatal", "-Wno-lint", "-Wno-style",
                        "--top-module", "answers_top", f"-GASYNC_CORE={two}", "-CFLAGS", f"-O1 -std=c++20 -DTWO={two}", "--Mdir", d, "-o", "answers", *src,
                        os.path.join(HERE, "answers_top.sv"), os.path.join(HERE, "answers.cpp")], capture_output=True, text=True)
    if b.returncode:
        return name, None, b.stderr[-600:]
    seen, why = [], ""
    for packets in ("2000", "6000"):                                             # the long runs only if the short ones notice nothing: a position needs time to pass 65,535 shares
        for seed in range(1, 13):
            r = subprocess.run([os.path.join(d, "answers"), "random", str(seed), packets], capture_output=True, text=True, timeout=1800)
            if r.returncode:
                seen.append(seed)
                why = why or (r.stdout.strip() or r.stderr.strip())[:170]
        if seen:
            why = f"{packets} packets; {why}"
            break
    return name, seen, why


with ThreadPoolExecutor(int(os.environ.get("J", "4"))) as pool:
    bad = 0
    todo = [k for k in range(len(FAULTS)) if all(x in FAULTS[k][0] for x in sys.argv[1:])]
    for k, (name, seen, why) in zip(todo, pool.map(one, todo)):
        ok = seen is not None and bool(seen) != name.startswith("none")
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {why if seen is None else f'{len(seen)} of 12 runs; {why}' if seen else 'nothing noticed' + (', as expected' if ok else '')}", flush=True)
sys.exit(bad > 0)

"""Faults planted in the way of the time stamps and in the statistics, one at a time: does latency.cpp notice them?   make faults
The assertions of the RTL are compiled out: the comparison has to notice by itself.  python3 faults.py <words>: only the lines with them."""
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = os.environ["RTL_FILES"].split()
TOP, BOOK, FRAME, UNIT, TXQ, RTC, STATS, HIST = ("mdp_itch_top.sv", "mdp_itch_book.sv", "mdp_itch_frame.sv", "mdp_itch_unit.sv", "mdp_tx_fifo.sv", "mdp_ptp_rtc.sv", "mdp_lat_stats.sv", "mdp_lat_hist.sv")
SEEDS, ORDERS = 9, 6000
ONE, TWO, LINES, BOTH = (0, 0), (1, 0), (0, 1), (1, 1)                           # ASYNC_CORE, AB
NAMES = {ONE: "one clock", TWO: "two clocks", LINES: "two lines", BOTH: "two lines, two clocks"}
LAT = ".valid(tx_first), .lat(ts_prev - tx_stamp)"
FAULTS = [                                                                       # name, build, how it is looked for, file, [(old, new), ...]
    ("a message is stamped at its first byte", ONE, "random", UNIT, [("                o_ts     <= ts_in;\n", ""), ("if (load) active <= 1'b1;", "if (load) begin active <= 1'b1; o_ts <= ts_in; end")]),
    ("the stamp of the message in front of it", ONE, "random", FRAME, [("assign m_ts    = d1_msg ? ts1 : ts0;", "assign m_ts    = d1_msg ? ts0 : ts1;")]),
    ("every second message keeps the stamp of the other unit", TWO, "random", FRAME, [("assign m_ts    = d1_msg ? ts1 : ts0;", "assign m_ts    = ts0;")]),
    ("stamped one cycle later, behind the framer", ONE, "random", TOP, [("assign f_word = {f_ts, f_len,", "assign f_word = {ts_now, f_len,")]),
    ("stamped at the crossing, not at the port", TWO, "random", TOP, [(".wr_en(hold_valid && !x_full), .wr_data(hold_word),", ".wr_en(hold_valid && !x_full), .wr_data({ts_now, hold_word[MW-TS_W-1:0]}),")]),
    ("stamped at the crossing, not at the port", BOTH, "random", TOP, [(".wr_en(hold_valid && !x_full), .wr_data(hold_word),", ".wr_en(hold_valid && !x_full), .wr_data({ts_now, hold_word[MW-TS_W-1:0]}),")]),
    ("line B carries the stamps of line A's framer", LINES, "random", TOP, [("{bf_num, bf_ts, bf_len,", "{bf_num, f_ts, bf_len,")]),
    ("a message of line B takes the stamp that waits on line A", LINES, "random", TOP, [(".b_data(hb_word[MW-1:0])", ".b_data({ha_word[MW-1 -: TS_W], hb_word[MW-TS_W-1:0]})")]),
    ("line B is stamped one cycle late", BOTH, "random", TOP, [("{bf_num, bf_ts, bf_len,", "{bf_num, ts_now, bf_len,")]),
    ("the book takes the stamp of the next message", ONE, "random", BOOK, [("a_ts      <= raw_ts;", "a_ts      <= in_ts;")]),
    ("the order takes the stamp of the message behind it", TWO, "random", BOOK, [("ord_ts       <= w_ts;", "ord_ts       <= a_ts;")]),
    ("an order that waited takes the stamp of the newest one", ONE, "random", TOP, [("assign tx_req_word  = oq_empty ? ord_word : oq_data;", "assign tx_req_word  = oq_empty ? ord_word : {ord_ts, oq_data[OWD-TS_W-1:0]};")]),
    ("the lowest bit of the stamp is lost in the crossing", TWO, "random", TOP, [("assign tx_req_word  = oq_data;", "assign tx_req_word  = {oq_data[OWD-1 -: TS_W-1], 1'b0, oq_data[OWD-TS_W-1:0]};")]),
    ("the TX FIFO gives the stamp of the frame that comes in", ONE, "random", TXQ, [("assign m_tlast  = last;", "assign m_tlast  = last;\n    logic [SW-1:0] st_q; always_ff @(posedge clk) if (s_first) st_q <= s_stamp;"),
                                                                                   ("assign {m_stamp, first, last, m_tkeep, m_tdata} = empty ? s_word : head;",
                                                                                    "logic [SW-1:0] unused_st;\n    assign {unused_st, first, last, m_tkeep, m_tdata} = empty ? s_word : head;\n    assign m_stamp = empty ? s_stamp : st_q;")]),
    ("one cycle too many", ONE, "random", TOP, [(LAT, ".valid(tx_first), .lat(ts_now - tx_stamp)")]),
    ("the wait for the MAC is not counted", ONE, "random", TOP, [("always_ff @(posedge clk) ts_prev <= ts_now;", "always_ff @(posedge clk) if (!m_tvalid || m_tready) ts_prev <= ts_now;")]),
    ("the wait for the MAC is not counted", TWO, "random", TOP, [("always_ff @(posedge clk) ts_prev <= ts_now;", "always_ff @(posedge clk) if (!m_tvalid || m_tready) ts_prev <= ts_now;")]),
    ("a latency when the frame starts, not when the MAC takes it", ONE, "random", TOP, [(LAT, ".valid(tx_take), .lat(ts_prev - tx_req_word[OWD-1 -: TS_W])")]),
    ("a clock that has come round gives 0", ONE, "random", TOP, [(LAT, ".valid(tx_first), .lat((ts_prev >= tx_stamp) ? ts_prev - tx_stamp : '0)")]),
    ("an order that was cut gives a latency", ONE, "random", TOP, [(LAT, ".valid(tx_first || tx_dropped), .lat(ts_prev - tx_stamp)")]),
    ("the trim has no sign", ONE, "random", RTC, [("INC_W'(cfg_trim)", "INC_W'({8'd0, cfg_trim})")]),
    ("an order in the cycle of a clear is still told", ONE, "random", STATS, [("        o_valid <= 1'b0;\n", "        o_valid <= clear && valid;\n")]),
    ("the first order behind a clear is not in the minimum", ONE, "random", STATS, [("if (o_lat < s_min) s_min", "if (o_lat < s_min && s_cnt != 0) s_min")]),
    ("the last value is taken one cycle late", ONE, "random", STATS, [("s_last <= o_lat;", "s_last <= lat;")]),
    ("a clear leaves the maximum", TWO, "random", STATS, [("            s_max  <= '0;\n", "            if (rst) s_max  <= '0;\n")]),
    ("the histogram is not cleared", ONE, "random", TOP, [(".clear(stat_clear),\n        .valid(lat_valid)", ".clear(1'b0),\n        .valid(lat_valid)")]),
    ("an order two cycles in front of a clear stays in the histogram", ONE, "random", HIST, [("            v2   <= 1'b0;\n", "            v2   <= v1;\n")]),
    ("an order three cycles in front of a clear stays in the histogram", TWO, "random", HIST, [("            v3   <= 1'b0;\n", "            v3   <= v2;\n")]),
    ("a read in the cycle of an order gets another bin", ONE, "random", HIST, [("wire              h_go  = h_req && !v1;", "wire              h_go  = h_req;")]),
    ("4 to 8 us are not in the last bin", ONE, "random", HIST, [("if (|u[UW-1:10])", "if (|u[UW-1:11])")]),
    ("the histogram's unit is 2 ns", LINES, "random", TOP, [(".UNIT_SH(TS_W - 30)", ".UNIT_SH(TS_W - 31)")]),
    ("the sum drops the upper 8 bits", ONE, "wait", STATS, [("s_sum  <= s_sum + 64'(o_lat);", "s_sum  <= s_sum + 64'(o_lat[31:0]);")]),
    ("the sum drops the upper 8 bits", ONE, "random", STATS, [("s_sum  <= s_sum + 64'(o_lat);", "s_sum  <= s_sum + 64'(o_lat[31:0]);")]),
    ("the difference has 32 bits", ONE, "wait", TOP, [(LAT, ".valid(tx_first), .lat(TS_W'(ts_prev[31:0] - tx_stamp[31:0]))")]),
    ("none", ONE, "wait", BOOK, []),
    ("none", ONE, "random", BOOK, []),
    ("none", TWO, "random", BOOK, []),
    ("none", LINES, "random", BOOK, []),
    ("none", BOTH, "random", BOOK, []),
]
SILENT = {("the sum drops the upper 8 bits", "random")}                          # no order of the random traffic waits for 16.8 ms


def one(k):
    name, (two, ab), how, file, edits = FAULTS[k]
    d = os.path.join(HERE, "build", "faults", str(k))
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(d, "rtl"))
    src = [shutil.copy(f, os.path.join(d, "rtl")) for f in FILES]
    p = os.path.join(d, "rtl", file)
    text = open(p, encoding="utf-8").read().replace("\r\n", "\n")
    for old, new in edits:
        if text.count(old) != 1:
            return None, f"cannot be planted: {text.count(old)} places"
        text = text.replace(old, new)
    open(p, "w", encoding="utf-8").write(text)
    b = subprocess.run(["verilator", "--cc", "--exe", "--build", "-j", "2", "-O3", "--output-split", "6000", "+define+SYNTHESIS", "--x-initial", "unique", "-Wno-fatal", "-Wno-lint", "-Wno-style", "--top-module", "mdp_itch_top",
                        f"-GASYNC_CORE={two}", f"-GAB={ab}", "-CFLAGS", f"-O1 -std=c++20 -DP_ASYNC={two} -DP_AB={ab}", "--Mdir", d, "-o", "latency", *src, os.path.join(HERE, "latency.cpp")], capture_output=True, text=True)
    if b.returncode:
        return None, b.stderr[-600:]
    exe, seen, why = os.path.join(d, "latency"), [], ""
    if how == "wait":                                                            # 17 ms
        r = subprocess.run([exe, "wait", "2656250", str(0x666666666)], capture_output=True, text=True, timeout=900)
        f = dict(w.split("=") for w in r.stdout.splitlines()[0].split()[2:]) if r.returncode == 0 else {}
        if not f or f["bad"] != "0" or int(f["lat_sum"]) != int(f["said0"]) + int(f["said1"]):
            return [1], f"said {f.get('said0')} and {f.get('said1')}, sum {f.get('lat_sum')}, bad {f.get('bad')}"
        return [], ""
    for seed in range(1, SEEDS + 1):
        try:
            r = subprocess.run([exe, "random", str(seed), str(ORDERS)], capture_output=True, text=True, timeout=600)
        except subprocess.TimeoutExpired:
            return None, f"seed {seed}: no end after 600 s"
        if r.returncode:
            seen.append(seed)
            why = why or ((r.stdout.strip() or r.stderr.strip() or f"exit code {r.returncode}").splitlines() + [""])[1 if r.stdout.count("\n") > 1 else 0].strip()[:150]
    return seen, why


with ThreadPoolExecutor(int(os.environ.get("J") or 8)) as pool:
    bad = 0
    todo = [k for k in range(len(FAULTS)) if all(x in FAULTS[k][0] for x in sys.argv[1:])]
    for k, (seen, why) in zip(todo, pool.map(one, todo)):
        name, build, how = FAULTS[k][:3]
        quiet = name == "none" or (name, how) in SILENT
        ok = seen is not None and bool(seen) == (not quiet)
        bad += not ok
        runs = "the wait of 17 ms" if how == "wait" else f"{len(seen or [])} of {SEEDS} runs"
        print(f"{'ok  ' if ok else 'FAIL'} {name} [{NAMES[build]}, {how}]: {why if seen is None else f'{runs}; {why}' if seen else 'nothing noticed' + (', as expected' if ok else '')}", flush=True)
sys.exit(bad > 0)

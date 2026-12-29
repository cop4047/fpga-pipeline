"""Faults planted in the resets and in the wiring of the top level, one at a time: does the random traffic of restart.cpp notice them?   make faults
ONCE in a new text: the reset of that part works only the first time.  The assertions of the RTL are compiled out: the comparison has to notice by itself.  python3 faults.py <words>: only the lines with them."""
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = os.environ["RTL_FILES"].split()
RX, TR, TX, TOP, BOOK, ARB = "mdp_ouch_rx.sv", "mdp_order_track.sv", "mdp_ouch_tx.sv", "mdp_itch_top.sv", "mdp_itch_book.sv", "mdp_ab_arb.sv"
SEEDS, PACKETS = 6, 1500
FAULTS = [                                                                       # name, build, file, [(old, new), ...]
    ("the order queue keeps its orders", "00", TOP, [(") u_ord_fifo (\n            .clk(clk), .rst(rst_n),", ") u_ord_fifo (\n            .clk(clk), .rst(rst_n && ONCE),")]),
    ("the order crossing keeps its orders", "11", TOP, [(".wclk(clk_core), .wrst(rst_c), .wr_en(ord_valid)", ".wclk(clk_core), .wrst(rst_c && ONCE), .wr_en(ord_valid)"),
                                                        (".rclk(clk), .rrst(rst_n), .rd_en(oq_rd)", ".rclk(clk), .rrst(rst_n && ONCE), .rd_en(oq_rd)")]),
    ("the TX FIFO keeps its frames", "01", TOP, [(".clk(clk), .rst(rst_n), .kill(kill_n)", ".clk(clk), .rst(rst_n && ONCE), .kill(kill_n)")]),
    ("the message crossing keeps its messages", "11", TOP, [(".wclk(clk), .wrst(rst_n), .wr_en(hold_valid && !x_full)", ".wclk(clk), .wrst(rst_n && ONCE), .wr_en(hold_valid && !x_full)"),
                                                           (".rclk(clk_core), .rrst(rst_c), .rd_en(mq_rd)", ".rclk(clk_core), .rrst(rst_c && ONCE), .rd_en(mq_rd)")]),
    ("line A's hold FIFO keeps its messages", "01", TOP, [(") u_hold (\n        .clk(clk), .rst(rst_n),", ") u_hold (\n        .clk(clk), .rst(rst_n && ONCE),")]),
    ("line B's framer goes on counting", "11", TOP, [("u_frame_b (\n            .clk(clk), .rst(rst_n),", "u_frame_b (\n            .clk(clk), .rst(rst_n && ONCE),")]),
    ("the arbiter goes on counting", "01", ARB, [("exp_q  <= N'(1);", "if (ONCE) exp_q <= N'(1);")]),
    ("line B is not used", "11", TOP, [(".b_valid(hb_valid)", ".b_valid(1'b0)")]),
    ("damaged packets of line B are used", "01", TOP, [(".s_tuser(b_tuser),\n            .ts_now", ".s_tuser(1'b0),\n            .ts_now")]),
    ("the numbers of the orders go on", "00", TX, [("seq      <= 32'd1;", "if (ONCE) seq <= 32'd1;")]),
    ("the number of the order that leaves goes on", "10", TOP, [("if (rst_n)                       out_id <= 32'd1;", "if (rst_n && ONCE)               out_id <= 32'd1;")]),
    ("the exposure outlives the reset", "10", BOOK, [("if (rst) exposure[i] <= '0;", "if (rst && ONCE) exposure[i] <= '0;")]),
    ("a used trigger outlives the reset", "11", BOOK, [("fired     <= '0;", "if (ONCE) fired <= '0;")]),
    ("the position outlives the reset", "00", TR, [("pos_q <= '0; open_q <= '0;", "if (ONCE) pos_q <= '0; open_q <= '0;")]),
    ("open shares outlive the reset", "01", TR, [("pos_q <= '0; open_q <= '0;", "pos_q <= '0; if (ONCE) open_q <= '0;")]),
    ("the warning outlives the reset", "10", TR, [("open_q <= '0; err_q <= 1'b0;", "open_q <= '0; if (ONCE) err_q <= 1'b0;")]),
    ("answers that wait outlive the reset", "00", RX, [(") u_hold (\n        .clk(clk), .rst(rst),", ") u_hold (\n        .clk(clk), .rst(rst && ONCE),")]),
    ("the answers start at 1 again", "00", RX, [("nxt <= cfg_first; seen_q <= cfg_first;", "nxt <= 32'd1; seen_q <= 32'd1;")]),
    ("the first answer behind a reset is skipped", "01", RX, [("nxt <= cfg_first; seen_q <= cfg_first;", "nxt <= cfg_first + 32'(cfg_first != 32'd1); seen_q <= cfg_first;")]),
    ("a fill of an order from before the reset gives no warning", "10", TR, [("(ours_q || old_q) && (k_q == EXE", "ours_q && (k_q == EXE")]),
    ("a cancel of an order from before the reset gives a warning", "11", TR, [("(k_q == EXE || k_q == BRK || k_q == ERR)", "1'b1")]),
    ("an order from before the reset counts as one of this run", "01", RX, [("ours  = hexok && (tok_q[13:8] == cfg_tok_prefix);", "ours  = hexok && (tok_q[13:10] == cfg_tok_prefix[47:16]);")]),
    ("ox_next is in front of what is booked", "00", TOP, [("else if (ox_rd && !ox_v)  ox_next", "else ox_next")]),
    ("ox_next goes up while the last answer is in work", "10", TOP, [("else if (ox_rd && !ox_v)  ox_next", "else if (!ox_v) ox_next")]),
    ("ox_next goes up while answers wait", "01", TOP, [("else if (ox_rd && !ox_v)  ox_next", "else if (ox_rd) ox_next")]),
    ("none", "11", RX, []),
]


def one(k):
    name, build, file, edits = FAULTS[k]
    d = os.path.join(HERE, "build", "faults", str(k))
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(d, "rtl"))
    src = [shutil.copy(f, os.path.join(d, "rtl")) for f in FILES]
    p = os.path.join(d, "rtl", file)
    text = open(p, encoding="utf-8").read().replace("\r\n", "\n")
    for old, new in edits:
        if text.count(old) != 1:
            return name, None, f"cannot be planted: {text.count(old)} places"
        text = text.replace(old, new.replace("ONCE", "!once_q"))
    if "once_q" in text:
        text = text.replace("\n);\n", "\n);\n    logic once_q = 1'b0;\n    always_ff @(posedge clk) if (!rst) once_q <= 1'b1;\n", 1)
    open(p, "w", encoding="utf-8").write(text)
    b = subprocess.run(["verilator", "--cc", "--exe", "--build", "-j", "2", "-O3", "--unroll-count", "4", "+define+SYNTHESIS", "--x-initial", "unique", "-Wno-fatal", "-Wno-lint", "-Wno-style",
                        "--top-module", "restart_top", f"-GASYNC_CORE={build[0]}", f"-GAB={build[1]}", "-CFLAGS", f"-O1 -std=c++20 -DTWO={build[0]} -DAB={build[1]}", "--Mdir", d, "-o", "restart", *src,
                        os.path.join(HERE, "restart_top.sv"), os.path.join(HERE, "restart.cpp")], capture_output=True, text=True)
    if b.returncode:
        return name, None, b.stderr[-600:]
    seen, why = [], ""
    for seed in range(1, SEEDS + 1):
        try:
            r = subprocess.run([os.path.join(d, "restart"), "random", str(seed), str(PACKETS), build[1]], capture_output=True, text=True, timeout=1800)
        except subprocess.TimeoutExpired:
            return name, None, f"seed {seed}: no end after 1800 s"
        if r.returncode:
            seen.append(seed)
            why = why or (r.stdout.strip() or r.stderr.strip())[:170]
    return name, seen, why


with ThreadPoolExecutor(int(os.environ.get("J", "8"))) as pool:
    bad = 0
    todo = [k for k in range(len(FAULTS)) if all(x in FAULTS[k][0] for x in sys.argv[1:])]
    for k, (name, seen, why) in zip(todo, pool.map(one, todo)):
        ok = seen is not None and bool(seen) != name.startswith("none")
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name} [{FAULTS[k][1]}]: {why if seen is None else f'{len(seen)} of {SEEDS} runs; {why}' if seen else 'nothing noticed' + (', as expected' if ok else '')}", flush=True)
sys.exit(bad > 0)

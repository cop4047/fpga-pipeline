"""Faults planted in the way of an order to the MAC, in the limits per stock and in the guard, one at a time: does the random traffic of send.cpp notice them?   make faults
One clock.  The assertions of the RTL are compiled out: the comparison has to notice by itself."""
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
RTL, MAC = os.environ["RTL_DIR"], os.environ["MAC"]
FIFO, TOP, BOOK, TX = "mdp_tx_fifo.sv", "mdp_itch_top.sv", "mdp_itch_book.sv", "mdp_ouch_tx.sv"
FAULTS = [
    ("none", FIFO, "", ""),
    ("the kill cuts a frame in the middle", FIFO, "if (between) dump_q <= kill;", "dump_q <= kill;"),
    ("the kill does not reach the TX FIFO", FIFO, "if (between) dump_q <= kill;", "dump_q <= 1'b0;"),
    ("a frame starts without room for all of it", FIFO, "(1 << AW) - FRAME - 2)", "(1 << AW) - FRAME + 2)"),
    ("the kill takes back a beat that was offered", FIFO, "assign m_tvalid = any && !dump_q;", "assign m_tvalid = any && !dump_q && !(kill && first);"),
    ("the kill ends while frames wait in the TX FIFO", TOP, "(tx_req_valid || dbg_txq_count != '0)", "tx_req_valid"),
    ("the kill ends while orders wait in the queue", TOP, "(tx_req_valid || dbg_txq_count != '0)", "(dbg_txq_count != '0)"),
    ("a waiting order starts during the kill", TOP, "tx_req_valid && !kill_n && tx_room", "tx_req_valid && tx_room"),
    ("a waiting order starts without room", TOP, "tx_req_valid && !kill_n && tx_room", "tx_req_valid && !kill_n"),
    ("a new order starts without room", TOP, "tx_room && fire_px", "fire_px"),
    ("an order that starts counts as discarded", TOP, "tx_drop = kill_n && !tx_take;", "tx_drop = kill_n;"),
    ("frames taken out are not counted", TOP, " + 32'(tx_dropped)", ""),
    ("an order that comes while another one leaves is lost", TOP, "ord_valid && !(oq_empty && oq_take)", "ord_valid && !oq_take"),
    ("a token is used twice", TX, "if (cnt == LAST) seq", "if (cnt == LAST && !start) seq"),
    ("the guard lets a locked book pass", BOOK, "(n_spr[LVL_W] || n_spr == '0)", "n_spr[LVL_W]"),
    ("the guard is off", BOOK, "!(x_guard_q && crossed)", "1'b1"),
    ("the limits of stock 0 hold for all", BOOK, "lim_mem[a_sym]", "lim_mem[0]"),
    ("a replace uses the window of stock 0", BOOK, "a_lvl   <= px_lvl_s[a_sym];", "a_lvl   <= px_lvl_s[0];"),
    ("an order has the price of stock 0's window", BOOK, "w_base  <= base_q[a_sym];", "w_base  <= base_q[0];"),
    ("halts are ignored", BOOK, "en_q && trading[a_sym]", "en_q"),
    ("control for the last line: stop if a frame is taken out while it arrives", FIFO, "    wire between =", "    always_ff @(posedge clk) if (!rst && dump_q && s_tvalid) $fatal(1, \"it happens\");\n    wire between ="),
]
# These two change nothing in the whole design: both need a frame that is taken out while it arrives at an empty FIFO.  The transmitter starts a frame only if the kill is off in the very cycle in
# which the FIFO decides whether to show it, so such a frame is always shown; and one that finds beats in front of it never sees the FIFO empty, because as many come as go.  The last line looks for it.
SAME = [
    ("a beat that is taken out is stored as well", FIFO, "!(empty && go)", "!(empty && m_tready)"),
    ("a frame taken out while it arrives is not counted", FIFO, "any && dump_q && last;", "any && dump_q && last && !empty;"),
    ("stop if a frame is taken out while it arrives at an empty FIFO", FIFO, "    wire between =", "    always_ff @(posedge clk) if (!rst && dump_q && empty && s_tvalid) $fatal(1, \"it happens\");\n    wire between ="),
]
N = len(FAULTS)
FAULTS += SAME


def one(k):
    name, file, old, new = FAULTS[k]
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
                        "-Wno-TIMESCALEMOD", "--top-module", "send_top", "-CFLAGS", "-O1 -std=c++20 -DTWO=0", "--Mdir", d, "-o", "send", *src, f"{MAC}/axis_baser_tx_64.v", f"{MAC}/lfsr.v",
                        os.path.join(HERE, "send_top.sv"), os.path.join(HERE, "send.cpp")], capture_output=True, text=True)
    if b.returncode:
        return name, None, b.stderr[-600:]
    seen, why = [], ""
    for seed in range(1, 9):
        r = subprocess.run([os.path.join(d, "send"), "random", str(seed), "1500"], capture_output=True, text=True, timeout=900)
        if r.returncode:
            seen.append(seed)
            why = why or (r.stdout.strip() or r.stderr.strip())[:160]
    return name, seen, why


with ThreadPoolExecutor(int(os.environ.get("J", "4"))) as pool:
    bad = 0
    todo = [k for k in range(len(FAULTS)) if all(x in FAULTS[k][0] for x in sys.argv[1:])]        # python3 faults.py <words>: only the lines with them
    for k, (name, seen, why) in zip(todo, pool.map(one, todo)):
        ok = seen is not None and bool(seen) == (0 < k < N)
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {why if seen is None else f'{len(seen)} of 8 runs; {why}' if seen else 'nothing noticed' + (', as expected' if ok else '')}", flush=True)
sys.exit(bad > 0)

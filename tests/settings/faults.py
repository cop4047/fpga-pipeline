"""Faults planted in the way of the settings, one at a time: does the random traffic of settings.cpp notice them?   make faults
LATCH(x, W) in a new text: the value that x had when the last reset ended.  The assertions of the RTL are compiled out: the comparison has to notice by itself.  python3 faults.py <words>: only the lines with them."""
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
FILES, PORT = os.environ["RTL_FILES"].split(), os.environ["PORT"]
TOP, BOOK, FRAME, TX = "mdp_itch_top.sv", "mdp_itch_book.sv", "mdp_itch_frame.sv", "mdp_ouch_tx.sv"
SEEDS, MESSAGES = 8, 60000
ROW = "if (row_done) lim_mem[row_s] <= {row_col, row_thr};"
FAULTS = [                                                                       # name, core clock of its own, file, [(old, new), ...]
    ("on and off only with a reset", 0, BOOK, [("en_q      <= cfg_en;", "en_q      <= LATCH(cfg_en, 1);")]),
    ("the microprice is switched only with a reset", 1, BOOK, [("sig_en_q  <= cfg_sig_en;", "sig_en_q  <= LATCH(cfg_sig_en, 1);")]),
    ("the edge only with a reset", 0, BOOK, [("edge_q    <= cfg_sig_edge;", "edge_q    <= LATCH(cfg_sig_edge, 4);")]),
    ("the edge minus 1 only with a reset", 0, BOOK, [("edge_m1_q <= cfg_sig_edge - 4'd1;", "edge_m1_q <= LATCH(cfg_sig_edge, 4) - 4'd1;")]),
    ("the guard only with a reset", 1, BOOK, [("x_guard_q <= cfg_x_guard;", "x_guard_q <= LATCH(cfg_x_guard, 1);")]),
    ("the size is judged only with a reset", 0, BOOK, [("qty_bad_q <= (cfg_qty == 32'd0) || (cfg_qty > cfg_max_qty);", "qty_bad_q <= (LATCH(cfg_qty, 32) == 32'd0) || (LATCH(cfg_qty, 32) > cfg_max_qty);")]),
    ("the largest size only with a reset", 0, TOP, [("max_qty_q <= (cfg_max_qty > OUCH_MAX_QTY) ? OUCH_MAX_QTY : cfg_max_qty;", "if (rst_c) max_qty_q <= (cfg_max_qty > OUCH_MAX_QTY) ? OUCH_MAX_QTY : cfg_max_qty;")]),
    ("the largest exposure only with a reset", 0, BOOK, [("$signed({2'b00, cfg_max_exp}) - $signed", "$signed({2'b00, LATCH(cfg_max_exp, 32)}) - $signed")]),
    ("the room for an order counts with the old size", 1, BOOK, [("- $signed({2'b00, cfg_qty});", "- $signed({2'b00, LATCH(cfg_qty, 32)});")]),
    ("the exposure counts with the old size", 0, BOOK, [("inc  = sent ? cfg_qty : 32'd0;", "inc  = sent ? LATCH(cfg_qty, 32) : 32'd0;")]),
    ("a new limit clears the exposure", 0, BOOK, [("if (rst) exposure[i] <= '0;", "if (rst || exp_room != $signed({2'b00, cfg_max_exp}) - $signed({2'b00, cfg_qty})) exposure[i] <= '0;")]),
    ("threshold and collar are worked out once", 0, BOOK, [(ROW, "if (row_done && init_busy) lim_mem[row_s] <= {row_col, row_thr};")]),
    ("only the threshold is worked out again", 1, BOOK, [(ROW, "if (row_done) lim_mem[row_s] <= {init_busy ? row_col : lim_mem[row_s][2*N_LVL-1:N_LVL], row_thr};")]),
    ("only the collar is worked out again", 0, BOOK, [(ROW, "if (row_done) lim_mem[row_s] <= {row_col, init_busy ? row_thr : lim_mem[row_s][N_LVL-1:0]};")]),
    ("the last stock keeps its threshold and collar", 0, BOOK, [(ROW, "if (row_done && (init_busy || row_s != '1)) lim_mem[row_s] <= {row_col, row_thr};")]),
    ("the highest level keeps its threshold", 0, BOOK, [("row_thr[wk2[LVL_W-1:0]] <= wk_thr;", "if (init_busy || !(&wk2[LVL_W-1:0])) row_thr[wk2[LVL_W-1:0]] <= wk_thr;")]),
    ("the upper end of the collar only with a reset", 1, TOP, [("            col_hi_q[i] <=", "            if (rst_c) col_hi_q[i] <=")]),
    ("switched off, the design forgets which triggers are used up", 0, BOOK, [("if (fin_sym[i]) fired[i] <= cond_px || (cond_sig && z_neg);", "if (!en_q) fired[i] <= 1'b0; else if (fin_sym[i]) fired[i] <= cond_px || (cond_sig && z_neg);")]),
    ("a new threshold makes used-up triggers fire again", 0, BOOK, [("if (fin_sym[i]) fired[i] <= cond_px || (cond_sig && z_neg);",
                                                                      "if (wk_buy != cfg_buy_px[32*wk_s +: 32] && wk_s == SYM_W'(i) && !(|wk[LVL_W-1:0])) fired[i] <= 1'b0; else if (fin_sym[i]) fired[i] <= cond_px || (cond_sig && z_neg);")]),
    ("cfg_trading is taken over while running", 0, BOOK, [("else if (ta_v && (&eq)) trading[i] <= ta_t;", "else if (ta_v && (&eq)) trading[i] <= ta_t; else if (!en_q) trading[i] <= cfg_trading[i];")]),
    ("the port of the feed only with a reset", 1, FRAME, [("== cfg_dport);", "== LATCH(cfg_dport, 16));")]),
    ("the session only with a reset", 0, FRAME, [("== cfg_session[31:0]);", "== LATCH(cfg_session, 80)[31:0]);")]),
    ("the old port of the feed is still taken", 0, FRAME, [("({s_tdata[39:32], s_tdata[47:40]} == cfg_dport);", "({s_tdata[39:32], s_tdata[47:40]} == cfg_dport || {s_tdata[39:32], s_tdata[47:40]} == cfg_dport_p);")]),
    ("the last four bytes of the session are not looked at", 1, FRAME, [("== cfg_session[31:0]);", "== cfg_session[31:0] || 1'b1);")]),
    ("the prefix of the orders only with a reset", 0, TX, [("8'h4F, cfg_tok_prefix,", "8'h4F, LATCH(cfg_tok_prefix, 48),")]),
    ("the checksum of the orders only with a reset", 1, TX, [("8'h11, cfg_ip_csum,", "8'h11, LATCH(cfg_ip_csum, 16),")]),
    ("the least quantity only with a reset", 0, TX, [("cfg_iso, cfg_min_qty,", "cfg_iso, LATCH(cfg_min_qty, 32),")]),
    ("none", 0, BOOK, []),
    ("none", 1, BOOK, []),
]


def one(k):
    name, two, file, edits = FAULTS[k]
    d = os.path.join(HERE, "build", "faults", str(k))
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(d, "rtl"))
    src = [shutil.copy(f, os.path.join(d, "rtl")) for f in FILES]
    p = os.path.join(d, "rtl", file)
    text = open(p, encoding="utf-8").read().replace("\r\n", "\n")
    for old, new in edits:
        if text.count(old) != 1:
            return name, None, f"cannot be planted: {text.count(old)} places"
        text = text.replace(old, new)
    held = dict(re.findall(r"LATCH\((\w+), (\d+)\)", text))
    if held:
        text = re.sub(r"LATCH\((\w+), \d+\)", r"\1_l", text)
        text = text.replace("\n);\n", "\n);\n" + "".join(f"    logic [{w}-1:0] {s}_l;\n    always_ff @(posedge clk) if (rst) {s}_l <= {s};\n" for s, w in held.items()), 1)
    if "cfg_dport_p" in text:                                                    # the value before the last change
        text = text.replace("\n);\n", "\n);\n    logic [15:0] cfg_dport_p, cfg_dport_n;\n    always_ff @(posedge clk) if (cfg_dport != cfg_dport_n) begin cfg_dport_n <= cfg_dport; cfg_dport_p <= cfg_dport_n; end\n", 1)
    open(p, "w", encoding="utf-8").write(text)
    shutil.copy(PORT, os.path.join(d, "port.cpp"))
    b = subprocess.run(["verilator", "--cc", "--exe", "--build", "-j", "2", "-O3", "+define+SYNTHESIS", "--x-initial", "unique", "-Wno-fatal", "-Wno-lint", "-Wno-style", "--top-module", "mdp_itch_top", f"-GASYNC_CORE={two}",
                        "-CFLAGS", f'-O1 -std=c++20 -DPORT=\\"port.cpp\\" -DP_SYM_W=3 -DP_ORD_AW=12 -DP_TICK=100 -DP_ORDQ_AW=7 -DP_ASYNC={two}', "--Mdir", d, "-o", "settings", *src,
                        os.path.join(HERE, "settings.cpp")], capture_output=True, text=True)
    if b.returncode:
        return name, None, b.stderr[-600:]
    seen, why = [], ""
    for seed in range(1, SEEDS + 1):
        try:
            r = subprocess.run([os.path.join(d, "settings"), "run", str(seed), str(MESSAGES)], capture_output=True, text=True, timeout=600)
        except subprocess.TimeoutExpired:
            return name, None, f"seed {seed}: no end after 600 s"
        if r.returncode:
            seen.append(seed)
            why = why or (r.stdout.strip() or r.stderr.strip()).splitlines()[0][:150]
    return name, seen, why


with ThreadPoolExecutor(int(os.environ.get("J") or 8)) as pool:
    bad = 0
    todo = [k for k in range(len(FAULTS)) if all(x in FAULTS[k][0] for x in sys.argv[1:])]
    for k, (name, seen, why) in zip(todo, pool.map(one, todo)):
        ok = seen is not None and bool(seen) != (name == "none")
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name} [{'two clocks' if FAULTS[k][1] else 'one clock'}]: {why if seen is None else f'{len(seen)} of {SEEDS} runs; {why}' if seen else 'nothing noticed' + (', as expected' if ok else '')}", flush=True)
sys.exit(bad > 0)

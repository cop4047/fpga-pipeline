#!/usr/bin/env python3
"""Mutation testing for the ITCH RTL: inject one bug at a time and check that the cocotb
regression notices.  A SURVIVED mutant is a testbench blind spot (or an equivalent
mutation -- inspect it).

    python3 tb_itch/mutation_test.py                  framer suite  (tb_itch/test_framer.py)
    python3 tb_itch/mutation_test.py --suite book     book suite    (tb_itch/test_pipeline.py, whole pipeline)
    python3 tb_itch/mutation_test.py --suite ouch     OUCH transmitter and early start (whole pipeline)
    python3 tb_itch/mutation_test.py --suite rtc      hardware clock           (tb_itch/test_rtc.py)
    python3 tb_itch/mutation_test.py --suite fifo     async FIFO / CDC         (tb_itch/test_async_fifo.py)
    python3 tb_itch/mutation_test.py --suite ts-framer  timestamp capture in the framer
    python3 tb_itch/mutation_test.py --suite ts-pipe    timestamp path + latency statistics, one clock
    python3 tb_itch/mutation_test.py --suite cdc-pipe   clock-crossing wiring of the whole pipeline (ASYNC=1)
    python3 tb_itch/mutation_test.py -k label-substring
    -k '=label' selects one mutant by its exact label
    -j N runs N mutants at the same time (each works in its own temporary copy)
A mutant entry's pattern may be a list of (old, new) pairs applied together.
"""
import argparse
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RTL = os.path.join(ROOT, "rtl")
TB = os.path.join(ROOT, "tb_itch")

# (rtl file, text to replace, replacement, label)
FRAMER_MUTANTS = [
    ("mdp_itch_frame.sv", "(nbc_q[2:0] != 3'd7);", "(nbc_q[2:0] < 3'd6);", "block start at lane 6 missed"),
    ("mdp_itch_frame.sv", "(jstart[2:0] + 3'd2)", "(jstart[2:0] + 3'd1)", "body start lane off by one"),
    ("mdp_itch_frame.sv", "wire       sk = (jstart == 18'sd6);", "wire       sk = (jstart == 18'sd5);", "skip-tick case wrong"),
    ("mdp_itch_frame.sv", "len_n < 16'(MIN_BLOCK)", "len_n < 16'(MIN_BLOCK + 1)", "minimum block length 13"),
    ("mdp_itch_frame.sv", "nb_1_8 && s_tkeep[nb_m1];", "nb_1_8;", "end ignores valid lanes"),
    ("mdp_itch_frame.sv", "(left_nz_n || pend_set || infl_n)", "(left_nz_n || pend_set)", "unfinished last block not counted"),
    ("mdp_itch_frame.sv", "end else if (lt_q) begin", "end else if (1'b0) begin", "duplicates not skipped"),
    ("mdp_itch_frame.sv", "ev_gap <= 1'b1; exp_q <= seq_q;", "ev_gap <= 1'b1;", "gap does not resync"),
    ("mdp_itch_frame.sv", "ok_q && ({s_tdata[39:32], s_tdata[47:40]} == cfg_dport)", "ok_q", "UDP port check removed"),
    ("mdp_itch_frame.sv", "== cfg_session[31:0]);", "== cfg_session[31:0] || 1'b1);", "session low check removed"),
    ("mdp_itch_frame.sv", "(!s_tlast || s_tkeep[5])", "(!s_tlast || s_tkeep[6])", "62-byte minimum off by one"),
    ("mdp_itch_frame.sv", "if (end_ev)   endu_q <= !endu_q;", "if (1'b0)   endu_q <= !endu_q;", "end unit never alternates"),
    ("mdp_itch_unit.sv", "for (int w = 0; w < 5; w++) begin", "for (int w = 0; w < 4; w++) begin", "word 4 not stored"),
    ("mdp_itch_unit.sv", "(4'(i) + {1'b0, r}) >= 4'd8;", "(4'(i) + {1'b0, r}) > 4'd8;", "lane-0 byte put in the wrong word"),
    ("mdp_itch_unit.sv", "if (widx == 3'd0 && !wrap[i]) msg", "if (1'b0) msg", "bytes of the length-prefix beat lost"),
    ("mdp_itch_unit.sv", "if (widx + 3'd1 == 3'(w) && !wrap[i] && w != 0)", "if (widx + 3'd1 == 3'(w) && !wrap[i] && w != 0 && !end_ev)", "last beat's next-word bytes not written"),
    ("mdp_itch_unit.sv", "if (widx != 3'd5) widx", "if (1'b1) widx", "word index wraps on long messages"),
    ("mdp_itch_unit.sv", "wire wr  = tick && active && !skip1;", "wire wr  = tick && active;", "skip tick ignored"),
    ("mdp_itch_unit.sv", "skip_new ? skip_any : ({1'b0, blk} < skip)", "({1'b0, blk} < skip)", "short first block judged by the previous packet's count"),
    ("mdp_itch_unit.sv", "({1'b0, blk} < skip)", "({1'b0, blk} <= skip)", "duplicate boundary"),
    # Equivalent mutant (documented): every block load overwrites the unit and an end event only
    # fires for a block in flight, so a stale active unit can never complete.  `clear` is kept as
    # defence in depth.  Run with -k "not cleared" to see it survive.
    ("mdp_itch_unit.sv", "if (clear) active <= 1'b0;", "if (1'b0) active <= 1'b0;", "unit not cleared at frame end (equivalent)"),
    ("mdp_itch_frame.sv", "wire         tick = s_tvalid;", "wire         tick = 1'b1;", "idle cycles taken as beats"),
    ("mdp_itch_frame.sv", "assign m_valid = d0_msg | d1_msg;", "logic mv0; always_ff @(posedge clk) mv0 <= d0_msg; assign m_valid = mv0 | d1_msg;", "one unit presents a cycle late"),
]


BOOK = "mdp_itch_book.sv"
TOP = "mdp_itch_top.sv"
BOOK_MUTANTS = [
    # --- message decode
    (BOOK, "is_a = (r_type == 8'h41)", "is_a = (r_type == 8'h40)", "type A not recognised"),
    (BOOK, "(is_f && raw_len == 16'd40)", "(is_f && raw_len == 16'd41)", "F length 41"),
    (BOOK, "(is_e && raw_len == 16'd31)", "(is_e && raw_len == 16'd30)", "E length 30"),
    (BOOK, "(is_c && raw_len == 16'd36)", "(is_c && raw_len == 16'd35)", "C length 35"),
    (BOOK, "(is_x && raw_len == 16'd23)", "(is_x && raw_len == 16'd24)", "X length 24"),
    (BOOK, "(is_d && raw_len == 16'd19)", "(is_d && raw_len == 16'd18)", "D length 18"),
    (BOOK, "(is_u && raw_len == 16'd35)", "(is_u && raw_len == 16'd36)", "U length 36"),
    (BOOK, "end else if (!len_ok) begin", "end else if (1'b0) begin", "wrong length not dropped"),
    (BOOK, "side_ok   <= (r_side == 8'h42) || (r_side == 8'h53);", "side_ok   <= (r_side == 8'h42);", "sell side rejected"),
    (BOOK, "w_side  <= (r_side == 8'h53);", "w_side  <= (r_side == 8'h42);", "side inverted"),
    (BOOK, "hit_c[i] = (r_stk == cfg_watch[64*i +: 64]);", "hit_c[i] = (r_stk[63:8] == cfg_watch[64*i+8 +: 56]);", "stock last byte not compared"),
    (BOOK, "hit_c[i] = (r_stk == cfg_watch[64*i +: 64]);", "hit_c[i] = (r_stk[55:0] == cfg_watch[64*i +: 56]);", "stock first byte not compared"),
    (BOOK, "for (int i = N_SYM-1; i >= 0; i--) if (hit_c[i]) idx_c = SYM_W'(i);", "for (int i = 0; i < N_SYM; i++) if (hit_c[i]) idx_c = SYM_W'(i);", "watchlist: highest index wins"),
    (BOOK, "wire [31:0] shs_c = (is_a || is_f) ? r_shs_a : (is_u ? r_shs_u : r_shs_r);", "wire [31:0] shs_c = (is_a || is_f) ? r_shs_a : (is_u ? r_shs_r : r_shs_r);", "replace shares taken from wrong bytes"),
    (BOOK, "wire [31:0] shs_c = (is_a || is_f) ? r_shs_a : (is_u ? r_shs_u : r_shs_r);", "wire [31:0] shs_c = (is_a || is_f) ? r_shs_a : (is_u ? r_shs_u : r_shs_a);", "execute shares taken from wrong bytes"),
    (BOOK, "n_shs_z   <= (shs_c == 32'd0);", "n_shs_z   <= (shs_c[15:0] == 16'd0);", "zero-share check on low half only"),
    (BOOK, "px_c   = r_type[4] ? r_px_u : r_px_a;", "px_c   = r_px_a;", "replace price taken from add offset"),
    (BOOK, "(px_c[31:DW] == base_hi1) && !base_top;", "(px_c[31:DW] == base_hi1);", "levels past 2^32 exist"),
    (BOOK, "px_hi0 = (px_c[31:DW] == base_hi);", "px_hi0 = (px_c[31:DW] <= base_hi);", "prices below the window alias into it"),
    # --- price window
    (BOOK, "px_hit[k] = px_lo[k] && (lvl_tab[k][DW] ? px_hi1 : px_hi0);", "px_hit[k] = px_lo[k];", "window upper bits ignored"),
    (BOOK, "px_hit[k] = px_lo[k] && (lvl_tab[k][DW] ? px_hi1 : px_hi0);", "px_hit[k] = px_lo[k] && px_hi0;", "price table: carry into the upper bits ignored"),
    (BOOK, "px_hit[k] = px_lo[k] && (lvl_tab[k][DW] ? px_hi1 : px_hi0);", "px_hit[k] = px_lo[k] && (px_hi1 || px_hi0);", "price table: carry not checked"),
    (BOOK, "(&tab_k) ? {1'b0, cfg_base_px[DW-1:0]} : tab_acc", "tab_acc", "price table walk never restarts"),
    (BOOK, "px_lo[k]  = (px_c[DW-1:0] == lvl_tab[k][DW-1:0]);", "px_lo[k]  = (px_c[DW-1:1] == lvl_tab[k][DW-1:1]);", "off-tick by one accepted"),
    (BOOK, "px_ok_r   <= px_ok_c;", "px_ok_r   <= 1'b1;", "price check bypassed"),
    # --- order table lookup
    (BOOK, "e_tag_eq  <= (oq_tag == r_tag1);", "e_tag_eq  <= (oq_tag[TAG_W-1:1] == r_tag1[TAG_W-1:1]);", "tag low bit ignored"),
    (BOOK, "e_tag_eq  <= (oq_tag == r_tag1);", "e_tag_eq  <= (oq_tag[31:0] == r_tag1[31:0]);", "tag high bits ignored"),
    (BOOK, "e_occ     <= oq_valid;", "e_occ     <= 1'b0;", "occupancy never seen"),
    (BOOK, "dec_reason = e_tag_eq ? R_DUP_REF : R_COLLISION; end\n            end else if (t_red)", "dec_reason = e_tag_eq ? R_COLLISION : R_DUP_REF; end\n            end else if (t_red)", "DUP/COLLISION swapped (add)"),
    (BOOK, "wire        tag_new  = (oq_tag == r_tag2);", "wire        tag_new  = (oq_tag == r_tag1);", "replace: new-slot tag compared with old ref"),
    (BOOK, "wire        occ_new  = oq_valid && !same_slot;", "wire        occ_new  = oq_valid;", "replace into own slot treated as occupied"),
    (BOOK, "same_slot <= (r_idx1 == r_idx2);", "same_slot <= (r_idx1[ORD_AW-1:1] == r_idx2[ORD_AW-1:1]);", "same-slot compare ignores low bit"),
    (BOOK, "assign ord_raddr = live ? in_idx : r_idx2;", "assign ord_raddr = live ? in_idx : r_idx1;", "replace never reads the new slot"),
    # --- drop precedence
    (BOOK, "else if (!w_hit)    begin", "else if (!w_hit && px_ok_r) begin", "NOT_WATCHED loses to BAD_PRICE"),
    (BOOK, "else if (n_shs_z)   begin dec_drop = 1'b1; dec_reason = R_BAD_QTY;     end\n                else if (e_occ)", "else if (n_shs_z && !e_occ) begin dec_drop = 1'b1; dec_reason = R_BAD_QTY;     end\n                else if (e_occ)", "DUP_REF beats BAD_QTY"),
    (BOOK, "if (!hit_old)       begin dec_drop = 1'b1; dec_reason = R_UNK_REF;     end\n            end else begin", "if (1'b0)       begin dec_drop = 1'b1; dec_reason = R_UNK_REF;     end\n            end else begin", "delete of unknown ref accepted"),
    # --- reduce / delete arithmetic
    (BOOK, "part    = t_red && !x_borrow;", "part    = t_red;", "over-execution not clamped"),
    (BOOK, "part    = t_red && !x_borrow;", "part    = !x_borrow;", "delete / replace treated as a partial reduce"),
    (BOOK, "part    = t_red && !x_borrow;", "part    = 1'b0;", "partial execute removes the whole order"),
    (BOOK, "w_nrem  <= x_diff;", "w_nrem  <= 32'd0;", "partial execute stores zero remaining"),
    (BOOK, "w_nz    <= x_ne;", "w_nz    <= 1'b1;", "fully executed order stays valid"),
    (BOOK, "w_nrem  <= r_shs_a;", "w_nrem  <= 32'd0;", "added order stores zero remaining"),
    # --- level RAM / occupancy
    (BOOK, "w_sub ? (lvl_rd - delta_x) : (lvl_rd + delta_x);", "w_sub ? (lvl_rd + delta_x) : (lvl_rd - delta_x);", "add/subtract swapped"),
    (BOOK, "localparam int LQ_W   = 32 + ORD_AW;", "localparam int LQ_W   = 32;", "level total can wrap"),
    # (Used to be equivalent: negated quantities keep zero / non-zero.  Since the empty test compares lvl_rd with
    # +/-delta directly, stored values must be the true ones, so this is now caught.)
    (BOOK, "lvl_nz = !w_sub || (lvl_rd != delta_x);", "lvl_nz = !w_sub || (lvl_rd[15:0] != delta_x[15:0]);", "occupancy bit from low half"),
    (BOOK, "lvl_nz = !w_sub || (lvl_rd != delta_x);", "lvl_nz = (lvl_rd != delta_x);", "empty test also applied to adds"),
    (BOOK, "lvl_nz = !w_sub || (lvl_rd != delta_x);", "lvl_nz = 1'b1;", "level never becomes empty"),
    (BOOK, "wire              lvl_wr_en   = init_busy | lvl_we;", "wire              lvl_wr_en   = lvl_we;", "level RAM not cleared after reset"),
    (BOOK, "wire              ord_wr_en   = init_busy | ord_we;", "wire              ord_wr_en   = ord_we;", "order table not cleared after reset"),
    # --- replace sequencing
    (BOOK, "w_lvl   <= q_lvl;\n                        w_delta <= q_shs;", "w_lvl   <= w_lvl;\n                        w_delta <= q_shs;", "replacement added at the old level"),
    (BOOK, "w_delta <= q_shs;\n                        w_sub   <= 1'b0;", "w_delta <= oq_rem;\n                        w_sub   <= 1'b0;", "replacement uses wrong share count"),
    (BOOK, "w_delta <= oq_rem;", "w_delta <= is_u ? r_shs_u : oq_rem;", "replace removes new shares from old level"),
    (BOOK, "w_nz    <= 1'b0;", "w_nz    <= 1'b1;", "replaced order stays valid"),
    (BOOK, "if (t_ign) begin", "if (t_ign && len_ok) begin", "ignored type reported as a drop"),
    # --- cached top of book, second best, microprice, risk gate
    (BOOK, "(w_lvl < t1_lvl) : (w_lvl > t1_lvl)", "(w_lvl > t1_lvl) : (w_lvl < t1_lvl)", "better / worse level swapped"),
    (BOOK, "better = (!t1_vld || ", "better = (", "first order of a side not taken as best"),
    (BOOK, "whole  = w_sub && !(t_red && !x_borrow && x_ne);", "whole  = w_sub;", "partial execute can empty the level"),
    (BOOK, "whole  = w_sub && !(t_red && !x_borrow && x_ne);", "whole  = w_sub && !t_red;", "full execute does not empty the best level"),
    (BOOK, "gone   = hit && whole && (t1_sz == LQ_W'(w_delta));", "gone   = hit && whole;", "best level gone although other orders remain"),
    (BOOK, "gone   = hit && whole && (t1_sz == LQ_W'(w_delta));", "gone   = hit && whole && (t1_sz[15:0] == w_delta[15:0]);", "best level gone: low half compared"),
    (BOOK, "d_c    = part ? x_shs : w_delta;", "d_c    = w_delta;", "best size: partial execute removes the whole order"),
    (BOOK, "upd_sz  = w_sub ? (t1_sz - LQ_W'(d_c))   : (t1_sz + LQ_W'(d_c));", "upd_sz  = t1_sz + LQ_W'(d_c);", "best size grows on a removal"),
    (BOOK, "upd_tot = w_sub ? (tot - (LQ_W+1)'(d_c)) : (tot + (LQ_W+1)'(d_c));", "upd_tot = tot;", "size total not updated"),
    (BOOK, "w_sub ? t2_sz : LQ_W'(w_delta)}", "LQ_W'(w_delta)}", "size total wrong when the best level empties"),
    (BOOK, "chg_vld = !gone || t2_vld;", "chg_vld = 1'b1;", "side still valid after its last level emptied"),
    (BOOK, "(gone ? t2_lvl : t1_lvl);", "t1_lvl;", "best level stays on an emptied level"),
    (BOOK, "n_spr     <= better ? spr_w : (gone ? spr_2 : spr_1);", "n_spr     <= better ? spr_w : spr_1;", "spread wrong when the best level empties"),
    (BOOK, "n_spr     <= better ? spr_w : (gone ? spr_2 : spr_1);", "n_spr     <= gone ? spr_2 : spr_1;", "spread wrong when the best improves"),
    (BOOK, "n_ask_sz  <= ( w_side && chg)", "n_ask_sz  <= (chg)", "bid size taken as ask size"),
    (BOOK, "n_bid_vld <= (!w_side && chg)", "n_bid_vld <= (chg)", "ask update shown as best bid"),
    (BOOK, "& ~(N_LVL'(1) << n_t_lvl);", ";", "second best equals best"),
    (BOOK, "rf_wen  <= lvl_nz && (w_lvl != n_t_lvl);", "rf_wen  <= (w_lvl != n_t_lvl);", "emptied level offered as second best"),
    (BOOK, "rf_wen  <= lvl_nz && (w_lvl != n_t_lvl);", "rf_wen  <= lvl_nz;", "touched best level offered as second best"),
    (BOOK, "rf_m = rf_rest | (rf_wen ? rf_w : '0);", "rf_m = rf_rest;", "new second best level missed"),
    (BOOK, "rf2_lvl <= w_side ? rf_lo : rf_hi;", "rf2_lvl <= w_side ? rf_hi : rf_lo;", "second best from the wrong end"),
    (BOOK, "else if (rf2_go) c2_vld[rf2_ix] <= rf2_vld;", "else if (rf2_go) c2_vld[rf2_ix] <= 1'b1;", "second best always valid"),
    (BOOK, "rf2_go  <= rf1_go && !rst;", "rf2_go  <= rf1_go && !rst && !in_valid;", "second best not refreshed under back-to-back load"),
    (BOOK, "z1[3:0] = edge_m1_q;", "z1[3:0] = edge_q;", "microprice: equality does not fire"),
    (BOOK, "z1[3:0] = edge_m1_q;", "", "microprice: constant missing"),
    (BOOK, "({ZW{n_spr[4]}} & (z_a << 8)) ^", "", "microprice: spread bit 4 lost in the sum"),
    (BOOK, "z6 = maj3({ZW{n_spr[3]}} & (z_a << 7),", "z6 = maj3({ZW{n_spr[3]}} & (z_a << 6),", "microprice: carry row misaligned"),
    (BOOK, "{ZW{edge_q[2]}} & (z_nt << 2));", "{ZW{edge_q[2]}} & (z_nt << 1));", "microprice: edge carry row misaligned"),
    (BOOK, "z_s + (z_c << 1) + (z_d << 2)", "z_s + (z_c << 1)", "microprice: compressor weight 4 dropped"),
    (BOOK, "~z_t'(n_tot[SIG_QW-1:0])", "~z_t'(n_bid_sz[SIG_QW-1:0])", "microprice: bid size instead of the total"),
    (BOOK, "(n_spr[LVL_W:5] == '0) &&", "(!n_spr[LVL_W]) &&", "microprice: spread over 31 aliases"),
    (BOOK, "(n_spr[LVL_W:5] == '0) &&", "(!n_spr[5]) &&", "microprice: crossed book accepted"),
    (BOOK, "(n_spr[4:0] != 5'd0) &&", "", "microprice: locked book accepted"),
    (BOOK, " &&\n                      (n_tot[LQ_W:SIG_QW] == '0);", ";", "microprice: size limit not checked"),
    (BOOK, "sig_usable = n_bid_vld &&", "sig_usable =", "microprice: missing bid accepted"),
    (BOOK, "c_px       = px_ok && !sig_en_q;", "c_px       = px_ok;", "microprice ignored"),
    (BOOK, "c_px       = px_ok && !sig_en_q;", "c_px       = 1'b0;", "microprice cannot be switched off"),
    (BOOK, "px_ok      = en_q && n_ask_vld &&", "px_ok      = en_q &&", "trigger without an ask"),
    (BOOK, "px_ok      = en_q &&", "px_ok      =", "trigger enable ignored"),
    (BOOK, "go_sig  = armed &&  pass && c_sig;", "go_sig  = armed &&  pass && px_ok && sig_en_q;", "microprice: order sent without a usable signal"),
    (BOOK, "rej_sig = armed && !pass && c_sig;", "rej_sig = 1'b0;", "risk: microprice order refused silently"),
    (BOOK, "fin   = (state == S_WR) && !(t_rep && !ph);", "fin   = (state == S_WR);", "replace triggers on its removal half"),
    (BOOK, "(cfg_qty == 32'd0) || (cfg_qty > cfg_max_qty);", "(cfg_qty > cfg_max_qty);", "risk: order of 0 shares sent"),
    (BOOK, "(cfg_qty > cfg_max_qty);", "(cfg_qty >= cfg_max_qty);", "risk: size limit off by one"),
    (BOOK, "(exp_sum[i] <= {1'b0, cfg_max_exp});", "(exp_sum[i] < {1'b0, cfg_max_exp});", "risk: exposure limit off by one"),
    (BOOK, "(exp_sum[i] <= {1'b0, cfg_max_exp});", "(exp_sum[i][31:0] <= cfg_max_exp);", "risk: exposure sum wraps"),
    (BOOK, "(ord_valid && ord_sym == 16'(i))", "ord_valid", "risk: exposure not per symbol"),
    (BOOK, "(exp_clr[i] && !exp_clr_q[i])", "1'b0", "risk: exposure never cleared"),
    (BOOK, "(exp_clr[i] && !exp_clr_q[i])", "(|exp_clr && !(|exp_clr_q))", "risk: clearing one symbol clears all"),
    (BOOK, "col_mask[col_k] <= col_ge && col_le;", "col_mask[col_k] <= col_ge;", "risk: upper collar ignored"),
    (BOOK, "col_mask[col_k] <= col_ge && col_le;", "col_mask[col_k] <= col_le;", "risk: lower collar ignored"),
    (BOOK, "(col_acc >= {1'b0, cfg_col_lo});", "(col_acc > {1'b0, cfg_col_lo});", "risk: lower collar off by one"),
    (BOOK, "(col_acc <= {1'b0, cfg_col_hi});", "(col_acc < {1'b0, cfg_col_hi});", "risk: upper collar off by one"),
    (BOOK, "col_k           <= tab_k;", "col_k           <= tab_k + 1'b1;", "risk: collar table shifted by a level"),
    (BOOK, "rj_c = {kill, ", "rj_c = {1'b0, ", "risk: kill switch ignored by the book"),
    (BOOK, "wire pass  = (rj_c == 4'd0);", "wire pass  = 1'b1;", "risk: refused order sent anyway"),
    (BOOK, "if (fin_sym[i]) fired[i]", "if (fin_sym[i] && pass) fired[i]", "risk: refused trigger fires later"),
    (TOP, "wire            oq_take = tx_take || tx_drop;", "wire            oq_take = tx_take;", "kill: queued orders wait instead of being discarded"),
    (TOP, ".start(tx_req_valid && !kill_n)", ".start(tx_req_valid)", "kill: transmitter still starts queued orders"),
    (TOP, "if (tx_req_valid && tx_drop) cnt_kill", "if (tx_drop) cnt_kill", "kill: discard counter runs freely"),
    (BOOK, "(LVL_W'(k) <= thr_lvl);", "(LVL_W'(k) < thr_lvl);", "trigger: < instead of <="),
    (BOOK, "wire               thr_ok   = (32'(thr_cand) * 32'(TICK) <= thr_diff_q);", "wire               thr_ok   = (32'(thr_cand) * 32'(TICK) < thr_diff_q);", "threshold search off by one"),
    (BOOK, "thr_never <= !thr_ge_q;", "thr_never <= 1'b0;", "threshold below window not handled"),
    (BOOK, "armed = fin && !fired[w_sym];", "armed = fin;", "fire on every update (no edge arming)"),
    (BOOK, "ord_lvl      <= n_ask_lvl;", "ord_lvl      <= n_bid_lvl;", "order priced at best bid"),
    (BOOK, "if (t_rep && !ph) begin", "if (t_rep && !ph && !lvl_nz) begin", "replace stops half way when the old level stays"),
]


RTC = "mdp_ptp_rtc.sv"
RTC_MUTANTS = [
    (RTC, "time_q <= set_en ? set_time : time_q + TIME_W'(inc_q);", "time_q <= time_q + TIME_W'(inc_q);", "step (set) ignored"),
    (RTC, "time_q <= set_en ? set_time : time_q + TIME_W'(inc_q);", "time_q <= set_en ? set_time + TIME_W'(inc_q) : time_q + TIME_W'(inc_q);", "step lands one increment late"),
    (RTC, "inc_q  <= cfg_inc + INC_W'(cfg_trim);", "inc_q  <= cfg_inc + INC_W'($unsigned(cfg_trim));", "trim not sign-extended"),
    (RTC, "inc_q  <= cfg_inc + INC_W'(cfg_trim);", "inc_q  <= cfg_inc;", "trim ignored"),
    (RTC, "time_q <= set_en ? set_time : time_q + TIME_W'(inc_q);", "time_q <= set_en ? set_time : time_q + TIME_W'(cfg_inc);", "increment not registered / trim bypassed"),
    (RTC, "            time_q <= '0;\n        end else begin", "        end else begin", "time not cleared by reset"),
    (RTC, "parameter int INC_W  = 40,", "parameter int INC_W  = 36,", "increment truncated to 36 bits"),
    (RTC, "time_q <= set_en ? set_time : time_q + TIME_W'(inc_q);", "time_q <= set_en ? set_time : {time_q[TIME_W-1:1] + TIME_W'(inc_q >> 1), time_q[0]};", "carry into the LSB lost"),
]

ASYNC_FIFO = "mdp_async_fifo.sv"
FIFO_MUTANTS = [
    (ASYNC_FIFO, [(".d(wgray), .q(wgray_r)", ".d(wbin), .q(wgray_r)"), ("rempty  <= (rgray_n == wgray_r);", "rempty  <= (rbin_n == wgray_r);"),
                  ("assign rcount  = g2b(wgray_r) - rbin;", "assign rcount  = wgray_r - rbin;")],
        "write pointer crosses in BINARY"),
    (ASYNC_FIFO, [(".d(rgray_r), .q(rgray_w)", ".d(rbin), .q(rgray_w)"), ("wfull <= (wgray_n == {~rgray_w[AW:AW-1], rgray_w[AW-2:0]});", "wfull <= (wbin_n == {~rgray_w[AW:AW-1], rgray_w[AW-2:0]});"),
                  ("assign wcount = wbin - g2b(rgray_w);", "assign wcount = wbin - rgray_w;")],
        "read pointer crosses in BINARY"),
    (ASYNC_FIFO, "wfull <= (wgray_n == {~rgray_w[AW:AW-1], rgray_w[AW-2:0]});", "wfull <= (wgray_n == rgray_w);", "full compare without MSB inversion"),
    (ASYNC_FIFO, "wfull <= (wgray_n == {~rgray_w[AW:AW-1], rgray_w[AW-2:0]});", "wfull <= (wgray == {~rgray_w[AW:AW-1], rgray_w[AW-2:0]});", "full from current pointer, not next"),
    (ASYNC_FIFO, "rempty  <= (rgray_n == wgray_r);", "rempty  <= (rgray_r == wgray_r);", "empty from current pointer, not next"),
    (ASYNC_FIFO, "wire         do_wr   = wr_en && !wfull;", "wire         do_wr   = wr_en;", "write while full not blocked"),
    (ASYNC_FIFO, "wire         do_rd   = rd_en && !rempty;", "wire         do_rd   = rd_en;", "read while empty not blocked"),
    (ASYNC_FIFO, "assign rd_data = mem[rbin[AW-1:0]];", "assign rd_data = mem[rbin_n[AW-1:0]];", "read data from the next address"),
    (ASYNC_FIFO, "b2g = (b >> 1) ^ b;", "b2g = (b >> 2) ^ b;", "Gray conversion wrong (several bits change)"),
    (ASYNC_FIFO, "if (wr_en && wfull) wovf <= 1'b1;", "if (1'b0) wovf <= 1'b1;", "overflow not reported"),
    (ASYNC_FIFO, "assign wcount = wbin - g2b(rgray_w);", "assign wcount = wbin - rgray_w;", "write-side count uses Gray as binary"),
    (ASYNC_FIFO, "assign rcount  = g2b(wgray_r) - rbin;", "assign rcount  = wgray_r - rbin;", "read-side count uses Gray as binary"),
    (ASYNC_FIFO, "if (do_wr) mem[wbin[AW-1:0]] <= wr_data;", "if (do_wr) mem[wbin[AW-1:0]] <= {wr_data[W-1:1], 1'b0};", "memory write drops the LSB"),
]

FRAME = "mdp_itch_frame.sv"
UNIT = "mdp_itch_unit.sv"
TS_FRAMER_MUTANTS = [
    (UNIT, "                o_ts     <= ts_in;\n", "                o_ts     <= o_ts;\n            end\n            if (load) begin\n                o_ts     <= ts_in;\n            end\n            if (end_ev) begin\n", "stamped when the block starts"),
    (UNIT, "                o_ts     <= ts_in;\n", "                o_ts     <= ts_in + TS_W'(1);\n", "stamped after the message is presented"),
    (FRAME, "assign m_ts    = d1_msg ? ts1 : ts0;", "assign m_ts    = ts0;", "always unit 0's stamp"),
    (FRAME, ".end_ev(end_ev && !endu_q), .ts_in(ts_now)", ".end_ev(end_ev && !endu_q), .ts_in(ts_now - TS_W'(1))", "unit 0 stamp one cycle early"),
    (FRAME, ".end_ev(end_ev && endu_q), .ts_in(ts_now)", ".end_ev(end_ev && endu_q), .ts_in('0)", "unit 1 stamp lost"),
]

STATS = "mdp_lat_stats.sv"
TS_PIPE_MUTANTS = [
    (BOOK, "raw_ts  <= in_ts;", "raw_ts  <= '0;", "book drops the stamp"),
    (BOOK, "ord_ts       <= raw_ts;", "ord_ts       <= in_ts;", "order carries the NEXT message's stamp"),
    (TOP, ".lat(ts_prev - tx_req_word[OWD-1:80])", ".lat(tx_req_word[OWD-1:80] - ts_prev)", "latency sign reversed"),
    (TOP, ".valid(tx_take), .lat(", ".valid(tx_req_valid), .lat(", "latency counted every waiting cycle"),
    (TOP, "wire [TS_W-1:0] ts_now = ptp_time[63 -: TS_W];", "wire [TS_W-1:0] ts_now = ptp_time[55 -: TS_W];", "timestamp from the wrong clock bits"),
    (TOP, "wire [OWD-1:0]  ord_word = {ord_ts, ord_sym, ord_px, ord_qty};", "wire [OWD-1:0]  ord_word = {ts_now, ord_sym, ord_px, ord_qty};", "order stamped at issue time, not ingress time"),
    (TOP, "assign f_word = {f_ts, f_len, f_data[319:32]};", "assign f_word = {f_ts[TS_W-1:1], 1'b0, f_len, f_data[319:32]};", "message FIFO drops the stamp LSB"),
    (STATS, "if (o_lat < s_min) s_min <= o_lat;", "if (o_lat > s_min) s_min <= o_lat;", "minimum inverted"),
    (STATS, "if (o_lat > s_max) s_max <= o_lat;", "if (o_lat < s_max) s_max <= o_lat;", "maximum inverted"),
    # Equivalent for reachable latencies: lat is 40 bits in 0.125 ns units, and a latency above 2^32 units (0.5 s)
    # never occurs, so the upper 8 bits of lat are always zero.
    (STATS, "s_sum  <= s_sum + 64'(o_lat);", "s_sum  <= s_sum + 64'(o_lat[31:0]);", "sum drops the high bits (equivalent)"),
    (STATS, "s_cnt  <= s_cnt + 32'd1;", "s_cnt  <= s_cnt + 32'd2;", "count wrong"),
    (STATS, "                s_last <= o_lat;\n", "", "last value not kept"),
    (TOP, ".set_en(ptp_set_en), .set_time(ptp_set_time), .time_q(ptp_time)", ".set_en(1'b0), .set_time(ptp_set_time), .time_q(ptp_time)", "clock step not wired"),
]

CDC_PIPE_MUTANTS = [
    (TOP, ".rclk(clk_core), .rrst(rst_c), .rd_en(mq_rd)", ".rclk(clk), .rrst(rst_c), .rd_en(mq_rd)", "message FIFO read side on the wrong clock"),
    (TOP, ".wclk(clk_core), .wrst(rst_c), .wr_en(ord_valid)", ".wclk(clk), .wrst(rst_c), .wr_en(ord_valid)", "order FIFO write side on the wrong clock"),
    (TOP, "wire  clk_c = (ASYNC_CORE != 0) ? clk_core : clk;", "wire  clk_c = clk;", "book left on the network clock"),
    (TOP, ".wclk(clk), .wrst(rst_n), .wr_en(f_valid), .wr_data(f_word)", ".wclk(clk_core), .wrst(rst_n), .wr_en(f_valid), .wr_data(f_word)", "message FIFO write side on the core clock"),
    (TOP, ".rclk(clk), .rrst(rst_n), .rd_en(oq_rd)", ".rclk(clk_core), .rrst(rst_n), .rd_en(oq_rd)", "order FIFO read side on the core clock"),
]

OUCH = "mdp_ouch_tx.sv"
OUCH_MUTANTS = [
    (OUCH, "vld_a  = !idle || start || fire_px;", "vld_a  = !idle || start;", "early start loses beat 0 (price)"),
    (OUCH, "m_tvalid <= vld_a || (fire_sig && fire_neg);", "m_tvalid <= vld_a;", "early start loses beat 0 (microprice)"),
    (OUCH, "m_tvalid <= vld_a || (fire_sig && fire_neg);", "m_tvalid <= vld_a || fire_sig;", "beat 0 sent before the microprice has decided"),
    (OUCH, "idle ? (start || fire_px)", "idle ? start", "early start sends beat 0 twice (price)"),
    (OUCH, "cnt0_a || (cnt0_b && fire_neg);", "cnt0_a;", "early start sends beat 0 twice (microprice)"),
    (OUCH, "cnt0_b = idle && fire_sig;", "cnt0_b = fire_sig;", "a decision during a frame disturbs the beat counter"),
    (OUCH, "assign take = (cnt == 4'd1);", "assign take = (cnt == 4'd2);", "order taken a cycle late"),
    (OUCH, "assign take = (cnt == 4'd1);", "assign take = idle && (start || fire_px || (fire_sig && fire_neg));", "order taken in the launch cycle"),
    (OUCH, "        if (take) begin\n", "        if (1'b1) begin\n", "order registers follow the queue during a frame"),
    (OUCH, "LAST = 4'd11;", "LAST = 4'd10;", "frame one beat short"),
    (OUCH, "? 8'h07 : 8'hFF;", "? 8'h0F : 8'hFF;", "last beat has 4 bytes"),
    (OUCH, "if (cnt == LAST) seq <= seq + 32'd1;", "if (idle) seq <= seq + 32'd1;", "token counts idle cycles"),
    (OUCH, "if (cnt == LAST) seq <= seq + 32'd1;", "if (cnt == 4'd3) seq <= seq + 32'd1;", "token advanced before it is sent"),
    (OUCH, "seq      <= 32'd1;", "seq      <= 32'd0;", "first token is 0"),
    (OUCH, "(8'h37 + 8'(n))", "(8'h57 + 8'(n))", "token digits in lower case"),
    (OUCH, "(n < 4'd10)", "(n < 4'd11)", "token digit A is a colon"),
    (OUCH, "for (int i = 0; i < 8; i++) seq_hex", "for (int i = 0; i < 1; i++) seq_hex", "upper token digits missing"),
    (OUCH, "8'h42, o_qty,", "8'h53, o_qty,", "sell instead of buy"),
    (OUCH, "o_qty, o_stock, o_px, cfg_tif", "o_px, o_stock, o_qty, cfg_tif", "shares and price swapped"),
    (OUCH, "cfg_tif, cfg_firm,", "cfg_firm, cfg_tif,", "time in force and firm swapped"),
    (OUCH, "cfg_display, cfg_capacity, cfg_iso,", "cfg_capacity, cfg_display, cfg_iso,", "display and capacity swapped"),
    (OUCH, "cfg_iso, cfg_min_qty,", "cfg_min_qty, cfg_iso,", "minimum quantity off by a byte"),
    (OUCH, "cfg_cross, cfg_customer,", "cfg_customer, cfg_cross,", "cross and customer type swapped"),
    (OUCH, "16'd77,", "16'd44,", "old IPv4 length"),
    (OUCH, "16'd57,", "16'd24,", "old UDP length"),
    (OUCH, "cfg_watch[64*o_sym +: 64];", "cfg_watch[63:0];", "always the first stock"),
    (TOP, "(ASYNC_CORE == 0) && fire_px;", "1'b0;", "no early start on price (one cycle slower)"),
    (TOP, "(ASYNC_CORE == 0) && fire_sig;", "1'b0;", "no early start on microprice (one cycle slower)"),
    (TOP, "wire            tx_drop = kill_n && !tx_take;", "wire            tx_drop = kill_n;", "kill in the first beat counted as a discard"),
    (TOP, "ts_prev <= ts_now;", "ts_prev <= ptp_time[62 -: TS_W];", "egress stamp from the wrong bits"),
    (TOP, ".lat(ts_prev -", ".lat(ts_now -", "egress stamped a cycle late"),
    (TOP, "(cfg_max_qty > OUCH_MAX_QTY) ? OUCH_MAX_QTY : cfg_max_qty;", "cfg_max_qty;", "OUCH share limit not enforced"),
    (TOP, "OUCH_MAX_QTY = 32'd999_999", "OUCH_MAX_QTY = 32'd1_000_000", "OUCH share limit off by one"),
    (TOP, "(cfg_col_hi  > OUCH_MAX_PX)  ? OUCH_MAX_PX  : cfg_col_hi;", "cfg_col_hi;", "OUCH price limit not enforced"),
    (TOP, "OUCH_MAX_PX = 32'd1_999_999_900;", "OUCH_MAX_PX = 32'd1_999_999_899;", "OUCH price limit off by one"),
]

# suite -> (mutants, extra make arguments, strict: the pattern must occur exactly once)
SUITES = {
    "framer": (FRAMER_MUTANTS, [], False),
    "book": (BOOK_MUTANTS, ["TOP=pipeline"], False),
    "ouch": (OUCH_MUTANTS, ["TOP=pipeline"], True),
    "rtc": (RTC_MUTANTS, ["TOP=rtc"], True),
    "fifo": (FIFO_MUTANTS, ["TOP=fifo"], True),
    "ts-framer": (TS_FRAMER_MUTANTS, ["TOP=frame"], True),
    "ts-pipe": (TS_PIPE_MUTANTS, ["TOP=pipeline", "ASYNC=0"], True),
    "cdc-pipe": (CDC_PIPE_MUTANTS, ["TOP=pipeline", "ASYNC=1"], True),
}


TIMEOUT_S = int(os.environ.get("MUTATION_TIMEOUT", "1800"))


def run(suite, tb):
    env = dict(os.environ, ITCH_SEEDS="1,2", ITCH_FRAMES="800")
    cmd = ["make"] + SUITES[suite][1]
    proc = subprocess.Popen(cmd, cwd=tb, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
                            start_new_session=True)
    # The verdict is known at the first failing test, so the rest of the regression is not run for that mutant.
    # A survivor always runs the complete regression.
    timer = threading.Timer(TIMEOUT_S, lambda: os.killpg(proc.pid, signal.SIGKILL))   # only this run's make + simulator
    timer.start()
    out, passed = [], 0
    for line in proc.stdout:
        out.append(line)
        passed += bool(re.search(r"\btest_\w+ passed", line))
        if re.search(r"\btest_\w+ failed", line):
            timer.cancel()
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            return (passed + 1, passed, 1), ""
    proc.wait()
    if not timer.is_alive():
        return None, f"no verdict within {TIMEOUT_S} s"   # slow machine or hang: undecided, never counted as killed
    timer.cancel()
    out = "".join(out)
    m = re.search(r"TESTS=(\d+) PASS=(\d+) FAIL=(\d+)", out)
    if not m:
        return None, out[-500:]
    return tuple(int(x) for x in m.groups()), ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-k", default="")
    ap.add_argument("-j", type=int, default=1, help="mutants to run at the same time")
    ap.add_argument("--suite", choices=tuple(SUITES), default="framer")
    a = ap.parse_args()
    MUTANTS, _, strict = SUITES[a.suite]
    backup = {f: open(os.path.join(RTL, f)).read() for f in os.listdir(RTL) if f.endswith(".sv")}
    killed, survived, broken = [], [], 0
    jobs = []
    for mut in MUTANTS:
        fname, old, new, label = mut if len(mut) == 4 else (mut[0], mut[1], None, mut[2])
        if (a.k[1:] != label) if a.k.startswith("=") else (a.k not in label):
            continue
        src = backup[fname]
        pairs = old if isinstance(old, list) else [(old, new)]
        bad = [o for o, _ in pairs if (src.count(o) != 1 if strict else o not in src)]
        if bad:
            print(f"[SKIP ] {label}: pattern {'not found' if strict is False else 'not found exactly once'} in {fname}: {bad[0][:60]!r}")
            broken += 1
            continue
        for o, n in pairs:
            src = src.replace(o, n, 1)
        jobs.append((label, fname, src))

    # The unmutated design has to pass under exactly these conditions, otherwise "a test failed" proves nothing.
    BASELINE = "unmutated design"
    jobs.insert(0, (BASELINE, "mdp_fifo.sv", backup["mdp_fifo.sv"]))

    def one(job):
        """Build and run one mutant in its own copy of rtl/, model/ and tb_itch/; the repository is never modified."""
        label, fname, text = job
        with tempfile.TemporaryDirectory(prefix="mut_") as d:
            for sub in ("rtl", "model", "tb_itch"):
                shutil.copytree(os.path.join(ROOT, sub), os.path.join(d, sub),
                                ignore=shutil.ignore_patterns("sim_build*", "__pycache__", "results.xml"))
            with open(os.path.join(d, "rtl", fname), "w") as f:
                f.write(text)
            return label, run(a.suite, os.path.join(d, "tb_itch"))

    with ThreadPoolExecutor(max_workers=max(1, a.j)) as pool:
        for fut in as_completed([pool.submit(one, j) for j in jobs]):
            label, (res, err) = fut.result()
            if label == BASELINE:
                if res is None or res[2]:
                    print(f"[INVALID] the regression fails on the unmutated design: {err or res}", flush=True)
                    pool.shutdown(cancel_futures=True)
                    return 2
                print("[BASELINE] the unmutated design passes", flush=True)
            elif res is None:
                broken += 1
                print(f"[ERROR] {label}: simulation did not complete\n{err}", flush=True)
            elif res[2]:
                killed.append(label)
                print(f"[KILLED]   {label}  (test {res[0]} of the run failed)", flush=True)
            else:
                survived.append(label)
                print(f"[SURVIVED] {label}", flush=True)
    real = [m for m in survived if "(equivalent)" not in m]
    equiv = [m for m in survived if "(equivalent)" in m]
    print(f"\n{broken} not run (pattern or build problem); {len(killed)} killed, {len(real)} survived, {len(equiv)} equivalent (cannot be killed), "
          f"of {len(killed) + len(survived)} mutants")
    return 1 if real or broken else 0


if __name__ == "__main__":
    sys.exit(main())

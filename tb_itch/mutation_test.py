#!/usr/bin/env python3
"""Mutation testing for the ITCH RTL: inject one bug at a time and check that the cocotb
regression notices.  A SURVIVED mutant is a testbench blind spot (or an equivalent
mutation -- inspect it).

    python3 tb_itch/mutation_test.py                  framer suite  (tb_itch/test_framer.py)
    python3 tb_itch/mutation_test.py --suite book     book suite    (tb_itch/test_book.py, then test_pipeline.py)
    python3 tb_itch/mutation_test.py --suite hazard   forwarding paths, places in the order table and cached levels of the book
    python3 tb_itch/mutation_test.py --suite halt     trading halts: what counts as one, from when on, and what it does to the trigger
    python3 tb_itch/mutation_test.py --suite ouch     OUCH transmitter and early start (whole pipeline)
    python3 tb_itch/mutation_test.py --suite size     capacity: address, tag, symbol and level-total widths
    python3 tb_itch/mutation_test.py --suite hist     latency histogram        (tb_itch/test_hist.py)
    python3 tb_itch/mutation_test.py --suite rtc      hardware clock           (tb_itch/test_rtc.py)
    python3 tb_itch/mutation_test.py --suite fifo     async FIFO / CDC         (tb_itch/test_async_fifo.py)
    python3 tb_itch/mutation_test.py --suite pfifo    hold FIFO: words hidden until their packet is good   (tb_itch/test_pkt_fifo.py)
    python3 tb_itch/mutation_test.py --suite txfifo   TX FIFO between the transmitter and the MAC, and its wiring   (tb_itch/test_tx_fifo.py, then test_pipeline.py)
    python3 tb_itch/mutation_test.py --suite hold     damaged frames in the whole pipeline, the original bug included
    python3 tb_itch/mutation_test.py --suite ts-framer  timestamp capture in the framer
    python3 tb_itch/mutation_test.py --suite ts-pipe    timestamp path + latency statistics, one clock
    python3 tb_itch/mutation_test.py --suite cdc-pipe   clock-crossing wiring of the whole pipeline (ASYNC=1)
    python3 tb_itch/mutation_test.py --suite inv-sfifo | inv-fifo | inv-pfifo | inv-txfifo | inv-book | inv-pipe | inv-cdc    the assertions in the RTL (see INV_*)
    python3 tb_itch/mutation_test.py --suite ab       two receive lines: arbiter, packets in doubt, crossing and their wiring   (tb_itch/test_arb.py, test_trust.py, test_rx_cdc.py, test_ab.py)
    python3 tb_itch/mutation_test.py --suite exec     answers of the exchange, position, exposure   (tb_itch/test_ouch_rx.py, test_order_track.py, test_exec.py); inv-exec: their assertions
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
    ("mdp_itch_frame.sv", "left_nz_n = !dead && (", "left_nz_n = (", "blocks still expected after a dead one"),
    ("mdp_itch_frame.sv", "infl_n = learn_ok || (", "infl_n = learn || (", "dead block still in flight"),
    ("mdp_itch_frame.sv", "(left_nz_n || pend_set || infl_n)", "(left_nz_n || pend_set)", "unfinished last block not counted"),
    ("mdp_itch_frame.sv", "skip_q <= !skip_any ? 17'd0", "skip_q <= 1'b1 ? 17'd0", "duplicates not skipped"),
    ("mdp_itch_frame.sv", "(gap_q ? seq_q : exp_q)", "(1'b0 ? seq_q : exp_q)", "gap does not resync"),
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
    # --- damaged frames: nothing but m_abort may tell that there was one
    ("mdp_itch_frame.sv", [("m_commit <= !s_tuser;", "m_commit <= 1'b1;"), ("m_abort  <= s_tuser;", "m_abort  <= 1'b0;")], None, "damaged frame handed on as good"),
    ("mdp_itch_frame.sv", [("m_commit <= !s_tuser;", "m_commit <= s_tuser;"), ("m_abort  <= s_tuser;", "m_abort  <= !s_tuser;")], None, "error flag active low"),
    ("mdp_itch_frame.sv", [("logic        fin_q, fin_ok_q;", "logic        fin_q, fin_ok_q, tu_q;\n    always_ff @(posedge clk) tu_q <= s_tvalid && !s_tlast && (s_tuser || tu_q);"),
                           ("m_commit <= !s_tuser;", "m_commit <= !(s_tuser || tu_q);"), ("m_abort  <= s_tuser;", "m_abort  <= s_tuser || tu_q;")], None, "error flag taken from any beat"),
    ("mdp_itch_frame.sv", [("logic        fin_q, fin_ok_q;", "logic        fin_q, fin_ok_q, mc_q;\n    always_ff @(posedge clk) mc_q <= !rst && s_tvalid && s_tlast && !s_tuser;"),
                           ("m_commit <= 1'b0;", "m_commit <= mc_q;"), ("m_commit <= !s_tuser;", "")], None, "good verdict a cycle late"),
    ("mdp_itch_frame.sv", "fin_ok_q <= ev_good;", "fin_ok_q <= ev_good || (m_abort && bidx < 4'd7);", "damaged frame moves the sequence number"),
    ("mdp_itch_frame.sv", "ev_good  <= !s_tuser && (bidx", "ev_good  <= (bidx", "damaged frame counted as good"),
    ("mdp_itch_frame.sv", "ev_bad   <= !s_tuser && !(", "ev_bad   <= !(", "damaged frame also counted as one with a bad header"),
    ("mdp_itch_frame.sv", "ev_trunc <= !s_tuser && (", "ev_trunc <= (", "cut-off damaged frame counted as truncated"),
    ("mdp_itch_frame.sv", "n_msg_q <= fin_q ? 16'd0", "n_msg_q <= fin_ok_q ? 16'd0", "messages of a damaged frame counted with the next one"),
    ("mdp_itch_frame.sv", "n_dup_q <= fin_q ? 16'd0", "n_dup_q <= fin_ok_q ? 16'd0", "duplicates of a damaged frame counted with the next one"),
    ("mdp_itch_frame.sv", "64'(far_q ? n_dup_q : n_msg_q);", "64'((far_q ? n_dup_q : n_msg_q) != 16'd0);", "sequence number advances by one per frame"),
    ("mdp_itch_frame.sv", "ev_hb     <= hb_q  && !unused;", "ev_hb     <= hb_q  && !unused && !gap_q;", "heartbeat that shows a gap not counted"),
    # --- numbers that are too high
    ("mdp_itch_frame.sv", "far_q  <= far && !fits;", "far_q  <= 1'b0;", "any number is believed: finding 8 of docs/AUDIT.md"),
    ("mdp_itch_frame.sv", "far_q  <= far && !fits;", "far_q  <= far;", "a second packet never confirms"),
    ("mdp_itch_frame.sv", "parameter int FAR_W = 7,", "parameter int FAR_W = 6,", "window half as large"),
    ("mdp_itch_frame.sv", "parameter int FAR_W = 7,", "parameter int FAR_W = 8,", "window twice as large"),
    ("mdp_itch_frame.sv", "(ahead[63:FAR_W] != '0)", "(ahead[31:FAR_W] != '0)", "distance to the expected number: 32 bits compared"),
    ("mdp_itch_frame.sv", "(ahead[63:FAR_W] != '0)", "(ahead[62:FAR_W] != '0)", "distance to the expected number: highest bit not compared"),
    ("mdp_itch_frame.sv", "(after[63:FAR_W] == '0)", "(after[31:FAR_W] == '0)", "distance to the other number: 32 bits compared"),
    ("mdp_itch_frame.sv", "(after[63:FAR_W] == '0)", "(after == 64'd0)", "second packet has to follow without a loss"),
    ("mdp_itch_frame.sv", "fits   = cand_vld_q && ", "fits   = ", "a number that has been forgotten still confirms"),
    ("mdp_itch_frame.sv", "unused = far_q || (conf_q && n_msg_q == 16'd0);", "unused = far_q;", "a heartbeat confirms"),
    ("mdp_itch_frame.sv", "unused = far_q || (conf_q && n_msg_q == 16'd0);", "unused = far_q || conf_q;", "a second packet hands its messages over and does not move the number"),
    ("mdp_itch_frame.sv", "64'(far_q ? n_dup_q : n_msg_q);", "64'(n_msg_q);", "a copy of the same packet confirms"),
    ("mdp_itch_frame.sv", "if (!old_q) cand_vld_q <= unused;", "cand_vld_q <= unused;", "an old packet in between makes the design forget"),
    ("mdp_itch_frame.sv", "if (!old_q) cand_vld_q <= unused;", "if (unused) cand_vld_q <= 1'b1;", "never forgotten"),
    ("mdp_itch_frame.sv", "if (unused) cand_q <= seq_e;", "if (unused && !cand_vld_q) cand_q <= seq_e;", "only the first of several numbers is kept"),
    ("mdp_itch_frame.sv", "skip_any = old_q || far_q;", "skip_any = old_q;", "messages of a packet far ahead handed over"),
    ("mdp_itch_frame.sv", "ev_dup    <= far_q ? 16'd0 : n_dup_q;\n            end\n", "ev_dup    <= n_dup_q;\n            end\n", "messages of a packet far ahead counted as duplicates"),
    ("mdp_itch_frame.sv", "ev_gap    <= gap_q && !unused;", "ev_gap    <= gap_q;", "a packet far ahead counted as a gap"),
    ("mdp_itch_frame.sv", "ev_hb     <= hb_q  && !unused;", "ev_hb     <= hb_q;", "a heartbeat far ahead counted"),
    ("mdp_itch_frame.sv", "ev_eos    <= eos_q && !unused;", "ev_eos    <= eos_q;", "an end of session far ahead counted"),
    ("mdp_itch_frame.sv", "ev_far    <= unused;", "ev_far    <= far_q;", "heartbeat that agrees with the number not counted as unused"),
    ("mdp_itch_frame.sv", "exp_q <= 64'd1; cand_q <= 64'd0; cand_vld_q <= 1'b0;", "exp_q <= 64'd1;", "reset: the other number kept"),
    ("mdp_itch_frame.sv", "exp_q <= 64'd1;", "exp_q <= 64'd0;", "the first message of the day has number 0"),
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
    (BOOK, "drop_valid <= a_v && !a_ph && !t_ign && (!len_ok || dec_drop);", "drop_valid <= a_v && !a_ph && !t_ign && dec_drop;", "wrong length not dropped"),
    (BOOK, "side_ok   <= (r_side == 8'h42) || (r_side == 8'h53);", "side_ok   <= (r_side == 8'h42);", "sell side rejected"),
    (BOOK, "a_side  <= (r_side == 8'h53);", "a_side  <= (r_side == 8'h42);", "side inverted"),
    (BOOK, "diff = {2'b00, in_data[95:32] ^ cfg_watch[64*i +: 64]};", "diff = {2'b00, in_data[95:40] ^ cfg_watch[64*i+8 +: 56], 8'd0};", "stock last byte not compared"),
    (BOOK, "diff = {2'b00, in_data[95:32] ^ cfg_watch[64*i +: 64]};", "diff = {10'd0, in_data[87:32] ^ cfg_watch[64*i +: 56]};", "stock first byte not compared"),
    (BOOK, "for (int i = N_SYM-1; i >= 0; i--) if (hit_c[i]) idx_c = SYM_W'(i);", "for (int i = 0; i < N_SYM; i++) if (hit_c[i]) idx_c = SYM_W'(i);", "watchlist: highest index wins"),
    (BOOK, "wire [31:0] shs_c = (is_a || is_f) ? r_shs_a : (is_u ? r_shs_u : r_shs_r);", "wire [31:0] shs_c = (is_a || is_f) ? r_shs_a : (is_u ? r_shs_r : r_shs_r);", "replace shares taken from wrong bytes"),
    (BOOK, "wire [31:0] shs_c = (is_a || is_f) ? r_shs_a : (is_u ? r_shs_u : r_shs_r);", "wire [31:0] shs_c = (is_a || is_f) ? r_shs_a : (is_u ? r_shs_u : r_shs_a);", "execute shares taken from wrong bytes"),
    (BOOK, "n_shs_z   <= (shs_c == 32'd0);", "n_shs_z   <= (shs_c[15:0] == 16'd0);", "zero-share check on low half only"),
    (BOOK, "in_px = in_data[284] ? in_data[39:8] : in_data[31:0];", "in_px = in_data[31:0];", "replace price taken from add offset"),
    (BOOK, "(px_c == base_hi1) && !base_top;", "(px_c == base_hi1);", "levels past 2^32 exist"),
    (BOOK, "px_hi0 = (px_c == base_hi);", "px_hi0 = (px_c <= base_hi);", "prices below the window alias into it"),
    # --- price window
    (BOOK, "px_ok_s[i]  = on_tick && (off[DW] ? px_hi1 : px_hi0);", "px_ok_s[i]  = on_tick;", "window upper bits ignored"),
    (BOOK, "px_ok_s[i]  = on_tick && (off[DW] ? px_hi1 : px_hi0);", "px_ok_s[i]  = on_tick && px_hi0;", "price window: borrow into the upper bits ignored"),
    (BOOK, "px_ok_s[i]  = on_tick && (off[DW] ? px_hi1 : px_hi0);", "px_ok_s[i]  = on_tick && (px_hi1 || px_hi0);", "price window: borrow not checked"),
    (BOOK, "base_q[i][DW-1:0]};", "base_q[0][DW-1:0]};", "price window: low part of the base price of stock 0 used for all"),
    (BOOK, "base_hi  <= base_q[i][31:DW];", "base_hi  <= base_q[0][31:DW];", "price window: upper part of the base price of stock 0 used for all"),
    (BOOK, "base_hi1 <= base_q[i][31:DW] + 1'b1;", "base_hi1 <= base_q[0][31:DW] + 1'b1;", "price window: upper part behind a borrow taken from stock 0"),
    (BOOK, "if (hit_c[i] && !hit_seen) begin", "if (hit_c[i]) begin", "a name that is in the list twice: the levels of both windows mixed"),
    (BOOK, "px_ok_c |= px_ok_s[i];", "px_ok_c |= |px_ok_s;", "a price that is a level of any stock accepted"),
    (BOOK, "u_ok      <= px_ok_s;", "u_ok      <= {N_SYM{|px_ok_s}};", "replace: a price that is a level of any stock accepted"),
    (BOOK, "a_lvl   <= px_lvl_s[a_sym];", "a_lvl   <= px_lvl_s[0];", "replace: level taken from the window of stock 0"),
    (BOOK, "if (!u_ok[a_sym])", "if (!u_ok[0])", "replace: price checked against the window of stock 0"),
    (BOOK, "w_base  <= base_q[a_sym];", "w_base  <= base_q[0];", "order and tap: price from the window of stock 0"),
    (BOOK, "ord_base     <= w_base;", "ord_base     <= base_q[a_sym];", "order and tap: base price of the message behind"),
    (BOOK, "if (off[DW-1:0] == DW'(k * TICK))", "if ((off[DW-1:0] & ~DW'(1)) == DW'(k * TICK))", "off-tick by one accepted"),
    (BOOK, "if (off[DW-1:0] == DW'(k * TICK))", "if (off[DW-2:0] == (DW-1)'(k * TICK))", "top bit of the price offset not compared"),
    (BOOK, "px_ok_r   <= px_ok_c;", "px_ok_r   <= 1'b1;", "price check bypassed"),
    # --- order table lookup
    (BOOK, "(ord_q.tag[KEY_W-1:0] == k_tag[KEY_W-1:0]);", "(ord_q.tag[KEY_W-1:1] == k_tag[KEY_W-1:1]);", "low bit of the key ignored"),
    (BOOK, "(ord_q.tag[TAG_W-1:KEY_W] == k_tag[TAG_W-1:KEY_W]);", "(ord_q.tag[TAG_W-1:KEY_W+1] == k_tag[TAG_W-1:KEY_W+1]);", "tag: lowest bit above the key ignored"),
    (BOOK, "(ord_q.tag[TAG_W-1:KEY_W] == k_tag[TAG_W-1:KEY_W]);", "(ord_q.tag[31:KEY_W] == k_tag[31:KEY_W]);", "tag high bits ignored"),
    (BOOK, "(ord_q.tag[TAG_W-1:KEY_W] == k_tag[TAG_W-1:KEY_W]);", "1'b1;", "another order with the same key taken for the one asked for"),
    (BOOK, "e_occ     <= a_ok ? occ_1 : occ_0;", "e_occ     <= 1'b0;", "occupancy never seen"),
    (BOOK, "dec_reason = e_hit ? R_DUP_REF : R_COLLISION; end\n            end else if (t_red)", "dec_reason = e_hit ? R_COLLISION : R_DUP_REF; end\n            end else if (t_red)", "DUP/COLLISION swapped (add)"),
    (BOOK, "k_ref <= dx_first ? r_ref2 : in_data[199:136];", "k_ref <= dx_first ? k_ref : in_data[199:136];", "replace: old reference looked up twice"),
    (BOOK, "(k_a ? a_ent.vld : o_old.vld) || (&u1);", "o_old.vld || (&u1);", "replace by a reference with the same key: its own order in the way"),
    (BOOK, "s_a = (a_idx == k_idx);", "s_a = (a_idx[ORD_AW-1:1] == k_idx[ORD_AW-1:1]);", "same-set compare ignores low bit"),
    (BOOK, "ord_raddr   = dx_first ? r_ref2[ORD_AW-1:0] : in_idx;", "ord_raddr   = dx_first ? k_idx : in_idx;", "replace never reads the set of its new reference"),
    (BOOK, "occ_0 = o_old.vld || (&u0);", "occ_0 = o_old.vld;", "fifth order of a set stored over the first"),
    (BOOK, [("occ_0 = o_old.vld || (&u0);", "occ_0 = o_old.vld || (|u0);"), ("(k_a ? a_ent.vld : o_old.vld) || (&u1);", "(k_a ? a_ent.vld : o_old.vld) || (|u1);")], None,
     "one order per set, finding 7 of docs/AUDIT.md"),
    # --- drop precedence
    (BOOK, "else if (!w_hit)    begin", "else if (!w_hit && px_ok_r) begin", "NOT_WATCHED loses to BAD_PRICE"),
    (BOOK, "else if (n_shs_z)   begin dec_drop = 1'b1; dec_reason = R_BAD_QTY;     end\n                else if (e_occ)", "else if (n_shs_z && !e_occ) begin dec_drop = 1'b1; dec_reason = R_BAD_QTY;     end\n                else if (e_occ)", "DUP_REF beats BAD_QTY"),
    (BOOK, "if (!e_hit)         begin dec_drop = 1'b1; dec_reason = R_UNK_REF;     end\n            end else begin", "if (1'b0)         begin dec_drop = 1'b1; dec_reason = R_UNK_REF;     end\n            end else begin", "delete of unknown ref accepted"),
    # --- reduce / delete arithmetic
    (BOOK, "wire               part   = t_red && !x_borrow;", "wire               part   = t_red;", "over-execution not clamped"),
    (BOOK, "wire               part   = t_red && !x_borrow;", "wire               part   = !x_borrow;", "delete / replace treated as a partial reduce"),
    (BOOK, "wire               part   = t_red && !x_borrow;", "wire               part   = 1'b0;", "partial execute removes the whole order"),
    (BOOK, "a_ent.rem  = part ? x_diff :", "a_ent.rem  = part ? 32'd0 :", "partial execute stores zero remaining"),
    (BOOK, "a_ent.vld  = part ? x_ne : !a_sub;", "a_ent.vld  = part ? 1'b1 : !a_sub;", "fully executed order stays valid"),
    (BOOK, "(a_sub ? 32'd0 : a_delta);", "32'd0;", "added order stores zero remaining"),
    # --- level RAM / occupancy
    (BOOK, "w_sub ? (lvl_rd - delta_x) : (lvl_rd + delta_x);", "w_sub ? (lvl_rd + delta_x) : (lvl_rd - delta_x);", "add/subtract swapped"),
    (BOOK, "localparam int LQ_W   = 32 + OC_W;", "localparam int LQ_W   = 32;", "level total can wrap"),
    # (Used to be equivalent: negated quantities keep zero / non-zero.  Since the empty test compares lvl_rd with
    # +/-delta directly, stored values must be the true ones, so this is now caught.)
    (BOOK, "lvl_nz  = !(w_sub && w_ord && lvl_ct.one);", "lvl_nz  = !(w_sub && lvl_ct.one);", "a partial execute of the only order empties the level"),
    (BOOK, "lvl_nz  = !(w_sub && w_ord && lvl_ct.one);", "lvl_nz  = !(w_ord && lvl_ct.one);", "empty test also applied to adds"),
    (BOOK, "lvl_nz  = !(w_sub && w_ord && lvl_ct.one);", "lvl_nz  = 1'b1;", "level never becomes empty"),
    (BOOK, "we = init_busy | (w_v &&", "we = (w_v &&", "level RAM not cleared after reset"),
    (BOOK, "ord_wr_en = init_busy | (w_v && w_way == WAY_W'(w));", "ord_wr_en = (w_v && w_way == WAY_W'(w));", "order table not cleared after reset"),
    # --- replace sequencing
    (BOOK, "a_lvl   <= px_lvl_s[a_sym];", "a_lvl   <= a_lvl;", "replacement added at the old level"),
    (BOOK, "a_delta <= r_shs_u;", "a_delta <= a_delta;", "replacement uses wrong share count"),
    (BOOK, "a_delta <= o_ent.rem;", "a_delta <= is_u ? r_shs_u : o_ent.rem;", "replace removes new shares from old level"),
    (BOOK, "a_ent.vld  = part ? x_ne : !a_sub;", "a_ent.vld  = part ? x_ne : (!a_sub || t_rep);", "replaced order stays valid"),
    (BOOK, "!a_ph && !t_ign && (!len_ok || dec_drop);", "!a_ph && (!len_ok || dec_drop);", "ignored type reported as a drop"),
    # --- cached top of book, second best, microprice, risk gate
    (BOOK, "return side ? (l < o) : (l > o);", "return side ? (l > o) : (l < o);", "better / worse level swapped"),
    (BOOK, "!s_vld[g] || hi_a || (hi_e && lo_a);", "(!s_vld[g] && g > 1) || hi_a || (hi_e && lo_a);", "first order of a side not taken as best"),
    (BOOK, "s_chg[g]    = !s_vld[g] || hi_a", "s_chg[g]    = hi_a", "first order of a side: its size not taken"),
    (BOOK, "!s_vld[g] || hi_a || (hi_e && lo_a);", "(!s_vld[g] && g < 2) || hi_a || (hi_e && lo_a);", "first order of a side not taken as best (d=1)"),
    (BOOK, "!s_vld[g] || hi_a || (hi_e && lo_a);", "!s_vld[g] || hi_a || lo_a;", "level compare: lower half without the upper"),
    (BOOK, "!s_vld[g] || hi_a || (hi_e && lo_a);", "!s_vld[g] || hi_a;", "level compare: lower half ignored"),
    (BOOK, "s_same[g]   = hi_e && lo_e;", "s_same[g]   = lo_e;", "level equality: upper half ignored"),
    (BOOK, "whole  = a_sub && !(part && x_ne);", "whole  = a_sub;", "partial execute can empty the level"),
    (BOOK, "whole  = a_sub && !(part && x_ne);", "whole  = a_sub && !t_red;", "full execute does not empty the best level"),
    (BOOK, "b_2nd = !a_side && (f_sym ? s_gone[2] : s_gone[0]);", "b_2nd = !a_side && s_gone[0];", "best bid gone: d=1 not forwarded"),
    (BOOK, "a_2nd =  a_side && (f_sym ? s_gone[3] : s_gone[1]);", "a_2nd =  a_side && s_gone[1];", "best ask gone: d=1 not forwarded"),
    (BOOK, "gone     = f_sym ? gone_f : gone_c;", "gone     = gone_c;", "best level gone: d=1 not handed to WR"),
    (BOOK, "hit      = f_sym ? (a_side ? s_same[3] : s_same[2]) :", "hit      = 1'b0 ? (a_side ? s_same[3] : s_same[2]) :", "best level hit: d=1 not forwarded"),
    (BOOK, "better   = f_sym ? better_f : better_c;", "better   = better_c;", "better level: d=1 not handed to WR"),
    (BOOK, "b_new = !a_side && (f_sym ? s_better[2] : s_better[0]);", "b_new = !a_side && s_better[0];", "better bid: d=1 not forwarded"),
    (BOOK, "a_new =  a_side && (f_sym ? s_better[3] : s_better[1]);", "a_new =  a_side && s_better[1];", "better ask: d=1 not forwarded"),
    (BOOK, "whole && s_one[g];", "whole && (s_one[g] || g < 2);", "best level gone although other orders remain"),
    (BOOK, "whole && s_one[g];", "whole && (s_one[g] || g > 1);", "best level gone although other orders remain (d=1)"),
    (BOOK, "whole && s_one[g];", "s_one[g];", "best level gone although part of the order remains"),
    (BOOK, "whole && s_one[g];", "whole && s_one[g ^ 1];", "best level gone: order count of the other side"),
    (BOOK, "moved(a_sub, rb1_sz,   d_c);", "moved(a_sub, rb1_sz,   a_delta);", "best size: partial execute removes the whole order (bid)"),
    (BOOK, "moved(a_sub, ra1_sz,   d_c);", "moved(a_sub, ra1_sz,   a_delta);", "best size: partial execute removes the whole order (ask)"),
    (BOOK, "moved(a_sub, n_bid_sz, d_c);", "moved(a_sub, n_bid_sz, a_delta);", "best size: partial execute removes the whole order (bid, d=1)"),
    (BOOK, "moved(a_sub, n_ask_sz, d_c);", "moved(a_sub, n_ask_sz, a_delta);", "best size: partial execute removes the whole order (ask, d=1)"),
    (BOOK, "return sub ? (q - LQ_W'(d)) : (q + LQ_W'(d));", "return q + LQ_W'(d);", "best size grows on a removal"),
    (BOOK, "moved_t(a_sub, c_tot[a_sym], TQ_W'(d_c));", "c_tot[a_sym];", "size total not updated"),
    (BOOK, "moved_t(a_sub, n_tot, TQ_W'(d_c));", "n_tot;", "size total not updated (d=1)"),
    (BOOK, "return sub ? (q - d) : (q + d);", "return q + d;", "size total grows on a removal"),
    (BOOK, "(a_sub ? TQ_W'(q2_sz) : TQ_W'(a_delta));", "TQ_W'(a_delta);", "size total wrong when the best level empties"),
    (BOOK, "tt_g   = f_sym && gone_f;", "tt_g   = 1'b0;", "size total wrong when the best level empties (d=1)"),
    (BOOK, "tt_c   = !f_sym && (better_c || gone_c);", "tt_c   = better_c || gone_c;", "size total: new sum d=1 not forwarded"),
    (BOOK, "b_new || (b_2nd ? t2_vld : old_bv);", "b_new || old_bv;", "bid still valid after its last level emptied"),
    (BOOK, "a_new || (a_2nd ? t2_vld : old_av);", "a_new || old_av;", "ask still valid after its last level emptied"),
    (BOOK, "(b_2nd ? t2_lvl : old_bl);", "old_bl;", "best bid stays on an emptied level"),
    (BOOK, "(a_2nd ? t2_lvl : old_al);", "old_al;", "best ask stays on an emptied level"),
    (BOOK, "(gone_c ? spr_c2 :", "(1'b0 ? spr_c2 :", "spread wrong when the best level empties"),
    (BOOK, "(gone_f ? spr_2 : n_spr);", "n_spr;", "spread wrong when the best level empties (d=1)"),
    (BOOK, "spr_c  = better_c ?", "spr_c  = 1'b0 ?", "spread wrong when the best improves"),
    (BOOK, "spr_f  = better_f ?", "spr_f  = 1'b0 ?", "spread wrong when the best improves (d=1)"),
    (BOOK, "n_spr     <= f_sym ? spr_f : spr_c;", "n_spr     <= spr_c;", "spread: d=1 not forwarded"),
    (BOOK, "a_new =  a_side && (", "a_new =  (", "bid size taken as ask size"),
    (BOOK, "a_sec =  a_side && (", "a_sec =  (", "second best bid size taken as ask size"),
    (BOOK, "b_new = !a_side && (", "b_new = (", "ask size taken as bid size"),
    (BOOK, "b_sec = !a_side && (", "b_sec = (", "second best ask size taken as bid size"),
    (BOOK, "a_old = !a_side || !(", "a_old = !(", "ask size lost when the bid changes"),
    (BOOK, "b_old = a_side  || !(", "b_old = !(", "bid size lost when the ask changes"),
    (BOOK, "a_uc   =  a_side && !f_sym", "a_uc   = !f_sym", "bid change also added to the ask size"),
    (BOOK, "a_uf   =  a_side &&  f_sym", "a_uf   = f_sym", "bid change also added to the ask size (d=1)"),
    (BOOK, "b_uc   = !a_side && !f_sym", "b_uc   = !f_sym", "ask change also added to the bid size"),
    (BOOK, "b_uf   = !a_side &&  f_sym", "b_uf   = f_sym", "ask change also added to the bid size (d=1)"),
    (BOOK, "b_2nd = !a_side && (", "b_2nd = (", "emptied ask also removes the best bid"),
    (BOOK, "a_2nd =  a_side && (", "a_2nd = (", "emptied bid also removes the best ask"),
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
    (BOOK, "(n_bid_sz[LQ_W-1:SIG_QW] == '0) && ", "", "microprice: size limit of the bid not checked"),
    (BOOK, " && (n_ask_sz[LQ_W-1:SIG_QW] == '0);", ";", "microprice: size limit of the ask not checked"),
    (BOOK, "sig_usable = n_bid_vld &&", "sig_usable =", "microprice: missing bid accepted"),
    (BOOK, "c_px       = px_ok && !sig_en_q;", "c_px       = px_ok;", "microprice ignored"),
    (BOOK, "c_px       = px_ok && !sig_en_q;", "c_px       = 1'b0;", "microprice cannot be switched off"),
    (BOOK, "px_ok      = w_on && n_ask_vld &&", "px_ok      = w_on &&", "trigger without an ask"),
    (BOOK, "w_on      <= en_q && trading[a_sym];", "w_on      <= trading[a_sym];", "trigger enable ignored"),
    (BOOK, "go_sig  = armed &&  pass && c_sig;", "go_sig  = armed &&  pass && px_ok && sig_en_q;", "microprice: order sent without a usable signal"),
    (BOOK, "rej_sig = armed && !pass && c_sig;", "rej_sig = 1'b0;", "risk: microprice order refused silently"),
    (BOOK, "fin   = w_v && !w_half;", "fin   = w_v;", "replace triggers on its removal half"),
    (BOOK, "(cfg_qty == 32'd0) || (cfg_qty > cfg_max_qty);", "(cfg_qty > cfg_max_qty);", "risk: order of 0 shares sent"),
    (BOOK, "(cfg_qty > cfg_max_qty);", "(cfg_qty >= cfg_max_qty);", "risk: size limit off by one"),
    (BOOK, "<= exp_room);", "< exp_room);", "risk: exposure limit off by one"),
    (BOOK, "exp_ok[i] <= ($signed({2'b00, base}) + $signed({2'b00, inc}) <= exp_room);", "exp_ok[i] <= (base + inc + cfg_qty <= cfg_max_exp);", "risk: exposure sum wraps"),
    (BOOK, "sent = ord_valid && ord_sym == 16'(i);", "sent = ord_valid;", "risk: exposure not per symbol"),
    (BOOK, "clr  = exp_clr[i] && !exp_clr_q[i];", "clr  = 1'b0;", "risk: exposure never cleared"),
    (BOOK, "clr  = exp_clr[i] && !exp_clr_q[i];", "clr  = |exp_clr && !(|exp_clr_q);", "risk: clearing one symbol clears all"),
    (BOOK, "<= wk_ge && wk_le;", "<= wk_ge;", "risk: upper collar ignored"),
    (BOOK, "<= wk_ge && wk_le;", "<= wk_le;", "risk: lower collar ignored"),
    (BOOK, "(wk_px1 >= {1'b0, wk_lo});", "(wk_px1 > {1'b0, wk_lo});", "risk: lower collar off by one"),
    (BOOK, "(wk_px1 <= {1'b0, wk_hi});", "(wk_px1 < {1'b0, wk_hi});", "risk: upper collar off by one"),
    (BOOK, "row_col[wk2[LVL_W-1:0]] <=", "row_col[wk1[LVL_W-1:0]] <=", "risk: collar table shifted by a level"),
    (BOOK, "wk_lo  <= cfg_col_lo[32*wk_s +: 32];", "wk_lo  <= cfg_col_lo[31:0];", "risk: lower collar of stock 0 used for all"),
    (BOOK, "wk_hi  <= cfg_col_hi[32*wk_s +: 32];", "wk_hi  <= cfg_col_hi[31:0];", "risk: upper collar of stock 0 used for all"),
    (BOOK, "{w_col, w_thr} <= lim_mem[a_sym];", "{w_col, w_thr} <= {lim_mem[0][2*N_LVL-1:N_LVL], lim_mem[a_sym][N_LVL-1:0]};", "risk: collar row of stock 0 read for all"),
    (BOOK, "rj_c = {kill, ", "rj_c = {1'b0, ", "risk: kill switch ignored by the book"),
    (BOOK, "wire pass  = (rj_c == 4'd0);", "wire pass  = 1'b1;", "risk: refused order sent anyway"),
    (BOOK, "if (fin_sym[i]) fired[i]", "if (fin_sym[i] && pass) fired[i]", "risk: refused trigger fires later"),
    (TOP, "wire            oq_take = tx_take || tx_drop;", "wire            oq_take = tx_take;", "kill: queued orders wait instead of being discarded"),
    (TOP, ".start(tx_req_valid && !kill_n && tx_room)", ".start(tx_req_valid && tx_room)", "kill: transmitter still starts queued orders"),
    (TOP, "32'(tx_req_valid && tx_drop)", "32'(tx_drop)", "kill: discard counter runs freely"),
    (BOOK, "(wk_px1 <= {1'b0, wk_buy});", "(wk_px1 < {1'b0, wk_buy});", "trigger: < instead of <="),
    (BOOK, "row_thr[wk2[LVL_W-1:0]] <=", "row_thr[wk1[LVL_W-1:0]] <=", "threshold table shifted by a level"),
    (BOOK, "wk_buy <= cfg_buy_px[32*wk_s +: 32];", "wk_buy <= cfg_buy_px[31:0];", "threshold of stock 0 used for all"),
    (BOOK, "{w_col, w_thr} <= lim_mem[a_sym];", "{w_col, w_thr} <= {lim_mem[a_sym][2*N_LVL-1:N_LVL], lim_mem[0][N_LVL-1:0]};", "threshold row of stock 0 read for all"),
    (BOOK, "cfg_base_px[32*(SYM_W'(wk_s + 1'b1)) +: 32]}", "cfg_base_px[31:0]}", "threshold and collar table: every row starts at the base price of stock 0"),
    (BOOK, "lim_mem[row_s] <=", "lim_mem[wk2[LVL_W +: SYM_W]] <=", "threshold and collar table: row written to the next stock"),
    (BOOK, "row_done <= &wk2[LVL_W-1:0];", "row_done <= &wk1[LVL_W-1:0];", "threshold and collar table: row written before its last level"),
    (BOOK, "wk       <= wk + 1'b1;", "wk       <= (&wk) ? wk : wk + 1'b1;", "threshold and collar table: walked only once"),
    (BOOK, "(wk_px1 <= {1'b0, wk_buy});", "(wk_px1 <= {1'b0, wk_buy}) || (wk1[LVL_W-1:0] == '0);", "threshold below window not handled"),
    # --- guard against a locked or crossed book
    (BOOK, "&& !(x_guard_q && crossed);", ";", "guard: never holds an order back"),
    (BOOK, "&& !(x_guard_q && crossed);", "&& !crossed;", "guard: cannot be switched off"),
    (BOOK, "crossed    = n_bid_vld && n_ask_vld && (n_spr[LVL_W] || n_spr == '0);", "crossed    = n_bid_vld && n_ask_vld && n_spr[LVL_W];", "guard: a locked book does not count"),
    (BOOK, "crossed    = n_bid_vld && n_ask_vld && (n_spr[LVL_W] || n_spr == '0);", "crossed    = n_bid_vld && n_ask_vld && (n_spr == '0);", "guard: only a locked book counts"),
    (BOOK, "crossed    = n_bid_vld && n_ask_vld && (n_spr[LVL_W] || n_spr == '0);", "crossed    = n_ask_vld && (n_spr[LVL_W] || n_spr == '0);", "guard: a stock without a bid held back"),
    (BOOK, "wire c_px       = px_ok && !sig_en_q;", "wire c_px       = w_on && n_ask_vld && w_thr[n_ask_lvl] && !sig_en_q && (!(x_guard_q && crossed) || fired[w_sym]);", "guard: a trigger that has fired is not ready again after a crossed book"),
    (BOOK, "armed = fin && !fired[w_sym];", "armed = fin;", "fire on every update (no edge arming)"),
    (BOOK, "ord_lvl      <= n_ask_lvl;", "ord_lvl      <= n_bid_lvl;", "order priced at best bid"),
]


# Trading halts (docs/AUDIT.md, finding 9).
TA = "ta_v <= !rst && dx_v && r_type == 8'h48 && raw_len == 16'd25;"
TA_SET = "else if (ta_v && (&eq)) trading[i] <= ta_t;"
HALT_MUTANTS = [
    (BOOK, "w_on      <= en_q && trading[a_sym];", "w_on      <= en_q;", "halt: the original bug, orders in spite of it"),
    (BOOK, "w_on      <= en_q && trading[a_sym];", "w_on      <= en_q && trading[w_sym];", "halt: state of the stock of the message in front"),
    (BOOK, "w_on      <= en_q && trading[a_sym];", "w_on      <= en_q && (&trading);", "halt: one halted stock stops all"),
    # (Reading the state in WR instead of RD would be right as well: it is written between the RD and the WR of the message in front.)
    (BOOK, "px_ok      = w_on &&", "px_ok      = w_on && !(ta_v && !ta_t) &&", "halt: it already stops the message in front of it"),
    (BOOK, [("    logic       w_on;", "    logic [N_SYM-1:0] tr_q;\n    logic       w_on;"), ("w_on      <= en_q && trading[a_sym];", "tr_q <= trading;\n        w_on      <= en_q && tr_q[a_sym];")],
     None, "halt: the message right behind it still orders"),
    (BOOK, [("k_ref ^ cfg_watch[64*i +: 64]};\n        logic [21:0] eq;", "k_ref ^ cfg_watch[64*i +: 64]};\n        logic [21:0] eq;\n        logic tv, tq;"),
            ("if (rst)                trading[i] <= cfg_trading[i];\n            " + TA_SET,
             "begin\n                tv <= ta_v && (&eq);\n                tq <= ta_t;\n                if (rst) trading[i] <= cfg_trading[i];\n                else if (tv) trading[i] <= tq;\n            end")],
     None, "halt: state written one cycle late"),
    (BOOK, TA_SET, "else if (dx_v && r_type == 8'h48 && raw_len == 16'd25 && diff == '0) trading[i] <= (r_side == 8'h54);", "halt: state written one cycle early"),
    (BOOK, [("armed = fin && !fired[w_sym];", "armed = fin && !fired[w_sym] && w_on;"), ("px_ok      = w_on &&", "px_ok      = en_q &&")], None, "halt: an order that is held back uses up the trigger"),
    (BOOK, "if (fin_sym[i]) fired[i] <=", "if (fin_sym[i] && w_on) fired[i] <=", "halt: an update in a halt does not arm the trigger again"),
    (BOOK, TA, "ta_v <= !rst && dx_v && r_type == 8'h48;", "halt: length not checked"),
    (BOOK, TA, "ta_v <= !rst && dx_v && raw_len == 16'd25;", "halt: type not checked"),
    (BOOK, TA, "ta_v <= !rst && dx_v && (r_type & 8'hDF) == 8'h48 && raw_len == 16'd25;", "halt: type h taken for H"),
    (BOOK, TA, "ta_v <= !rst && r_type == 8'h48 && raw_len == 16'd25;", "halt: the last message counts again after a reset"),
    (BOOK, TA, "ta_v <= dx_v && r_type == 8'h48 && raw_len == 16'd25;", "halt: a message outlives a reset of one cycle"),
    (BOOK, "ta_t <= r_side == 8'h54;", "ta_t <= r_side != 8'h48;", "halt: only state H stops orders"),
    (BOOK, "ta_t <= r_side == 8'h54;", "ta_t <= r_side == 8'h54 || r_side == 8'h51;", "halt: quotation only taken for trading"),
    (BOOK, "ta_t <= r_side == 8'h54;", "ta_t <= r_side[6:0] == 7'h54;", "halt: top bit of the state not compared"),
    (BOOK, "ta_t <= r_side == 8'h54;", "ta_t <= 1'b0;", "halt: never ends"),
    (BOOK, "always_ff @(posedge clk) eq[k] <= (diff[3*k +: 3] == 3'd0);\n        end\n        always_ff", "always_ff @(posedge clk) eq[k] <= (diff[3*k +: 3] == 3'd0) || k == 21;\n        end\n        always_ff", "halt: first bit of the name not compared"),
    (BOOK, "always_ff @(posedge clk) eq[k] <= (diff[3*k +: 3] == 3'd0);\n        end\n        always_ff", "always_ff @(posedge clk) eq[k] <= (diff[3*k +: 3] == 3'd0) || k == 0;\n        end\n        always_ff", "halt: last three bits of the name not compared"),
    (BOOK, TA_SET, "else if (ta_v) trading[i] <= ta_t;", "halt: one message stops every stock"),
    (BOOK, TA_SET, "else if (ta_v && (&eq) && (i == 0 || !(&g_ta[0].eq))) trading[i] <= ta_t;", "halt: only the first of two places with the same name"),
    (BOOK, "if (rst)                trading[i] <= cfg_trading[i];", "if (rst)                trading[i] <= 1'b1;", "halt: every stock trades after a reset"),
    (BOOK, "if (rst)                trading[i] <= cfg_trading[i];", "if (rst)                trading[i] <= 1'b0;", "halt: no stock trades after a reset"),
    (BOOK, "if (rst)                trading[i] <= cfg_trading[i];", "if (rst)                trading[i] <= cfg_trading[N_SYM-1-i];", "halt: start state of another stock"),
    (BOOK, "if (rst)                trading[i] <= cfg_trading[i];", "if (rst && trading[i] === 1'bx) trading[i] <= cfg_trading[i];", "halt: state survives a reset"),
    (TOP, ".cfg_trading(cfg_trading),", ".cfg_trading('1),", "halt: start state not connected"),
    (TOP, ".trading(tap_trading),", ".trading(),", "halt: state not reported"),
]


# Pipeline hazards of the book: every forwarding path removed, given the wrong priority or taken from the wrong place.
HAZARD_MUTANTS = [
    # --- order table, distance 1 / 2 / 3
    (BOOK, "f_a = a_ok && k_a;", "f_a = 1'b0;", "order d=1 not forwarded"),
    (BOOK, "f_a = a_ok && k_a;", "f_a = a_v && k_a;", "order d=1 forwarded from a dropped message"),
    (BOOK, "side_ok && w_hit && px_ok_r && !n_shs_z && !e_occ;", "side_ok && w_hit && px_ok_r && !n_shs_z;", "refused duplicate applied"),
    (BOOK, "w_hit && px_ok_r && !n_shs_z && !e_occ;", "w_hit && !n_shs_z && !e_occ;", "add with a bad price applied"),
    (BOOK, "ok_rem = e_hit && !(t_red && n_shs_z);", "ok_rem = e_hit;", "execute of 0 shares applied"),
    (BOOK, "ok_rem = e_hit && !(t_red && n_shs_z);", "ok_rem = 1'b1;", "message about an unknown reference applied"),
    (BOOK, "(a_ph ? w_half : (len_ok && (", "(a_ph ? w_half : ((", "message with a wrong length applied"),
    (BOOK, "k_a = s_a && (a_tag[KEY_W-1:0] == k_tag[KEY_W-1:0]);", "k_a = s_a;", "order d=1: another order of the set forwarded"),
    (BOOK, "f_w = s_w  && (w_ent.tag[KEY_W-1:0] == k_tag[KEY_W-1:0]);", "f_w = 1'b0;", "order d=2 not forwarded"),
    (BOOK, "f_w = s_w  && (w_ent.tag[KEY_W-1:0] == k_tag[KEY_W-1:0]);", "f_w = s_w;", "order d=2: another order of the set forwarded"),
    (BOOK, "s_w = w_v && (w_idx == k_idx);", "s_w = (w_idx == k_idx);", "order d=2 forwarded from a dropped message"),
    (BOOK, "f_l = s_l  && (l_ent.tag[KEY_W-1:0] == k_tag[KEY_W-1:0]);", "f_l = 1'b0;", "order d=3 not forwarded (RAM returns old data)"),
    (BOOK, "f_l = s_l  && (l_ent.tag[KEY_W-1:0] == k_tag[KEY_W-1:0]);", "f_l = s_l;", "order d=3: another order of the set forwarded"),
    (BOOK, "s_l = l_v && (l_idx == k_idx);", "s_l = (l_idx == k_idx);", "order d=3: valid bit ignored"),
    (BOOK, "o_old = f_w ? w_ent : (f_l ? l_ent : m_ent);", "o_old = f_l ? l_ent : (f_w ? w_ent : m_ent);", "order: older write wins over newer"),
    (BOOK, "o_ent = f_a ? a_ent : o_old;", "o_ent = f_w ? w_ent : (f_a ? a_ent : o_old);", "order: d=2 wins over d=1"),
    (BOOK, "({33{f_a}} & diff_a) | ({33{!f_a && !f_q}} & diff_w);", "({33{!f_q}} & diff_w);", "remaining shares: d=1 not used"),
    (BOOK, "{1'b0, f_w ? w_ent.rem : l_ent.rem}", "{1'b0, l_ent.rem}", "remaining shares: d=2 not used"),
    (BOOK, "{1'b0, f_w ? w_ent.rem : l_ent.rem}", "{1'b0, w_ent.rem}", "remaining shares: d=3 not used"),
    (BOOK, "f_q  = !f_a && !f_w && !f_l;", "f_q  = !f_w && !f_l;", "remaining shares: RAM and d=1 mixed"),
    (BOOK, "f_q  = !f_a && !f_w && !f_l;", "f_q  = 1'b1;", "remaining shares: RAM and forwarded value mixed"),
    (BOOK, "tt_c   = !f_sym && (better_c || gone_c);", "tt_c   = !f_sym && better_c;", "size total: second best not added (cached)"),
    (BOOK, "tt_o   = f_sym ? !chg_f : !chg_c;", "tt_o   = f_sym || !chg_c;", "size total: old and new total mixed"),
    (BOOK, "tt_a   = f_sym && better_f;", "tt_a   = 1'b0;", "size total: new order not added (d=1)"),
    (BOOK, "!(f_sym ? s_chg[2] : s_chg[0]);", "!s_chg[0];", "bid size unchanged: d=1 not forwarded"),
    (BOOK, "!(f_sym ? s_chg[3] : s_chg[1]);", "!s_chg[1];", "ask size unchanged: d=1 not forwarded"),
    (BOOK, "&& s_vld[2] && !s_gone[2];", "&& !s_gone[2];", "size change taken on an empty bid side (d=1)"),
    (BOOK, "&& s_vld[3] && !s_gone[3];", "&& !s_gone[3];", "size change taken on an empty ask side (d=1)"),
    (BOOK, "&& s_vld[0] && !s_gone[0];", "&& !s_gone[0];", "size change taken on an empty bid side"),
    (BOOK, "&& s_vld[1] && !s_gone[1];", "&& !s_gone[1];", "size change taken on an empty ask side"),
    (BOOK, "x_ne      <= f_a ? (a_ent.rem != r_shs_r) : ne_o;", "x_ne      <= ne_o;", "full-execution test: d=1 not used"),
    (BOOK, "ne_o  = f_w ? (w_ent.rem != r_shs_r) : (f_l", "ne_o  = 1'b0 ? (w_ent.rem != r_shs_r) : (f_l", "full-execution test: d=2 not used"),
    (BOOK, "(f_l ? (l_ent.rem != r_shs_r) : |(q_key & q_ne));", "(1'b0 ? (l_ent.rem != r_shs_r) : |(q_key & q_ne));", "full-execution test: d=3 not used"),
    (BOOK, "|(q_key & q_ne));", "|q_ne);", "full-execution test: another order of the set compared"),
    (BOOK, "e_hit     <= f_a ? hit_a : hit_o;", "e_hit     <= hit_o;", "reference: d=1 not used"),
    (BOOK, "hit_o = f_w ? (w_ent.vld && w_ent.tag == k_tag) : (f_l", "hit_o = 1'b0 ? (w_ent.vld && w_ent.tag == k_tag) : (f_l", "reference: d=2 not used"),
    (BOOK, "(f_l ? (l_ent.vld && l_ent.tag == k_tag) : |(q_key & q_tag));", "(1'b0 ? (l_ent.vld && l_ent.tag == k_tag) : |(q_key & q_tag));", "reference: d=3 not used"),
    (BOOK, "hit_a = a_ent.vld && (a_tag == k_tag);", "hit_a = (a_tag == k_tag);", "reference: an order that has just gone is found again (d=1)"),
    (BOOK, "(w_ent.vld && w_ent.tag == k_tag) : (f_l", "(w_ent.tag == k_tag) : (f_l", "reference: an order that has just gone is found again (d=2)"),
    (BOOK, "(l_ent.vld && l_ent.tag == k_tag) : |(q", "(l_ent.tag == k_tag) : |(q", "reference: an order that has just gone is found again (d=3)"),
    (BOOK, "hit_a = a_ent.vld && (a_tag == k_tag);", "hit_a = a_ent.vld;", "reference: another order with the same key taken for the one asked for (d=1)"),
    # --- the place of an order in its set
    (BOOK, "a_way <= f_a ? a_way : (f_w ? w_way : (f_l ? l_way : m_way));", "a_way <= (f_w ? w_way : (f_l ? l_way : m_way));", "place of a stored order: d=1 not used"),
    (BOOK, "(f_w ? w_way : (f_l ? l_way : m_way));", "(f_l ? l_way : m_way);", "place of a stored order: d=2 not used"),
    (BOOK, "(f_l ? l_way : m_way)", "m_way", "place of a stored order: d=3 not used"),
    (BOOK, "m_way  |= {WAY_W{q_key[i]}} & WAY_W'(i);", "m_way  |= {WAY_W{q_key[i] && i != 3}} & WAY_W'(i);", "place of a stored order: the fourth taken for the first"),
    (BOOK, "l_way <= w_way;", "l_way <= '0;", "place of the last write lost"),
    (BOOK, "a_way <= a_ok ? free_way(u1) : free_way(u0);", "a_way <= free_way(u0);", "place for a new order: the step in front has just taken it"),
    (BOOK, "a_way <= a_ok ? free_way(u1) : free_way(u0);", "a_way <= free_way(u1);", "place for a new order: freed by a message that was refused"),
    (BOOK, "u1[i] = (s_a && a_way == WAY_W'(i)) ? a_ent.vld : u0[i];", "u1[i] = u0[i];", "places in use: d=1 not seen"),
    (BOOK, "u1[i] = (s_a && a_way == WAY_W'(i)) ?", "u1[i] = (a_way == WAY_W'(i)) ?", "places in use: d=1 of another set counted"),
    (BOOK, "u0[i] = (s_w && w_way == WAY_W'(i)) ?", "u0[i] = (1'b0 && w_way == WAY_W'(i)) ?", "places in use: d=2 not seen"),
    (BOOK, "u0[i] = (s_w && w_way == WAY_W'(i)) ?", "u0[i] = (w_v && w_way == WAY_W'(i)) ?", "places in use: d=2 of another set counted"),
    (BOOK, "((s_l && l_way == WAY_W'(i)) ? l_ent.vld : q_vld[i]);", "q_vld[i];", "places in use: d=3 not seen"),
    (BOOK, "((s_l && l_way == WAY_W'(i)) ? l_ent.vld : q_vld[i]);", "((l_v && l_way == WAY_W'(i)) ? l_ent.vld : q_vld[i]);", "places in use: d=3 of another set counted"),
    (BOOK, "u0[i] = (s_w && w_way == WAY_W'(i)) ? w_ent.vld : ((s_l && l_way == WAY_W'(i)) ? l_ent.vld : q_vld[i]);",
     "u0[i] = (s_l && l_way == WAY_W'(i)) ? l_ent.vld : ((s_w && w_way == WAY_W'(i)) ? w_ent.vld : q_vld[i]);", "places in use: older write wins over newer"),
    (BOOK, "e_occ     <= a_ok ? occ_1 : occ_0;", "e_occ     <= occ_0;", "room for a new order: d=1 not seen"),
    (BOOK, "e_occ     <= a_ok ? occ_1 : occ_0;", "e_occ     <= occ_1;", "room for a new order: a refused message in front counted"),
    (BOOK, "(k_a ? a_ent.vld : o_old.vld) || (&u1);", "(k_a ? a_ent.vld : o_old.vld) || (&u0);", "room for a new order: a full set, d=1 not seen"),
    (BOOK, "occ_0 = o_old.vld || (&u0);", "occ_0 = (&u0);", "room for a new order: key in use not seen"),
    (BOOK, "occ_new  = occ_1;", "occ_new  = occ_0;", "replace: the place of its old order not counted as free"),
    # --- level RAM and cached best levels
    (BOOK, "lvl_rd <= f_lvl ? new_q : bk_rd[t_ix];", "lvl_rd <= bk_rd[t_ix];", "level total d=1 not forwarded"),
    (BOOK, "f_lvl  = f_side && (w_lvl == a_lvl);", "f_lvl  = f_side;", "level total forwarded from another level"),
    (BOOK, "f_side = f_sym && (w_side == a_side);", "f_side = f_sym;", "forwarded from the other side"),
    (BOOK, "f_sym  = w_v && (w_sym == a_sym);", "f_sym  = w_v;", "best levels forwarded from another symbol"),
    (BOOK, "f_sym  = w_v && (w_sym == a_sym);", "f_sym  = 1'b0;", "best levels d=1 not forwarded"),
    (BOOK, "f_sym  = w_v && (w_sym == a_sym);", "f_sym  = (w_sym == a_sym);", "best levels forwarded from a dropped message"),
    (BOOK, "t1_sz  = f_sym ? (a_side ? n_ask_sz  : n_bid_sz)  : q1_sz;", "t1_sz  = q1_sz;", "best size d=1 not forwarded"),
    (BOOK, "old_b  = f_sym ? n_bid_sz : rb1_sz,", "old_b  = rb1_sz,", "bid size d=1 not forwarded"),
    (BOOK, "old_a = f_sym ? n_ask_sz : ra1_sz;", "old_a = ra1_sz;", "ask size d=1 not forwarded"),
    (BOOK, "a_uf   =  a_side &&  f_sym", "a_uf   =  a_side", "best size: change of an older ask state also taken"),
    (BOOK, "b_uf   = !a_side &&  f_sym", "b_uf   = !a_side", "best size: change of an older bid state also taken"),
    (BOOK, "a_uc   =  a_side && !f_sym", "a_uc   =  a_side", "best size: change of the cached ask also taken at d=1"),
    (BOOK, "b_uc   = !a_side && !f_sym", "b_uc   = !a_side", "best size: change of the cached bid also taken at d=1"),
    (BOOK, "a_nq   =  a_side && f_sym && s_gone[3] && nq;", "a_nq   = 1'b0;", "best ask size: changed second best not forwarded"),
    (BOOK, "b_nq   = !a_side && f_sym && s_gone[2] && nq;", "b_nq   = 1'b0;", "best bid size: changed second best not forwarded"),
    (BOOK, "f_side && eq2 && !from3;", "f_side && eq2;", "best size: emptied second best taken instead of the third"),
    (BOOK, "t2_szr = from1 ? k1_sz : (", "t2_szr = (", "best size: old best not used as second best"),
    (BOOK, "(fromw ? delta_x : (from3 ? k3_sz : q2_sz));", "(from3 ? k3_sz : q2_sz);", "best size: added level not used as second best"),
    (BOOK, "(fromw ? delta_x : (from3 ? k3_sz : q2_sz));", "(fromw ? delta_x : q2_sz);", "best size: third not used as second best"),
    (BOOK, "old_bl = f_sym ? n_bid_lvl : rb1_lvl,", "old_bl = rb1_lvl,", "bid level d=1 not forwarded"),
    (BOOK, "old_al = f_sym ? n_ask_lvl : ra1_lvl;", "old_al = ra1_lvl;", "ask level d=1 not forwarded"),
    (BOOK, "old_bv = f_sym ? n_bid_vld : rb1_vld,", "old_bv = rb1_vld,", "bid valid d=1 not forwarded"),
    (BOOK, "old_av = f_sym ? n_ask_vld : ra1_vld;", "old_av = ra1_vld;", "ask valid d=1 not forwarded"),
    (BOOK, "tot    = f_sym ? n_tot : c_tot[a_sym];", "tot    = c_tot[a_sym];", "size total d=1 not forwarded"),
    (BOOK, "t2_vld = from1 ? k1_vld : (fromw || (from3 ? k3_vld : q2_vld));", "t2_vld = q2_vld;", "second best valid d=1 not forwarded"),
    (BOOK, "t2_lvl = from1 ? k1_lvl : (fromw ? w_lvl : (from3 ? k3_lvl : q2_lvl));", "t2_lvl = q2_lvl;", "second best level d=1 not forwarded"),
    (BOOK, "spr_2  = from1 ? spr_21 : (", "spr_2  = (", "spread: old best not used as second best"),
    (BOOK, "(fromw ? spr_2w : (from3", "(1'b0 ? spr_2w : (from3", "spread: added level not used as second best"),
    (BOOK, "(from3 ? spr_23 : spr_22));", "spr_22);", "spread: third not used as second best"),
    (BOOK, "tot_g = from1 ? k_tot : (", "tot_g = (", "size total: old best not used as second best"),
    (BOOK, "k_tot  <= tot;", "k_tot  <= c_tot[a_sym];", "size total kept for WR: d=1 not forwarded"),
    (BOOK, "(fromw ? tot_x : (from3 ? tot_3", "(1'b0 ? tot_x : (from3 ? tot_3", "size total: added level not used as second best"),
    (BOOK, "(from3 ? tot_3 : (nq", "(1'b0 ? tot_3 : (nq", "size total: third not used as second best"),
    (BOOK, "(nq ? tot_w : tot_2)", "tot_2", "size total: changed second best not forwarded"),
    (BOOK, "drop_dup_q   <= len_ok && dec_new && tag_new;", "drop_dup_q   <= len_ok && tag_new;", "duplicate reported for every drop"),
    (BOOK, "drop_dup_q   <= len_ok && dec_new && tag_new;", "drop_dup_q   <= 1'b0;", "replace onto its own reference reported as a collision"),
    (BOOK, "tot_w = w_sub ?", "tot_w = !w_sub ?", "size total: sign of the forwarded change"),
    (BOOK, "eq2_n  = from1 ? (k1_vld && a_lvl == k1_lvl) :", "eq2_n  = 1'b0 ? (k1_vld && a_lvl == k1_lvl) :", "second best compare: old best not used"),
    (BOOK, "(fromw ? (a_lvl == w_lvl) :", "(1'b0 ? (a_lvl == w_lvl) :", "second best compare: added level not used"),
    (BOOK, "(from3 ? (k3_vld && a_lvl == k3_lvl) :", "(1'b0 ? (k3_vld && a_lvl == k3_lvl) :", "second best compare: third not used"),
    (BOOK, "ah2_n  = from1 ? (!k1_vld || ahead(a_side, a_lvl, k1_lvl)) :", "ah2_n  = 1'b0 ? (!k1_vld || ahead(a_side, a_lvl, k1_lvl)) :", "in front of second: old best not used"),
    (BOOK, "(fromw ? ahead(a_side, a_lvl, w_lvl) :", "(1'b0 ? ahead(a_side, a_lvl, w_lvl) :", "in front of second: added level not used"),
    (BOOK, "(from3 ? (!k3_vld || ahead(a_side, a_lvl, k3_lvl)) :", "(1'b0 ? (!k3_vld || ahead(a_side, a_lvl, k3_lvl)) :", "in front of second: third not used"),
    (BOOK, "t2_sz  = f_side ? s2_sz : q2_sz;", "t2_sz  = q2_sz;", "second best size d=1 not forwarded"),
    # --- second and third best
    (BOOK, "c2_sz[g]  <= s2_sz;", "if (!eq2) c2_sz[g]  <= s2_sz;", "cached second size not updated"),
    (BOOK, "s2_sz = eq2 ? new_q : k2_sz;", "s2_sz = k2_sz;", "second best keeps its old size"),
    (BOOK, "(q2_vld && a_lvl == q2_lvl)));", "(a_lvl == q2_lvl)));", "second best: valid bit ignored"),
    (BOOK, "(!q2_vld || ahead(a_side, a_lvl, q2_lvl))));", "!q2_vld));", "add between first and second missed"),
    (BOOK, "(!q2_vld || ahead(a_side, a_lvl, q2_lvl))));", "ahead(a_side, a_lvl, q2_lvl)));", "first second-best level missed"),
    (BOOK, "(!k3_vld || ahead(w_side, w_lvl, k3_lvl));", "!k3_vld;", "add between second and third missed"),
    (BOOK, "(!k3_vld || ahead(w_side, w_lvl, k3_lvl));", "ahead(w_side, w_lvl, k3_lvl);", "first third-best level missed"),
    (BOOK, "(!k4_vld || ahead(w_side, w_lvl, k4_lvl));", "!k4_vld;", "add between third and fourth missed"),
    (BOOK, "(!k4_vld || ahead(w_side, w_lvl, k4_lvl));", "ahead(w_side, w_lvl, k4_lvl);", "first fourth-best level missed"),
    (BOOK, "s3_sz = eq3 ? new_q : k3_sz;", "s3_sz = k3_sz;", "third best keeps its old size"),
    (BOOK, "w_low && !in3 && !eq3 &&", "w_low && !in3 &&", "add at the third level also taken as fourth"),
    (BOOK, "w_low  = w_new && !in2 && !eq2;", "w_low  = w_new && !in2;", "add at the second level also taken as third"),
    (BOOK, "up2    = w_gone || (eq2 && !lvl_nz);", "up2    = w_gone;", "emptied second best stays"),
    (BOOK, "up2    = w_gone || (eq2 && !lvl_nz);", "up2    = (eq2 && !lvl_nz);", "third does not move up when the best goes"),
    (BOOK, "up3    = up2 || (eq3 && !lvl_nz);", "up3    = up2;", "emptied third best stays"),
    (BOOK, "up3    = up2 || (eq3 && !lvl_nz);", "up3    = (eq3 && !lvl_nz);", "third not refilled"),
    (BOOK, "up4    = up3 || (eq4 && !lvl_nz);", "up4    = up3;", "emptied fourth best stays"),
    (BOOK, "up4    = up3 || (eq4 && !lvl_nz);", "up4    = (eq4 && !lvl_nz);", "fourth not refilled"),
    (BOOK, "s2_lvl = k3_lvl; s2_sz = k3_sz;", "s2_lvl = k3_lvl; s2_sz = k2_sz;", "third moves up with the wrong size"),
    (BOOK, "up3 ? bk_s4[g]  : s3_sz;", "s3_sz;", "fourth moves up without its size"),
    (BOOK, "s3_lvl = k2_lvl; s3_sz = k2_sz;", "s3_lvl = k2_lvl; s3_sz = k3_sz;", "second moves down with the wrong size"),
    (BOOK, "s3_lvl = w_lvl;  s3_sz = delta_x;", "s3_lvl = w_lvl;  s3_sz = k3_sz;", "new third level with the wrong size"),
    (BOOK, "s2_lvl = k1_lvl; s2_sz = k1_sz;", "s2_lvl = k1_lvl; s2_sz = k2_sz;", "old best moves down with the wrong size"),
    (BOOK, "c5_lvl = w_side ? c5_a : c5_b;", "c5_lvl = w_side ? c5_b : c5_a;", "fourth refilled from the wrong end"),
    (BOOK, "(LVL_W'(i) > k4_lvl);", "(LVL_W'(i) >= k4_lvl);", "fourth refilled with itself"),
    (BOOK, "k_mask <= f_side ? u_mask : (a_side ? ra_mask : rb_mask);", "k_mask <= f_side ? u_mask : (a_side ? rb_mask : ra_mask);", "fourth refilled from the other side"),
    (BOOK, "c5_vld = k4_vld && ", "c5_vld = ", "fifth level offered without a fourth"),
    (BOOK, "u4_vld = up4 ? c5_vld :", "u4_vld = up4 ? 1'b1 :", "fourth best always valid"),
    (BOOK, "(c.n == OC_W'(2)) : (c.n == '0);", "(c.n == OC_W'(3)) : (c.n == '0);", "order count: flag set with two orders left"),
    (BOOK, "(c.n == OC_W'(2)) : (c.n == '0);", "1'b0 : (c.n == '0);", "order count: flag not set when one order is left"),
    (BOOK, "(c.n == OC_W'(2)) : (c.n == '0);", "(c.n == OC_W'(2)) : 1'b0;", "order count: flag not set by the first order"),
    (BOOK, "cnt_upd.n   = sub ? (c.n - 1'b1) : (c.n + 1'b1);", "cnt_upd.n   = c.n + 1'b1;", "order count never falls"),
    (BOOK, "        if (ord) begin\n", "        if (1'b1) begin\n", "order count: a partial execute counts as a removal"),
    (BOOK, "lvl_ct <= f_lvl ? new_ct : bc_rd[t_ix];", "lvl_ct <= bc_rd[t_ix];", "order count d=1 not forwarded"),
    (BOOK, "t1_ct  = f_sym ? (a_side ? n_ask_ct  : n_bid_ct)  : q1_ct;", "t1_ct  = q1_ct;", "best count d=1 not forwarded"),
    (BOOK, "old_bc = f_sym ? n_bid_ct  : rb1_ct;", "old_bc = rb1_ct;", "bid count d=1 not forwarded"),
    (BOOK, "old_ac = f_sym ? n_ask_ct  : ra1_ct;", "old_ac = ra1_ct;", "ask count d=1 not forwarded"),
    (BOOK, "ord_c && !a_side && hit);", "ord_c && !a_side);", "bid count moves with every bid order"),
    (BOOK, "ord_c &&  a_side && hit);", "ord_c &&  hit);", "ask count moves with a bid order at the same level"),
    (BOOK, "t2_ct  = f_side ? s2_ct : q2_ct;", "t2_ct  = q2_ct;", "second best count d=1 not forwarded"),
    (BOOK, "(b_2nd ? t2_ct : upd_bk);", "upd_bk;", "new best bid keeps the count of the old one"),
    (BOOK, "(a_2nd ? t2_ct : upd_ak);", "upd_ak;", "new best ask keeps the count of the old one"),
    (BOOK, "(eq2 ? new_ct : k2_ct)", "k2_ct", "second best keeps its old count"),
    (BOOK, "(up2 ? k3_ct :", "(up2 ? k2_ct :", "third moves up with the wrong count"),
    (BOOK, "w_better ? k1_ct :", "w_better ? k2_ct :", "old best moves down with the wrong count"),
    (BOOK, "down3    ? k2_ct :", "down3    ? k3_ct :", "second moves down with the wrong count"),
    (BOOK, "(eq3 ? new_ct : k3_ct)", "k3_ct", "third best keeps its old count"),
    (BOOK, "up3 ? bc_s4[g]  : s3_ct;", "s3_ct;", "fourth moves up without its count"),
    (BOOK, "k1_ct  <= t1_ct;", "k1_ct  <= q1_ct;", "row handed to WR: best count d=1 not forwarded"),
    (BOOK, "k2_ct  <= t2_ct;", "k2_ct  <= q2_ct;", "row handed to WR: second count d=1 not forwarded"),
    (BOOK, "k1_lvl <= t1_lvl;", "k1_lvl <= q1_lvl;", "row handed to WR: best level d=1 not forwarded"),
    (BOOK, "k1_sz  <= t1_sz;", "k1_sz  <= q1_sz;", "row handed to WR: best size d=1 not forwarded"),
    (BOOK, "k2_lvl <= t2_lvl;", "k2_lvl <= q2_lvl;", "row handed to WR: second level d=1 not forwarded"),
    (BOOK, "k2_sz  <= t2_sz;", "k2_sz  <= q2_sz;", "row handed to WR: second size d=1 not forwarded"),
    (BOOK, "k3_vld <= f_side ? u3_vld : q3_vld;", "k3_vld <= q3_vld;", "row handed to WR: third valid d=1 not forwarded"),
    (BOOK, "k3_lvl <= f_side ? u3_lvl : q3_lvl;", "k3_lvl <= q3_lvl;", "row handed to WR: third level d=1 not forwarded"),
    (BOOK, "k4_vld <= f_side ? u4_vld : q4_vld;", "k4_vld <= q4_vld;", "row handed to WR: fourth valid d=1 not forwarded"),
    (BOOK, "k4_lvl <= f_side ? u4_lvl : q4_lvl;", "k4_lvl <= q4_lvl;", "row handed to WR: fourth level d=1 not forwarded"),
    (BOOK, "k4_lvl <= f_side ? u4_lvl : q4_lvl;", "k4_lvl <= f_sym ? u4_lvl : q4_lvl;", "row handed to WR: fourth level forwarded from the other side"),
    (BOOK, "k_mask <= f_side ? u_mask :", "k_mask <= 1'b0 ? u_mask :", "row handed to WR: occupancy d=1 not forwarded"),
    (BOOK, "        u_mask[w_lvl] = lvl_nz;\n", "", "row handed to WR: occupancy without the change of the step in front"),
    (BOOK, "(a_side ? ra3_sz : rb3_sz);", "(a_side ? rb3_sz : ra3_sz);", "third size read from the other side"),
    (BOOK, "f_side ? (up3 ? bk_s4[t_ix] : s3_sz) :", "f_side ? s3_sz :", "row handed to WR: third size not refilled from the RAM"),
    (BOOK, "f_side ? (up3 ? bk_s4[t_ix] : s3_sz) :", "1'b0 ? (up3 ? bk_s4[t_ix] : s3_sz) :", "row handed to WR: third size d=1 not forwarded"),
    (BOOK, "f_side ? (up3 ? bc_s4[t_ix] : s3_ct) :", "f_side ? s3_ct :", "row handed to WR: third count not refilled from the RAM"),
    (BOOK, "f_side ? (up3 ? bc_s4[t_ix] : s3_ct) :", "1'b0 ? (up3 ? bc_s4[t_ix] : s3_ct) :", "row handed to WR: third count d=1 not forwarded"),
    (BOOK, "q4_lvl = a_side ? ra4_lvl : rb4_lvl;", "q4_lvl = a_side ? rb4_lvl : ra4_lvl;", "fourth level read from the other side"),
    # --- slots
    (BOOK, "assign in_ready = !init_busy && !dx_first;", "assign in_ready = !init_busy;", "message accepted in the second slot of a replace"),
    (BOOK, "assign in_ready = !init_busy && !dx_first;", "assign in_ready = !init_busy && !dx_first && !a_v;", "a bubble after every message"),
    (BOOK, "assign in_ready = !init_busy && !dx_first;", "assign in_ready = !init_busy && !dx_first && !(dx_v && in_idx == k_idx);", "stall on a dependent message instead of forwarding"),
    (BOOK, " && (in_len == 16'd35);   //", ";   //", "malformed replace takes two slots"),
    (BOOK, "a_ok   = a_v && (a_ph ? w_half :", "a_ok   = a_v && (a_ph ? 1'b1 :", "second half of a dropped replace applied"),
    # --- a replace whose new order cannot be stored
    (BOOK, "(t_red || t_del || t_rep) && ok_rem", "(t_red || t_del || (t_rep && !dec_drop)) && ok_rem", "replace: the old order stays if the new one is refused, finding 7 of docs/AUDIT.md"),
    (BOOK, "a_ok   = a_v && (a_ph ? w_half :", "a_ok   = a_v && (a_ph ? w_v :", "replace: second step taken whenever the first one was"),
    (BOOK, "w_half  <= t_rep && !a_ph && !dec_drop;", "w_half  <= t_rep && !a_ph;", "replace: refused new order stored"),
    (BOOK, "w_half  <= t_rep && !a_ph && !dec_drop;", "w_half  <= t_rep && !a_ph && !(dec_drop && !dec_new);", "replace: new order stored although its key is in use or its set full"),
    (BOOK, "fin   = w_v && !w_half;", "fin   = w_v && !w_half && !drop_valid;", "replace: trigger not looked at when only the old order goes"),
    (BOOK, "tob_valid  <= w_v && !w_half;", "tob_valid  <= w_v && !w_half && !drop_valid;", "replace: no book update when only the old order goes"),
    (BOOK, "tob_valid  <= w_v && !w_half;", "tob_valid  <= w_v;", "replace: book update after its first step"),
    (BOOK, "!a_ph && !t_ign && (!len_ok || dec_drop);", "!a_ph && !t_ign && (!len_ok || (dec_drop && !a_ok));", "replace: refused new order not reported when the old one goes"),
    # --- exposure
    (BOOK, "inc  = sent ? cfg_qty : 32'd0;", "inc  = 32'd0;", "risk: sent orders not added to the exposure"),
    (BOOK, "exp_ok[i] <= ($signed({2'b00, base}) + $signed({2'b00, inc}) <= exp_room);", "exp_ok[i] <= ($signed({2'b00, base}) <= exp_room);", "risk: exposure test one order late"),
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
    (BOOK, "ord_ts       <= w_ts;", "ord_ts       <= a_ts;", "order carries the NEXT message's stamp"),
    (TOP, ".lat(ts_prev - tx_stamp)", ".lat(tx_stamp - ts_prev)", "latency sign reversed"),
    (TOP, ".valid(tx_first), .lat(", ".valid(tx_req_valid), .lat(", "latency counted every waiting cycle"),
    (TOP, "wire [TS_W-1:0] ts_now = ptp_time[63 -: TS_W];", "wire [TS_W-1:0] ts_now = ptp_time[55 -: TS_W];", "timestamp from the wrong clock bits"),
    (TOP, "ord_word = {ord_ts, ord_ep,", "ord_word = {ts_now, ord_ep,", "order stamped at issue time, not ingress time"),
    (TOP, "assign f_word = {f_ts, f_len, f_data[319:32]};", "assign f_word = {f_ts[TS_W-1:1], 1'b0, f_len, f_data[319:32]};", "message FIFO drops the stamp LSB"),
    (STATS, "if (o_lat < s_min) s_min <= o_lat;", "if (o_lat > s_min) s_min <= o_lat;", "minimum inverted"),
    (STATS, "if (o_lat > s_max) s_max <= o_lat;", "if (o_lat < s_max) s_max <= o_lat;", "maximum inverted"),
    # Equivalent for reachable latencies: lat is 40 bits in 0.125 ns units, and a latency above 2^32 units (0.5 s)
    # never occurs, so the upper 8 bits of lat are always zero.
    (STATS, "s_sum  <= s_sum + 64'(o_lat);", "s_sum  <= s_sum + 64'(o_lat[31:0]);", "sum drops the high bits (equivalent)"),
    (STATS, "s_cnt  <= s_cnt + 32'd1;", "s_cnt  <= s_cnt + 32'd2;", "count wrong"),
    (STATS, "                s_last <= o_lat;\n", "", "last value not kept"),
    (TOP, ".set_en(ptp_set_en), .set_time(ptp_set_time), .time_q(ptp_time)", ".set_en(1'b0), .set_time(ptp_set_time), .time_q(ptp_time)", "clock step not wired"),
    (TOP, ".UNIT_SH(TS_W - 30)", ".UNIT_SH(TS_W - 31)", "histogram unit 2 ns instead of 4"),
    (TOP, ".clk(clk), .rst(rst_n), .clear(stat_clear),\n        .valid(lat_valid)", ".clk(clk), .rst(rst_n), .clear(1'b0),\n        .valid(lat_valid)", "histogram not cleared with the statistics"),
    (TOP, ".valid(lat_valid), .lat(lat_value)", ".valid(tx_take), .lat(lat_value)", "histogram takes the latency a cycle early"),
    (TOP, ".rd_bin(hist_rd_bin)", ".rd_bin({1'b0, hist_rd_bin[4:0]})", "upper histogram bins cannot be read"),
]

HIST = "mdp_lat_hist.sv"
HIST_MUTANTS = [
    (HIST, "{3'(p - 2), u[p-1 -: 3]}", "{3'(p - 3), u[p-1 -: 3]}", "octave off by one"),
    (HIST, "{3'(p - 2), u[p-1 -: 3]}", "{3'(p - 2), u[p-2 -: 3]}", "wrong three bits below the leading one"),
    (HIST, "for (int p = 4; p < 10; p++)", "for (int p = 4; p < 9; p++)", "top octave missing"),
    (HIST, "for (int p = 4; p < 10; p++)", "for (int p = 5; p < 10; p++)", "first octave missing"),
    (HIST, "for (int p = 4; p < 10; p++)", "for (int p = 9; p >= 4; p--)", "lowest set bit wins"),
    (HIST, "if (|u[UW-1:10]) bin_of = 6'd63;", "", "latencies past the last bin wrap around"),
    (HIST, "if (|u[UW-1:10])", "if (|u[UW-1:11])", "4 to 8 us not put into the last bin"),
    (HIST, "if (|u[UW-1:10])", "if (|u[UW-2:10])", "largest latencies not put into the last bin"),
    (HIST, "base  = m1 ? w1 : (m2 ? w2 : (u3 ? q3 : '0));", "base  = m2 ? w2 : (u3 ? q3 : '0);", "no forwarding from the slot ahead"),
    (HIST, "base  = m1 ? w1 : (m2 ? w2 : (u3 ? q3 : '0));", "base  = m1 ? w1 : (u3 ? q3 : '0);", "no forwarding from two slots ahead"),
    (HIST, "base  = m1 ? w1 : (m2 ? w2 : (u3 ? q3 : '0));", "base  = m2 ? w2 : (m1 ? w1 : (u3 ? q3 : '0));", "older count forwarded first"),
    (HIST, "base  = m1 ? w1 : (m2 ? w2 : (u3 ? q3 : '0));", "base  = m1 ? w1 : (m2 ? w2 : q3);", "unused bin counts from an old value"),
    (HIST, "m1 <= v3 && (b3 == b2);", "m1 <= (b3 == b2);", "forwarding from a slot without an event"),
    (HIST, "m2 <= v4 && (b4 == b2);", "m2 <= (b4 == b2);", "forwarding from an empty slot two ahead"),
    (HIST, "u3 <= used[b2];", "u3 <= used[b3];", "valid bit of the wrong bin"),
    (HIST, "next  = base + 1'b1;", "next  = {base[CNT_W-1:16], base[15:0] + 16'd1};", "carry stops at 16 bits"),
    (HIST, "if (v3) mem[b3] <= next;", "if (v2) mem[b3] <= next;", "write enable a cycle early"),
    (HIST, "if (v3) used[b3] <= 1'b1;", "if (v3) used[b2] <= 1'b1;", "valid bit set for the wrong bin"),
    (HIST, "h_go  = h_req && !v1;", "h_go  = h_req;", "host read answered while an event has the port"),
    (HIST, "raddr = v1 ? b1 : h_bin;", "raddr = h_req ? h_bin : b1;", "host read takes the port from an event"),
    (HIST, "h_req    <= rd_en || (h_req && !h_go);", "h_req    <= rd_en;", "a host read that has to wait is lost"),
    (HIST, "h_req    <= rd_en || (h_req && !h_go);", "h_req    <= rd_en || h_req;", "host read answered for ever"),
    (HIST, "rd_cnt  <= h3_used ? q3 : '0;", "rd_cnt  <= q3;", "host sees the old count of a cleared bin"),
    (HIST, "h2_used <= used[h_bin];", "h2_used <= used[rd_bin];", "host valid bit of the wrong bin"),
    (HIST, "rd_valid <= h3;", "rd_valid <= h2;", "host answer a cycle early"),
    (HIST, "if (rst || clear) begin", "if (rst) begin", "clear ignored"),
    (HIST, "            v1   <= 1'b0;\n", "            v1   <= valid;\n", "an event presented with the clear is kept"),
    (HIST, "            v2   <= 1'b0;\n", "            v2   <= v1;\n", "an event in S1 survives the clear"),
    (HIST, "            v3   <= 1'b0;\n", "            v3   <= v2;\n", "an event in S2 survives the clear"),
    (HIST, "            used <= '0;\n", "            used <= '0;\n            if (v3) used[b3] <= 1'b1;\n", "an event in S3 survives the clear"),
    # v4 only qualifies m2, for an event that is in S2 one cycle after the clear; the clear removed every such event.
    (HIST, "            v4   <= 1'b0;\n", "            v4   <= v3;\n", "forwarding flag survives the clear (equivalent)"),
]

CDC_PIPE_MUTANTS = [
    (TOP, ".rclk(clk_core), .rrst(rst_c), .rd_en(mq_rd)", ".rclk(clk), .rrst(rst_c), .rd_en(mq_rd)", "message FIFO read side on the wrong clock"),
    (TOP, ".wclk(clk_core), .wrst(rst_c), .wr_en(ord_valid)", ".wclk(clk), .wrst(rst_c), .wr_en(ord_valid)", "order FIFO write side on the wrong clock"),
    (TOP, "wire  clk_c = (ASYNC_CORE != 0) ? clk_core : clk;", "wire  clk_c = clk;", "book left on the network clock"),
    (TOP, ".wclk(clk), .wrst(rst_n), .wr_en(hold_valid && !x_full)", ".wclk(clk_core), .wrst(rst_n), .wr_en(hold_valid && !x_full)", "message FIFO write side on the core clock"),
    (TOP, "assign hold_rd        = !x_full;", "assign hold_rd        = 1'b1;", "messages lost while the crossing is full"),
    (TOP, ".rclk(clk), .rrst(rst_n), .rd_en(oq_rd)", ".rclk(clk_core), .rrst(rst_n), .rd_en(oq_rd)", "order FIFO read side on the core clock"),
]

# A damaged frame counts as never received: the way from the MAC's verdict to the book, one clock.
HOLD_MUTANTS = [
    (TOP, ".s_tuser(a_tuser),", ".s_tuser(1'b0),", "the MAC's verdict ignored: finding 3 of docs/AUDIT.md"),
    (TOP, ".wr_commit(f_commit), .wr_abort(f_abort),", ".wr_commit(f_commit || (f_valid && !f_abort)), .wr_abort(f_abort),", "messages reach the book before the verdict"),
    (TOP, ".wr_commit(f_commit), .wr_abort(f_abort),", ".wr_commit(f_commit || f_abort), .wr_abort(1'b0),", "messages of a damaged frame released at its end"),
    (TOP, ".wr_commit(f_commit), .wr_abort(f_abort),", ".wr_commit(f_commit), .wr_abort(1'b0),", "messages of a damaged frame released with the next frame"),
    (TOP, "MSGQ_AW    = 7,", "MSGQ_AW    = 6,", "hold FIFO too small for a full frame"),
    (TOP, "if (f_abort)        cnt_fcs", "if (ev_bad)         cnt_fcs", "frames with a bad header counted as damaged"),
    (TOP, "if (good_q)         cnt_ovf_n", "if (over_q)         cnt_ovf_n", "losses of a damaged frame counted"),
    (TOP, "over_q <= f_commit || f_abort;", "over_q <= f_commit;", "losses of a damaged frame counted with the next one"),
    (TOP, "+ 32'(lost_q) + 32'(mq_ovf);", "+ 32'(lost_q);", "loss of a frame's last message not counted"),
    (TOP, "assign hold_rd        = book_in_ready;", "assign hold_rd        = 1'b1;", "message lost while the book is busy with a replace"),
]

PFIFO = "mdp_pkt_fifo.sv"
PF_VALID = "assign rd_valid = vis_q || (wr_commit && (any_q || wr_en));"
PFIFO_MUTANTS = [
    (PFIFO, PF_VALID, "assign rd_valid = any_q || wr_en;", "words readable before the verdict"),
    (PFIFO, PF_VALID, "assign rd_valid = vis_q;", "commit seen a cycle late"),
    (PFIFO, PF_VALID, "assign rd_valid = vis_q || (wr_commit && wr_en);", "commit without a word of its own not seen at once"),
    (PFIFO, PF_VALID, "assign rd_valid = vis_q || (wr_commit && any_q);", "lone word not handed on in the cycle of its commit"),
    (PFIFO, PF_VALID, "assign rd_valid = vis_q || wr_commit;", "empty packet offers a word"),
    (PFIFO, "assign rd_data  = any_q ? head : wr_data;", "assign rd_data  = vis_q ? head : wr_data;", "newest word offered in front of the waiting ones"),
    (PFIFO, "wire full = (count == (AW+1)'(1 << AW));", "wire full = (count == (AW+1)'((1 << AW) - 1));", "last place never used"),
    (PFIFO, "wire full = (count == (AW+1)'(1 << AW));", "wire full = ((cp - rp) == (AW+1)'(1 << AW));", "places of hidden words not counted"),
    (PFIFO, "wire pop  = take && any_q;", "wire pop  = take;", "word that goes straight through moves the read pointer"),
    (PFIFO, "wire put  = wr_en && !full;", "wire put  = wr_en;", "write while full overwrites a word"),
    (PFIFO, "wire push = put && !(take && !any_q);", "wire push = put;", "word that goes straight through is stored as well"),
    (PFIFO, "any_n = push || (any_q && !(pop && rp_p1 == wp));", "any_n = push || (any_q && !pop);", "one read makes the FIFO look empty"),
    (PFIFO, "any_n = push || (any_q && !(pop && rp_p1 == wp));", "any_n = push || any_q;", "FIFO never looks empty again"),
    (PFIFO, "vis_n = vis_q && !(pop && rp_p1 == cp);", "vis_n = vis_q && !(pop && rp_p1 == wp);", "reader runs on into the hidden words"),
    (PFIFO, "vis_n = vis_q && !(pop && rp_p1 == cp);", "vis_n = vis_q && !pop;", "one read hides the rest of a good packet"),
    (PFIFO, "if (is_1st) head <= wr_data;", "", "first word does not reach the head register"),
    (PFIFO, "head <= is_2nd ? wr_data : nxt;", "head <= nxt;", "second word written while the first one is read: not forwarded into the head register"),
    (PFIFO, "head <= is_2nd ? wr_data : nxt;", "head <= put ? wr_data : nxt;", "every word written during a read taken for the second one"),
    (PFIFO, "if (is_2nd) nxt  <= wr_data;", "", "second word does not reach its register"),
    (PFIFO, "if (is_2nd) nxt  <= wr_data;", "if (put) nxt <= wr_data;", "newest word in the register of the second one"),
    (PFIFO, "nxt  <= is_3rd ? wr_data : third;", "nxt  <= third;", "third word written while the first one is read: old contents of its place used"),
    (PFIFO, "nxt  <= is_3rd ? wr_data : third;", "nxt  <= put ? wr_data : third;", "every word written during a read taken for the third one"),
    (PFIFO, "third  = mem[rp_p2];", "third  = mem[rp_p1[AW-1:0]];", "second word read again instead of the third one"),
    (PFIFO, "is_3rd = put && (wp[AW-1:0] == rp_p2);", "is_3rd = wr_en && (wp[AW-1:0] == rp_p2);", "a word that found no place taken for the third one (equivalent)"),
    (PFIFO, "is_2nd = put && (wp == rp_p1);", "is_2nd = put && (cp == rp_p1);", "second word looked for behind the good ones only"),
    (PFIFO, "rp_p2 <= AW'(2);", "rp_p2 <= AW'(1);", "address of the third word wrong from the reset on"),
    (PFIFO, "wp    <= wr_abort ? cp : wp_n;", "wp    <= wp_n;", "damaged words keep their places"),
    (PFIFO, "wp    <= wr_abort ? cp : wp_n;", "wp    <= wr_abort ? rp : wp_n;", "abort throws away good words, too"),
    (PFIFO, "if (wr_commit) cp <= wp_n;", "if (wr_commit) cp <= wp;", "word of the commit cycle left out"),
    (PFIFO, "if (wr_commit) cp <= wp_n;", "if (wr_commit || wr_abort) cp <= wp_n;", "abort moves the end of the good words"),
    (PFIFO, "any_q <= wr_abort ? vis_n : any_n;", "any_q <= any_n;", "flag still says stored after an abort"),
    (PFIFO, "vis_q <= wr_commit ? any_n : vis_n;", "vis_q <= any_n;", "hidden words readable one cycle later"),
    (PFIFO, "vis_q <= wr_commit ? any_n : vis_n;", "vis_q <= wr_commit || vis_n;", "empty packet leaves the FIFO readable"),
    (PFIFO, "ovf   <= wr_en && full;", "ovf   <= 1'b0;", "lost word not reported"),
    (PFIFO, "ovf   <= wr_en && full;", "ovf   <= wr_en && full && !rd_en;", "lost word not reported when a read comes with it"),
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
    (TOP, "(ASYNC_CORE == 0) && tx_room && fire_px;", "1'b0;", "no early start on price (one cycle slower)"),
    (TOP, "(ASYNC_CORE == 0) && tx_room && fire_sig;", "1'b0;", "no early start on microprice (one cycle slower)"),
    (TOP, "wire            tx_drop = kill_n && !tx_take;", "wire            tx_drop = kill_n;", "kill in the first beat counted as a discard"),
    (TOP, "ORDQ_AW    = 7,", "ORDQ_AW    = 6,", "order FIFO half as deep"),
    (TOP, "(kill_n && (tx_req_valid || dbg_txq_count != '0));", "1'b0;", "short kill leaves stale orders in the queue"),
    (TOP, "(kill_n && (tx_req_valid || dbg_txq_count != '0));", "kill_n;", "kill never ends"),
    (TOP, "assign {kill_c, clr_c} = {kill_n, clr_n};", "logic rk_q; always_ff @(posedge clk) rk_q <= risk_kill; assign {kill_c, clr_c} = {rk_q, clr_n};", "book fires while the queue is being discarded"),
    (OUCH, "wire idle = (cnt == 4'd0);", "wire idle = (cnt == 4'd0) && !m_tlast;", "idle beat between queued frames"),
    (TOP, "ts_prev <= ts_now;", "ts_prev <= ptp_time[62 -: TS_W];", "egress stamp from the wrong bits"),
    (TOP, ".lat(ts_prev -", ".lat(ts_now -", "egress stamped a cycle late"),
    (TOP, "(cfg_max_qty > OUCH_MAX_QTY) ? OUCH_MAX_QTY : cfg_max_qty;", "cfg_max_qty;", "OUCH share limit not enforced"),
    (TOP, "OUCH_MAX_QTY = 32'd999_999", "OUCH_MAX_QTY = 32'd1_000_000", "OUCH share limit off by one"),
    (TOP, "(cfg_col_hi[32*i +: 32] > OUCH_MAX_PX) ? OUCH_MAX_PX : cfg_col_hi[32*i +: 32];", "cfg_col_hi[32*i +: 32];", "OUCH price limit not enforced"),
    (TOP, "(cfg_col_hi[32*i +: 32] > OUCH_MAX_PX) ? OUCH_MAX_PX : cfg_col_hi[32*i +: 32];", "(cfg_col_hi[31:0] > OUCH_MAX_PX) ? OUCH_MAX_PX : cfg_col_hi[32*i +: 32];", "OUCH price limit decided by the collar of stock 0"),
    (TOP, "OUCH_MAX_PX = 32'd1_999_999_900;", "OUCH_MAX_PX = 32'd1_999_999_899;", "OUCH price limit off by one"),
]

# One address, symbol or width bit too few: everything that a table of 16,384 orders and 8 symbols has and a smaller one has not.
SIZE_MUTANTS = [
    (BOOK, "k_idx = k_ref[ORD_AW-1:0];", "k_idx = {1'b0, k_ref[ORD_AW-2:0]};", "set written without the top address bit"),
    (BOOK, "dx_first ? r_ref2[ORD_AW-1:0] : in_idx;", "dx_first ? {1'b0, r_ref2[ORD_AW-2:0]} : in_idx;", "new set of a replace read without the top address bit"),
    (BOOK, "in_idx = in_data[136 +: ORD_AW];", "in_idx = {1'b0, in_data[136 +: ORD_AW-1]};", "set read without the top address bit"),
    (BOOK, "k_tag = k_ref[63:ORD_AW];", "k_tag = {k_ref[63:ORD_AW+1], 1'b0};", "lowest tag bit lost"),
    (BOOK, "k_ref <= dx_first ? r_ref2 :", "k_ref <= dx_first ? {1'b0, r_ref2[62:0]} :", "highest tag bit of a replace lost"),
    (BOOK, "for (int i = N_WAY-1; i >= 0; i--) if (!u[i])", "for (int i = N_WAY-2; i >= 0; i--) if (!u[i])", "fourth place of a set never used"),
    (BOOK, "localparam int KEY_W  = 12;", "localparam int KEY_W  = 11;", "key one bit short: two orders that fit shut each other out"),
    (BOOK, "if (&init_cnt) init_busy <= 1'b0;", "if (&init_cnt[ORD_AW-2:0]) init_busy <= 1'b0;", "only half of the order table cleared"),
    (BOOK, "init_busy | (w_v && w_row[g]);", "(init_busy && !g[SYM_W]) | (w_v && w_row[g]);", "level totals of the upper symbols not cleared"),
    (BOOK, "localparam int LQ_W   = 32 + OC_W;", "localparam int LQ_W   = 31 + OC_W;", "level total one bit short"),
    (BOOK, [("logic [OC_W-1:0] n;", "logic [OC_W-2:0] n;"), ("CNT_ONE = {1'b1, OC_W'(1)};", "CNT_ONE = {1'b1, (OC_W-1)'(1)};"),
             ("logic [OC_W:0] cmem", "logic [OC_W-1:0] cmem"), ("wire [OC_W:0]    wc", "wire [OC_W-1:0]    wc"), ("logic [OC_W:0]   c1_ct", "logic [OC_W-1:0]   c1_ct"),
             ("logic [OC_W:0]   c2_ct", "logic [OC_W-1:0]   c2_ct"), ("logic [OC_W:0]   c3_ct", "logic [OC_W-1:0]   c3_ct")],
     "order count one bit short"),
    (BOOK, "if (hit_c[i]) idx_c = SYM_W'(i);", "if (hit_c[i]) idx_c = SYM_W'(i % (N_SYM / 2));", "upper symbols share the book of the lower ones"),
    (BOOK, "sent = ord_valid && ord_sym == 16'(i);", "sent = ord_valid && ord_sym[SYM_W-2:0] == (SYM_W-1)'(i);", "exposure shared by two symbols"),
    (OUCH, "cfg_watch[64*o_sym +: 64];", "cfg_watch[64*o_sym[SYM_W-2:0] +: 64];", "stock name of the upper symbols wrong"),
    (TOP, "clr_n  <= risk_exp_clr;", "clr_n  <= risk_exp_clr & N_SYM'((1 << (N_SYM/2)) - 1);", "exposure of the upper symbols cannot be cleared"),
]

# Do the assertions in the RTL work?  Here a failing test is not enough: the fifth field is the message of the assertion that has to
# report the fault.  Any other failure counts as SURVIVED.
SFIFO = "mdp_fifo.sv"
INV_SFIFO_MUTANTS = [
    (SFIFO, "wire push = wr_en && !full;", "wire push = wr_en;", "write while full overwrites a word", "mdp_fifo: overflow, write accepted"),
    (SFIFO, "else      wp  <= wp + 1'b1;", "wp  <= wp + 1'b1;", "write pointer passes the read pointer", "mdp_fifo: overflow,"),
    (SFIFO, "wire pop  = rd_en && !empty;", "wire pop  = rd_en;", "read while empty not blocked", "mdp_fifo: underflow"),
    (SFIFO, "if (full) ovf <= 1'b1;", "if (full) ovf <= 1'b0;", "dropped write not reported", "mdp_fifo: dropped write"),
    (SFIFO, "if (full) ovf <= 1'b1;", "if (full) ovf <= !rd_en;", "drop not reported when a read comes with it", "mdp_fifo: dropped write"),
    (SFIFO, "if (push && (wp[AW-1:0] == rp_n)) head", "if (1'b0) head", "no forward into the head register", "mdp_fifo: head register"),
    (SFIFO, "rp_p1 <= rp_p1 + 1'b1;", "rp_p1 <= rp_p1 + (AW+1)'(1 + 32'(&rp_p1));", "read pointer skips a word at the wrap", "mdp_fifo: occupancy went"),
]
INV_FIFO_MUTANTS = [
    (ASYNC_FIFO, "do_wr   = wr_en && !wfull;", "do_wr   = wr_en;", "write while full not blocked", "mdp_async_fifo: overflow, write accepted"),
    (ASYNC_FIFO, "do_rd   = rd_en && !rempty;", "do_rd   = rd_en;", "read while empty not blocked", "mdp_async_fifo: underflow"),
    (ASYNC_FIFO, "wfull <= (wgray_n ==", "wfull <= (wgray ==", "full one write late", "mdp_async_fifo: overflow"),
    (ASYNC_FIFO, "rempty  <= (rgray_n ==", "rempty  <= (rgray_r ==", "empty one read late", "mdp_async_fifo: underflow"),
    (ASYNC_FIFO, "if (wr_en && wfull) wovf <= 1'b1;", "if (1'b0) wovf <= 1'b1;", "dropped write not reported", "mdp_async_fifo: dropped write"),
    (ASYNC_FIFO, "b2g = (b >> 1) ^ b;", "b2g = (b >> 2) ^ b;", "several pointer bits cross at once", "mdp_async_fifo: more than one bit"),
]
INV_PFIFO_MUTANTS = [
    (PFIFO, PF_VALID, "assign rd_valid = any_q || wr_en;", "words readable before the verdict", "mdp_pkt_fifo: a word of an undecided or damaged packet"),
    (PFIFO, "vis_q <= wr_commit ? any_n : vis_n;", "vis_q <= any_n;", "hidden words readable one cycle later", "mdp_pkt_fifo: a word of an undecided or damaged packet|mdp_pkt_fifo: flags"),
    (PFIFO, PF_VALID, "assign rd_valid = vis_q;", "commit seen a cycle late", "mdp_pkt_fifo: a word of a good packet is withheld"),
    (PFIFO, "wp    <= wr_abort ? cp : wp_n;", "wp    <= wp_n;", "damaged words keep their places", "mdp_pkt_fifo: .* words stored, expected"),
    (PFIFO, "wire put  = wr_en && !full;", "wire put  = wr_en;", "write while full overwrites a word", "mdp_pkt_fifo: .* words stored, expected"),
    (PFIFO, "any_q <= wr_abort ? vis_n : any_n;", "any_q <= any_n;", "flag still says stored after an abort", "mdp_pkt_fifo: flags disagree"),
    (PFIFO, "if (is_1st) head <= wr_data;", "", "first word does not reach the head register", "mdp_pkt_fifo: head register"),
    (PFIFO, "if (is_2nd) nxt  <= wr_data;", "", "second word does not reach its register", "mdp_pkt_fifo: next register"),
    (PFIFO, "nxt  <= is_3rd ? wr_data : third;", "nxt  <= third;", "third word not forwarded", "mdp_pkt_fifo: next register"),
    (PFIFO, "ovf   <= wr_en && full;", "ovf   <= 1'b0;", "lost word not reported", "mdp_pkt_fifo: dropped write not reported"),
]
INV_BOOK_MUTANTS = [
    (BOOK, "mask[i][w_lvl] <= lvl_nz;", "mask[i][w_lvl] <= 1'b1;", "occupancy bit never cleared", "does not match its total|is wrong after a write"),
    (BOOK, "wd = init_busy ? '0 : new_q;", "wd = init_busy ? '0 : ((&w_lvl) ? '0 : new_q);", "total of the top level lost", "does not match its total|is wrong after a write"),
    (BOOK, "mem[wa]  <= wd;", "mem[wa]  <= wd; if (w_v && w_lvl == LVL_W'(21) && !mask[g][63]) mem[63] <= wd;", "a write also hits an unused level", "does not match its total"),
    (BOOK, "init_busy | (w_v && w_row[g]);", "w_v && w_row[g];", "totals survive a reset", "does not match its total|is wrong after a write"),
    (BOOK, "cnt_upd.one = sub ? (c.n == OC_W'(2)) :", "cnt_upd.one = sub ? (c.n == OC_W'(3)) :", "single-order flag set one order early", "order count"),
    (BOOK, "&& !n_shs_z && !e_occ;", "&& !n_shs_z;", "refused duplicate applied", "what is done and what is reported disagree"),
    (BOOK, "w_on      <= en_q && trading[a_sym];", "w_on      <= en_q;", "orders in spite of a halt", "an order for a stock that does not trade"),
    (BOOK, "a_way <= a_ok ? free_way(u1) : free_way(u0);", "a_way <= free_way(u0);", "two new orders in one place", "a new order on top of another one"),
    (BOOK, "occ_0 = o_old.vld || (&u0);", "occ_0 = (&u0);", "two orders with one key", "a new order on top of another one, or next to one with its key"),
    (BOOK, "(f_l ? l_way : m_way)", "m_way", "an order that has just come is changed in another place", "the order that changes is not in the place that is written"),
]
INV_PIPE_MUTANTS = [
    (BOOK, "assign in_ready = !init_busy && !dx_first;", "assign in_ready = !init_busy && !dx_first && !dx_v && !a_v && !w_v;", "book takes 4 cycles per message",
     "message FIFO overflow on one clock"),
    (FRAME, "m_abort  <= s_tuser;", "m_abort  <= 1'b1;", "every frame good and damaged at once", "mdp_pkt_fifo: packet both good and damaged"),
    # not in INV_BOOK: the bench of the book compares the state itself, one cycle before the assertion could speak
    (BOOK, TA_SET, "else if (ta_v) trading[i] <= ta_t;", "a halt of one stock stops all of them", "the trading state is not what the last Trading Action said"),
]

INV_CDC_MUTANTS = [
    (BOOK, "ord_rd_en   = accept || dx_first;", "ord_rd_en   = 1'b1;", "order table read while the FIFO word still changes", "order table enabled while its address changes"),
]

# The FIFO between the transmitter and the MAC: the module, then its wiring in the top level.
TXFIFO = "mdp_tx_fifo.sv"
TXFIFO_MUTANTS = [
    (TXFIFO, "(m_tready || dump_q);", "1'b1;", "the MAC's tready ignored: finding 4 of docs/AUDIT.md"),
    (TXFIFO, ".wr_en(s_tvalid && !(empty && go))", ".wr_en(s_tvalid && !empty)", "beat not taken in the bypass is lost"),
    (TXFIFO, ".wr_en(s_tvalid && !(empty && go))", ".wr_en(s_tvalid)", "beat taken in the bypass is sent twice"),
    (TXFIFO, ".wr_en(s_tvalid && !(empty && go))", ".wr_en(s_tvalid && !go)", "beats that come while others leave are lost"),
    (TXFIFO, "empty ? s_word : head;", "s_tvalid ? s_word : head;", "a new beat overtakes the stored ones"),
    (TXFIFO, "wire any  = s_tvalid || !empty;", "wire any  = !empty;", "no bypass"),
    (TXFIFO, "assign m_tvalid = any && !dump_q;", "assign m_tvalid = any && !dump_q && m_tready;", "tvalid waits for tready"),
    (TXFIFO, "assign m_tvalid = any && !dump_q;", "assign m_tvalid = any;", "beats that are taken out are shown"),
    (TXFIFO, "if (between) dump_q <= kill;", "dump_q <= kill;", "kill cuts a frame"),
    (TXFIFO, "if (between) dump_q <= kill;", "if (between) dump_q <= 1'b0;", "kill does not reach the stored frames"),
    (TXFIFO, "if (between) dump_q <= kill;", "if (between) dump_q <= dump_q || kill;", "kill never ends"),
    (TXFIFO, "between = !any || (go && last);", "between = !any || last;", "kill cuts a frame whose last beat waits"),
    (TXFIFO, "between = !any || (go && last);", "between = !any || (go && last) || (m_tvalid && first && !m_tready);", "kill takes back a first beat that was shown"),
    (TXFIFO, "between = !any || (go && last);", "between = go && last;", "kill in an idle cycle not seen"),
    (TXFIFO, "- FRAME - 2)", "- FRAME - 1)", "one place less kept free"),
    (TXFIFO, "- FRAME - 2)", "- FRAME - 3)", "one place more kept free"),
    (TXFIFO, "- FRAME - 2)", "- 2)", "frame starts without places for all of its beats"),
    (TXFIFO, "assign m_first  = m_tvalid && m_tready && first;", "assign m_first  = m_tvalid && first;", "first beat reported before it is taken"),
    (TXFIFO, "assign m_first  = m_tvalid && m_tready && first;", "assign m_first  = go && first;", "frames that are taken out counted as sent"),
    (TXFIFO, "assign dropped  = any && dump_q && last;", "assign dropped  = any && dump_q && first && last;", "frames that are taken out not counted"),
    (TXFIFO, "assign dropped  = any && dump_q && last;", "assign dropped  = any && dump_q;", "every beat that is taken out counted"),
    (TOP, ".m_tready(m_tready)", ".m_tready(1'b1)", "top: the MAC's tready ignored: finding 4 of docs/AUDIT.md"),
    (TOP, "wire            tx_fire_px  = (ASYNC_CORE == 0) && tx_room && fire_px;", "wire            tx_fire_px  = (ASYNC_CORE == 0) && fire_px;", "top: early start on price without places for the frame"),
    (TOP, "wire            tx_fire_sig = (ASYNC_CORE == 0) && tx_room && fire_sig;", "wire            tx_fire_sig = (ASYNC_CORE == 0) && fire_sig;", "top: early start on microprice without places for the frame"),
    (TOP, ".start(tx_req_valid && !kill_n && tx_room)", ".start(tx_req_valid && !kill_n)", "top: queued order started without places for the frame"),
    (TOP, "(tx_req_valid || dbg_txq_count != '0)", "tx_req_valid", "top: short kill leaves stale frames in the TX FIFO"),
    (TOP, ".rst(rst_n), .kill(kill_n),", ".rst(rst_n), .kill(1'b0),", "top: kill switch not wired to the TX FIFO"),
    (TOP, " + 32'(tx_dropped);", ";", "top: frames taken out of the TX FIFO not counted"),
    (TOP, ".lat(ts_prev - tx_stamp)", ".lat(ts_prev - tx_req_word[OWD-1 -: TS_W])", "top: latency of a frame that waited uses the stamp of another order"),
    (TOP, ".valid(tx_first), .lat(", ".valid(tx_take), .lat(", "top: latency without the time in front of the MAC"),
]
# its assertions: whatever the bench sees as well, they have to say it
INV_TXFIFO_MUTANTS = [
    (TXFIFO, "- FRAME - 2)", "- 2)", "frame starts without places for all of its beats", "mdp_tx_fifo: a beat of an order is lost|mdp_fifo: dropped write"),
    (TXFIFO, "empty ? s_word : head;", "s_tvalid ? s_word : head;", "a new beat overtakes the stored ones", "mdp_tx_fifo: "),
    (TXFIFO, "if (between) dump_q <= kill;", "dump_q <= kill;", "kill cuts a frame", "mdp_tx_fifo: "),
    (TXFIFO, ".wr_en(s_tvalid && !(empty && go))", ".wr_en(s_tvalid)", "beat taken in the bypass is sent twice", "mdp_tx_fifo: "),
]

TX_TESTS = ["TOP=pipeline", "COCOTB_TEST_FILTER=test_[mk][ai][cl]"]       # those that look at the TX FIFO, before the complete regression

ARB, RXC, TRU = "mdp_ab_arb.sv", "mdp_rx_cdc.sv", "mdp_ab_trust.sv"
AB_MUTANTS = [
    (ARB, "assign b_rd    = b_old || (b_hit && o_rd && !a_hit);", "assign b_rd    = b_old || (b_hit && o_rd);", "arb: a message that both lines show counts for both"),
    (ARB, "assign o_data  = a_hit ? a_data : b_data;", "assign o_data  = a_valid ? a_data : b_data;", "arb: number of one line with the words of the other"),
    (ARB, "(a_num < exp_q)", "(a_num[31:0] < exp_q[31:0])", "arb: 32 bits of the number compared"),
    (ARB, "(b_num == exp_q)", "(b_num[47:0] == exp_q[47:0])", "arb: 48 bits of line B's number compared"),
    (ARB, "wire         jump    = (a_ahead && b_ahead) || ", "wire         jump    = ", "arb: waits although both lines have lost it"),
    (ARB, "wire         a_tired = a_ahead && ((!b_valid && done) ||", "wire         a_tired = a_ahead && (done ||", "arb: gives up while line B works through its old copies"),
    (ARB, "(a_open && (held_q || !a_first) && done) || ((!a_valid || a_open) && b_press)", "(a_open && (held_q || !a_first) && done)", "arb: line B waits until its queue overflows"),
    (ARB, "(a_num < b_num)", "(a_num[15:0] < b_num[15:0])", "arb: the smaller number chosen by 16 bits"),
    (ARB, "exp_q <= to_a ? a_num : b_num;", "exp_q <= exp_q + 1'b1;", "arb: a gap is walked through number by number"),
    (ARB, "(wait_q >= cfg_hold)", "(wait_q[7:0] >= cfg_hold[7:0])", "arb: 8 bits of the wait compared"),
    (ARB, "else if ((alone || held || behind ||", "else if ((a_ahead || b_ahead || alone || held || behind ||", "arb: the clock runs on while the other line works through old copies"),
    (ARB, "else if (!a_ahead && !b_ahead && !a_open && !b_open)          wait_q <= '0;", "else                                                          wait_q <= '0;", "arb: the clock starts again with every old copy"),
    (ARB, "exp_q  <= N'(1);", "exp_q  <= N'(0);", "arb: the first message of the day has number 0"),
    (ARB, "lost <= lost + (exp_q - from_q);", "lost <= lost + 1'b1;", "arb: gaps counted, not messages"),
    (ARB, "2'(a_old) + 2'(b_old)", "2'(a_old || b_old)", "arb: two copies thrown away in one cycle counted once"),
    (ARB, "wire a_use = a_valid && !a_pend && !a_dead;", "wire a_use = a_valid && !a_dead;", "arb: a word in doubt is used"),
    (ARB, "wire b_use = b_valid && !b_pend && !b_dead;", "wire b_use = b_valid && !b_pend;", "arb: a wrong word of line B is used"),
    (ARB, "(a_dead || (a_num < exp_q))", "(a_num < exp_q)", "arb: a wrong word blocks line A"),
    (ARB, "a_trust   <= use_a ||", "a_trust   <= ", "arb: a word in front of a line that has waited is jumped over for ever"),
    (ARB, "b_trust   <= use_b || (a_open && b_open && same && (a_data[CMP-1:0] == b_data[CMP-1:0]));", "b_trust   <= use_b || (a_open && b_open && same);", "arb: the same number is enough, whatever the text"),
    (ARB, "b_trust   <= use_b || (a_open && b_open && same && (a_data[CMP-1:0] == b_data[CMP-1:0]));", "b_trust   <= use_b || (a_open && b_open && (a_data[CMP-1:0] == b_data[CMP-1:0]));", "arb: the same text is enough, whatever the number"),
    (ARB, "wire         use_b   = (a_tired && b_open && b_first) ||", "wire         use_b   = (a_tired && b_open) ||", "arb: a word in doubt behind the other line's is vouched for"),
    (ARB, "(a_open && (held_q || !a_first) && done)", "(a_open && done)", "arb: a word in doubt gets no time of its own"),
    (ARB, "(a_open && (held_q || !a_first) && done)", "(a_open && held_q && done)", "arb: line B waits for ever for a word in doubt behind its own"),
    (ARB, "|| behind || (say_q && empty)", "|| (say_q && empty)", "arb: the clock stands still while the other line shows a word in doubt behind this one"),
    (ARB, "wire         held    = (a_ahead && b_open && b_first) || (b_ahead && a_open && a_first) || stuck;", "wire         held    = (a_ahead && b_open) || (b_ahead && a_open) || stuck;", "arb: every new word in doubt starts the wait again (finding 36)"),
    (ARB, "(b_ahead && a_open && a_first) || stuck;", "(b_ahead && a_open && a_first);", "arb: two words in doubt wait for their lines for ever, although one was put off (finding 41)"),
    (ARB, "wire         stuck  = a_open && b_open && (a_put || b_put);", "wire         stuck  = a_open && b_open;", "arb: two words in doubt do not wait for their lines"),
    (ARB, "wire         stuck  = a_open && b_open && (a_put || b_put);", "wire         stuck  = a_open && b_open && a_put;", "arb: only line A's word counts as put off"),
    (ARB, "wire         s_tired = stuck && ((held_q && done) || a_press || b_press);", "wire         s_tired = stuck && (done || a_press || b_press);", "arb: a word that was put off gets no time of its own"),
    (ARB, "wire         s_tired = stuck && ((held_q && done) || a_press || b_press);", "wire         s_tired = stuck && held_q && done;", "arb: two words in doubt wait until a queue overflows"),
    (ARB, "wire         s_to_a  = a_first || (same && a_put);", "wire         s_to_a  = b_first || (same && a_put);", "arb: the larger one of two words in doubt is right"),
    (ARB, "wire         s_to_a  = a_first || (same && a_put);", "wire         s_to_a  = a_first || same;", "arb: with equal numbers always line A's word"),
    (ARB, "(!solo_q || done)", "1'b1", "arb: one line's heartbeat is believed without a wait"),
    (ARB, "a_solo <= a_say_rep && !b_seen && !b_live;", "a_solo <= !b_seen && !b_live;", "arb: one heartbeat of one line is enough"),
    (ARB, "b_solo <= b_say_rep && !a_seen && !a_live;", "b_solo <= b_say_rep;", "arb: line B's heartbeats count alone although line A lives"),
    (ARB, "if (a_live || b_live) {a_solo, b_solo} <= '0;", "if (a_live) b_solo <= 1'b0; else if (b_live) a_solo <= 1'b0;", "arb: a new number takes over the wait of the old one"),
    (ARB, "b_say_vld && (a_say_num == b_say_num)", "b_say_vld", "arb: two heartbeats need not say the same"),
    (TRU, "if (trust && !known[h_tag])", "if (trust)", "trust: a packet gets a second verdict"),
    (TRU, "says_no  = ~known & (", "says_no  = (", "trust: the line overrules the arbiter"),
    (TRU, "(w_all_yes ? chain : '0)", "'0", "trust: packets that were put off never turn out right"),
    (TRU, "(w_all_no  ? chain : '0)", "'0", "trust: packets that were put off never turn out wrong"),
    (TRU, "chain[last] <= 1'b1;", "chain <= newest;", "trust: only the last packet that was put off gets the verdict"),
    (TRU, "                chain[next] <= 1'b0;\n", "", "trust: a tag takes its place among those put off along to the next packet"),
    (TRU, "assign h_put  = h_pend && chain[h_tag];", "assign h_put  = 1'b0;", "trust: nobody is told that a packet was put off"),
    (TRU, "assign h_put  = h_pend && chain[h_tag];", "assign h_put  = h_pend;", "trust: every packet in doubt counts as put off"),
    # equivalent, by induction on both modules side by side: behind the verdict every packet of the chain is `known`, and only w_new takes that back, together with the bit in `chain`
    (TRU, "if (w_all_yes || w_all_no) chain       <= '0;\n            else if", "if", "trust: a packet stays among those put off behind the verdict (equivalent)"),
    (TRU, "$countones(says_no)", "|says_no", "trust: several wrong packets counted as one"),
    (TRU, "last = tag - 1'b1,", "last = tag,", "trust: the verdict goes to the next packet"),
    (TRU, "known[next] <= 1'b0;", "", "trust: a tag keeps the verdict of the packet that had it before"),
    (TRU, "if (empty)                first <= tag;\n            else if", "if", "trust: tags of packets that nobody reads are not given back"),
    (TRU, "assign full   = (next == first);", "assign full   = 1'b0;", "trust: a tag is given out twice"),
    (FRAME, "wire         sure   = (ahead == '0 && !prev_vld_q) ||", "wire         sure   = (ahead == '0 && !prev_vld_q) || !far ||", "framer, two lines: a number that is a little wrong is believed (finding 18)"),
    (FRAME, "wire         sure   = (ahead == '0 && !prev_vld_q) ||", "wire         sure   = (ahead == '0 && !prev_vld_q) || ahead[64] ||", "framer, two lines: a number that is too low is believed"),
    (FRAME, "if (agree && near_q) begin", "if (agree) begin", "framer, two lines: any larger number is a witness (finding 37)"),
    (FRAME, "w_keep <= hasm_q;", "w_no   <= hasm_q;", "framer, two lines: a packet between two long outages is thrown away"),
    (FRAME, "near_q  <= fits;", "near_q  <= cand_vld_q && (after[63:FAR_W+1] == '0);", "framer, two lines: a witness may be twice as far away"),
    (FRAME, "if (pnear_q) begin", "if (1'b0) begin", "framer, two lines: packets that wait get no verdict when the newest one is wrong"),
    (FRAME, "wire         sure   = (ahead == '0 && !prev_vld_q) ||", "wire         sure   = (ahead == '0) ||", "framer, two lines: the place where the line stood in front of its outages is not in doubt"),
    (FRAME, "if ((!old_q && !gap_q && !prev_vld_q) ||", "if ((!old_q && !gap_q) ||", "framer, two lines: a packet at that place throws away all that wait (finding 43)"),
    (FRAME, "|| (prev_vld_q && !old_q)) begin", ") begin", "framer, two lines: a heartbeat at that place is not looked at while packets wait"),
    (FRAME, "end else if (prev_vld_q && !ppast_q && !front_q) begin", "end else if (1'b0) begin", "framer, two lines: a packet in front of those that wait costs the newest one"),
    (FRAME, "end else if (prev_vld_q && !ppast_q && !front_q) begin", "end else if (prev_vld_q && !ppast_q) begin", "framer, two lines: two packets in front, and the first one waits with those behind it"),
    (FRAME, "                        w_keep  <= hasm_q;\n                        front_q <= 1'b1;", "                        w_no    <= hasm_q;\n                        front_q <= 1'b1;", "framer, two lines: the newest packet is wrong because one stands in front of those that wait"),
    (FRAME, "                        front_q <= 1'b1;\n", "", "framer, two lines: nobody remembers that a packet stands in front of those that wait"),
    (FRAME, "                            since_q <= wild_n_q;\n", "", "framer, two lines: the count of the packet before is kept when the newest one begins to wait"),
    (FRAME, "if (front_q ? ppast_q : past_q) since_q", "if (past_q) since_q", "framer, two lines: messages in front of those that wait counted as behind them"),
    (FRAME, "front_q <= front_q && !ppast_q && !pnear_q;", "front_q <= front_q;", "framer, two lines: a packet behind those that wait still counts as in front"),
    (FRAME, "|| (prev_vld_q && !ppast_q);", ";", "framer, two lines: any later packet confirms one in front of those that wait"),
    (FRAME, "!(front_q ? ppast_q : past_q));", "!past_q);", "framer, two lines: a hole counted again behind a packet in front"),
    (FRAME, "w_all_no   <= prev_vld_q && front_q;", "w_all_no   <= 1'b0;", "framer, two lines: two heartbeats in front leave those that wait undecided"),
    (FRAME, "(at_q && (news || hasm_q)) || pat_q) begin", "(at_q && (news || hasm_q))) begin", "framer, two lines: a packet that goes on behind one that waits stays in doubt"),
    (FRAME, "w_all_yes  <= prev_vld_q && (!front_q || pat_q);", "w_all_yes  <= prev_vld_q && pat_q;", "framer, two lines: an exact fit says nothing about those that wait"),
    (FRAME, "w_all_no   <= prev_vld_q && front_q && !pat_q;", "w_all_no   <= 1'b0;", "framer, two lines: the line goes on where it was, and those that wait stay undecided"),
    (FRAME, "w_rep <= 1'b1;\n                    w_all_yes  <= prev_vld_q && !front_q;", "w_rep <= 1'b1;\n                    w_all_yes  <= 1'b0;", "framer, two lines: a heartbeat for the second time decides nothing"),
    (FRAME, "prev_q     <= cand_q;", "prev_q     <= seq_e;", "framer, two lines: the wrong number is kept for the packet that waits"),
    (FRAME, "prev_q  <= cand_q;", "prev_q  <= prev_q;", "framer, two lines: the end of the newest packet is not kept when it waits with the others"),
    (FRAME, "|| (prev_vld_q && seq_q == prev_q && !p_in);", ";", "framer, two lines: a packet that goes on behind one that waits is in doubt"),
    (FRAME, "!at_q && !pnear_q;", "!at_q;", "framer, two lines: a packet just behind one that waits counted as far ahead"),
    (FRAME, "< wild_n_q);", "< '0);", "framer, two lines: messages under an impossible number say nothing about the packet in doubt"),
    (FRAME, "< since_q);", "< '0);", "framer, two lines: messages under a wrong number say nothing about those that wait"),
    (FRAME, "since_q <= more(hasm_q ? wild_n_q : since_q, n_all);", "since_q <= '0;", "framer, two lines: messages of the packet that puts another one off not counted"),
    (FRAME, "more(hasm_q ? wild_n_q : since_q, n_all)", "more(hasm_q ? '0 : since_q, n_all)", "framer, two lines: the count is lost when a packet is put off"),
    (FRAME, "if (front_q ? ppast_q : past_q) since_q <= more(since_q, n_all);", "", "framer, two lines: messages of a later wrong packet not counted"),
    (FRAME, "if (front_q ? ppast_q : past_q) since_q <= more(since_q, n_all);", "since_q <= more(since_q, n_all);", "framer, two lines: a repeat counted as more messages"),
    (FRAME, "                    since_q  <= more(since_q, n_all);\n", "", "framer, two lines: an impossible number behind a packet that waits not counted"),
    (FRAME, "                    wild_n_q   <= '0;\n", "", "framer, two lines: the count goes on behind the next packet"),
    (FRAME, "return (s[FAR_W+16:FAR_W] != '0) ? {1'b1, FAR_W'(0)} : s[FAR_W:0];", "return s[FAR_W:0];", "framer, two lines: the count comes round"),
    (FRAME, "past_q && !low_cand_q && !old_q", "past_q && !old_q", "framer, two lines: a number that is too low is confirmed by any later packet"),
    (FRAME, "low_cand_q <= old_q || (cand_vld_q && !past_q) ||", "low_cand_q <= old_q ||", "framer, two lines: a number inside the packet in doubt is confirmed by any later packet"),
    (FRAME, "wild_q  <= seq_q[63];", "wild_q  <= 1'b0;", "framer, two lines: a number of 2^63 and more counts as a heartbeat"),
    (FRAME, "far_q   <= !sure && (w_full || seq_q[63]);\n                    if (!sure && (w_full || seq_q[63])) many_q <= 1'b1;\n                    wild_q  <= seq_q[63];",
     "far_q   <= !sure && w_full;\n                    if (!sure && w_full) many_q <= 1'b1;\n                    wild_q  <= 1'b0;", "framer, two lines: numbers start again at 0 behind 2^64"),
    (FRAME, "w_no       <= hasm_q && !at_q;", "w_no       <= 1'b0;", "framer, two lines: a wrong number stays undecided"),
    (FRAME, "w_say      <= !news;", "w_say      <= 1'b0;", "framer, two lines: the first heartbeat does not start the count to two"),
    (FRAME, "cand_vld_q && !hasm_q;", "1'b0;", "framer, two lines: a heartbeat reports no loss (finding 17)"),
    (FRAME, "ev_dup    <= far_q ? 16'd0 : n_dup_q;\n            end else", "ev_dup    <= n_dup_q;\n            end else", "framer, two lines: messages of a packet that is not used counted as duplicates"),
    (FRAME, "ev_gap    <= gap_q && !wild_q && !(cand_vld_q && !(front_q ? ppast_q : past_q));", "ev_gap    <= gap_q && !wild_q && !at_q;", "framer, two lines: a hole counted again with a repeat"),
    (TOP, ".CMP(MW - TS_W)", ".CMP(MW)", "top: the time stamps of the two copies have to agree"),
    (TOP, "+ 32'(wrong_b) + 32'(fb_drop);", ";", "top: wrong numbers of line B not counted"),
    (RXC, "END_BAD = {1'b1, 1'b1,", "END_BAD = {1'b0, 1'b1,", "rx: a cut frame ends as a good one"),
    (RXC, "if (lose)                       skip_q <= !s_tlast;", "if (lose)                       skip_q <= 1'b0;", "rx: a frame goes on behind a hole"),
    (RXC, "end_q <= (lose && open_q) || (end_q && full);", "end_q <= 1'b0;", "rx: a cut frame has no end"),
    (RXC, "(lose && open_q) || (end_q && full);", "lose || (end_q && full);", "rx: an end for a frame that never began"),
    (RXC, "ovf <= lose;", "ovf <= lose && open_q;", "rx: frames left out as a whole not counted"),
    (RXC, "{s_tuser, s_tlast, s_tkeep, s_tdata}),", "{1'b0, s_tlast, s_tkeep, s_tdata}),", "rx: the MAC's verdict does not cross"),
    (RXC, ".rd_en(1'b1)", ".rd_en(!head[72])", "rx: stops at the end of a frame"),
    (ASYNC_FIFO, "out_q <= mem[rbin_n[AW-1:0]];", "out_q <= mem[rbin[AW-1:0]];", "rx: output register one word behind"),
    (TOP, ".s_tuser(sb_tuser), .ovf(cut_b)", ".s_tuser(1'b0), .ovf(cut_b)", "top: damaged frames of line B taken for good"),
    (TOP, ".rclk(clk_b), .rrst(rst_b)", ".rclk(clk_a), .rrst(rst_a)", "top: line B read with the clock of line A"),
    (TOP, ".a_num(ha_word[MW +: 64])", ".a_num(64'(ha_word[MW +: 16]))", "top: 16 bits of line A's number arrive"),
    (TOP, ".wr_commit(bf_commit), .wr_abort(bf_abort),", ".wr_commit(bf_commit || bf_abort), .wr_abort(1'b0),", "top: messages of a damaged frame of line B used"),
    (TOP, ".cfg_hold(cfg_ab_hold)", ".cfg_hold(16'd0)", "top: no wait: first copy wins and nothing is repaired (finding 11 of docs/AUDIT.md)"),
    (TOP, "pa_q <= ha_count >= (HQ_AW+1)'(PRESS);", "pa_q <= 1'b0;", "top: line A waits until its hold FIFO overflows"),
    (TOP, "localparam int HQ_AW = (AB != 0) ? MSGQ_AW + 1 : MSGQ_AW;", "localparam int HQ_AW = MSGQ_AW;", "top: hold FIFOs of two lines only half as deep"),
    (TOP, "+ 32'(eb_dup) + 32'(ab_old);", "+ 32'(eb_dup);", "top: copies thrown away by the arbiter not counted"),
    (TOP, "cnt_gap      <= cnt_gap      + 32'(ab_jump);", "cnt_gap      <= cnt_gap      + 32'(ev_gap);", "top: gaps of line A counted as gaps of the feed"),
    (TOP, "if (eb_gap)   cnt_ab_miss_b", "if (ev_gap)   cnt_ab_miss_b", "top: losses of line A counted for line B"),
    (TOP, ".ts_now(ts_now),\n            .m_valid(bf_valid)", ".ts_now('0),\n            .m_valid(bf_valid)", "top: messages of line B without a time stamp"),
    (FRAME, "if (sync2_q)      num_q <= gap_q ? seq_q : exp_q;", "if (sync2_q)      num_q <= seq_q;", "framer: packet that starts in front of the expected number: numbers too low"),
    (FRAME, "else if (m_valid) num_q <= num_q + 64'd1;", "else if (m_valid) num_q[15:0] <= num_q[15:0] + 16'd1;", "framer: number of a message counts with 16 bits"),
]
# The way back: answers of the exchange, position, and the exposure of the risk gate.
OXR, TRK = "mdp_ouch_rx.sv", "mdp_order_track.sv"
EXEC_MUTANTS = [
    (OXR, "s_tdata[47:32] == 16'h0008 && s_tdata[55:48] == 8'h45", "s_tdata[47:32] == 16'h0008", "rx: header length not looked at"),
    (OXR, "(s_tdata[47:32] & 16'hFF3F) == '0", "1'b1", "rx: fragments taken"),
    (OXR, "be32(s_tdata, 2) == cfg_ex_ip", "1'b1", "rx: any sender"),
    (OXR, "== cfg_my_ip &&", "== cfg_my_ip ||", "rx: address or ports are enough"),
    (OXR, "be32(s_tdata, 2) == {cfg_ex_port, cfg_my_port}", "be32(s_tdata, 2) == {cfg_my_port, cfg_ex_port}", "rx: ports the wrong way round"),
    (OXR, "(lane(s_tdata, 3'd2) == 8'h53 || lane(s_tdata, 3'd2) == 8'h45)", "1'b1", "rx: login packets taken for data"),
    (OXR, "if (s1_q) start_q <= num_q + 32'(eos_q);", "if (s1_q) start_q <= num_q;", "rx: end of the session one message short"),
    (OXR, "ahead_q <= !away[32] && away != '0;", "ahead_q <= 1'b0;", "rx: a packet behind a gap is used"),
    (OXR, "ahead_q <= !away[32] && away != '0;", "ahead_q <= away[31:0] != '0;", "rx: overlapping packet refused"),
    (OXR, "skip_q  <= away[32] ? -away[31:0] : '0;", "skip_q  <= '0;", "rx: repeated messages used again"),
    (OXR, "nxt     <= nxt + 32'(used);", "nxt     <= start_q + 32'(count_q);", "rx: an old packet turns the number back"),
    (OXR, "if (far_q > seen_q) begin", "if (1'b1) begin", "rx: an old packet hides a gap"),
    (OXR, "if (right_q && agree_q) seen_q <= far_q;", "", "rx: a wrong number is never taken back (finding 25 of docs/AUDIT.md)"),
    (OXR, "if (right_q && agree_q) seen_q <= far_q;", "if (right_q) seen_q <= far_q;", "rx: one heartbeat is enough to take a gap back"),
    (OXR, "if (right_q && agree_q) seen_q <= far_q;", "if (agree_q) seen_q <= far_q;", "rx: any packet takes a gap back"),
    (OXR, "if (right_q || (some_q && fits_q == '1)) agree_q <= 1'b1;", "if (right_q) agree_q <= 1'b1;", "rx: messages that were used never count against a wrong number"),
    (OXR, "if (right_q || (some_q && fits_q == '1)) agree_q <= 1'b1;", "agree_q <= 1'b1;", "rx: a repeat counts against a gap"),
    (OXR, "if (right_q || (some_q && fits_q == '1)) agree_q <= 1'b1;", "if (right_q || some_q) agree_q <= 1'b1;", "rx: one message that was used counts against a gap (finding 26)"),
    (OXR, "if (right_q || (some_q && fits_q == '1)) agree_q <= 1'b1;", "if (some_q && fits_q == '1) agree_q <= 1'b1;", "rx: a second heartbeat does not count"),
    (OXR, "if (some_q && fits_q != '1)              fits_q", "if (fits_q != '1)                        fits_q", "rx: repeats and old heartbeats counted as used packets"),
    # equivalent: the packet that takes the count round sets agree_q, and only what clears the count takes that back
    (OXR, "if (some_q && fits_q != '1)              fits_q", "if (some_q)                              fits_q", "rx: the count of used packets comes round (equivalent)"),
    (OXR, "                    fits_q  <= '0;\n", "", "rx: used packets from before a new gap counted against it"),
    (OXR, "parameter int FITS = 16", "parameter int FITS = 8", "rx: eight used packets are enough"),
    (OXR, "                    agree_q <= 1'b0;\n                    fits_q", "                    fits_q", "rx: what fitted before a new gap counts against it"),
    (OXR, "right_q  <= !ahead_q && skip_q == '0 && count_q == '0;", "right_q  <= !ahead_q && count_q == '0;", "rx: an old heartbeat counts as a right one"),
    (OXR, "right_q  <= !ahead_q && skip_q == '0 && count_q == '0;", "right_q  <= skip_q == '0 && count_q == '0;", "rx: a heartbeat behind a gap counts as a right one"),
    (OXR, "gap <= (seen_q > nxt);", "gap <= 1'b0;", "rx: gap not reported"),
    (OXR, "nxt <= cfg_first; seen_q", "nxt <= 32'd1; seen_q", "rx: start number ignored"),
    (OXR, "fin_ok_q <= !s_tuser && ", "fin_ok_q <= ", "rx: damaged frame used"),
    (OXR, "&& left_n == '0 && !infl_n", "&& !infl_n", "rx: blocks missing at the end not seen"),
    (OXR, "&& left_n == '0 && !infl_n", "&& left_n == '0", "rx: last message cut not seen"),
    (OXR, "len_n < MIN_LEN || len_n > MAX_LEN", "len_n < MIN_LEN", "rx: length without an upper limit"),
    (OXR, "len_n < MIN_LEN || len_n > MAX_LEN", "len_n > MAX_LEN", "rx: length without a lower limit"),
    (OXR, "pend_n = s_tkeep[7];", "pend_n = 1'b0;", "rx: length split over two beats lost"),
    (OXR, "len_n = {hi_q, lane(s_tdata, 3'd0)};", "len_n = {8'd0, lane(s_tdata, 3'd0)};", "rx: high byte of a split length lost"),
    (OXR, "(state_q == 8'h44) ? DEAD : ACC", "ACC", "rx: dead order taken for a live one"),
    (OXR, "if (act_q && here(rel_q, sl_q, 7'd64)) state_q", "if (act_q && here(rel_q, sl_q, 7'd63)) state_q", "rx: order state one byte early"),
    (OXR, "8'h47:   if (r_len == 16'd45) kind = EXE;", "8'h47:   rec = 1'b0;", "rx: executions with a reference price ignored"),
    (OXR, "8'h44:   if (r_len == 16'd38) kind = CXL;", "8'h44:   if (r_len == 16'd37) kind = CXL;", "rx: wrong length for AIQ cancels"),
    (OXR, "(r_type == 8'h41) ? sh_q[3:0] : sh_q[4:1]", "sh_q[4:1]", "rx: shares of an accepted order one byte early"),
    (OXR, "hexok = r_len >= 16'd23 && ", "hexok = ", "rx: token of the message before"),
    (OXR, "(tok_q[13:8] == cfg_tok_prefix)", "(tok_q[13:9] == cfg_tok_prefix[47:8])", "rx: last byte of the prefix not compared"),
    (OXR, "&& hexbad == '0;     ", ";     ", "rx: any eight characters are a number"),
    (OXR, "(tok_q[13:10] == cfg_tok_prefix[47:16]) && !ours;", "1'b0;", "rx: an order from before a reset not known as one (finding 24)"),
    (OXR, "(tok_q[13:10] == cfg_tok_prefix[47:16]) && !ours;", "!ours;", "rx: every foreign order taken for one from before a reset"),
    (OXR, "(tok_q[13:10] == cfg_tok_prefix[47:16]) && !ours;", "(tok_q[13:11] == cfg_tok_prefix[47:24]) && !ours;", "rx: three characters are enough for an order from before a reset"),
    (OXR, "c[6] ? c[3:0] + 4'd9 : c[3:0]", "c[3:0]", "rx: letters of the hex number read wrong"),
    (OXR, "wire          lost   = lost_q || (wr && count[AW]);", "wire          lost   = 1'b0;", "rx: a record without a place is lost silently"),
    (OXR, ".wr_commit(good), .wr_abort(fin_q && !good)", ".wr_commit(fin_q), .wr_abort(1'b0)", "rx: records of a bad packet come out"),
    (TRK, "ours_q && id_q != '0 && ", "ours_q && ", "track: order number 0 is known"),
    (TRK, "id_q <= sent_q && ", "", "track: an order that has not been sent is known"),
    (TRK, " && ((sent_q - id_q) >> AW) == '0;", ";", "track: an order that has left the ring is known"),
    (TRK, "((sent_q - id_q) >> AW) == '0;", "((sent_q - id_q) >> (AW - 1)) == '0;", "track: half of the ring"),
    (TRK, "known <= ours_q && ", "known <= ", "track: foreign token taken for ours"),
    (TRK, "(ours_q || old_q) &&", "ours_q &&", "track: a fill of an order from before a reset not reported"),
    (TRK, "CUT:       off = e.live;", "CUT:       off = '0;", "track: an order that never left stays open (finding 23)"),
    (TRK, "CUT:       off = e.live;", "CUT:       begin off = e.live; rel = off; end", "track: an order that never left gives its shares back"),
    (TRK, "else if (st == 2'd0) c_v <= 1'b0;", "else                 c_v <= 1'b0;", "track: an order that never left is forgotten while a record is worked on"),
    (TRK, "assign i_rd = (st == 2'd0) && !c_v;", "assign i_rd = (st == 2'd0);", "track: a record is lost behind an order that never left"),
    (TRK, "(sh_q[31:20] != '0) || ", "", "track: 20 bits of the shares compared"),
    (TRK, "off = e.live - sh_q[19:0]; rel = off;", "off = e.live - sh_q[19:0];", "track: shares that were not accepted are not released"),
    (TRK, "ACC:       if (!over) begin", "ACC:       begin", "track: accepted with more shares than sent"),
    (TRK, "DEAD, REJ: begin off = e.live; rel = off; end", "REJ:       begin off = e.live; rel = off; end", "track: dead order stays open"),
    (TRK, "EXE:       begin off = over ? e.live : sh_q[19:0]; bad = over; end", "EXE:       begin off = over ? e.live : sh_q[19:0]; rel = off; bad = over; end", "track: a fill releases exposure"),
    (TRK, "CXL:       begin off = over ? e.live : sh_q[19:0]; rel = off; bad = over; end", "CXL:       begin off = e.live; rel = off; bad = over; end", "track: a partial cancel takes all"),
    (TRK, "CXL:       begin off = over ? e.live : sh_q[19:0]; rel = off; bad = over; end", "CXL:       begin off = over ? e.live : sh_q[19:0]; rel = off; end", "track: too many shares cancelled not reported"),
    (TRK, "default:   bad = 1'b1;", "default:   bad = 1'b0;", "track: broken trade not reported"),
    (TRK, "fill = (k_q == EXE) ? sh_q : '0;", "fill = (k_q == EXE) ? 32'(off) : '0;", "track: position without the shares that were not open"),
    (TRK, "t_v && st != 2'd2 && !fin_q;", "t_v && st != 2'd2;", "track: a record and an order write at once"),
    (TRK, "t_v && st != 2'd2 && !fin_q;", "t_v && !fin_q;", "track: the place is given away between look and write"),
    (TRK, "else if (t_go) t_v <= 1'b0;", "else t_v <= 1'b0;", "track: an order that has to wait is lost"),
    (TRK, "{e.sym, e.ep, e.live - off}", "{e.sym, e.ep, e.live}", "track: shares of an order never go down"),
    (TRK, "{t_sym, t_ep, t_qty} :", "{t_sym, EP_W'(0), t_qty} :", "track: epoch not kept"),
    (TRK, "(ours_q || old_q) && (k_q == EXE || k_q == BRK || k_q == ERR)", "1'b0", "track: a fill of an unknown order not reported"),
    (TRK, "rel_v   <= wr && !rst && rel != '0;", "rel_v   <= fin_q && !rst && rel != '0;", "track: unknown orders release shares"),
    (BOOK, "exposure[i] <= base + inc - dec;", "exposure[i] <= base + inc;", "book: nothing comes back"),
    (BOOK, "exposure[i] <= base + inc - dec;", "exposure[i] <= back ? base - dec : base + inc;", "book: an order is not counted while shares come back"),
    (BOOK, "&& rl_ep == ep_q && !clr;", "&& !clr;", "book: shares from before a clear come off the new count"),
    (BOOK, "&& rl_ep == ep_q && !clr;", "&& rl_ep == ep_q;", "book: a release in the cycle of a clear"),
    (BOOK, "assign ep_now[i] = ep_q + EP_W'(clr && !last_q);", "assign ep_now[i] = ep_q;", "book: the epoch starts one cycle late (and never counts)"),
    (BOOK, "EP_W'(clr && !last_q);", "EP_W'(clr);", "book: the epoch comes round (finding 22)"),
    (BOOK, "back = rl_v && !last_q &&", "back = rl_v &&", "book: orders of the last epoch give their shares back"),
    (BOOK, "assign ord_ep = ep_now[ord_sym[SYM_W-1:0]];", "assign ord_ep = ep_now[0];", "book: epoch of stock 0 for all"),
    (BOOK, "rl_sym == SYM_W'(i) && rl_ep", "rl_ep", "book: a release counts for every stock"),
    (TOP, ".cfg_my_ip(cfg_src_ip), .cfg_ex_ip(cfg_dst_ip)", ".cfg_my_ip(cfg_dst_ip), .cfg_ex_ip(cfg_src_ip)", "top: addresses the wrong way round"),
    (TOP, ".cfg_first(cfg_ox_first)", ".cfg_first(32'd1)", "top: start number not connected"),
    (TOP, ".s_tuser(ox_tuser)", ".s_tuser(1'b0)", "top: the MAC's verdict on answers not connected"),
    (TOP, "else if (ox_rd && !ox_v)  ox_next", "else                      ox_next", "top: ox_next in front of what is booked (finding 27)"),
    (TOP, "else if (ox_rd && !ox_v)  ox_next", "else if (ox_rd)           ox_next", "top: ox_next goes up while records wait"),
    (TOP, "else if (ox_rd && !ox_v)  ox_next", "else if (!ox_v)           ox_next", "top: ox_next goes up while the last record is in work"),
    (TOP, "ox_next <= cfg_ox_first;", "ox_next <= 32'd1;", "top: ox_next starts at 1 whatever the host says"),
    (TOP, ".tx_ep(tx_req_word[72 +: EP_W])", ".tx_ep('0)", "top: epoch not connected"),
    (TOP, "localparam int EP_W = 13; ", "localparam int EP_W = 8; ", "top: 8 bits for the epoch"),
    (TOP, "else if (tx_first || tx_dropped) out_id", "else if (tx_first) out_id", "top: orders that never left not counted among those that leave"),
    (TOP, "else if (tx_first || tx_dropped) out_id", "else if (tx_dropped) out_id", "top: orders that left not counted among those that leave"),
    (TOP, ".cut_v(tx_dropped)", ".cut_v(1'b0)", "top: the tracker does not hear of orders that never left (finding 23)"),
    (TOP, ".i_old(ox_old)", ".i_old(1'b0)", "top: orders from before a reset not connected (finding 24)"),
    (TOP, ".tx_v(tx_take), .tx_id(tx_id)", ".tx_v(tx_take), .tx_id(tx_id + 32'd1)", "top: order entered under the next number"),
    (TOP, "assign rel_v = nrel_v && cfg_pos_en;", "assign rel_v = nrel_v;", "top: cannot be switched off"),
    (TOP, ".wr_en(nrel_v && cfg_pos_en)", ".wr_en(nrel_v)", "top: cannot be switched off with two clocks"),
    (TOP, ".rd_en(rel_v), .rd_data({rel_sym, rel_ep, rel_sh})", ".rd_en(1'b0), .rd_data({rel_sym, rel_ep, rel_sh})", "top: a release is never taken out of the crossing"),
    (TOP, "cnt_ox_unk   <= cnt_ox_unk   + 32'(ox_ev_unk);", "cnt_ox_unk   <= cnt_ox_unk;", "top: unknown orders not counted"),
]
# its assertions
INV_EXEC_MUTANTS = [
    (OXR, "nxt     <= nxt + 32'(used);", "nxt     <= start_q + 32'(count_q);", "an old packet turns the number back", "mdp_ouch_rx: the next number goes back"),
    (OXR, "wire          fresh  = !ahead_q && skip_q == '0;", "wire          fresh  = skip_q == '0;", "messages behind a gap are used", "mdp_ouch_rx: messages behind a gap are used"),
    (TRK, "EXE:       begin off = over ? e.live : sh_q[19:0]; bad = over; end", "EXE:       begin off = over ? e.live : sh_q[19:0]; rel = off; bad = over; end", "a fill releases exposure",
     "mdp_order_track: an execution releases shares"),
    (TRK, "{e.sym, e.ep, e.live - off}", "{e.sym, e.ep, e.live}", "shares of an order never go down", "mdp_order_track: open shares below 0"),
    (TOP, ".cut_id(out_id)", ".cut_id(out_id + 32'd8)", "a number that nobody has is cut", "mdp_order_track: an order that never left is not known"),
    (TOP, ".tx_v(tx_take), .tx_id(tx_id)", ".tx_v(tx_take), .tx_id(tx_id << 1)", "order numbers with holes", "mdp_order_track: a hole in the order numbers"),
    (BOOK, "&& rl_ep == ep_q && !clr;", "&& !clr;", "shares from before a clear come off the new count", "mdp_itch_book: more shares come back than were sent"),
    (TOP, ".rd_en(rel_v), .rd_data({rel_sym, rel_ep, rel_sh})", ".rd_en(1'b0), .rd_data({rel_sym, rel_ep, rel_sh})", "releases are lost in the crossing",
     "mdp_itch_top: a release is lost in the crossing|mdp_itch_book: more shares come back"),
]
EXEC_RUNS = [["TOP=ouchrx"], ["TOP=track"], ["TOP=exec", "ORD_AW=10"], ["TOP=exec", "ORD_AW=10", "ASYNC=1"]]

AB_SMALL = ["SYM_W=2", "ORD_AW=10"]                                   # clearing 1,024 sets instead of 4,096 after each reset

# suite -> (mutants, make arguments of each regression to run until one fails, strict: the pattern must occur exactly once)
SUITES = {
    "framer": (FRAMER_MUTANTS, [[]], False),
    "book": (BOOK_MUTANTS, [["TOP=book"], ["TOP=pipeline"]], False),
    "hazard": (HAZARD_MUTANTS, [["TOP=book"], ["TOP=pipeline"]], True),
    "halt": (HALT_MUTANTS, [["TOP=book"], ["TOP=pipeline"]], True),
    "ouch": (OUCH_MUTANTS, [["TOP=pipeline"]], True),
    "size": (SIZE_MUTANTS, [["TOP=book"], ["TOP=pipeline"]], True),
    "hist": (HIST_MUTANTS, [["TOP=hist"]], True),
    "inv-sfifo": (INV_SFIFO_MUTANTS, [["TOP=sfifo"]], True),
    "inv-fifo": (INV_FIFO_MUTANTS, [["TOP=fifo"]], True),
    "inv-pfifo": (INV_PFIFO_MUTANTS, [["TOP=pfifo"]], True),
    "inv-book": (INV_BOOK_MUTANTS, [["TOP=book"]], True),
    "inv-cdc": (INV_CDC_MUTANTS, [["TOP=pipeline", "ASYNC=1"]], True),
    "inv-pipe": (INV_PIPE_MUTANTS, [["TOP=pipeline"]], True),
    "inv-txfifo": (INV_TXFIFO_MUTANTS, [TX_TESTS], True),
    "txfifo": (TXFIFO_MUTANTS, [["TOP=txfifo"], TX_TESTS, ["TOP=pipeline"]], True),
    "ab": (AB_MUTANTS, [["TOP=arb"], ["TOP=trust"], ["TOP=rxcdc"], ["TOP=ab"] + AB_SMALL], True),
    "exec": (EXEC_MUTANTS, EXEC_RUNS, True),
    "inv-exec": (INV_EXEC_MUTANTS, EXEC_RUNS, True),
    "rtc": (RTC_MUTANTS, [["TOP=rtc"]], True),
    "fifo": (FIFO_MUTANTS, [["TOP=fifo"]], True),
    "pfifo": (PFIFO_MUTANTS, [["TOP=pfifo"]], True),
    "hold": (HOLD_MUTANTS, [["TOP=pipeline"]], True),
    "ts-framer": (TS_FRAMER_MUTANTS, [["TOP=frame"]], True),
    "ts-pipe": (TS_PIPE_MUTANTS, [["TOP=pipeline", "ASYNC=0"]], True),
    "cdc-pipe": (CDC_PIPE_MUTANTS, [["TOP=pipeline", "ASYNC=1"]], True),
}


TIMEOUT_S = int(os.environ.get("MUTATION_TIMEOUT", "1800"))


def run(suite, tb, expect=None):
    """Regressions of the suite one after the other; the first one with a failing test decides.
    expect: regular expression for the message of the assertion that has to stop the simulation."""
    if expect:
        for args in SUITES[suite][1]:
            try:
                out = subprocess.run(["make"] + args, cwd=tb, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=mut_env(),
                                     timeout=TIMEOUT_S).stdout
            except subprocess.TimeoutExpired:
                return None, f"no verdict within {TIMEOUT_S} s"
            if re.search(r"FATAL:.*(" + expect + ")", out):
                return (1, 0, 1), ""
            if not re.search(r"\btest_\w+ (passed|failed)", out):
                return None, out[-500:]                       # did not build: proves nothing
        return (1, 1, 0), ""
    total = [0, 0, 0]
    for args in SUITES[suite][1]:
        res, err = run_one(args, tb)
        if res is None:
            return None, err
        total = [a + b for a, b in zip(total, res)]
        if res[2]:
            break
    return tuple(total), ""


def mut_env():
    return dict(os.environ, ITCH_SEEDS="1,2", ITCH_FRAMES="800", BOOK_MSGS="4000")


def run_one(args, tb):
    env = mut_env()
    cmd = ["make"] + args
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
        expect = mut[4] if len(mut) == 5 else None
        fname, old, new, label = mut[:4] if len(mut) >= 4 else (mut[0], mut[1], None, mut[2])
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
        jobs.append((label, fname, src, expect))

    # The unmutated design has to pass under exactly these conditions, otherwise "a test failed" proves nothing.
    BASELINE = "unmutated design"
    jobs.insert(0, (BASELINE, "mdp_fifo.sv", backup["mdp_fifo.sv"], None))

    def one(job):
        """Build and run one mutant in its own copy of rtl/, model/ and tb_itch/; the repository is never modified."""
        label, fname, text, expect = job
        with tempfile.TemporaryDirectory(prefix="mut_") as d:
            for sub in ("rtl", "model", "tb_itch"):
                shutil.copytree(os.path.join(ROOT, sub), os.path.join(d, sub),
                                ignore=shutil.ignore_patterns("sim_build*", "__pycache__", "results.xml"))
            with open(os.path.join(d, "rtl", fname), "w") as f:
                f.write(text)
            return label, run(a.suite, os.path.join(d, "tb_itch"), expect)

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

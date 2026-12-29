#!/usr/bin/env python3
"""Does the random traffic of storm.cpp notice a wrong design on its own?  One fault at a time, planted in a temporary copy.

  faults.py rtl [-j N] [-k TEXT] [SUITE ...]     faults in the RTL: those of tb_itch/mutation_test.py, and those listed here for the order table (suite "table").  One clock,
                                                 assertions left out.  Those that the traffic does not notice: again with the assertions compiled in, and then
                                                 with the small order table.  Needs the builds fast, checked and small
  faults.py port [-j N] [-k TEXT]                faults in the C++ port, and which of them its own check (make -C baseline itch-check) finds
  faults.py model [-j N] [-k TEXT]               faults in the Python model

Exit code 0 only if every fault is found, or is listed in NOT_VISIBLE with the reason.
"""
import argparse
import collections
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
FAST = os.path.join(HERE, "build", "fast")
OBJECTS = ("storm.o", "verilated.o", "verilated_threads.o")          # of either build: everything that does not depend on the fault
PORT = os.path.join(ROOT, "baseline", "cpu_itch50.cpp")
MODEL = os.path.join(ROOT, "model")
SUITES = {"table": "", "hazard": "HAZARD_MUTANTS", "book": "BOOK_MUTANTS", "size": "SIZE_MUTANTS", "ouch": "OUCH_MUTANTS", "hold": "HOLD_MUTANTS", "pfifo": "PFIFO_MUTANTS"}
RTL = ("mdp_fifo.sv mdp_pkt_fifo.sv mdp_sync2.sv mdp_async_fifo.sv mdp_rst_sync.sv mdp_ptp_rtc.sv mdp_lat_stats.sv mdp_lat_hist.sv mdp_itch_unit.sv mdp_itch_frame.sv "
       "mdp_itch_book.sv mdp_ouch_tx.sv mdp_tx_fifo.sv mdp_rx_cdc.sv mdp_ab_trust.sv mdp_ab_arb.sv mdp_ouch_rx.sv mdp_order_track.sv mdp_itch_top.sv").split()
# Seeds and messages.  The first group finds nearly all and is built without optimisation, which takes the least time; the others are for what it misses.
QUICK = [(s, 12000) for s in (1, 2, 3)]
REST = [(s, 60000) for s in range(4, 16)]
SMALL = "-GSYM_W=1 -GORD_AW=8 -GTICK=1 -GORDQ_AW=3".split()                 # as in the Makefile: 1,024 orders fill it instead of 16,384, so all bits of counts and totals are used often
STAGES = [("traffic", "fast", ["+define+SYNTHESIS"], "-O0", QUICK), ("traffic", "fast", ["+define+SYNTHESIS"], "-O1", REST),
          ("assertion", "checked", ["--assert"], "-O1", QUICK + REST), ("small table", "small", ["--assert", *SMALL], "-O1", REST)]

# why this traffic cannot show some of the faults
KILL = "the kill switch is on or off for a whole episode, so no order ever waits when it comes on"
CLEAR = "nothing clears the exposure but a reset"
STAMP = "latencies are not compared"
LONG = "takes more than 128 messages in one frame, and 1,514 bytes hold 103"
NOT_VISIBLE = {
    "kill: queued orders wait instead of being discarded": KILL, "kill: transmitter still starts queued orders": KILL, "kill in the first beat counted as a discard": KILL,
    "short kill leaves stale orders in the queue": KILL, "book fires while the queue is being discarded": KILL,
    "risk: exposure never cleared": CLEAR, "risk: clearing one symbol clears all": CLEAR, "exposure of the upper symbols cannot be cleared": CLEAR,
    "egress stamp from the wrong bits": STAMP, "egress stamped a cycle late": STAMP,
    "losses of a damaged frame counted": LONG, "losses of a damaged frame counted with the next one": LONG, "loss of a frame's last message not counted": LONG,
    "last place never used": LONG, "places of hidden words not counted": LONG, "write while full overwrites a word": LONG, "lost word not reported": LONG,
    "lost word not reported when a read comes with it": LONG}

# Faults in the order table of four places per set (commit e813672), one for each rule: which place answers, what is forwarded from the three messages in front,
# where a new order goes, when it is refused.  They were written for this test, from the RTL and docs/ITCH50.md.
BOOK = "mdp_itch_book.sv"
TABLE_FAULTS = [(BOOK, [(old, new)], label) for old, new, label in (
    # the answer of the block RAM
    ("(ord_q.tag[KEY_W-1:0] == k_tag[KEY_W-1:0])", "(ord_q.tag[KEY_W-1:1] == k_tag[KEY_W-1:1])", "key: lowest bit not compared"),
    ("(ord_q.tag[KEY_W-1:0] == k_tag[KEY_W-1:0])", "(ord_q.tag[KEY_W-2:0] == k_tag[KEY_W-2:0])", "key: highest bit not compared"),
    ("assign q_key[w]  = ord_q.vld && (", "assign q_key[w]  = (", "key: an order that has left still answers"),
    ("(ord_q.tag[TAG_W-1:KEY_W] == k_tag[TAG_W-1:KEY_W])", "(ord_q.tag[TAG_W-1:KEY_W+1] == k_tag[TAG_W-1:KEY_W+1])", "lowest bit above the key not compared"),
    ("(ord_q.tag[TAG_W-1:KEY_W] == k_tag[TAG_W-1:KEY_W])", "(ord_q.tag[TAG_W-2:KEY_W] == k_tag[TAG_W-2:KEY_W])", "highest bit of the reference not compared"),
    ("(l_ent.vld && l_ent.tag == k_tag) : |(q_key & q_tag))", "(l_ent.vld && l_ent.tag == k_tag) : ((|q_key) && (|q_tag)))", "key found in one place, the bits above it in another"),
    ("(l_ent.rem != r_shs_r) : |(q_key & q_ne))", "(l_ent.rem != r_shs_r) : |q_ne)", "is anything left of the order: asked of all four places"),
    ("m_way  |= {WAY_W{q_key[i]}} & WAY_W'(i);", "m_way  |= {WAY_W{q_key[i]}} & WAY_W'(i & 1);", "an order in place 2 or 3 is changed in place 0 or 1"),
    # what the messages in front have done to the order, d messages ahead
    ("wire               f_a = a_ok && k_a;", "wire               f_a = 1'b0;", "entry, d=1: not forwarded"),
    ("wire               f_a = a_ok && k_a;", "wire               f_a = a_v && k_a;", "entry, d=1: forwarded from a refused message"),
    ("wire               f_w = s_w  && (", "wire               f_w = 1'b0 && (", "entry, d=2: not forwarded"),
    ("wire               f_l = s_l  && (", "wire               f_l = 1'b0 && (", "entry, d=3: not forwarded"),
    ("wire               s_w = w_v && (w_idx == k_idx);", "wire               s_w = (w_idx == k_idx);", "d=2: forwarded from a refused message"),
    ("wire               s_l = l_v && (l_idx == k_idx);", "wire               s_l = (l_idx == k_idx);", "d=3: forwarded from a refused message"),
    ("wire               s_a = (a_idx == k_idx);", "wire               s_a = (a_idx[ORD_AW-1:1] == k_idx[ORD_AW-1:1]);", "d=1: lowest bit of the set ignored"),
    ("wire               s_a = (a_idx == k_idx);", "wire               s_a = (a_idx[ORD_AW-2:0] == k_idx[ORD_AW-2:0]);", "d=1: highest bit of the set ignored"),
    ("w_v && (w_idx == k_idx)", "w_v && (w_idx[ORD_AW-1:1] == k_idx[ORD_AW-1:1])", "d=2: lowest bit of the set ignored"),
    ("l_v && (l_idx == k_idx)", "l_v && (l_idx[ORD_AW-1:1] == k_idx[ORD_AW-1:1])", "d=3: lowest bit of the set ignored"),
    ("s_a && (a_tag[KEY_W-1:0] == k_tag[KEY_W-1:0])", "s_a && (a_tag[KEY_W-1:1] == k_tag[KEY_W-1:1])", "d=1: lowest bit of the key ignored"),
    ("s_a && (a_tag[KEY_W-1:0] == k_tag[KEY_W-1:0])", "s_a && (a_tag == k_tag)", "d=1: another order with the same key not seen"),
    ("(w_ent.tag[KEY_W-1:0] == k_tag[KEY_W-1:0])", "(w_ent.tag == k_tag)", "d=2: another order with the same key not seen"),
    ("(l_ent.tag[KEY_W-1:0] == k_tag[KEY_W-1:0])", "(l_ent.tag == k_tag)", "d=3: another order with the same key not seen"),
    ("assign o_old = f_w ? w_ent : (f_l ? l_ent : m_ent);", "assign o_old = f_l ? l_ent : (f_w ? w_ent : m_ent);", "entry: d=3 wins over d=2"),
    ("assign o_ent = f_a ? a_ent : o_old;", "assign o_ent = (f_w || f_l) ? o_old : (f_a ? a_ent : o_old);", "entry: d=2 and d=3 win over d=1"),
    ("wire               hit_a = a_ent.vld && (a_tag == k_tag);", "wire               hit_a = (a_tag == k_tag);", "d=1: an order that has just left still answers"),
    ("wire               hit_a = a_ent.vld && (a_tag == k_tag);", "wire               hit_a = a_ent.vld;", "d=1: only the key is compared"),
    ("(w_ent.vld && w_ent.tag == k_tag)", "(w_ent.tag == k_tag)", "d=2: an order that has just left still answers"),
    ("(w_ent.vld && w_ent.tag == k_tag)", "w_ent.vld", "d=2: only the key is compared"),
    ("(l_ent.vld && l_ent.tag == k_tag)", "(l_ent.tag == k_tag)", "d=3: an order that has just left still answers"),
    ("(l_ent.vld && l_ent.tag == k_tag)", "l_ent.vld", "d=3: only the key is compared"),
    ("e_hit     <= f_a ? hit_a : hit_o;", "e_hit     <= hit_a || hit_o;", "an order that d=1 has taken out is found further back"),
    ("{1'b0, f_w ? w_ent.rem : l_ent.rem}", "{1'b0, l_ent.rem}", "remaining shares: d=2 taken from d=3"),
    ("{1'b0, f_w ? w_ent.rem : l_ent.rem}", "{1'b0, w_ent.rem}", "remaining shares: d=3 taken from d=2"),
    ("wire               f_q  = !f_a && !f_w && !f_l;", "wire               f_q  = !f_a && !f_w;", "remaining shares: d=3 mixed with the block RAM"),
    ("x_ne      <= f_a ? (a_ent.rem != r_shs_r) : ne_o;", "x_ne      <= ne_o;", "is anything left of the order: d=1 not asked"),
    ("ne_o  = f_w ? (w_ent.rem != r_shs_r) : (f_l ?", "ne_o  = 1'b0 ? (w_ent.rem != r_shs_r) : (f_l ?", "is anything left of the order: d=2 not asked"),
    ("a_ent.vld  = part ? x_ne : !a_sub;", "a_ent.vld  = part ? 1'b1 : !a_sub;", "a wholly executed order keeps its place"),
    # a place for a new order
    ("(s_w && w_way == WAY_W'(i)) ? w_ent.vld :", "(1'b0 && w_way == WAY_W'(i)) ? w_ent.vld :", "place: d=2 not seen"),
    ("((s_l && l_way == WAY_W'(i)) ? l_ent.vld : q_vld[i])", "q_vld[i]", "place: d=3 not seen"),
    ("u0[i] = (s_w && w_way == WAY_W'(i)) ? w_ent.vld : ((s_l && l_way == WAY_W'(i)) ? l_ent.vld : q_vld[i]);",
     "u0[i] = (s_l && l_way == WAY_W'(i)) ? l_ent.vld : ((s_w && w_way == WAY_W'(i)) ? w_ent.vld : q_vld[i]);", "place: d=3 wins over d=2"),
    ("u1[i] = (s_a && a_way == WAY_W'(i)) ? a_ent.vld : u0[i];", "u1[i] = u0[i];", "place: d=1 not seen"),
    ("u1[i] = (s_a && a_way == WAY_W'(i)) ? a_ent.vld : u0[i];", "u1[i] = u0[i] || (s_a && a_way == WAY_W'(i) && a_ent.vld);", "place: one that d=1 gives back is not used"),
    ("u1[i] = (s_a && a_way == WAY_W'(i)) ? a_ent.vld : u0[i];", "u1[i] = (s_a && a_way == WAY_W'(i)) ? 1'b0 : u0[i];", "place: one that d=1 takes is given away again"),
    ("a_way <= a_ok ? free_way(u1) : free_way(u0);", "a_way <= free_way(u1);", "place: a refused message in front counts"),
    ("a_way <= a_ok ? free_way(u1) : free_way(u0);", "a_way <= free_way(u0);", "place: chosen without the message in front"),
    ("a_way <= f_a ? a_way : (f_w ? w_way : (f_l ? l_way : m_way));", "a_way <= f_w ? w_way : (f_l ? l_way : m_way);", "place of an order that changes: d=1 not asked"),
    ("a_way <= f_a ? a_way : (f_w ? w_way : (f_l ? l_way : m_way));", "a_way <= f_a ? a_way : (f_l ? l_way : m_way);", "place of an order that changes: d=2 not asked"),
    ("a_way <= f_a ? a_way : (f_w ? w_way : (f_l ? l_way : m_way));", "a_way <= f_a ? a_way : (f_w ? w_way : m_way);", "place of an order that changes: d=3 not asked"),
    ("l_way <= w_way;", "l_way <= a_way;", "place of the last write: that of the next message"),
    # when a new order is refused
    ("occ_0 = o_old.vld || (&u0);", "occ_0 = o_old.vld;", "full set not noticed"),
    ("(k_a ? a_ent.vld : o_old.vld) || (&u1);", "(k_a ? a_ent.vld : o_old.vld);", "full set not noticed behind an accepted message"),
    ("(k_a ? a_ent.vld : o_old.vld) || (&u1);", "(k_a ? a_ent.vld : o_old.vld) || (&u0);", "full set: the message in front not counted"),
    ("(k_a ? a_ent.vld : o_old.vld) || (&u1);", "(k_a ? 1'b0 : o_old.vld) || (&u1);", "key taken by the message in front not noticed"),
    ("(k_a ? a_ent.vld : o_old.vld) || (&u1);", "((k_a && a_ent.vld) || o_old.vld) || (&u1);", "key given back by the message in front still blocks"),
    ("e_occ     <= a_ok ? occ_1 : occ_0;", "e_occ     <= occ_1;", "refusal: a refused message in front counts"),
    ("e_occ     <= a_ok ? occ_1 : occ_0;", "e_occ     <= occ_0;", "refusal: the message in front does not count"),
    ("else if (e_occ)     begin dec_drop = 1'b1; dec_reason = e_hit ? R_DUP_REF : R_COLLISION; end", "else if (e_occ)     begin dec_drop = 1'b1; dec_reason = R_COLLISION; end", "Add: used reference reported as a collision"),
    ("wire        occ_new  = occ_1;", "wire        occ_new  = occ_0;", "Replace: its old order still blocks the new one"),
    ("dec_reason = R_COLLISION; dec_new = 1'b1; end", "dec_reason = R_COLLISION; end", "Replace: used reference reported as a collision"),
    # reading and writing
    ("k_ref <= dx_first ? r_ref2 : in_data[199:136];", "k_ref <= dx_first ? {r_ref2[63:ORD_AW], k_ref[ORD_AW-1:0]} : in_data[199:136];", "Replace: new order looked up in the set of the old one"),
    ("dx_first ? r_ref2[ORD_AW-1:0] : in_idx;", "in_idx;", "Replace: set of the new order never read"),
    ("init_busy | (w_v && w_way == WAY_W'(w));", "init_busy | w_v;", "every write goes to all four places"),
    ("init_busy | (w_v && w_way == WAY_W'(w));", "(init_busy && w != N_WAY - 1) | (w_v && w_way == WAY_W'(w));", "the last place of a set is not cleared after a reset"),
    # widths
    ("localparam int LQ_W   = 32 + OC_W;", "localparam int LQ_W   = 32 + ORD_AW;", "level total: room for one order per set only"),
    ("localparam int OC_W   = ORD_AW + WAY_W;", "localparam int OC_W   = ORD_AW;", "order count and level total: room for one order per set only"),
    ("localparam int KEY_W  = 12;", "localparam int KEY_W  = 11;", "key of 11 bits: more orders refused than documented"),
)]
PORT_FAULTS = [
    ("else if (((o.ref ^ ref) & KEY) == 0) return o.ref == ref ? R_DUP_REF : R_COLLISION;", "else if (o.ref == ref) return R_DUP_REF;", "two orders with the same low 24 bits stored"),
    ("return o.ref == ref ? R_DUP_REF : R_COLLISION;", "return uint32_t(o.ref) == uint32_t(ref) ? R_DUP_REF : R_COLLISION;", "used reference: only 32 bits compared"),
    ("return o.ref == ref ? R_DUP_REF : R_COLLISION;", "return R_COLLISION;", "used reference reported as a collision"),
    ("if (o.valid && o.ref == ref) return &o;", "if (o.valid && uint32_t(o.ref) == uint32_t(ref)) return &o;", "an order is found by 32 bits of its reference"),
    ("if (o.valid && o.ref == ref) return &o;", "if (o.valid && ((o.ref ^ ref) & KEY) == 0) return &o;", "an order is found by the low 24 bits of its reference"),
    ("if (!o.valid || &o == gone) to = &o;", "if (!o.valid) to = &o;", "Replace: the old order still blocks its place and its key"),
    ("if (!o.valid || &o == gone) to = &o;", "if (&o == gone) continue;\n            if (!o.valid) to = &o;", "Replace: the new order does not get the place of the old one"),
    ("return to ? 0 : R_COLLISION;", "if (!to) to = &tbl_[ref % N_SET][0];\n        return 0;", "full set: a new order overwrites the first one"),
    ("constexpr int N_SET = 4096, N_WAY = 4;", "constexpr int N_SET = 4096, N_WAY = 3;", "three places per set"),
    ("constexpr uint64_t KEY = (1ull << 24) - 1;", "constexpr uint64_t KEY = (1ull << 23) - 1;", "key of 11 bits"),
    ("if (why) drop(why, s);\n        const uint8_t sym", "if (why) return drop(why, s);\n        const uint8_t sym", "Replace: the old order stays if the new one is refused, finding 7 of docs/AUDIT.md"),
    ("if (why) drop(why, s);\n        const uint8_t sym", "const uint8_t sym", "Replace: refused new order not reported when the old one goes"),
    ("lv < 0 ? uint8_t(R_BAD_PRICE) : shs == 0 ? uint8_t(R_BAD_QTY)", "shs == 0 ? uint8_t(R_BAD_QTY) : lv < 0 ? uint8_t(R_BAD_PRICE)", "Replace: order of the reasons"),
    ("const int lv = level_of(px, o->sym);", "const int lv = level_of(px, 0);", "Replace: price looked up in the window of the first stock"),
    ("const int lv = level_of(px, unsigned(sym));", "const int lv = level_of(px, 0);", "Add: price looked up in the window of the first stock"),
    ("ap <= c_.buy_px[sym]", "ap <= c_.buy_px[0]", "one threshold for all stocks"),
    ("px < c_.col_lo[sym] ||", "px < c_.col_lo[0] ||", "one lower collar for all stocks"),
    ("!(c_.x_guard && bv && bp >= ap)", "!(c_.x_guard && bv && bp > ap)", "guard: a locked book does not stop the order"),
    ("!(c_.x_guard && bv && bp >= ap)", "true", "guard: never holds an order back"),
    ("lvl_[sym][sd][olv] -= o->rem;", "lvl_[sym][sd][olv] -= shs;", "Replace takes the new size off the old level"),
    ("uint64_t lvl_[N_SYM][2][N_LVL];", "uint32_t lvl_[N_SYM][2][N_LVL];", "level total of 32 bits: the bug that RTL, C++ and model shared until 2026-12-22"),
    ("if (o.rem == 0) o.valid = 0;", "if (all) o.valid = 0;", "a fully executed order stays"),
    ("const uint32_t delta = (all || shs >= o.rem) ? o.rem : shs;", "const uint32_t delta = all ? o.rem : shs;", "executing more than is left not limited"),
    ("if (c_.watch[i] == stock) { sym = i; break; }", "if (c_.watch[i] == stock) sym = i;", "stock listed twice: the last entry counts"),
    ("return lv < uint32_t(N_LVL) ? int(lv) : -1;", "return lv < uint32_t(N_LVL) - 1 ? int(lv) : -1;", "highest level refused"),
    ("sp > SIG_MAX_SPREAD ||", "sp >= SIG_MAX_SPREAD ||", "microprice: spread of 31 ticks gives no signal"),
    ("((a + b) >> SIG_QW)", "((a | b) >> SIG_QW)", "microprice: limit on each size, not on the sum"),
    ("return 16 * uint64_t(sp) * a <= uint64_t(c_.sig_edge) * (a + b);", "return 16 * uint64_t(sp) * a < uint64_t(c_.sig_edge) * (a + b);", "microprice: equality does not fire"),
    ("(uint64_t(exposure_[sym]) + c_.qty > c_.max_exp ? 4 : 0)", "(uint64_t(exposure_[sym]) + c_.qty >= c_.max_exp ? 4 : 0)", "exposure limit off by one"),
    ("(uint64_t(exposure_[sym]) + c_.qty > c_.max_exp ? 4 : 0)", "(exposure_[sym] + c_.qty > c_.max_exp ? 4 : 0)", "exposure sum of 32 bits"),
    ("px > std::min(c_.col_hi[sym], OUCH_MAX_PX) ? 2 : 0)", "px > c_.col_hi[sym] ? 2 : 0)", "price limit of OUCH not enforced"),
    ("fired_[sym] = true;  // a refused order uses up the trigger as well\n            if (const uint8_t why = risk(sym, ap)) {", "if (const uint8_t why = risk(sym, ap)) {", "a refused order does not use up the trigger"),
    ("exposure_[sym] += c_.qty;", "exposure_[0] += c_.qty;", "one exposure for all stocks"),
]
MODEL_FAULTS = [
    ("if o is not None and o[0] != gone:", "if o is not None:", "Replace: the old order still blocks its key"),
    ("        lv = self._level(px, sym)\n        why = R_BAD_PRICE", "        lv = self._level(px, 0)\n        why = R_BAD_PRICE", "Replace: price looked up in the window of the first stock"),
    ("        if self.cfg.x_guard and bv and bp >= ap:", "        if self.cfg.x_guard and bv and bp > ap:", "guard: a locked book does not stop the order"),
    ("cond = bool(self.cfg.en and self.trading[sym] and av and ap <= at(self.cfg.buy_px, sym))", "cond = bool(self.cfg.en and self.trading[sym] and av and ap <= at(self.cfg.buy_px, 0))", "one threshold for all stocks"),
    ("left = gone is not None and gone % N_SET == ref % N_SET", "left = False", "Replace: the old order still blocks its place"),
    ("left = gone is not None and gone % N_SET == ref % N_SET", "left = gone is not None", "Replace: an order that leaves another set makes room, too"),
    ("return R_DUP_REF if o[0] == ref else R_COLLISION", "return R_COLLISION", "used reference reported as a collision"),
    ("- left == N_WAY else None", "- left == N_WAY - 1 else None", "three places per set"),
    ("        self.used[ref % N_SET] -= 1\n", "", "a place is never given back"),
    ("            self._drop(why)\n        self.lvl[(sym, sd, olv)] -= rem", "            return self._drop(why)\n        self.lvl[(sym, sd, olv)] -= rem",
     "Replace: the old order stays if the new one is refused, finding 7 of docs/AUDIT.md"),
    ("        if why is None:\n            self._store(new, sym, sd, lv, shs)", "        if lv is not None and shs:\n            self._store(new, sym, sd, lv, shs)", "Replace: a refused new order is stored"),
    ("return e if (e is not None and e[0] == ref) else None", "return e", "an order is found by the low 24 bits of its reference"),
    ("delta = rem if (shs is None or shs >= rem) else shs", "delta = rem if (shs is None or shs > rem + 1) else shs", "executing one share too many not limited"),
    ("self.lvl[(sym, sd, lv)] = self.lvl.get((sym, sd, lv), 0) + shs", "self.lvl[(sym, sd, lv)] = (self.lvl.get((sym, sd, lv), 0) + shs) & 0xFFFFFFFF",
     "level total of 32 bits: the bug that RTL, C++ and model shared until 2026-12-22"),
    ("a + b >= 1 << SIG_QW", "a + b > 1 << SIG_QW", "microprice: sum of exactly 2^24 accepted"),
    ("self.exposure[sym] + c.qty > c.max_exp", "self.exposure[sym] + c.qty >= c.max_exp", "exposure limit off by one"),
    ("            self.fired[sym] = True              # a refused order uses up the trigger: it must not fire later\n            why = self.risk(sym, ap)\n            if why:",
     "            why = self.risk(sym, ap)\n            self.fired[sym] = not why\n            if why:", "a refused order does not use up the trigger"),
]


def call(cmd, cwd=None, timeout=600, env=None):
    try:
        return subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired as e:
        return subprocess.CompletedProcess(cmd, 124, (e.stdout or b"").decode(errors="replace") + "\ntimeout", "")


def planted(src, pairs, label, once=True):
    for old, new in pairs:
        if src.count(old) != 1 if once else old not in src:
            sys.exit(f"[ERROR] {label}: pattern found {src.count(old)} times: {old[:70]!r}")
        src = src.replace(old, new, 1)
    return src


# ------------------------------------------------------------------------------------------------ RTL
def rtl_faults(names):
    spec = importlib.util.spec_from_file_location("mutation_test", os.path.join(ROOT, "tb_itch", "mutation_test.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    seen = {}
    for name in names:
        for m in TABLE_FAULTS if name == "table" else getattr(mod, SUITES[name]):
            pairs, label = (m[1], m[-1]) if isinstance(m[1], list) else ([(m[1], m[2])], m[3])
            text = planted(open(os.path.join(ROOT, "rtl", m[0]), encoding="utf-8").read(), pairs, label, once=name != "book")
            seen.setdefault(text, (name, label, m[0], text))    # some lists share a fault
    return list(seen.values())


def rtl_one(common, inc, fault):
    """(suite, label, which run found it or None, message)"""
    name, label, file, text = fault
    with tempfile.TemporaryDirectory(prefix="storm_") as d:
        for f in RTL:
            os.symlink(os.path.join(common, f), os.path.join(d, f))
        if file:
            os.unlink(os.path.join(d, file))
            with open(os.path.join(d, file), "w", encoding="utf-8") as fh:
                fh.write(text)
        for stage, build, options, opt, runs in STAGES:
            if not os.path.isdir(os.path.join(d, build)):
                p = call(["verilator", "--cc", "-O3", "-Wno-fatal", "--x-initial", "unique", *options, "--top-module", "mdp_itch_top", "--Mdir", build, *RTL], d)
                if p.returncode:
                    return name, label, "ERROR", p.stdout[-600:]
                with open(os.path.join(d, "one.cpp"), "w") as fh:     # everything that depends on the changed design, in one compiler run
                    fh.write("".join(f'#include "{f}"\n' for f in sorted(os.listdir(os.path.join(d, build))) if f.endswith(".cpp")))
            p = call(["g++", opt, "-w", "-std=c++20", "-DVERILATOR=1", "-DVM_COVERAGE=0", "-DVM_SC=0", "-DVM_TIMING=0", "-DVM_TRACE=0", "-DVM_TRACE_FST=0", "-DVM_TRACE_VCD=0", "-DVM_TRACE_SAIF=0",
                      f"-I{build}", f"-I{inc}", f"-I{inc}/vltstd", "one.cpp", *[f"{common}/{build}/{o}" for o in OBJECTS], "-o", "storm", "-lpthread"], d)
            if p.returncode:
                return name, label, "ERROR", p.stdout[-600:]
            for seed, messages in runs:
                p = call([os.path.join(d, "storm"), "run", str(seed), str(messages)])
                if p.returncode == 1 and "FAIL" in p.stdout:
                    return name, label, stage if build == "small" else "traffic", p.stdout[p.stdout.find("FAIL"):].splitlines()[0]
                if p.returncode and "--assert" in options and (hit := re.search(r"mdp_\w+: [^\n]+", p.stdout)):
                    return name, label, "assertion", f"{build}, seed {seed}: {hit[0]}"
                if p.returncode:
                    return name, label, "ERROR", f"seed {seed}: exit code {p.returncode}\n{p.stdout[-600:]}"
    return name, label, None, ""


# ------------------------------------------------------------------------------------------------ C++ port and model
def traffic(out, jobs):
    """Episodes written by the unchanged design, which RTL, port and reference agree on: 960,000 messages, about as many as the model gets from storm.py."""
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    with ThreadPoolExecutor(jobs) as pool:
        for p in pool.map(lambda s: call([os.path.join(FAST, "storm"), "run", str(s), "20000", os.path.join(out, str(s))]), range(101, 149)):
            if p.returncode:
                sys.exit(f"[ERROR] {p.stdout[-600:]}")
    return sorted(os.path.join(out, s, e) for s in os.listdir(out) for e in os.listdir(os.path.join(out, s)))


def port_one(folders, vectors, fault):
    old, new, label = fault
    with tempfile.TemporaryDirectory(prefix="storm_") as d:
        with open(os.path.join(d, "p.cpp"), "w", encoding="utf-8") as fh:
            fh.write(planted(open(PORT, encoding="utf-8").read(), [(old, new)] if old else [], label))
        p = call(["g++", "-std=c++20", "-O1", "-w", "-o", "p", "p.cpp"], d)
        if p.returncode:
            return "port", label, "ERROR", p.stdout[-600:]
        own = next((c for v in vectors if (c := call([os.path.join(d, "p"), "--check", v])).returncode), None)
        if old and own is None:
            own = "NOT found by the port's own check"
        elif not old and own:
            return "port", label, "ERROR", "the port's own check fails: " + own.stdout[-300:]
        else:
            own = "found by the port's own check as well"
        hits, first = 0, ""
        for f in folders:
            q = call([os.path.join(d, "p"), "--check", f])
            if q.returncode:
                hits += 1
                first = first or " ".join(q.stdout.split())[:110]
        return "port", label, "traffic" if hits else None, f"{own}; by {hits} of {len(folders)} episodes: {first}"


def model_one(folders, _, fault):
    old, new, label = fault
    with tempfile.TemporaryDirectory(prefix="storm_") as d:
        for f in os.listdir(MODEL):
            if f.endswith(".py"):
                shutil.copy(os.path.join(MODEL, f), d)
        if old:
            text = planted(open(os.path.join(MODEL, "itch50.py"), encoding="utf-8").read(), [(old, new)], label, once=False)
            with open(os.path.join(d, "itch50.py"), "w", encoding="utf-8") as fh:
                fh.write(text)
        for i, f in enumerate(folders):
            p = call([sys.executable, "-B", os.path.join(HERE, "storm.py"), "--model", f], env=dict(os.environ, MODEL_DIR=d))
            if p.returncode:
                return "model", label, "traffic" if "FAIL model" in p.stdout else "ERROR", f"in episode {i + 1} of {len(folders)}: {p.stdout.strip()[-200:]}"
    return "model", label, None, ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("part", choices=("rtl", "port", "model"))
    ap.add_argument("suites", nargs="*", default=list(SUITES))
    ap.add_argument("-j", type=int, default=max(1, (os.cpu_count() or 4) // 2))
    ap.add_argument("-k", default="", help="only faults whose name matches this regular expression")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="stormcommon_") as common:
        if a.part == "rtl":
            for f in RTL:
                shutil.copy(os.path.join(ROOT, "rtl", f), common)
            for build in {s[1] for s in STAGES}:
                os.mkdir(os.path.join(common, build))
                for o in OBJECTS:
                    shutil.copy(os.path.join(HERE, "build", build, o), os.path.join(common, build))
            inc = call(["verilator", "--getenv", "VERILATOR_ROOT"]).stdout.strip() + "/include"
            jobs = [("", "unchanged", "", "")] + [f for f in rtl_faults(a.suites) if re.search(a.k, f[1])]
            work = lambda f: rtl_one(common, inc, f)
        else:
            folders = traffic(os.path.join(HERE, "out", f"faults-{a.part}"), a.j)
            vectors = []
            if a.part == "port":
                sets = re.findall(r"^\tpython3 gen_itch_vectors.py *(.*)$", open(os.path.join(ROOT, "baseline", "Makefile"), encoding="utf-8").read(), re.M)     # those of make itch-check
                vectors = [os.path.join(common, f"vectors{i}") for i in range(len(sets))]
                with ThreadPoolExecutor(a.j) as pool:
                    for p in pool.map(lambda v, s: call([sys.executable, "-B", os.path.join(ROOT, "baseline", "gen_itch_vectors.py"), *re.sub(r"--out \S+", "", s).split(), "--out", v]), vectors, sets):
                        if p.returncode:
                            sys.exit(p.stdout[-600:])
            jobs = [("", "", "unchanged")] + [f for f in (PORT_FAULTS if a.part == "port" else MODEL_FAULTS) if re.search(a.k, f[2])]
            work = lambda f: (port_one if a.part == "port" else model_one)(folders, vectors, f)
        found, unseen, errors, late = collections.Counter(), [], 0, 0
        with ThreadPoolExecutor(a.j) as pool:
            for fut in as_completed([pool.submit(work, j) for j in jobs]):
                name, label, by, msg = fut.result()
                if label == "unchanged":
                    if by:
                        print(f"[INVALID] the unchanged design fails: {msg}")
                        pool.shutdown(cancel_futures=True)
                        return 2
                    print("[ok] unchanged: no difference", flush=True)
                elif by == "ERROR":
                    errors += 1
                    print(f"[ERROR] {name}, {label}: {msg}", flush=True)
                elif by:
                    found[by] += 1
                    late += bool(re.search(r"RTL: .*cycles late$", msg))
                    print(f"[found, {by}] {name}, {label}: {msg}", flush=True)
                else:
                    unseen.append(label)
                    print(f"[not found] {name}, {label}" + (f"  (expected: {NOT_VISIBLE[label]})" if label in NOT_VISIBLE else ""), flush=True)
    n = sum(found.values())
    print(f"{n} of {n + len(unseen)} faults found ({', '.join(f'{k} {v}' for k, v in found.items())})" + (f", {late} of them because a result came in the wrong cycle" if late else "")
          + f"; {len(unseen)} not found, {sum(u in NOT_VISIBLE for u in unseen)} of them as expected; {errors} errors")
    return 1 if errors or set(unseen) - set(NOT_VISIBLE) else 0


if __name__ == "__main__":
    sys.exit(main())

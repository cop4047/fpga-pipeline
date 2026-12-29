"""One fault at a time, planted in a copy of the design: prove.py faults.  "found" means that the proof that is there for it does not go through: the solver shows
a state in which a stated fact breaks.  A fault that is not found is printed, and the exit code is 1 unless it is listed in SAME with the reason why it changes nothing.
"""
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

import prove as P

F, K, A, B = "rtl/mdp_fifo.sv", "rtl/mdp_pkt_fifo.sv", "rtl/mdp_async_fifo.sv", P.BOOK
M, X = "rtl/mdp_ab_arb.sv", "rtl/mdp_rx_cdc.sv"
ARB, RX, ASYNC_OUT = P.CHECK["ab_arb"], P.CHECK["rx_cdc"], P.CHECK["async_fifo 74x16"]
FIFO, PKT, ASYNC = (P.CHECK[n] for n in ("fifo 8x8", "pkt_fifo 8x8", "async_fifo 4x4"))
ORDERS, SUMS, ROWS = (P.CHECK[f"book_{n}"] for n in ("orders small", "sums small", "rows small 0"))
BASE, STEP, SPLIT = ("base",), ("step",), ("split",)

# (name, proof, file, old text, new text, parts of the proof to ask)
FAULTS = [
    ("fifo: no forward into the head register", FIFO, F, "if (push && (wp[AW-1:0] == rp_n)) head <= wr_data;\n        else                            head", "head", BASE),
    ("fifo: full one word late", FIFO, F, "wire push = wr_en && !full;", "wire push = wr_en;", BASE),
    ("fifo: write counted while full", FIFO, F, "if (full) ovf <= 1'b1;\n                else      wp", "if (full) ovf <= 1'b1;\n                wp", BASE),
    ("fifo: read while empty", FIFO, F, "wire pop  = rd_en && !empty;", "wire pop  = rd_en;", BASE),
    ("fifo: drop not reported", FIFO, F, "ovf <= 1'b1;", "ovf <= 1'b0;", BASE),
    ("fifo: head looks at the old pointer", FIFO, F, "pop ? rp_p1[AW-1:0] : rp[AW-1:0]", "rp[AW-1:0]", BASE),
    ("pkt: hidden word offered", PKT, K, "assign rd_valid = vis_q || (wr_commit && (any_q || wr_en));", "assign rd_valid = any_q || (wr_commit && wr_en);", BASE),
    ("pkt: last word of a packet not offered with the verdict", PKT, K, "(wr_commit && (any_q || wr_en))", "(wr_commit && any_q)", BASE),
    ("pkt: abort keeps the places", PKT, K, "wp    <= wr_abort ? cp : wp_n;", "wp    <= wp_n;", BASE),
    ("pkt: abort leaves the flag", PKT, K, "any_q <= wr_abort ? vis_n : any_n;", "any_q <= any_n;", BASE),
    ("pkt: abort forgets good words", PKT, K, "any_q <= wr_abort ? vis_n : any_n;", "any_q <= wr_abort ? 1'b0 : any_n;", BASE),
    ("pkt: commit without the word of its cycle", PKT, K, "if (wr_commit) cp <= wp_n;", "if (wr_commit) cp <= wp;", BASE),
    ("pkt: word that went straight through stored as well", PKT, K, "wire push = put && !(take && !any_q);", "wire push = put;", BASE),
    ("pkt: second word not kept", PKT, K, "if (is_2nd) nxt  <= wr_data;", "", BASE),
    ("pkt: second word not forwarded into the head", PKT, K, "head <= is_2nd ? wr_data : nxt;", "head <= nxt;", BASE),
    ("pkt: third word not forwarded", PKT, K, "nxt  <= is_3rd ? wr_data : third;", "nxt  <= third;", BASE),
    ("pkt: last good word not noticed", PKT, K, "vis_q && !(pop && rp_p1 == cp)", "vis_q && !(pop && rp_p1 == wp)", BASE),
    ("async: binary write pointer crosses", ASYNC, A, "wgray <= wgray_n;", "wgray <= wbin_n;", BASE),
    ("async: full compares one bit", ASYNC, A, "{~rgray_w[AW:AW-1], rgray_w[AW-2:0]}", "{~rgray_w[AW], rgray_w[AW-1:0]}", BASE),
    ("async: empty from the present pointer", ASYNC, A, "rempty  <= (rgray_n == wgray_r);", "rempty  <= (rgray_r == wgray_r);", BASE),
    ("async: full from the present pointer", ASYNC, A, "wfull <= (wgray_n ==", "wfull <= (wgray ==", BASE),
    ("async: write while full", ASYNC, A, "wire         do_wr   = wr_en && !wfull;", "wire         do_wr   = wr_en;", BASE),
    ("async: read pointer not reset", ASYNC, A, "            rgray_r <= '0;\n            rempty  <= 1'b1;", "            rempty  <= 1'b1;", BASE),
    ("async: empty after a reset is 0", ASYNC, A, "rempty  <= 1'b1;", "rempty  <= 1'b0;", BASE),
    ("out: register loaded from the present address", ASYNC_OUT, A, "out_q <= mem[rbin_n[AW-1:0]]", "out_q <= mem[rbin[AW-1:0]]", STEP),
    ("out: register loaded while empty only", ASYNC_OUT, A, "if (rgray_n != wgray_r) out_q", "if (rempty) out_q", STEP),
    ("arb: A's copy thrown away one too early", ARB, M, "(a_num < exp_q)", "(a_num <= exp_q)", BASE),
    ("arb: what A has lost is taken from A all the same", ARB, M, "a_hit ? a_data : b_data", "a_valid ? a_data : b_data", BASE),
    ("arb: jump to the later one", ARB, M, "wire         to_a    = a_ahead && (!b_ahead || a_first);", "wire         to_a    = a_ahead && (!b_ahead || !a_first);", BASE),
    ("arb: jump over a line that works through old copies", ARB, M, "b_ahead && ((!a_valid && done)", "b_ahead && ((!a_ahead && !o_valid && done)", BASE),
    ("arb: a blocked reader is not waited for", ARB, M, "assign a_rd    = a_old || (a_hit && o_rd);", "assign a_rd    = a_old || a_hit;", BASE),
    ("arb: wait one cycle too long", ARB, M, "(wait_q >= cfg_hold)", "(wait_q > cfg_hold)", BASE),
    ("arb: the wait does not start again", ARB, M, "if (take || jump || jump_s ||", "if (jump || jump_s ||", STEP),
    ("arb: an undecided word is handed over", ARB, M, "wire b_use = b_valid && !b_pend && !b_dead;", "wire b_use = b_valid && !b_dead;", BASE),
    ("arb: a wrong word blocks its line", ARB, M, "(b_dead || (b_num < exp_q))", "(b_num < exp_q)", BASE),
    ("arb: twins need not say the same", ARB, M, "a_trust   <= use_a || (a_open && b_open && same &&", "a_trust   <= use_a || (a_open && b_open &&", BASE),
    ("arb: a word in doubt in front is jumped over", ARB, M, "(a_tired && !use_b)", "a_tired", BASE),
    ("arb: a heartbeat is believed while a message waits", ARB, M, "say_q && empty && (!solo_q || done)", "say_q && (!solo_q || done)", BASE),
    ("arb: a lone heartbeat does not wait", ARB, M, "(!solo_q || done)", "1'b1", BASE),
    ("arb: both lines count alone", ARB, M, "if (a_live || b_live) {a_solo, b_solo} <= '0;", "", STEP),
    ("rx: a cut frame ends as a good one", RX, X, "END_BAD = {1'b1, 1'b1,", "END_BAD = {1'b0, 1'b1,", BASE),
    ("rx: a frame goes on behind a hole", RX, X, "if (lose)                       skip_q <= !s_tlast;", "if (lose)                       skip_q <= 1'b0;", BASE),
    ("rx: a cut frame has no end", RX, X, "end_q <= (lose && open_q) || (end_q && full);", "end_q <= 1'b0;", BASE),
    ("rx: the end is forgotten while there is no place", RX, X, "(lose && open_q) || (end_q && full)", "(lose && open_q)", BASE),
    ("orders: RD not forwarded", ORDERS, B, "wire               f_a = a_ok && k_a;", "wire               f_a = 1'b0;", STEP),
    ("orders: RD forwarded although refused", ORDERS, B, "wire               f_a = a_ok && k_a;", "wire               f_a = k_a;", STEP),
    ("orders: WR not forwarded", ORDERS, B, "wire               f_w = s_w  &&", "wire               f_w = 1'b0 &&", STEP),
    ("orders: last write not forwarded", ORDERS, B, "wire               s_l = l_v &&", "wire               s_l = 1'b0 &&", STEP),
    ("orders: the older write wins", ORDERS, B, "assign o_old = f_w ? w_ent : (f_l ? l_ent : m_ent);", "assign o_old = f_l ? l_ent : (f_w ? w_ent : m_ent);", STEP),
    ("orders: subtraction from the older write", ORDERS, B, "{1'b0, f_w ? w_ent.rem : l_ent.rem}", "{1'b0, f_l ? l_ent.rem : w_ent.rem}", STEP),
    ("orders: key instead of reference in RD", ORDERS, B, "a_ent.vld && (a_tag == k_tag)", "a_ent.vld", STEP),
    ("orders: place of WR not taken over", ORDERS, B, "(f_w ? w_way : (f_l ? l_way : m_way))", "(f_l ? l_way : m_way)", STEP),
    ("orders: place in WR looks free", ORDERS, B, "(s_w && w_way == WAY_W'(i)) ? w_ent.vld :", "", STEP),
    ("orders: place in RD looks free", ORDERS, B, "(s_a && a_way == WAY_W'(i)) ? a_ent.vld : u0[i]", "u0[i]", STEP),
    ("orders: replaced order still in the way", ORDERS, B, "(k_a ? a_ent.vld : o_old.vld) || (&u1)", "o_old.vld || (&u1)", STEP),
    ("orders: second step of a replace always goes", ORDERS, B, "a_v && (a_ph ? w_half :", "a_v && (a_ph ? 1'b1 :", STEP),
    ("sums: level total not forwarded", SUMS, B, "lvl_rd <= f_lvl ? new_q : bk_rd[t_ix];", "lvl_rd <= bk_rd[t_ix];", STEP),
    ("sums: level count not forwarded", SUMS, B, "lvl_ct <= f_lvl ? new_ct : bc_rd[t_ix];", "lvl_ct <= bc_rd[t_ix];", STEP),
    ("sums: forwarded from the other side", SUMS, B, "wire              f_lvl  = f_side &&", "wire              f_lvl  = f_sym &&", STEP),
    ("sums: count moves with a part of an order", SUMS, B, "assign          new_ct  = cnt_upd(lvl_ct, w_sub, w_ord);", "assign          new_ct  = cnt_upd(lvl_ct, w_sub, 1'b1);", STEP),
    ("rows: second best not taken from the third", ROWS, B, "(from3 ? k3_lvl : q2_lvl));\n    wire [LQ_W-1:0]   t2_sz", "q2_lvl);\n    wire [LQ_W-1:0]   t2_sz", SPLIT),
    ("rows: second best with its old size", ROWS, B, "wire              nq     = f_side && eq2 && !from3;", "wire              nq     = 1'b0;", SPLIT),
    ("rows: total with the old second best", ROWS, B, "(from3 ? tot_3 : (nq ? tot_w : tot_2))", "(from3 ? tot_3 : tot_2)", SPLIT),
    ("rows: total of the step before not kept", ROWS, B, "tot_g = from1 ? k_tot :", "tot_g = from1 ? tot_2 :", SPLIT),
    ("rows: spread to the old second best", ROWS, B, "(fromw ? spr_2w : (from3 ? spr_23 : spr_22))", "(fromw ? spr_2w : spr_22)", SPLIT),
    ("rows: third best not forwarded", ROWS, B, "k3_lvl <= f_side ? u3_lvl : q3_lvl;", "k3_lvl <= q3_lvl;", SPLIT),
    ("rows: occupancy not forwarded", ROWS, B, "k_mask <= f_side ? u_mask :", "k_mask <= f_side ? k_mask :", SPLIT),
    ("rows: best level not forwarded", ROWS, B, "old_bl = f_sym ? n_bid_lvl : rb1_lvl", "old_bl = rb1_lvl", SPLIT),
    ("rows: fifth best may be the fourth", ROWS, B, "k_mask[i] && (LVL_W'(i) > k4_lvl)", "k_mask[i] && (LVL_W'(i) >= k4_lvl)", SPLIT),
    ("rows: size of the fourth not fetched", ROWS, B, "c3_sz[g]  <= up3 ? bk_s4[g]  : s3_sz;", "c3_sz[g]  <= s3_sz;", SPLIT),
]
SAME = {}                                                                        # name: why the design does the same with it


def run(jobs, only):
    todo = [f for f in FAULTS if re.search(only, f[0])]
    src = os.path.join(P.BUILD, "faults")
    t0 = time.time()

    def one(fault):
        name, proof, file, old, new, kinds = fault
        t, tag = time.time(), "fault " + re.sub(r"\W+", "_", name)
        text = open(os.path.join(P.ROOT, file), encoding="utf-8").read()
        if text.count(old) != 1:
            return name, "the text to replace is there %d times" % text.count(old), 0
        d = os.path.join(src, re.sub(r"\W+", "_", name))
        for f in proof[1]:
            os.makedirs(os.path.dirname(os.path.join(d, f)), exist_ok=True)
            body = open(os.path.join(P.ROOT, f), encoding="utf-8").read()
            open(os.path.join(d, f), "w", encoding="utf-8").write(body.replace(old, new) if f == file else body)
        if kinds == BASE:                                                        # the FIFOs: from the reset on, and only by what the ports have to do
            body = open(os.path.join(P.HERE, proof[2]), encoding="utf-8").read()
            ports = "ports.sv"
            open(os.path.join(d, ports), "w", encoding="utf-8").write(re.sub(r"(?m)^ +[ir]_\w+: +assert .*\n", "", body))
            proof = (proof[0], proof[1], os.path.join(d, ports), *proof[3:])
        out = P.build(tag, proof, d)
        verdict, text = None, ""
        for kind, solver, steps, limit in proof[4]:
            if kind in kinds:
                verdict, text = P.part(out, kind, solver, steps, limit, 2, stop=True)
        res = "found" if verdict is False else "NOT FOUND" if verdict else "no answer"
        if res == "NOT FOUND" and name in SAME:
            res = "changes nothing"
        print(f"{res:15} {time.time() - t:5.0f} s  {name}: {text[:110]}", flush=True)
        return name, res, time.time() - t

    with ThreadPoolExecutor(max(1, jobs // 2)) as pool:
        res = list(pool.map(one, todo))
    for name, r, _ in res:
        if r.startswith("the text"):
            print(f"{name}: {r}")
    n = sum(r == "found" for _, r, _ in res)
    print(f"{n} of {len(res)} faults found, {sum(r == 'changes nothing' for _, r, _ in res)} change nothing, {time.time() - t0:.0f} s")
    return 0 if all(r in ("found", "changes nothing") for _, r, _ in res) else 1

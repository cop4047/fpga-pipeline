// mdp_itch_book, cached book: after every step the four best levels of each side, their sizes and counts, the size total and the spread are those of the
// level RAM, although up to two steps are under way and nothing ever waits.
//
// The reference is the level RAM and the list of its occupied levels, best first, found by a plain search.
//
// Assumed about the step in RD: what must be true of a level because its total and count are sums over the orders in the table (book_sums.sv), of which each
// has at least one share, and because the step does what step_ok says (book_orders.sv).  No solver has to believe more than this:
//   S1  a sum is at least as large as each of its parts, larger if there is another part, and equal if there is none
//   S2  a level without orders has the total 0, and the largest possible total still fits (2^OC_W orders of 2^32 - 1 shares)
module book_rows_props
`include "book_dut.svh"
    localparam int TQ_W = 24;
    localparam logic [SYM_W-1:0] sym = SYM_W'(WATCH);           // the stock that is watched

    // ---- the level RAM and the occupancy bits of the stock.  [0] bid, [1] ask
    qty_t             mem [2][N_LVL];
    cnt_t             cnt [2][N_LVL];
    logic [N_LVL-1:0] occ [2];                                 // by the total, not by the design's occupancy bits
    for (genvar s = 0; s < 2; s++) begin : g_mem
        for (genvar l = 0; l < N_LVL; l++) begin : g_l
            assign mem[s][l] = dut.g_bank[2*WATCH + s].mem[l];
            assign cnt[s][l] = dut.g_bank[2*WATCH + s].cmem[l];
            assign occ[s][l] = mem[s][l] != '0;
        end
    end

    // the same RAM read at a level that is itself a signal: the levels of the steps in RD and WR, the three best ones and the new best one
    localparam int NA = 6;
    lvl_t at [2][NA];
    qty_t rq [2][NA];
    cnt_t rc [2][NA];
    for (genvar s = 0; s < 2; s++) begin : g_at
        assign at[s][0] = dut.a_lvl;
        assign at[s][1] = dut.w_lvl;
        assign at[s][2] = dut.c1_lvl[2*WATCH + s];
        assign at[s][3] = dut.c2_lvl[2*WATCH + s];
        assign at[s][4] = dut.c3_lvl[2*WATCH + s];
        assign at[s][5] = s == 0 ? dut.n_bid_lvl : dut.n_ask_lvl;
        for (genvar k = 0; k < NA; k++) begin : g_k
            assign rq[s][k] = dut.g_bank[2*WATCH + s].mem[at[s][k]];
            assign rc[s][k] = dut.g_bank[2*WATCH + s].cmem[at[s][k]];
        end
    end

    // ---- S1 and S2 for the step in RD, on the level as the step in WR will leave it
    wire  a_here = dut.a_ok && dut.a_sym == sym;
    wire  w_here = dut.w_v  && dut.w_sym == sym;
    wire  w_same = w_here && dut.w_side == dut.a_side && dut.w_lvl == dut.a_lvl;
    wire qty_t w_d = qty_t'(dut.w_delta), a_all = qty_t'(dut.a_delta), a_d = qty_t'(dut.d_c);
    qty_t            t;                                        // total and number of orders in front of the step
    logic [OC_W-1:0] n;
    always_comb begin
        t = rq[dut.a_side][0];
        n = rc[dut.a_side][0].n;
        if (w_same) begin
            t = dut.w_sub ? t - w_d : t + w_d;
            if (dut.w_ord) n = dut.w_sub ? n - 1'b1 : n + 1'b1;
        end
        if (a_here) begin
            assume (a_d != '0 && (dut.ord_c ? a_d == a_all : a_d < a_all) && (dut.a_sub || dut.ord_c));                // step_ok
            if (dut.a_sub) assume (n == OC_W'(1) ? t == a_all : t > a_all);                                             // S1
            else           assume ((n == '0) == (t == '0) && {1'b0, t} + {1'b0, a_all} < (LQ_W+1)'(1) << LQ_W);         // S2
        end
    end

    // ---- the levels of a side, best first
    typedef struct packed {
        logic v;
        lvl_t l;
    } best_t;
    function automatic best_t best_of(input logic [N_LVL-1:0] m, input logic side);
        best_of = '0;
        for (int i = 0; i < N_LVL; i++) if (m[i] && (!side || !best_of.v)) best_of = {1'b1, lvl_t'(i)};
    endfunction
    function automatic logic [N_LVL-1:0] less(input logic [N_LVL-1:0] m, input best_t b);
        return b.v ? m & ~(N_LVL'(1) << b.l) : m;
    endfunction
    function automatic logic [4*(LVL_W+1)-1:0] four(input logic [N_LVL-1:0] m, input logic side);
        best_t e1, e2, e3, e4;
        logic [N_LVL-1:0] r;
        e1 = best_of(m, side); r = less(m, e1);
        e2 = best_of(r, side); r = less(r, e2);
        e3 = best_of(r, side); r = less(r, e3);
        e4 = best_of(r, side);
        return {e1, e2, e3, e4};
    endfunction
    best_t e [2][1:4];
    always_comb for (int s = 0; s < 2; s++) {e[s][1], e[s][2], e[s][3], e[s][4]} = four(occ[s], s[0]);

    // the same after the step in WR
    qty_t new_t;
    cnt_t new_c;
    logic [N_LVL-1:0] nocc [2];
    best_t            f [2];
    always_comb begin
        new_t = dut.w_sub ? rq[dut.w_side][1] - w_d : rq[dut.w_side][1] + w_d;
        new_c = rc[dut.w_side][1];
        if (dut.w_ord) new_c.n = dut.w_sub ? new_c.n - 1'b1 : new_c.n + 1'b1;
        new_c.one = new_c.n == OC_W'(1);
        nocc = occ;
        nocc[dut.w_side][dut.w_lvl] = new_t != '0;
        for (int s = 0; s < 2; s++) f[s] = best_of(nocc[s], s[0]);
    end
    function automatic qty_t size_after(input logic s, input lvl_t l);
        return (s == dut.w_side && l == dut.w_lvl) ? new_t : mem[s][l];
    endfunction
    function automatic cnt_t count_after(input logic s, input lvl_t l);
        return (s == dut.w_side && l == dut.w_lvl) ? new_c : cnt[s][l];
    endfunction

    wire run = !first && !rst && !dut.init_busy;
    for (genvar s = 0; s < 2; s++) begin : g_side
        wire [SYM_W:0] g = {sym, s[0]};
        // the cache is what the search finds
        always_comb if (run) begin
            a_c1:  assert (dut.c1_vld[g] == e[s][1].v && (!e[s][1].v || (dut.c1_lvl[g] == e[s][1].l)));
            a_c2:  assert (dut.c2_vld[g] == e[s][2].v && (!e[s][2].v || (dut.c2_lvl[g] == e[s][2].l)));
            a_c3:  assert (dut.c3_vld[g] == e[s][3].v && (!e[s][3].v || (dut.c3_lvl[g] == e[s][3].l)));
            a_c4:  assert (dut.c4_vld[g] == e[s][4].v && (!e[s][4].v || dut.c4_lvl[g] == e[s][4].l));
            a_occ: assert (dut.mask[g] == occ[s]);
        end
        for (genvar l = 0; l < N_LVL; l++) begin : g_l
            always_comb if (run)
                i_cnt: assert (cnt[s][l].one == (cnt[s][l].n == OC_W'(1)) && (occ[s][l] || cnt[s][l] == '0));
        end
    end
    // the same without a search, for the induction: valid ones first, in order, occupied, and every other occupied level is behind them
    function automatic logic ahead(input logic side, input lvl_t l, o);
        return side ? l < o : l > o;
    endfunction
    for (genvar s = 0; s < 2; s++) begin : g_rel
        wire [SYM_W:0]    g = {sym, s[0]};
        wire [N_LVL-1:0]  m = dut.mask[g];
        wire              v1 = dut.c1_vld[g], v2 = dut.c2_vld[g], v3 = dut.c3_vld[g], v4 = dut.c4_vld[g];
        wire lvl_t        l1 = dut.c1_lvl[g], l2 = dut.c2_lvl[g], l3 = dut.c3_lvl[g], l4 = dut.c4_lvl[g];
        wire              nv = s == 0 ? dut.n_bid_vld : dut.n_ask_vld;
        wire lvl_t        nl = s == 0 ? dut.n_bid_lvl : dut.n_ask_lvl;
        always_comb if (run) begin
            i_occ:  assert (m == occ[s]);
            i_ord:  assert ((v1 || !v2) && (v2 || !v3) && (v3 || !v4) && (!v2 || ahead(s[0], l1, l2)) && (!v3 || ahead(s[0], l2, l3)) && (!v4 || ahead(s[0], l3, l4)));
            i_in:   assert ((!v1 || m[l1]) && (!v2 || m[l2]) && (!v3 || m[l3]) && (!v4 || m[l4]));
            i_sz1:  assert (!v1 || (dut.c1_sz[g] == rq[s][2] && dut.c1_ct[g] == rc[s][2]));
            i_sz2:  assert (!v2 || (dut.c2_sz[g] == rq[s][3] && dut.c2_ct[g] == rc[s][3]));
            i_sz3:  assert (!v3 || (dut.c3_sz[g] == rq[s][4] && dut.c3_ct[g] == rc[s][4]));
            if (w_here) i_nin: assert (!nv || nocc[s][nl]);
            if (w_here) i_nsz: assert (!nv || (s == 0 ? {dut.n_bid_sz, dut.n_bid_ct} : {dut.n_ask_sz, dut.n_ask_ct}) == ((s[0] == dut.w_side && nl == dut.w_lvl) ? {new_t, new_c} : {rq[s][5], rc[s][5]}));
        end
        // the facts below for the levels of the steps in RD and WR, so that the solver need not find out which of the N_LVL copies it has to look at
        for (genvar k = 0; k < 2; k++) begin : g_at
            wire lvl_t l = at[s][k];
            wire       o = (s[0] == dut.w_side && l == dut.w_lvl) ? new_t != '0 : m[l];          // occupied after the step in WR
            always_comb if (run) begin
                j_occ:  assert (m[l] == (rq[s][k] != '0) && rc[s][k].one == (rc[s][k].n == OC_W'(1)) && (m[l] || rc[s][k] == '0));
                j_rest: assert (!m[l] || (v1 && l1 == l) || (v2 && l2 == l) || (v3 && l3 == l) || (v4 && (l4 == l || ahead(s[0], l4, l))));
                if (w_here) j_nrest: assert (!o || (nv && (nl == l || ahead(s[0], nl, l))));
            end
        end
        for (genvar l = 0; l < N_LVL; l++) begin : g_l
            always_comb if (run) begin
                i_rest: assert (!m[l] || (v1 && l1 == l) || (v2 && l2 == l) || (v3 && l3 == l) || (v4 && (l4 == l || ahead(s[0], l4, lvl_t'(l)))));
                if (w_here) i_nrest: assert (!nocc[s][l] || (nv && (nl == l || ahead(s[0], nl, lvl_t'(l)))));
            end
        end
    end
    // what the trigger sees in WR: the book after this step
    always_comb if (run && w_here) begin
        a_bid:   assert (dut.n_bid_vld == f[0].v && (!f[0].v || (dut.n_bid_lvl == f[0].l && dut.n_bid_sz == size_after(1'b0, f[0].l) && dut.n_bid_ct == count_after(1'b0, f[0].l))));
        a_ask:   assert (dut.n_ask_vld == f[1].v && (!f[1].v || (dut.n_ask_lvl == f[1].l && dut.n_ask_sz == size_after(1'b1, f[1].l) && dut.n_ask_ct == count_after(1'b1, f[1].l))));
        i_total: assert (!(dut.n_bid_vld && dut.n_ask_vld) || dut.n_tot == TQ_W'(dut.n_bid_sz) + TQ_W'(dut.n_ask_sz));
        i_spr:   assert (!(dut.n_bid_vld && dut.n_ask_vld) || dut.n_spr == {1'b0, dut.n_ask_lvl} - {1'b0, dut.n_bid_lvl});
        j_newq:  assert (dut.new_q == new_t && dut.new_ct == new_c && dut.lvl_nz == (new_t != '0));
        j_step:  assert (w_d != '0 && (dut.w_sub ? rq[dut.w_side][1] >= w_d : dut.w_ord));
        i_level: assert (dut.lvl_rd == rq[dut.w_side][1] && dut.lvl_ct == rc[dut.w_side][1] && (new_t != '0 || new_c == '0));
    end
    // what WR was told about its own step, against the row it was given
    always_comb if (run && w_here) begin
        i_better: assert (dut.w_better == (!dut.w_sub && (!dut.k1_vld || ahead(dut.w_side, dut.w_lvl, dut.k1_lvl))));
        j_gone:   assert (dut.w_gone == (dut.w_sub && new_t == '0 && dut.w_lvl == dut.k1_lvl));
        i_new:    assert (dut.w_new == (!dut.w_sub && !dut.w_better && dut.w_lvl != dut.k1_lvl));
        i_in2:    assert (dut.in2 == (dut.w_new && (!dut.k2_vld || ahead(dut.w_side, dut.w_lvl, dut.k2_lvl))));
        i_eq2:    assert (dut.eq2 == (dut.k2_vld && dut.w_lvl == dut.k2_lvl));
    end
    // the row handed from RD to WR is the cached one
    wire [SYM_W:0] wr = {sym, dut.w_side};
    always_comb if (run && w_here) begin
        i_k1: assert (dut.k1_vld == dut.c1_vld[wr] && (!dut.k1_vld || (dut.k1_lvl == dut.c1_lvl[wr] && dut.k1_sz == dut.c1_sz[wr] && dut.k1_ct == dut.c1_ct[wr])));
        i_k2: assert (dut.k2_vld == dut.c2_vld[wr] && (!dut.k2_vld || (dut.k2_lvl == dut.c2_lvl[wr] && dut.k2_sz == dut.c2_sz[wr] && dut.k2_ct == dut.c2_ct[wr])));
        i_k3: assert (dut.k3_vld == dut.c3_vld[wr] && (!dut.k3_vld || (dut.k3_lvl == dut.c3_lvl[wr] && dut.k3_sz == dut.c3_sz[wr] && dut.k3_ct == dut.c3_ct[wr])));
        i_k4: assert (dut.k4_vld == dut.c4_vld[wr] && (!dut.k4_vld || dut.k4_lvl == dut.c4_lvl[wr]));
        i_km: assert (dut.k_mask == dut.mask[wr]);
        i_kt: assert (!(dut.c1_vld[{sym, 1'b0}] && dut.c1_vld[{sym, 1'b1}]) || dut.k_tot == dut.c_tot[sym]);
    end
    always_comb if (run)
        i_tot: assert (!(dut.c1_vld[{sym, 1'b0}] && dut.c1_vld[{sym, 1'b1}]) || dut.c_tot[sym] == TQ_W'(dut.c1_sz[{sym, 1'b0}]) + TQ_W'(dut.c1_sz[{sym, 1'b1}]));

    always_comb if (!first && !rst) i_init: assert (!dut.init_busy || (!dut.w_v && !dut.a_v && !dut.dx_v));
    always_comb if (!first && !rst && dut.w_v) i_row: assert (dut.w_row == ((2 << SYM_W)'(1) << {dut.w_sym, dut.w_side}));      // no other stock is touched
    for (genvar s = 0; s < 2; s++) begin : g_clr
        always_comb if (!first && !rst) i_swept: assert (!dut.init_busy || ({dut.c1_vld[{sym, s[0]}], dut.c2_vld[{sym, s[0]}], dut.c3_vld[{sym, s[0]}], dut.c4_vld[{sym, s[0]}]} == '0 && dut.mask[{sym, s[0]}] == '0));
        for (genvar l = 0; l < N_LVL; l++) begin : g_l
            always_comb if (!first && !rst && dut.init_busy && 32'(dut.init_cnt) > l)
                i_clear: assert (mem[s][l] == '0 && cnt[s][l] == '0);
        end
    end

    // ---- the situations that need forwarding can come up, and the assumptions leave them open
    always_comb if (run && w_here && a_here && dut.w_side == dut.a_side) begin
        c_gone2: cover (dut.w_gone && dut.gone);                                                  // the best level empties twice in a row
        c_new1:  cover (dut.w_better && dut.gone && dut.k1_vld);                                  // a new best is taken out again at once
        c_ins:   cover (dut.in2 && dut.gone);                                                     // the level that WR puts in second place takes over
        c_sec:   cover (dut.nq && dut.gone);                                                      // the second best, whose size WR is changing, takes over
        c_same:  cover (w_same && !dut.w_sub && dut.a_sub && !dut.ord_c && dut.hit);
        c_fifth: cover (dut.up4 && dut.c5_vld);                                                   // a level comes up from behind the fourth
    end
endmodule

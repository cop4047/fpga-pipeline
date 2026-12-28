// The exposure gate of mdp_itch_book against a ledger written down here: any order size, any limit, any number of clears, shares that come back at any time, resets at any time.
// Written before the first run, for the RTL of 2227c28.
//
// One stock (`s`, one run for each), and the orders that were counted behind its w-th clear since the reset, for any w, are followed.  The ledger does not know the number that the design gives
// an epoch: a release says behind which clear its order was counted (`rel_n`), and brings the number along that the design gave to orders of that time.
//
//   a_ep       an order carries min(clears of its stock so far, 2^EP_W - 1), a clear in the very cycle of the order included (ITCH50.md: the number stops at the last one)
//   a_truth    at every order: shares counted since the last clear, minus those of THESE orders that have come back, this order included, are within cfg_max_exp.  "Never too loose"
//   a_bound    the same in every cycle
//   a_exact, a_refuse   an order or a refusal: bit 2 of the reason is set if and only if the order did not fit two cycles earlier, where a release counts from two cycles behind its arrival on, and in
//              the last epoch never.  So nothing is refused without a reason, and shares that are not from this stock and this epoch change nothing
//   a_size     no order with 0 shares or more than cfg_max_qty
//   a_one      an order and a refusal are never the same cycle, and those of one stock are at least two cycles apart
// Any difference is a finding.
//
// What the proof takes for granted:
//   e_cfg      sizes and limits only change while rst is high ("static while running")
//   e_back     no more shares come back than the orders behind that clear still had, and none in the cycle of the order itself.  tests/track proves it for the tracker, order by order
//   e_start    no decision in the cycle right behind a reset (the sweep of the tables takes thousands)
//   e_wrap     fewer than 2^32 - 2 clears since the reset
// Everything in front of the gate is cut off and free (prove.py): which message is in WR, for which stock, its trigger, the sign of the microprice, the collar.  So the proof holds for every
// feed, and a counterexample would first have to be shown to be reachable.
module gate_props #(
    parameter int SYM_W = 3, parameter int LVL_W = 6, parameter int ORD_AW = 12, parameter int EP_W = 13,
    parameter int STOCK = 0                                    // the one that is followed: one run for each, a free choice is too slow for the solvers
) (
    input logic clk, rst, kill,
    input logic [31:0] cfg_qty, cfg_max_qty, cfg_max_exp,
    input logic [(1<<SYM_W)-1:0] exp_clr,
    input logic             rel_valid,
    input logic [SYM_W-1:0] rel_sym,
    input logic [31:0]      rel_n,
    input logic [19:0]      rel_sh,
    input logic [31:0]      w
);
    wire [SYM_W-1:0] s = SYM_W'(STOCK);
    localparam logic [31:0] LAST = (32'd1 << EP_W) - 32'd1;
    function automatic logic [EP_W-1:0] num(input logic [31:0] n);
        num = n >= LAST ? '1 : EP_W'(n);
    endfunction
    logic             ord_valid, rej_valid;
    logic [15:0]      ord_sym, rej_sym;
    logic [31:0]      ord_qty;
    logic [EP_W-1:0]  ord_ep;
    logic [3:0]       rej_reason;
    mdp_itch_book #(.SYM_W(SYM_W), .LVL_W(LVL_W), .ORD_AW(ORD_AW), .EP_W(EP_W)) dut (
        .clk, .rst, .in_valid(1'b0), .in_len('0), .in_data('0), .in_ts('0), .in_ready(), .ready(), .busy(),
        .cfg_base_px('0), .cfg_buy_px('0), .cfg_qty, .cfg_en(1'b1), .cfg_trading('1), .cfg_sig_en(1'b0), .cfg_sig_edge('0), .cfg_x_guard(1'b0),
        .cfg_max_qty, .cfg_max_exp, .cfg_col_lo('0), .cfg_col_hi('1), .kill, .exp_clr,
        .rel_valid, .rel_sym, .rel_ep(num(rel_n)), .rel_sh, .cfg_watch('0),
        .fire_px(), .fire_sig(), .fire_neg(), .ord_valid, .ord_sym, .ord_lvl(), .ord_base(), .ord_qty, .ord_ep, .ord_ts(),
        .rej_valid, .rej_sym, .rej_reason, .trading(), .drop_valid(), .drop_reason(), .ign_valid(),
        .tob_valid(), .tob_sym(), .tob_bid_vld(), .tob_bid_px(), .tob_ask_vld(), .tob_ask_px());

    logic ok = 1'b0;                                           // there has been a reset
    logic rst_l;
    logic [31:0] qty_l, mq_l, me_l, w_l;
    always_ff @(posedge clk) begin
        if (rst) ok <= 1'b1;
        rst_l <= rst; qty_l <= cfg_qty; mq_l <= cfg_max_qty; me_l <= cfg_max_exp; w_l <= w;
    end

    // ---- the ledger
    logic             clr_l;
    logic [31:0]      n;                                       // clears of stock s since the reset
    logic [33:0]      live;                                    // shares of the orders behind clear w that have not come back
    logic [33:0]      gross;                                   // the same without what came back
    logic [19:0]      due;                                     // came back one cycle ago: the gate still counts them
    wire              clr  = exp_clr[s] && !clr_l;
    wire  [31:0]      now  = n + 32'(clr);
    wire              ord  = ord_valid && ord_sym == 16'(s);
    wire              rej  = rej_valid && rej_sym == 16'(s);
    wire              back = rel_valid && rel_sym == s && rel_n == w;
    wire              mine = now == w;                         // what is counted in this cycle belongs to clear w
    wire  [33:0]      inc  = (ord && mine) ? 34'(cfg_qty) : 34'd0;
    wire  [33:0]      seen = (w < LAST ? live + 34'(due) : gross) + inc;      // what the gate has to count
    logic             h1, h2;                                  // ... one and two cycles ago, if that was in the time of clear w and not in a reset
    logic [33:0]      v1, v2;
    logic             ev1;                                     // an order or a refusal of stock s one cycle ago
    logic             q_v, came;                               // the release of one cycle ago, of any stock and clear; shares of clear w have come back
    logic [SYM_W-1:0] q_sym;
    logic [31:0]      q_n;
    logic [19:0]      q_sh;
    logic [EP_W-1:0]  d_ep [1 << SYM_W];
    logic             d_last [1 << SYM_W];
    for (genvar g = 0; g < (1 << SYM_W); g++) begin : g_ep
        assign d_ep[g]   = dut.g_exp[g].ep_q;
        assign d_last[g] = dut.g_exp[g].last_q;
    end
    always_ff @(posedge clk) begin
        q_v <= rel_valid && !rst; q_sym <= rel_sym; q_n <= rel_n; q_sh <= rel_sh;
        came <= !rst && (came || (back && rel_sh != '0));
        clr_l <= exp_clr[s];
        n     <= rst ? 32'd0 : now;
        live  <= rst ? 34'd0 : live + inc - (back ? 34'(rel_sh) : 34'd0);
        gross <= rst ? 34'd0 : (w < LAST) ? 34'd0 : gross + inc;             // only the last epoch needs it: there nothing comes off, so it stays within the limit
        due   <= (rst || !back) ? 20'd0 : rel_sh;
        h1 <= mine && !rst; h2 <= h1 && !rst;
        v1 <= seen;         v2 <= v1;
        ev1 <= !rst && (ord || rej);
    end
    always_comb begin
        e_const: assume (w == w_l);
        e_cfg:   assume (rst || (cfg_qty == qty_l && cfg_max_qty == mq_l && cfg_max_exp == me_l));
        e_back:  assume (!back || 34'(rel_sh) <= live);
        e_start: assume (!(rst_l && dut.fin));
        e_wrap:  assume (n < 32'hFFFF_FFFD);
    end
    always_comb if (ok && !rst) begin
        a_ep:     assert (!ord || ord_ep == num(now));
        a_truth:  assert (!(ord && mine) || live + 34'(cfg_qty) <= 34'(cfg_max_exp));
        a_bound:  assert (!(n == w) || live <= 34'(cfg_max_exp));
        a_exact:  assert (!(h2 && ord) || v2 + 34'(cfg_qty) <= 34'(cfg_max_exp));
        a_refuse: assert (!(h2 && rej) || rej_reason[2] == (v2 + 34'(cfg_qty) > 34'(cfg_max_exp)));
        a_size:   assert (!ord || (ord_qty == cfg_qty && cfg_qty != '0 && cfg_qty <= cfg_max_qty));
        a_one:    assert (!(ord && rej) && !(ev1 && (ord || rej)));
`ifndef PORTS
        // the registers
        i_num:    assert (dut.exp_clr_q[s] == clr_l && d_ep[s] == num(n) && d_last[s] == (n >= LAST));
`ifdef BEFORE                                                 // 5846ea0: a release of the last epoch does not get as far as rl_v
        i_rel:    assert ((q_v && q_n < LAST) == dut.rl_v && (!(q_v && q_n < LAST) || (dut.rl_sym == q_sym && dut.rl_ep == num(q_n) && dut.rl_sh == q_sh)));
`else
        i_rel:    assert (q_v == dut.rl_v && (!q_v || (dut.rl_sym == q_sym && dut.rl_ep == num(q_n) && dut.rl_sh == q_sh)));
`endif
        i_due:    assert (due == ((q_v && q_sym == s && q_n == w) ? q_sh : 20'd0));
        i_count:  assert (n != w || 34'(dut.exposure[s]) == (w < LAST ? live + 34'(due) : gross));
        i_gross:  assert (w < LAST || live + 34'(due) <= gross);
        i_future: assert (n >= w || (live == '0 && gross == '0 && due == '0));
        i_cfg:    assert (dut.exp_room == $signed({2'b00, cfg_max_exp}) - $signed({2'b00, cfg_qty}) && dut.qty_bad_q == (cfg_qty == '0 || cfg_qty > cfg_max_qty));
        i_fired:  assert (!(ord || rej) || dut.fired[s]);
        i_gate:   assert (!h1 || dut.exp_ok[s] == (v1 + 34'(cfg_qty) <= 34'(cfg_max_exp)));
        i_fits:   assert (rst_l || !dut.exp_ok[s] || cfg_qty <= cfg_max_exp);
        i_down:   assert (!(h1 && n == w) || (w < LAST ? live + 34'(due) : gross) <= v1);
        i_order:  assert (!ord || (cfg_qty <= cfg_max_exp && (n != w || (w < LAST ? live + 34'(due) : gross) + 34'(cfg_qty) <= 34'(cfg_max_exp))));
        i_limit:  assert (n != w || (w < LAST ? live + 34'(due) : gross) <= 34'(cfg_max_exp));
`endif
    end
    always_comb if (ok && !rst) begin
        c_again:   cover (ord && mine && w != '0 && w < LAST && came && live + 34'(cfg_qty) == 34'(cfg_max_exp));     // room for this order only because shares came back
        c_full:    cover (rej && rej_reason == 4'b0100 && h2 && live != '0);
        c_late:    cover (rej && rej_reason == 4'b0100 && mine && w < LAST && live + 34'(cfg_qty) <= 34'(cfg_max_exp));     // refused in the cycles in which a release does not count yet
        c_old:     cover (q_v && q_sym == s && q_n < n && n == w && live != '0 && q_sh != '0);                          // shares from before a clear, while the new count is not 0
        c_meet:    cover (clr && q_v && q_sym == s && q_n == n && q_sh != '0);                                        // a release and a clear
        c_clrord:  cover (clr && ord);
        c_ordback: cover (ord && due != '0);
        c_three:   cover (clr && ord && q_v && q_sym == s && q_sh != '0);
        c_last:    cover (n == w && w > LAST && due != '0 && live != '0);                                             // shares of the last epoch, behind one more clear than there are numbers
        c_lastrej: cover (rej && rej_reason == 4'b0100 && mine && w > LAST && h2 && live == '0);                       // too strict there, as documented
        c_big:     cover (ord && mine && cfg_qty > 32'h8000_0000);
    end
endmodule

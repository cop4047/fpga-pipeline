// From the bytes of a message to the order: decoding, the limits of each stock, trading halts, the guard and the microprice of mdp_itch_book against rules that are written down here in prices.
// Written before the first run, for the RTL of 2227c28.  formal/README.md names exactly this as not proved.  Any difference is a finding.
//
// One stock (`s`) and one level (`k`) are followed; k is free, s is one run each.  Any feed, a message in every cycle, resets at any time.  Three parts, so that no solver sees all at once:
//
// PART 0, decoding.  A message is taken when valid and ready meet, and is followed for three cycles.
//   a_ready    a message can be taken in every cycle once the sweep is over, but not in the one behind a well-formed replace
//   a_ign      a type other than A F E C X D U is ignored, and no other one is
//   a_refuse   the first reason in the order of model/itch50.py: length; for A and F side, name, price, shares; for E, C, X shares; for U the unknown order, price, shares.  What only the order table can
//              know (unknown, twice, no place) is free here, but only those reasons may then come
//   a_order    what is handed to the order table: the reference, the shares, the side; the stock is the first one in the list with this name; base + level * TICK is the price, without passing 2^32
//   a_second   the same for the second step of a replace: new reference, new shares, new price in the window of the stock of the old order
//   a_px       "is a level": base + n * TICK for some n from 0 to 63, in 33 bits
// PART 1, limits.  They may change at any time (docs/ITCH50.md: in force after at most 1,024 cycles plus a few).
//   a_row      in the last step of a message, the two bits of level k are "price <= cfg_buy_px" and "inside the collar", once the limits have not changed for SETTLE + 1 cycles
//   a_time     SETTLE is no more than the two walks that the document gives
// PART 2, decision.  At the ports, in the cycle in which the new best prices show (tob_*):
//   a_ord      an order leaves if and only if the message changed this stock, the condition holds, it did not hold after the stock's change before, and no limit is against it
//   a_rej, a_reason   the same with a limit against it: a refusal, with exactly the reasons that hold
//   a_what     the order's price is the best ask that is shown, its shares cfg_qty, its time that of the message
//   a_early    fire_* say the same one cycle earlier
//   The condition: cfg_en; the stock trades, by the Trading Actions in front of this message in the feed; best ask <= cfg_buy_px; with cfg_x_guard not (bid >= ask); with cfg_sig_en both sides there,
//   1 to 31 ticks apart, less than 2^24 shares together, E not 0, and 16 * ticks * ask shares <= E * (bid shares + ask shares), multiplied out here
// PART 3, the microprice alone, for every pair of sizes, every spread and every E:
//   a_micro    what the design works out without a division is the inequality above, multiplied out
//
// What the proof takes for granted:
//   e_cfg      sizes, names, base prices and the switches of the signal only change while rst is high ("static while running").  cfg_en, kill and the limits of the stocks may change at any time
//   e_top      best prices with sizes, their sum and spread, belong to each other, and no best level lies beyond 2^32: formal/book_rows.sv, and a_order here
//   e_row      in part 2: a_row, which part 1 proves
//   e_micro    in part 2: a_micro, which part 3 proves
//   What the order table says, the exposure (tests/epoch) and in part 2 the best prices are cut off and free (prove.py).
module trig_props #(
    parameter int PART = 0, parameter int SYM_W = 3, parameter int LVL_W = 6, parameter int ORD_AW = 12, parameter int TICK = 100,
    parameter int STOCK = 0
) (
    input logic clk, rst, kill, in_valid,
    input logic [15:0]  in_len,
    input logic [287:0] in_data,
    input logic [39:0]  in_ts,
    input logic [(1<<SYM_W)*32-1:0] cfg_base_px, cfg_buy_px, cfg_col_lo, cfg_col_hi,
    input logic [(1<<SYM_W)*64-1:0] cfg_watch,
    input logic [(1<<SYM_W)-1:0]    cfg_trading,
    input logic [31:0]  cfg_qty, cfg_max_qty,
    input logic         cfg_en, cfg_sig_en, cfg_x_guard,
    input logic [3:0]   cfg_sig_edge,
    input logic [LVL_W-1:0] k,
    input logic         le_free                                // part 2: the outcome of the inequality, which part 3 is about
);
    localparam int N_SYM = 1 << SYM_W, N_LVL = 1 << LVL_W, WALK = N_SYM * N_LVL, SETTLE = WALK + N_LVL + 2;
    wire [SYM_W-1:0] s = SYM_W'(STOCK);
    logic             in_ready, ready, ord_valid, rej_valid, drop_valid, ign_valid, tob_valid, tob_bid_vld, tob_ask_vld, fire_px, fire_sig, fire_neg;
    logic [15:0]      ord_sym, rej_sym, tob_sym;
    logic [LVL_W-1:0] ord_lvl;
    logic [31:0]      ord_base, ord_qty, tob_bid_px, tob_ask_px;
    logic [39:0]      ord_ts;
    logic [3:0]       rej_reason, drop_reason;
    mdp_itch_book #(.SYM_W(SYM_W), .LVL_W(LVL_W), .ORD_AW(ORD_AW), .TICK(TICK)) dut (
        .clk, .rst, .in_valid, .in_len, .in_data, .in_ts, .in_ready, .ready, .busy(),
        .cfg_base_px, .cfg_buy_px, .cfg_qty, .cfg_en, .cfg_trading, .cfg_sig_en, .cfg_sig_edge, .cfg_x_guard,
        .cfg_max_qty, .cfg_max_exp('1), .cfg_col_lo, .cfg_col_hi, .kill, .exp_clr('0),
        .rel_valid(1'b0), .rel_sym('0), .rel_ep('0), .rel_sh('0), .cfg_watch,
        .fire_px, .fire_sig, .fire_neg, .ord_valid, .ord_sym, .ord_lvl, .ord_base, .ord_qty, .ord_ep(), .ord_ts,
        .rej_valid, .rej_sym, .rej_reason, .trading(), .drop_valid, .drop_reason, .ign_valid,
        .tob_valid, .tob_sym, .tob_bid_vld, .tob_bid_px, .tob_ask_vld, .tob_ask_px);

    // ---- settings
    function automatic logic [32:0] price(input logic [31:0] base, input logic [LVL_W-1:0] l);
        price = {1'b0, base} + 33'(l) * 33'(TICK);
    endfunction
    wire [31:0] base_s = cfg_base_px[32*STOCK +: 32], buy_s = cfg_buy_px[32*STOCK +: 32], lo_s = cfg_col_lo[32*STOCK +: 32], hi_s = cfg_col_hi[32*STOCK +: 32];
`ifdef AFTER
    logic        ok = 1'b1;
`else
    logic        ok = 1'b0;                                    // there has been a reset
`endif
    logic [LVL_W-1:0] k_l;
    logic [(1<<SYM_W)*96-1:0] fix_l;                           // names and base prices
    logic [70:0] sw_l;
    logic [95:0] lim_l;
    logic [13:0] since;                                        // cycles since the reset, stops at the top
    logic [13:0] quiet;                                        // for so many cycles the limits of stock s have been what they are, stops at the top
    wire  [70:0] sw = {cfg_qty, cfg_max_qty, cfg_sig_en, cfg_x_guard, cfg_sig_edge, 1'b0};
    wire  [13:0] quiet_n = ({buy_s, lo_s, hi_s} != lim_l) ? 14'd0 : (&quiet ? quiet : quiet + 14'd1);      // in this cycle
    always_ff @(posedge clk) begin
        if (rst) ok <= 1'b1;
        k_l   <= k; fix_l <= {cfg_watch, cfg_base_px}; sw_l <= sw; lim_l <= {buy_s, lo_s, hi_s};
        since <= rst ? 14'd0 : (&since ? since : since + 14'd1);
        quiet <= quiet_n;
    end
    always_comb begin
        e_const: assume (k == k_l);
        e_cfg:   assume (rst || (fix_l == {cfg_watch, cfg_base_px} && sw_l == sw));
    end


    // ---- what a message says
    function automatic logic [7:0] at(input logic [287:0] m, input int n); at = m[287-8*n -: 8]; endfunction
    function automatic logic [31:0] at4(input logic [287:0] m, input int n); at4 = {at(m, n), at(m, n+1), at(m, n+2), at(m, n+3)}; endfunction
    function automatic logic [63:0] at8(input logic [287:0] m, input int n); at8 = {at4(m, n), at4(m, n+4)}; endfunction
    function automatic logic [15:0] want(input logic [7:0] t);
        case (t) "A": want = 16'd36; "F": want = 16'd40; "E": want = 16'd31; "C": want = 16'd36; "X": want = 16'd23; "D": want = 16'd19; "U": want = 16'd35; default: want = 16'd0; endcase
    endfunction
    function automatic logic is_level(input logic [31:0] base, input logic [31:0] px);
        is_level = 1'b0;
        for (int n = 0; n < N_LVL; n++) is_level |= ({1'b0, px} == price(base, LVL_W'(n)));
    endfunction

    // ---- the messages on their way: DX (1), RD (2), results of RD (3), results of WR (4)
    logic         v1, v2, v3, v4, ph1, ph2, ph3, ph4;          // ph: second step of a replace
    logic [287:0] m1, m2, m3;
    logic [15:0]  n1, n2, n3;
    logic [39:0]  t1, t2, t3, t4;
    logic         tr, tr1, tr2, tr3, tr4;                      // does stock s trade?  tr: by all messages taken so far.  tr1..: by those in front of this message
    wire          take  = in_valid && in_ready && !rst;
    wire          first = v1 && !ph1 && at(m1, 0) == "U" && n1 == 16'd35;       // a replace that stays for its second step
    always_ff @(posedge clk) begin
        v1 <= !rst && (take || first); v2 <= v1 && !rst; v3 <= v2 && !rst; v4 <= v3 && !rst;
        ph1 <= !rst && first;          ph2 <= ph1 && !rst; ph3 <= ph2 && !rst; ph4 <= ph3 && !rst;
        if (take) begin m1 <= in_data; n1 <= in_len; t1 <= in_ts; end
        m2 <= m1; m3 <= m2; n2 <= n1; n3 <= n2; t2 <= t1; t3 <= t2; t4 <= t3;
        if (rst) tr <= cfg_trading[STOCK];
        else if (take && at(in_data, 0) == "H" && in_len == 16'd25 && at8(in_data, 11) == cfg_watch[64*STOCK +: 64]) tr <= at(in_data, 19) == "T";
        tr1 <= rst ? cfg_trading[STOCK] : tr;                  // the message is in DX one cycle after it was taken; in the second step of a replace nothing new has been taken
        tr2 <= rst ? cfg_trading[STOCK] : tr1;
        tr3 <= tr2;
        tr4 <= tr3;
    end
`ifndef PORTS
    always_comb if (ok) i_sweep: assert (rst || (dut.init_busy ? (since < 14'(1 << ORD_AW) && since == 14'(dut.init_cnt)) : since >= 14'(1 << ORD_AW)));
    always_comb if (ok) i_pipe:  assert (rst || (dut.dx_v == v1 && dut.a_v == v2 && dut.dx_ph == ph1 && dut.a_ph == ph2 && (!ph1 || v1) && (!v1 || !dut.init_busy) && (!v2 || !dut.init_busy) &&
                                                 (!v3 || !dut.init_busy) && (!v4 || !dut.init_busy) && (!dut.w_v || v3)));
`endif

`ifdef AFTER                                                   // for cover points and planted faults: start where the sweep behind a reset has just ended.  The proofs do not: they include it
    logic went = 1'b0;
    always_ff @(posedge clk) went <= 1'b1;
    always_comb if (!went) begin
        s_reset: assume (ok && !rst && since >= 14'(1 << ORD_AW) && !(&since) && !dut.init_busy);
        s_empty: assume (!v1 && !v2 && !v3 && !v4 && !ph1 && !ph2 && !ph3 && !ph4 && !dut.dx_v && !dut.a_v && !dut.w_v && !dut.dx_ph && !dut.a_ph && !dut.w_half &&
                         !dut.ta_v && !drop_valid && !ign_valid && !tob_valid && !ord_valid && !rej_valid && dut.fired == '0);
        s_known: assume (dut.trading == cfg_trading && tr == cfg_trading[STOCK] && tr1 == tr && tr2 == tr && tr3 == tr && tr4 == tr && dut.base_q == cfg_base_px && dut.sig_en_q == cfg_sig_en &&
                         dut.x_guard_q == cfg_x_guard && dut.edge_q == cfg_sig_edge && dut.edge_m1_q == cfg_sig_edge - 4'd1 && dut.qty_bad_q == (cfg_qty == 32'd0 || cfg_qty > cfg_max_qty));
    end
`endif

    if (PART == 0) begin : g_dec
        wire  [7:0]   ty3 = at(m3, 0);
        wire          known = want(ty3) != 16'd0, good = n3 == want(ty3), add3 = ty3 == "A" || ty3 == "F", red3 = ty3 == "E" || ty3 == "C" || ty3 == "X";
        wire  [31:0]  px3 = ty3 == "U" ? at4(m3, 31) : at4(m3, 32);
        wire  [31:0]  sh3 = add3 ? at4(m3, 20) : ty3 == "U" ? at4(m3, 27) : at4(m3, 19);
        logic [SYM_W-1:0] who3, who2;                          // the first stock in the list with this name
        logic         listed3, listed2;
        logic [N_SYM-1:0] lev3;
        logic         hit3;                                    // the table has the order.  Free, but the reasons have to go with it
        logic [SYM_W-1:0] of3, of2_l;                          // and it is one of this stock
        logic         side2_l;
        always_comb begin
            who3 = '0; listed3 = 1'b0; who2 = '0; listed2 = 1'b0;
            for (int i = 0; i < N_SYM; i++) begin
                lev3[i] = is_level(cfg_base_px[32*i +: 32], px3);
                if (!listed3 && at8(m3, 24) == cfg_watch[64*i +: 64]) begin listed3 = 1'b1; who3 = SYM_W'(i); end
                if (!listed2 && at8(m2, 24) == cfg_watch[64*i +: 64]) begin listed2 = 1'b1; who2 = SYM_W'(i); end
            end
        end
        always_ff @(posedge clk) begin hit3 <= dut.e_hit; of3 <= dut.a_sym; of2_l <= dut.a_sym; side2_l <= dut.a_side; end
        logic [3:0] why;                                       // the reason that the message itself gives, 0: none
        always_comb begin
            why = 4'd0;
            if (!good)                                        why = 4'd1;
            else if (add3 && at(m3, 19) != "B" && at(m3, 19) != "S") why = 4'd2;
            else if (add3 && !listed3)                        why = 4'd3;
            else if (add3 && !lev3[who3])                     why = 4'd4;
            else if (ty3 == "U" && !hit3)                     why = 4'd8;
            else if (ty3 == "U" && !lev3[of3])                why = 4'd4;
            else if (ty3 != "D" && sh3 == 32'd0)              why = 4'd5;
        end
        wire [7:0]  ty2 = at(m2, 0);
        wire        good2 = n2 == want(ty2), add2 = ty2 == "A" || ty2 == "F", red2 = ty2 == "E" || ty2 == "C" || ty2 == "X";
        wire [31:0] base_a = cfg_base_px[32*dut.a_sym +: 32];
        always_comb if (ok && !rst) begin
            a_ready:  assert (in_ready == (ready && !first));
            a_ign:    assert (ign_valid == (v3 && !ph3 && !known));
            a_none:   assert (!drop_valid || (v3 && !ph3 && known));
            a_refuse: assert (!(v3 && !ph3 && known) || (why != 4'd0 ? (drop_valid && drop_reason == why) :
                              (!drop_valid || (add3 && (drop_reason == 4'd6 || drop_reason == 4'd7)) || ((red3 || ty3 == "D") && drop_reason == 4'd8) || (ty3 == "U" && (drop_reason == 4'd6 || drop_reason == 4'd7)))));
            a_order:  assert (!(v2 && !ph2 && want(ty2) != 16'd0 && good2) ||
                              ({dut.a_tag, dut.a_idx} == at8(m2, 11) &&
                               (!add2 || !listed2 || (dut.a_sym == who2 && dut.a_side == (at(m2, 19) == "S") && dut.a_delta == at4(m2, 20) && !dut.a_sub)) &&
                               (!(add2 && dut.a_ok) || price(base_a, dut.a_lvl) == {1'b0, at4(m2, 32)}) &&
                               (!red2 || dut.x_shs == at4(m2, 19)) && (add2 || dut.a_sub)));
            a_second: assert (!(v2 && ph2) || ({dut.a_tag, dut.a_idx} == at8(m2, 19) && dut.a_sym == of2_l && dut.a_side == side2_l && dut.a_delta == at4(m2, 27) && !dut.a_sub &&
                               (!dut.a_ok || price(base_a, dut.a_lvl) == {1'b0, at4(m2, 31)})));
            a_px:     assert (!(v2 && !ph2 && add2 && good2 && listed2 && {1'b0, at4(m2, 32)} == price(cfg_base_px[32*who2 +: 32], k)) || (dut.px_ok_r && dut.a_lvl == k));
`ifndef PORTS
            i_base:   assert (since < 14'd1 || dut.base_q == cfg_base_px);
`endif
        end
        always_comb if (ok && !rst) begin
            c_len: cover (drop_valid && drop_reason == 4'd1);  c_side: cover (drop_valid && drop_reason == 4'd2); c_name: cover (drop_valid && drop_reason == 4'd3);
            c_bad: cover (drop_valid && drop_reason == 4'd4 && add3 && lev3[STOCK]);                                      // a level of another stock, but not of its own
            c_qty: cover (drop_valid && drop_reason == 4'd5 && ty3 == "U");
            c_ubad: cover (drop_valid && drop_reason == 4'd4 && ty3 == "U" && lev3 != '0);
            c_twice: cover (v2 && !ph2 && add2 && dut.a_ok && cfg_watch[63:0] == cfg_watch[127:64] && who2 == '0 && cfg_base_px[31:0] != cfg_base_px[63:32]);
            c_high: cover (v2 && !ph2 && add2 && dut.a_ok && at4(m2, 32) == 32'hFFFF_FFFF);
            c_borrow: cover (v2 && !ph2 && add2 && dut.a_ok && at4(m2, 32) < 32'(N_LVL * TICK) && dut.a_lvl != '0);
            c_rep:  cover (v2 && ph2 && dut.a_ok);
        end
    end

    // the rule for level k and for the best ask
    if (PART == 1) begin : g_lim
        wire [32:0]              pk  = price(base_s, k);
        wire                     thr = pk <= {1'b0, buy_s}, col = pk >= {1'b0, lo_s} && pk <= {1'b0, hi_s};
        localparam int W = SYM_W + LVL_W;
        wire [W-1:0]             age = dut.wk - {s, k};        // cycles since the walk was at this level
        wire                     fresh = quiet_n >= 14'(age) && since >= 14'(age);                    // ... and it saw these limits there
        wire                     older = quiet_n >= 14'(age) + 14'(WALK) && since >= 14'(age) + 14'(WALK);     // it saw them the time before
        wire [W-1:0]             w3  = dut.wk - W'(3);
`ifdef AFTER                                                   // ... and in a state that meets the facts of the proof
        always_comb if (!went) s_facts: assume (((&since || dut.wk == W'(since)) && dut.wk_px == price(cfg_base_px[32*dut.wk[LVL_W +: SYM_W] +: 32], dut.wk[LVL_W-1:0])) &&
                 ((since < 14'd1 || dut.wk1 == dut.wk - W'(1)) && (since < 14'd2 || dut.wk2 == dut.wk - W'(2)) && (since < 14'd3 || (dut.row_done == (&w3[LVL_W-1:0]) && dut.row_s == w3[LVL_W +: SYM_W]))) &&
                 (!(age == W'(1) && fresh) || (dut.wk_px1 == pk && dut.wk_buy == buy_s && dut.wk_lo == lo_s && dut.wk_hi == hi_s)) &&
                 (!(age == W'(2) && fresh) || (dut.wk_thr == thr && (dut.wk_ge && dut.wk_le) == col)) &&
                 (!(age >= W'(3) && age <= W'(N_LVL + 2) && fresh) || (dut.row_thr[k] == thr && dut.row_col[k] == col)) &&
                 (!(age >= W'(N_LVL + 3) - W'(k) ? fresh : older) || dut.lim_mem[s] [k] == thr && dut.lim_mem[s] [N_LVL + 32'(k)] == col) &&
                 (!(dut.w_sym == s && quiet_n > 14'(SETTLE) && since > 14'(SETTLE)) || (dut.w_thr[k] == thr && dut.w_col[k] == col)));
`endif
        always_comb if (ok && !rst) begin
            a_row:   assert (!(dut.w_sym == s && quiet_n > 14'(SETTLE) && since > 14'(SETTLE)) || (dut.w_thr[k] == thr && dut.w_col[k] == col));
            a_time:  assert (SETTLE <= 2 * WALK && (dut.init_busy || since > 14'(SETTLE)));
`ifndef PORTS
            i_walk:  assert ((&since || dut.wk == W'(since)) && dut.wk_px == price(cfg_base_px[32*dut.wk[LVL_W +: SYM_W] +: 32], dut.wk[LVL_W-1:0]));
            i_follow: assert ((since < 14'd1 || dut.wk1 == dut.wk - W'(1)) && (since < 14'd2 || dut.wk2 == dut.wk - W'(2)) &&
                              (since < 14'd3 || (dut.row_done == (&w3[LVL_W-1:0]) && dut.row_s == w3[LVL_W +: SYM_W])));
            i_one:   assert (!(age == W'(1) && fresh) || (dut.wk_px1 == pk && dut.wk_buy == buy_s && dut.wk_lo == lo_s && dut.wk_hi == hi_s));
            i_two:   assert (!(age == W'(2) && fresh) || (dut.wk_thr == thr && (dut.wk_ge && dut.wk_le) == col));
            i_part:  assert (!(age >= W'(3) && age <= W'(N_LVL + 2) && fresh) || (dut.row_thr[k] == thr && dut.row_col[k] == col));
            i_mem:   assert (!(age >= W'(N_LVL + 3) - W'(k) ? fresh : older) || dut.lim_mem[s] [k] == thr && dut.lim_mem[s] [N_LVL + 32'(k)] == col);
`endif
        end
        always_comb if (ok && !rst) begin
            c_late: cover (quiet_n == 14'(SETTLE - 1) && since > 14'(SETTLE) && dut.lim_mem[s] [k] != thr);        // one cycle earlier the old limit can still be there: SETTLE is exact
            c_end:  cover (pk[32] && !thr && buy_s == '1);
        end
    end

    localparam int LQ = 32 + ORD_AW + 2;                       // bits of a size (WAY_W = 2)
    if (PART >= 2) begin : g_go
        // the best prices in WR, free, but they belong to each other
        wire [32:0] wb = price(base_s, dut.n_bid_lvl), wa = price(base_s, dut.n_ask_lvl);
        wire        mine = dut.w_v && dut.w_sym == s;
        wire signed [LVL_W+1:0] gap = $signed({2'b00, dut.n_ask_lvl}) - $signed({2'b00, dut.n_bid_lvl});
        wire        set = quiet_n > 14'(SETTLE);
        wire [LQ:0] both = {1'b0, dut.n_bid_sz} + {1'b0, dut.n_ask_sz};
        wire        usable = dut.n_bid_vld && dut.n_ask_vld && wb < wa && gap <= (LVL_W+2)'(31) && both < (LQ+1)'(1 << 24) && cfg_sig_edge != 4'd0;
        logic       le;                                        // 16 * ticks * ask shares <= E * (bid shares + ask shares)
        if (PART == 3) begin : g_micro
            wire [63:0] left = 64'd16 * 64'(gap[4:0]) * 64'(dut.n_ask_sz[23:0]), right = 64'(cfg_sig_edge) * 64'(both[23:0]);
            assign le = left <= right;
            always_comb if (ok && !rst) begin                  // the last ratio of shares that fires, and the first that does not
                c_last:  cover (mine && dut.n_ask_vld && usable && left == right && gap == (LVL_W+2)'(3) && dut.z_neg);
                c_first: cover (mine && dut.n_ask_vld && usable && left == right + 64'd1 && !dut.z_neg);
                c_wrap:  cover (mine && dut.n_ask_vld && dut.sig_usable && !usable && both >= (LQ+1)'(1 << 24) && cfg_sig_edge == '1);
            end
            always_comb if (ok && !rst) a_micro: assert (!(mine && dut.n_ask_vld) || (dut.sig_usable && dut.z_neg) == (usable && le));
        end else begin : g_free
            assign le = le_free;
            always_comb if (ok && !rst) e_micro: assume (!(mine && dut.n_ask_vld) || (dut.sig_usable && dut.z_neg) == (usable && le));
        end
        always_comb if (ok && !rst) begin                      // no more than the other parts prove: nothing about a cycle with a reset
            e_top: assume (!mine || ((!dut.n_bid_vld || !wb[32]) && (!dut.n_ask_vld || !wa[32]) &&
                           (!(dut.n_bid_vld && dut.n_ask_vld) || (dut.n_spr == gap[LVL_W:0] && dut.n_tot == 24'(dut.n_bid_sz + dut.n_ask_sz)))));
            e_row: assume (!(mine && set && dut.n_ask_vld) || (dut.w_thr[dut.n_ask_lvl] == (wa <= {1'b0, buy_s}) && dut.w_col[dut.n_ask_lvl] == (wa >= {1'b0, lo_s} && wa <= {1'b0, hi_s})));
        end
        // ... and one cycle later, next to the ports
        logic [LQ-1:0]    bs, as;
        logic [LVL_W+1:0] ticks;
        logic             le_q, usable_q, set_q, thr_q, col_q, kill_q, exp_q, en1, en2, en3, was, early, rst_q;
        logic [31:0]      buy_q, lo_q, hi_q;
        always_ff @(posedge clk) begin
            bs <= dut.n_bid_sz; as <= dut.n_ask_sz; ticks <= gap; le_q <= le;
            usable_q <= usable; set_q <= set; thr_q <= dut.w_thr[dut.n_ask_lvl]; col_q <= dut.w_col[dut.n_ask_lvl]; kill_q <= kill; exp_q <= dut.exp_ok[s];
            buy_q <= buy_s; lo_q <= lo_s; hi_q <= hi_s;
            en1 <= cfg_en; en2 <= en1; en3 <= en2;             // cfg_en counts as it was two cycles in front of the decision
            early <= fire_px || (fire_sig && fire_neg);
            rst_q <= rst;
        end
        wire        upd  = tob_valid && tob_sym == 16'(STOCK);
        wire        thr  = set_q ? tob_ask_px <= buy_q : thr_q;                                       // while a changed limit is not in force yet, nothing is said about it
        wire        col  = set_q ? (tob_ask_px >= lo_q && tob_ask_px <= hi_q) : col_q;
        wire [LQ:0] sum  = {1'b0, bs} + {1'b0, as};
        wire        micro = tob_bid_vld && tob_bid_px < tob_ask_px && ticks <= (LVL_W+2)'(31) && sum < (LQ+1)'(1 << 24) && cfg_sig_edge != 4'd0 && le_q;
        wire        cond = en3 && tr4 && tob_ask_vld && thr && !(cfg_x_guard && tob_bid_vld && tob_bid_px >= tob_ask_px) && (!cfg_sig_en || micro);
        wire        now  = upd && cond && !was;
        wire [3:0]  r    = {kill_q, !exp_q, !col, cfg_qty == 32'd0 || cfg_qty > cfg_max_qty};
        wire        ord  = ord_valid && ord_sym == 16'(STOCK), rej = rej_valid && rej_sym == 16'(STOCK);
        always_ff @(posedge clk) was <= !rst && (upd ? cond : was);
`ifdef AFTER
        always_comb if (!went) s_was: assume (!was && !early);
`endif
        always_comb if (ok && !rst && PART == 2) begin
            a_ord:    assert (ord == (now && r == 4'd0));
            a_rej:    assert (rej == (now && r != 4'd0));
            a_reason: assert (!rej || rej_reason == r);
            a_what:   assert (!ord || ({1'b0, tob_ask_px} == price(ord_base, ord_lvl) && ord_base == base_s && ord_qty == cfg_qty && ord_ts == t4));
            a_early:  assert (rst_q || ord_valid == early);
`ifndef PORTS
            i_fired:  assert (dut.fired[s] == (upd ? cond : was));
            i_trade:  assert (dut.trading[s] == tr2);
            i_tob:    assert (!tob_valid || v4);
`endif
        end
`ifndef PORTS
        always_comb if (ok && !rst) begin
            i_switch: assert (since < 14'd2 || (dut.sig_en_q == cfg_sig_en && dut.x_guard_q == cfg_x_guard && dut.edge_q == cfg_sig_edge && dut.edge_m1_q == cfg_sig_edge - 4'd1 &&
                              dut.qty_bad_q == (cfg_qty == 32'd0 || cfg_qty > cfg_max_qty) && dut.base_q == cfg_base_px));
        end
`endif
        always_comb if (ok && !rst && PART == 2) begin
            c_ord:   cover (ord && cfg_sig_en && set_q);
            c_miss:  cover (upd && !was && cfg_sig_en && set_q && en3 && tr4 && thr && !cond && usable_q);
            c_guard: cover (upd && cfg_x_guard && en3 && tr4 && thr && tob_ask_vld && !cfg_sig_en && !cond && set_q);
            c_halt:  cover (upd && set_q && thr && tob_ask_vld && en3 && !tr4 && tr2 && v2);                      // the message two behind trades again: a T is between them
            c_again: cover (ord && set_q && !tr2 && v2);                                                          // and the last order in front of a halt
            c_all:   cover (rej && set_q && rej_reason == 4'b1111);
            c_edge:  cover (ord && set_q && tob_ask_px == buy_q && tob_ask_px == lo_q && tob_ask_px == hi_q);
        end
    end
endmodule

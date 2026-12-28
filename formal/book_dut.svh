// mdp_itch_book with free inputs.  Included at the top of the book_*.sv checkers: ports, the design as it is, and the reset at the start.
#(
    parameter int SYM_W = 3, parameter int LVL_W = 6, parameter int ORD_AW = 12, parameter int WAY_W = 2,
    parameter int WATCH = 0                                    // book_rows.sv: the stock that is watched; one run for each
) (
    input logic clk, rst, in_valid,
    input logic [15:0]  in_len,
    input logic [287:0] in_data,
    input logic         cfg_en, cfg_sig_en, cfg_x_guard, kill,
    input logic [31:0]  cfg_qty, cfg_max_qty, cfg_max_exp,
    input logic [(1<<SYM_W)*32-1:0] cfg_base_px, cfg_buy_px, cfg_col_lo, cfg_col_hi,
    input logic [3:0]   cfg_sig_edge,
    input logic [(1<<SYM_W)-1:0]    cfg_trading, exp_clr,
    input logic             rel_valid,
    input logic [SYM_W-1:0] rel_sym,
    input logic [7:0]       rel_ep,
    input logic [19:0]      rel_sh,
    input logic [(1<<SYM_W)*64-1:0] cfg_watch,
    input logic [63:0]  any                                    // one arbitrary value that never changes: the checkers cut out of it which set, stock or level they watch
);
    localparam int N_WAY = 1 << WAY_W, N_LVL = 1 << LVL_W, TAG_W = 64 - ORD_AW, KEY_W = 12, OC_W = ORD_AW + WAY_W, LQ_W = 32 + OC_W;
    typedef struct packed {
        logic             vld;
        logic [TAG_W-1:0] tag;
        logic [SYM_W-1:0] sym;
        logic             side;
        logic [LVL_W-1:0] lvl;
        logic [31:0]      rem;
    } ord_t;
    typedef struct packed {
        logic            one;
        logic [OC_W-1:0] n;
    } cnt_t;
    typedef logic [LQ_W-1:0]  qty_t;
    typedef logic [LVL_W-1:0] lvl_t;

    logic in_ready;
    mdp_itch_book #(.SYM_W(SYM_W), .LVL_W(LVL_W), .ORD_AW(ORD_AW), .WAY_W(WAY_W)) dut (
        .*, .in_ts('0), .ready(), .busy(), .fire_px(), .fire_sig(), .fire_neg(), .ord_valid(), .ord_sym(), .ord_lvl(), .ord_base(), .ord_qty(), .ord_ts(), .ord_ep(),
        .rej_valid(), .rej_sym(), .rej_reason(), .trading(), .drop_valid(), .drop_reason(), .ign_valid(),
        .tob_valid(), .tob_sym(), .tob_bid_vld(), .tob_bid_px(), .tob_ask_vld(), .tob_ask_px());

    logic        first = 1'b1;
    logic [63:0] any_l;
    always_ff @(posedge clk) begin
        first <= 1'b0;
        any_l <= any;
    end
    always_comb begin
`ifdef AFTER_SWEEP
        // for the cover points only: start where the sweep after a reset has just ended, instead of waiting 2^ORD_AW cycles for it.  RAMs: `initial` in the design
        if (first) assume (!rst && !dut.init_busy && {dut.dx_v, dut.dx_ph, dut.a_v, dut.a_ph, dut.w_v, dut.l_v} == '0 && {dut.c1_vld, dut.c2_vld, dut.c3_vld, dut.c4_vld} == '0);
        if (first) for (int g = 0; g < (2 << SYM_W); g++) assume (dut.mask[g] == '0);
`else
        if (first)  assume (rst);
`endif
        if (!first) assume (any == any_l);
    end

    // What a write does to the table: `old` is what the place held.  Proved in book_orders.sv for the step in RD and the step in WR, assumed in the other two.
    function automatic logic step_ok(input logic sub, ord, input logic [SYM_W-1:0] sym, input logic side, input lvl_t lvl, input logic [31:0] d, input ord_t x, old);
        if (d == '0) return 1'b0;
        if (!sub) return ord && !old.vld && x.vld && {x.sym, x.side, x.lvl, x.rem} == {sym, side, lvl, d};           // a new order of d shares
        if (!old.vld || {old.sym, old.side, old.lvl} != {sym, side, lvl}) return 1'b0;
        if (ord) return !x.vld && d == old.rem;                                                                        // the whole order goes
        return x.vld && {x.sym, x.side, x.lvl} == {sym, side, lvl} && d < old.rem && x.rem == old.rem - d;             // a part of it
    endfunction

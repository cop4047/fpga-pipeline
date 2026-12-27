// mdp_itch_book, level RAM: the total and the count of every level are the sum over the orders in the table, whatever hits the same level back to back.
//
// The sum over 16,384 orders is not computed.  It starts at 0 when the table has been cleared, and every write to the table changes it by what the place holds
// afterwards minus what it held before.  That is what the sum is, not an assumption about the design.
//
// Assumed: every write does to the table what step_ok says.  book_orders.sv proves that for every set.
module book_sums_props
`include "book_dut.svh"
    wire [SYM_W:0] row = any[SYM_W:0];                         // {stock, side} and level that are watched
    wire lvl_t     lvl = any[32 +: LVL_W];

    ord_t old [N_WAY];
    for (genvar i = 0; i < N_WAY; i++) begin : g_old
        assign old[i] = dut.g_way[i].ord_mem[dut.w_idx];
    end
    wire ord_t was = old[dut.w_way];
    ord_t      w_ent, a_ent;
    assign w_ent = dut.w_ent;
    assign a_ent = dut.a_ent;
    always_comb if (dut.w_v) assume (step_ok(dut.w_sub, dut.w_ord, dut.w_sym, dut.w_side, dut.w_lvl, dut.w_delta, w_ent, was));

    wire  out = was.vld   && {was.sym, was.side, was.lvl}       == {row, lvl};
    wire  in  = w_ent.vld && {w_ent.sym, w_ent.side, w_ent.lvl} == {row, lvl};
    qty_t            sum = '0;
    logic [OC_W-1:0] num = '0;                                    // like the count in the design: a full table on one level reads 0
    always_ff @(posedge clk)
        if (rst || dut.init_busy) begin
            sum <= '0;
            num <= '0;
        end else if (dut.w_v) begin
            sum <= sum - (out ? qty_t'(was.rem) : '0) + (in ? qty_t'(w_ent.rem) : '0);
            num <= num - OC_W'(out) + OC_W'(in);
        end

    qty_t mem [2 << SYM_W];
    cnt_t cnt [2 << SYM_W];
    for (genvar g = 0; g < (2 << SYM_W); g++) begin : g_mem
        assign mem[g] = dut.g_bank[g].mem[lvl];
        assign cnt[g] = dut.g_bank[g].cmem[lvl];
    end
    wire w_here = dut.w_v && {dut.w_sym, dut.w_side} == row && dut.w_lvl == lvl;
    wire a_here = dut.a_ok && {dut.a_sym, dut.a_side} == row && dut.a_lvl == lvl;
    logic here_q;
    always_ff @(posedge clk) here_q <= w_here;
    always_ff @(posedge clk) if (!first && !rst) begin
        a_sum:   assert (dut.init_busy || mem[row] == sum);
        a_num:   assert (dut.init_busy || cnt[row] == {num == OC_W'(1), num});
        a_read:  assert (!w_here || (dut.lvl_rd == mem[row] && dut.lvl_ct == cnt[row]));       // what WR adds to is what is stored, forwarded or not
        i_row:   assert (!dut.w_v || dut.w_row == ((2 << SYM_W)'(1) << {dut.w_sym, dut.w_side}));
        i_swept: assert (!(dut.init_busy && 32'(dut.init_cnt) > 32'(lvl)) || (mem[row] == '0 && cnt[row] == '0));
        i_init:  assert (!dut.init_busy || !(dut.dx_v || dut.a_v || dut.w_v));
        c_back:  cover (w_here && a_here && here_q);                                           // three in a row on the same level
        c_part:  cover (w_here && a_here && dut.w_sub && dut.w_ent.vld && !dut.a_sub);
        c_two:   cover (num == OC_W'(2) && w_here && dut.w_sub && dut.w_ord);
    end
endmodule

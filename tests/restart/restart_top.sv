// The design with one or two receive lines, one or two clocks, and the way back from the exchange, for restart.cpp.  Simulation only.
module restart_top #(parameter int ASYNC_CORE = 0, parameter int AB = 0) (
    input  logic         clk, clk_core, clk_a, clk_b, rst, m_tready,
    input  logic [511:0] cfg_watch,
    input  logic [47:0]  cfg_tok_prefix,
    input  logic [31:0]  cfg_max_exp, cfg_ox_first,
    input  logic         risk_kill,
    input  logic [7:0]   risk_exp_clr,
    input  logic [63:0]  s_tdata,
    input  logic [7:0]   s_tkeep,
    input  logic         s_tvalid, s_tlast, s_tuser,
    input  logic [63:0]  sb_tdata,
    input  logic [7:0]   sb_tkeep,
    input  logic         sb_tvalid, sb_tlast, sb_tuser,
    input  logic [63:0]  ox_tdata,
    input  logic [7:0]   ox_tkeep,
    input  logic         ox_tvalid, ox_tlast, ox_tuser,
    output logic [63:0]  m_tdata,
    output logic [7:0]   m_tkeep,
    output logic         m_tvalid, m_tlast,
    output logic [31:0]  ox_next,
    output logic         ox_gap,
    output logic [255:0] pos_shares, pos_open,
    output logic [7:0]   pos_err,
    output logic         o_ready, o_ord, o_lost, o_rej,  // an order is decided; the one decided a cycle earlier found no place; one is refused.  In the clock of the book
    output logic [7:0]   o_sym, o_rsym,
    output logic [3:0]   o_why,
    output logic [255:0] o_exp,                          // the exposures that the risk gate works with, and the clears as they reach it
    output logic [7:0]   o_clr,
    output logic [31:0]  cnt_ord, cnt_kill, cnt_ovf, cnt_rej, cnt_drop, cnt_gap, cnt_ab_miss_a, cnt_ab_miss_b, cnt_ab_use_a, cnt_ab_use_b,
    output logic [63:0]  cnt_ab_lost,
    output logic [31:0]  cnt_ox_pkt, cnt_ox_ahead, cnt_ox_bad, cnt_ox_msg, cnt_ox_unk, cnt_ox_rej, cnt_ox_brk
);
    logic [15:0] rsym;
    assign o_ord  = dut.ord_valid;
    assign o_sym  = dut.ord_sym[7:0];
    assign o_lost = dut.oq_ovf;
    assign o_rsym = rsym[7:0];
    assign o_clr  = dut.u_book.exp_clr & ~dut.u_book.exp_clr_q;
    for (genvar i = 0; i < 8; i++) begin : g_exp
        assign o_exp[32*i +: 32] = dut.u_book.exposure[i];
    end
    /* verilator lint_off PINMISSING */
    mdp_itch_top #(.ASYNC_CORE(ASYNC_CORE), .AB(AB)) dut (
        .clk, .clk_core, .rst, .cfg_md_dport(16'd26477), .cfg_session("MDPIPE0001"), .cfg_watch, .cfg_base_px({8{32'd1000000}}), .cfg_buy_px({8{32'd1003000}}), .cfg_qty(32'd100), .cfg_en(1'b1),
        .cfg_trading('1), .cfg_sig_en(1'b0), .cfg_sig_edge('0), .cfg_x_guard(1'b0), .cfg_max_qty(32'd1000), .cfg_max_exp, .cfg_col_lo('0), .cfg_col_hi('1), .risk_kill, .risk_exp_clr,
        .cfg_dst_mac(48'h020000000001), .cfg_src_mac(48'h020000000002), .cfg_src_ip(32'h0A000002), .cfg_dst_ip(32'h0A000003), .cfg_sport(16'd4000), .cfg_odport(16'd5000),
        .cfg_ip_csum(16'h1234), .cfg_tok_prefix, .cfg_tif(32'd99999), .cfg_firm("    "), .cfg_display("Y"), .cfg_capacity("P"), .cfg_iso("N"), .cfg_min_qty('0), .cfg_cross("N"), .cfg_customer("N"),
        .cfg_pos_en(1'b1), .cfg_ox_first, .ox_tdata, .ox_tkeep, .ox_tvalid, .ox_tlast, .ox_tuser, .ox_next, .ox_gap, .pos_shares, .pos_open, .pos_err,
        .cfg_ptp_inc(40'h666666666), .cfg_ptp_trim('0), .ptp_set_en(1'b0), .ptp_set_time('0), .stat_clear(1'b0),
        .s_tdata, .s_tkeep, .s_tvalid, .s_tlast, .s_tuser,
        .clk_a, .clk_b, .sb_tdata, .sb_tkeep, .sb_tvalid, .sb_tlast, .sb_tuser, .cfg_ab_hold(16'd600),
        .m_tdata, .m_tkeep, .m_tvalid, .m_tlast, .m_tready,
        .tap_rej_valid(o_rej), .tap_rej_sym(rsym), .tap_rej_reason(o_why), .hist_rd_en(1'b0), .hist_rd_bin('0),
        .cnt_ord, .cnt_kill, .cnt_ovf, .cnt_rej, .cnt_drop, .cnt_gap, .cnt_ab_miss_a, .cnt_ab_miss_b, .cnt_ab_use_a, .cnt_ab_use_b, .cnt_ab_lost, .cnt_ox_pkt, .cnt_ox_ahead, .cnt_ox_bad, .cnt_ox_msg, .cnt_ox_unk, .cnt_ox_rej, .cnt_ox_brk, .o_ready);
    /* verilator lint_on PINMISSING */
endmodule

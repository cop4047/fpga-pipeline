// The design (one receive line) in front of a MAC, for send.cpp.  Simulation only.
//   tb_mac = 0  m_tready is tb_ready: the harness plays the MAC
//   tb_mac = 1  m_axis goes to the transmit half of the open-source 10GBASE-R MAC (verilog-ethernet, axis_baser_tx_64.v, see tests/moonshot/fetch_mac.sh), which has its own reset
module send_top #(parameter int ASYNC_CORE = 0) (
    input  logic         clk, clk_core, rst, mac_rst, tb_mac, tb_ready,
    input  logic [255:0] cfg_base_px, cfg_buy_px, cfg_col_hi,
    input  logic [511:0] cfg_watch,
    input  logic         cfg_x_guard,
    input  logic [47:0]  cfg_tok_prefix,
    input  logic         risk_kill,
    input  logic [7:0]   risk_exp_clr,
    input  logic [31:0]  cfg_max_exp,
    input  logic [63:0]  s_tdata,
    input  logic [7:0]   s_tkeep,
    input  logic         s_tvalid, s_tlast,
    output logic [63:0]  m_tdata,
    output logic [7:0]   m_tkeep,
    output logic         m_tvalid, m_tlast, m_tready,
    output logic [63:0]  enc_data,                       // what the MAC sends: 64b/66b blocks before the scrambler
    output logic [1:0]   enc_hdr,
    output logic         underflow,
    output logic         o_ready, o_ord, o_lost, o_rej,  // an order is decided; the one decided a cycle earlier found no place; one is refused.  In the clock of the book
    output logic [3:0]   o_why,
    output logic [31:0]  cnt_ord, cnt_kill, cnt_ovf, cnt_rej, cnt_drop, lat_cnt,
    output logic [7:0]   ordq
);
    logic mac_ready;
    assign m_tready = tb_mac ? mac_ready : tb_ready;
    assign o_ord    = dut.ord_valid;
    assign o_lost   = dut.oq_ovf;
    /* verilator lint_off PINMISSING */
    mdp_itch_top #(.ASYNC_CORE(ASYNC_CORE)) dut (
        .clk, .clk_core, .rst, .cfg_md_dport(16'd26477), .cfg_session("MDPIPE0001"), .cfg_watch, .cfg_base_px, .cfg_buy_px, .cfg_qty(32'd100), .cfg_en(1'b1), .cfg_trading('1),
        .cfg_sig_en(1'b0), .cfg_sig_edge('0), .cfg_x_guard, .cfg_max_qty(32'd1000), .cfg_max_exp, .cfg_col_lo('0), .cfg_col_hi, .risk_kill, .risk_exp_clr,
        .cfg_dst_mac(48'h020000000001), .cfg_src_mac(48'h020000000002), .cfg_src_ip(32'h0A000002), .cfg_dst_ip(32'h0A000003), .cfg_sport(16'd4000), .cfg_odport(16'd5000),
        .cfg_ip_csum(16'h1234), .cfg_tok_prefix, .cfg_tif('0), .cfg_firm("    "), .cfg_display("Y"), .cfg_capacity("P"), .cfg_iso("N"), .cfg_min_qty('0), .cfg_cross("N"), .cfg_customer("N"),
        .cfg_ptp_inc(40'h666666666), .cfg_ptp_trim('0), .ptp_set_en(1'b0), .ptp_set_time('0), .stat_clear(1'b0),
        .s_tdata, .s_tkeep, .s_tvalid, .s_tlast, .s_tuser(1'b0),
        .clk_a(1'b0), .clk_b(1'b0), .sb_tdata('0), .sb_tkeep('0), .sb_tvalid(1'b0), .sb_tlast(1'b0), .sb_tuser(1'b0), .cfg_ab_hold('0),
        .m_tdata, .m_tkeep, .m_tvalid, .m_tlast, .m_tready,
        .tap_rej_valid(o_rej), .tap_rej_reason(o_why), .lat_cnt, .hist_rd_en(1'b0), .hist_rd_bin('0),
        .cnt_ord, .cnt_kill, .cnt_ovf, .cnt_rej, .cnt_drop, .o_ready, .dbg_ordq_count(ordq));
    axis_baser_tx_64 mac (
        .clk, .rst(mac_rst), .s_axis_tdata(m_tdata), .s_axis_tkeep(m_tkeep), .s_axis_tvalid(m_tvalid && tb_mac), .s_axis_tready(mac_ready), .s_axis_tlast(m_tlast), .s_axis_tuser(1'b0),
        .encoded_tx_data(enc_data), .encoded_tx_hdr(enc_hdr), .ptp_ts('0), .cfg_ifg(8'd12), .cfg_tx_enable(1'b1), .error_underflow(underflow));
    /* verilator lint_on PINMISSING */
endmodule

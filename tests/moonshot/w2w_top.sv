// Wire-to-wire test top (simulation only): the unmodified mdp_itch_top on one clock, between the receive and the transmit side of
// the open-source 10GBASE-R MAC/PCS eth_mac_phy_10g (verilog-ethernet, 64 bits at 156.25 MHz, see fetch_mac.sh).
//
//   serdes_rx (66 bits per cycle) -> PCS + MAC -> mdp_itch_top -> MAC + PCS -> serdes_tx
//
// tb_direct = 0  m_axis is wired to the MAC, tready included: the TX FIFO in the design holds what the MAC does not take.
// tb_direct = 1  the design is told that the MAC is always ready, as it assumed until the TX FIFO was built in: beats are lost (finding 4 of docs/AUDIT.md).
// Receive and transmit share one clock, as mdp_itch_top requires.  On a board that means clocking TX from the recovered clock.
module w2w_top (
    input  logic         clk, rst,
    input  logic         tb_direct,                      // constant during a run
    input  logic [2:0]   tb_break,                       // fault planted in the shadow trigger, see fast_trigger.sv
    input  logic         tb_nofcs,                       // 1: the design is not told what the MAC found wrong (finding 3 of docs/AUDIT.md)
    input  logic [63:0]  serdes_rx_data,
    input  logic [1:0]   serdes_rx_hdr,
    output logic [63:0]  serdes_tx_data,
    output logic [1:0]   serdes_tx_hdr,
    // configuration of mdp_itch_top
    input  logic [15:0]  cfg_md_dport,
    input  logic [79:0]  cfg_session,
    input  logic [511:0] cfg_watch,
    input  logic [255:0] cfg_base_px, cfg_buy_px,
    input  logic [31:0]  cfg_qty,
    input  logic         cfg_en, cfg_sig_en, cfg_x_guard,
    input  logic [7:0]   cfg_trading,
    input  logic [3:0]   cfg_sig_edge,
    input  logic [31:0]  cfg_max_qty, cfg_max_exp,
    input  logic [255:0] cfg_col_lo, cfg_col_hi,
    input  logic         risk_kill,
    input  logic [47:0]  cfg_dst_mac, cfg_src_mac,
    input  logic [31:0]  cfg_src_ip, cfg_dst_ip,
    input  logic [15:0]  cfg_sport, cfg_odport, cfg_ip_csum,
    input  logic [47:0]  cfg_tok_prefix,
    input  logic [31:0]  cfg_tif, cfg_firm,
    input  logic [7:0]   cfg_display, cfg_capacity, cfg_iso,
    input  logic [31:0]  cfg_min_qty,
    input  logic [7:0]   cfg_cross, cfg_customer,
    // for the harness
    output logic         o_ready, block_lock,
    output logic         rx_v, rx_last, rx_bad,          // receive AXI-Stream; rx_bad: the MAC rejects the frame that ends here
    output logic         ord_v, ord_last,                // m_axis: a beat that the design hands over
    output logic         lost,                           // a beat that the design handed over and the MAC did not take
    output logic [31:0]  tx_depth,                       // deepest fill of the TX FIFO
    output logic         lat_valid,
    output logic [39:0]  lat_value,
    output logic         tap_tob_valid, tap_drop_valid, tap_rej_valid,
    output logic [31:0]  cnt_frm_good, cnt_frm_bad, cnt_fcs, cnt_msg, cnt_ord, cnt_drop, cnt_rej, cnt_ovf, cnt_trunc,
    output logic [31:0]  ft_same, ft_missed, ft_false, ft_other, ft_older
);
    // ---- MAC and PCS
    logic [63:0] rx_d, tx_d;
    logic [7:0]  rx_k, tx_k;
    logic        tx_v, tx_r, tx_l;
    logic [6:0]  fill;
    logic        unused_ok;
    logic [95:0] u0, u1;
    logic [15:0] u2;
    logic [1:0]  u4, u6;
    logic [6:0]  u7;
    logic        u3, u5, u8, u9, u10, u11, u12, u13, u14;
    assign unused_ok = &{1'b0, u0, u1, u2, u3, u4, u5, u6, u7, u8, u9, u10, u11, u12, u13, u14};
    eth_mac_phy_10g u_mac (
        .rx_clk(clk), .rx_rst(rst), .tx_clk(clk), .tx_rst(rst),
        .tx_axis_tdata(tx_d), .tx_axis_tkeep(tx_k), .tx_axis_tvalid(tx_v), .tx_axis_tready(tx_r), .tx_axis_tlast(tx_l), .tx_axis_tuser(1'b0),
        .rx_axis_tdata(rx_d), .rx_axis_tkeep(rx_k), .rx_axis_tvalid(rx_v), .rx_axis_tlast(rx_last), .rx_axis_tuser(rx_bad),
        .serdes_tx_data(serdes_tx_data), .serdes_tx_hdr(serdes_tx_hdr), .serdes_rx_data(serdes_rx_data), .serdes_rx_hdr(serdes_rx_hdr),
        .serdes_rx_bitslip(u13), .serdes_rx_reset_req(u14),
        .tx_ptp_ts(96'd0), .rx_ptp_ts(96'd0), .tx_axis_ptp_ts(u0), .tx_axis_ptp_ts_tag(u2), .tx_axis_ptp_ts_valid(u3),
        .tx_start_packet(u4), .tx_error_underflow(u5), .rx_start_packet(u6), .rx_error_count(u7), .rx_error_bad_frame(u8),
        .rx_error_bad_fcs(u9), .rx_bad_block(u10), .rx_block_lock(block_lock), .rx_high_ber(u11), .rx_status(u12),
        .cfg_ifg(8'd12), .cfg_tx_enable(1'b1), .cfg_rx_enable(1'b1), .cfg_tx_prbs31_enable(1'b0), .cfg_rx_prbs31_enable(1'b0));
    assign u1 = '0;

    // ---- the design
    /* verilator lint_off PINCONNECTEMPTY */
    mdp_itch_top dut (
        .clk, .clk_core(1'b0), .rst, .cfg_md_dport, .cfg_session, .cfg_watch, .cfg_base_px, .cfg_buy_px, .cfg_qty, .cfg_en, .cfg_trading,
        .cfg_sig_en, .cfg_sig_edge, .cfg_x_guard, .cfg_max_qty, .cfg_max_exp, .cfg_col_lo, .cfg_col_hi, .risk_kill, .risk_exp_clr('0),
        .cfg_pos_en(1'b0), .cfg_ox_first(32'd1), .ox_tdata('0), .ox_tkeep('0), .ox_tvalid(1'b0), .ox_tlast(1'b0), .ox_tuser(1'b0),
        .ox_next(), .ox_gap(), .pos_shares(), .pos_open(), .pos_err(),
        .cnt_ox_pkt(), .cnt_ox_ahead(), .cnt_ox_bad(), .cnt_ox_msg(), .cnt_ox_unk(), .cnt_ox_rej(), .cnt_ox_brk(),
        .cfg_dst_mac, .cfg_src_mac, .cfg_src_ip, .cfg_dst_ip, .cfg_sport, .cfg_odport, .cfg_ip_csum, .cfg_tok_prefix, .cfg_tif, .cfg_firm,
        .cfg_display, .cfg_capacity, .cfg_iso, .cfg_min_qty, .cfg_cross, .cfg_customer,
        .cfg_ptp_inc(40'h666666666), .cfg_ptp_trim('0), .ptp_set_en(1'b0), .ptp_set_time('0), .stat_clear(1'b0), .ptp_time(),
        .s_tdata(rx_d), .s_tkeep(rx_k), .s_tvalid(rx_v), .s_tlast(rx_last), .s_tuser(rx_bad && !tb_nofcs),
        .clk_a(1'b0), .clk_b(1'b0), .sb_tdata('0), .sb_tkeep('0), .sb_tvalid(1'b0), .sb_tlast(1'b0), .sb_tuser(1'b0), .cfg_ab_hold('0),
        .m_tdata(tx_d), .m_tkeep(tx_k), .m_tvalid(tx_v), .m_tlast(tx_l), .m_tready(tx_r || tb_direct),
        .tap_tob_valid, .tap_tob_sym(), .tap_tob_bid_vld(), .tap_tob_bid_px(), .tap_tob_ask_vld(), .tap_tob_ask_px(),
        .tap_drop_valid, .tap_drop_reason(), .tap_rej_valid, .tap_rej_sym(), .tap_rej_reason(), .tap_trading(),
        .lat_valid, .lat_value, .lat_last(), .lat_min(), .lat_max(), .lat_sum(), .lat_cnt(),
        .hist_rd_en(1'b0), .hist_rd_bin('0), .hist_rd_valid(), .hist_rd_cnt(),
        .cnt_frm_good, .cnt_frm_bad, .cnt_fcs, .cnt_hb(), .cnt_eos(), .cnt_gap(), .cnt_far(), .cnt_dup(), .cnt_trunc, .cnt_msg, .cnt_ign(), .cnt_drop, .cnt_ord,
        .cnt_ovf, .cnt_rej, .cnt_kill(), .cnt_ab_use_a(), .cnt_ab_use_b(), .cnt_ab_miss_a(), .cnt_ab_miss_b(), .cnt_ab_lost(), .cnt_ab_cut_a(), .cnt_ab_cut_b(), .o_ready, .dbg_msgq_count(), .dbg_ordq_count(), .dbg_txq_count(fill));
    /* verilator lint_on PINCONNECTEMPTY */
    assign ord_v    = tx_v && (tx_r || tb_direct);
    assign ord_last = tx_l;
    assign lost     = ord_v && !tx_r;
    always_ff @(posedge clk) tx_depth <= rst ? '0 : 32'(fill) > tx_depth ? 32'(fill) : tx_depth;

    // ---- shadow of a trigger that does not wait for the book
    logic [11:0]      i1, i2;
    logic [3:0][56:0] set1, set2;                        // {vld, tag[52], sym[3], side} of the four places, as they are in this cycle
    for (genvar w = 0; w < 4; w++) begin : g_set         // an entry of the table goes on with level[6], shares[32]
        assign set1[w] = dut.u_book.g_way[w].ord_mem[i1][94:38];
        assign set2[w] = dut.u_book.g_way[w].ord_mem[i2][94:38];
    end
    wire  [94:0] w_ent = dut.u_book.w_ent;
    always_ff @(posedge clk)                             // the slices still mean what they say
        if (dut.u_book.w_v && ({dut.u_book.w_ent.vld, dut.u_book.w_ent.tag, dut.u_book.w_ent.sym, dut.u_book.w_ent.side, dut.u_book.w_ent.lvl, dut.u_book.w_ent.rem} != w_ent
                               || $bits(dut.u_book.w_ent) != 95 || dut.u_book.KEY_W != 12))
            $fatal(1, "w2w_top: order-table entry changed");
    logic [7:0]  exp_ok_n;                               // the book's exp_ok of the next cycle: the order that is just being sent counts
    always_comb for (int i = 0; i < 8; i++)
        exp_ok_n[i] = $signed({2'b00, dut.u_book.exposure[i]}) + $signed({2'b00, (dut.u_book.ord_valid && dut.u_book.ord_sym == 16'(i)) ? cfg_qty : 32'd0})
                      <= dut.u_book.exp_room;
    fast_trigger u_fast (
        .clk, .rst, .BREAK(tb_break), .v_in(dut.book_in_valid && dut.book_in_ready), .len_in(dut.book_word[303:288]), .m_in(dut.book_word[287:0]),
        .en(dut.u_book.en_q),
        .base_px(cfg_base_px), .watch(cfg_watch), .lim(dut.u_book.lim_mem),
        .fired(dut.u_book.fired), .exp_ok(exp_ok_n), .kill(dut.u_book.kill), .qty_bad(dut.u_book.qty_bad_q),
        .idx1(i1), .idx2(i2), .set1, .set2,
        .w_v(dut.u_book.w_v), .w_fin(dut.u_book.fin), .w_cond(dut.u_book.cond_px),
        .w_idx(dut.u_book.w_idx), .w_way(dut.u_book.w_way), .w_ent(w_ent[94:38]), .w_sym(dut.u_book.w_sym),
        .older(dut.u_book.dx_v || dut.u_book.a_v),
        .b_fire(dut.u_book.go_px || (dut.u_book.go_sig && dut.u_book.z_neg)), .b_rej(dut.u_book.rej_px || (dut.u_book.rej_sig && dut.u_book.z_neg)),
        .b_sym(dut.u_book.w_sym), .b_lvl(dut.u_book.n_ask_lvl),
        .n_same(ft_same), .n_missed(ft_missed), .n_false(ft_false), .n_other(ft_other), .n_older(ft_older));
endmodule

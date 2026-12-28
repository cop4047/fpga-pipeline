// What track_props.sv takes for granted about mdp_ouch_tx: `take` comes at least 12 cycles after the last one, and take_id is 1, 2, 3 ... from the reset on.  Everything else is arbitrary in every cycle.
module tx_props (
    input logic clk, rst, fire_px, fire_sig, fire_neg, start,
    input logic [79:0] req_data
);
    logic        take, m_tvalid, m_tlast;
    logic [31:0] take_id;
    logic [63:0] m_tdata;
    logic [7:0]  m_tkeep;
    mdp_ouch_tx #(.SYM_W(3)) dut (.*, .cfg_dst_mac('0), .cfg_src_mac('0), .cfg_src_ip('0), .cfg_dst_ip('0), .cfg_sport('0), .cfg_odport('0), .cfg_ip_csum('0), .cfg_watch('0), .cfg_tok_prefix('0),
        .cfg_tif('0), .cfg_firm('0), .cfg_display('0), .cfg_capacity('0), .cfg_iso('0), .cfg_min_qty('0), .cfg_cross('0), .cfg_customer('0));
    logic        ok = 1'b0;
    logic [31:0] n;                                            // takes since the reset
    logic [3:0]  ago;                                          // cycles since the last one, stops at 12
    always_ff @(posedge clk) begin
        if (rst) begin
            ok <= 1'b1; n <= '0; ago <= 4'd12;
        end else begin
            n   <= n + 32'(take);
            ago <= take ? 4'd1 : (ago == 4'd12) ? ago : ago + 4'd1;
        end
    end
    always_comb if (ok) begin
        a_apart: assert (!take || ago == 4'd12);
        a_id:    assert (!take || take_id == n + 32'd1);
`ifndef PORTS
        i_cnt:   assert (dut.cnt <= 4'd11 && ago <= 4'd12 && (dut.cnt < 4'd2 || ago == dut.cnt - 4'd1) && (dut.cnt != 4'd0 || ago >= 4'd11) && (dut.cnt != 4'd1 || ago == 4'd12));
        i_seq:   assert (dut.seq == n + 32'(dut.cnt < 4'd2));
`endif
        c_next:  cover (take && take_id == 32'd3);
    end
endmodule

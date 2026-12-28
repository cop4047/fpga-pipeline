// mdp_rx_cdc: what it writes into its FIFO, whenever that one is full.  That the FIFO itself loses and changes nothing is proved in async_fifo.sv.
//
// The FIFO is replaced by the stand-in below, whose `wfull` may be anything in any cycle: it is wired to the input `rst`, which goes nowhere else.
// Every beat that is written is compared with the beat on s_* in that cycle, and both sides count their beats.
module mdp_async_fifo #(
    parameter int W = 64,
    parameter int AW = 4,
    parameter int REG_OUT = 0
) (
    input  logic wclk, wrst, wr_en, input logic [W-1:0] wr_data, output logic wfull, wovf, output logic [AW:0] wcount,
    input  logic rclk, rrst, rd_en, output logic [W-1:0] rd_data, output logic rempty, output logic [AW:0] rcount
);
    assign wfull = rrst;
    assign {wovf, wcount, rd_data, rempty, rcount} = '0;
endmodule

module rx_cdc_props (
    input logic clk, rrst, rst,
    input logic [63:0] s_tdata, input logic [7:0] s_tkeep, input logic s_tvalid, s_tlast, s_tuser
);
    logic ovf, m_tvalid, m_tlast, m_tuser;
    logic [63:0] m_tdata;
    logic [7:0] m_tkeep;
    mdp_rx_cdc dut (.rclk(clk), .*);

    logic first = 1'b1;
    always_ff @(posedge clk) first <= 1'b0;
    always_comb if (first) assume (rrst);

    logic [15:0] n_in, n_wr;                                   // beats of the frame on s_*, and of the one being written
    logic        hole, lost_q;                                 // a beat of the frame on s_* has not been written
    wire         wr    = dut.u_fifo.wr_en && !dut.u_fifo.wfull;
    wire         w_usr = dut.u_fifo.wr_data[73], w_lst = dut.u_fifo.wr_data[72];
    wire         same  = s_tvalid && dut.u_fifo.wr_data == {s_tuser, s_tlast, s_tkeep, s_tdata};
    always_comb assume (n_in != '1 && n_wr != '1);             // a frame has fewer than 65,535 beats
    always_ff @(posedge clk) begin
        if (rrst) begin n_in <= '0; n_wr <= '0; hole <= 1'b0; lost_q <= 1'b0; end
        else begin
            if (s_tvalid) n_in <= s_tlast ? '0 : n_in + 1'b1;
            if (wr)       n_wr <= w_lst ? '0 : n_wr + 1'b1;
            if (s_tvalid) hole <= !s_tlast && (hole || !(wr && same && !dut.end_q));
            lost_q <= s_tvalid && !hole && !(wr && same && !dut.end_q);
        end
    end
    always_ff @(posedge clk) if (!first && !rrst) begin
        a_good:  assert (!(wr && w_lst && !w_usr) || (same && !hole && n_wr == n_in));     // an end that says "intact": this very frame, complete
        a_beat:  assert (!(wr && !w_lst) || (same && !hole && n_wr == n_in));              // any other beat: the next one of the frame on s_*
        a_ovf:   assert (ovf == lost_q);                                                   // one pulse for each frame with a hole
        i_hole:  assert (hole == dut.skip_q);
        i_open:  assert ((dut.open_q || dut.end_q) == (n_wr != '0) && !(dut.open_q && dut.end_q));
        i_step:  assert (!dut.open_q || (n_wr == n_in && !hole));
        i_new:   assert (dut.open_q || hole || n_in == '0);
    end
    always_ff @(posedge clk) if (!first && !rrst) begin
        c_cut:   cover (wr && w_lst && w_usr && dut.end_q && s_tvalid && n_in == 16'd0);   // the end of a cut frame is written while the next frame begins
        c_after: cover (wr && w_lst && !w_usr && n_wr == 16'd2 && lost_q == 1'b0);
    end
endmodule

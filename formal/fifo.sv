// mdp_fifo: what a FIFO has to do, in terms of its ports, and the facts about its registers that make the proof go through by induction.
//
// `pick` is free.  It marks any accepted word, whose value and place in the queue are then followed until it is read.  A proof for every `pick` is a
// proof for every word: none is lost, changed, doubled or overtaken.  A reset may come in any cycle.
module fifo_props #(
    parameter int W  = 120,
    parameter int AW = 7
) (
    input logic clk, rst, wr_en, rd_en, pick,
    input logic [W-1:0] wr_data
);
    localparam int N = 1 << AW;
    logic [W-1:0] rd_data;
    logic         empty, ovf;
    logic [AW:0]  count;
    mdp_fifo #(.W(W), .AW(AW)) dut (.*);

    logic first = 1'b1;
    always_ff @(posedge clk) first <= 1'b0;
    always_comb if (first) assume (rst);                       // the only assumption: it starts with a reset

    logic [AW:0]  occ;                                         // words that must be stored
    logic         trk, lost_q;
    logic [AW:0]  pos;                                         // words in front of the marked one
    logic [W-1:0] val;
    wire put = wr_en && occ != (AW+1)'(N);
    wire get = rd_en && occ != '0;
    always_ff @(posedge clk) begin
        lost_q <= !rst && wr_en && !put;
        occ    <= rst ? '0 : occ + (AW+1)'(put) - (AW+1)'(get);
        if (rst)                             trk <= 1'b0;
        else if (!trk && put && pick)        begin trk <= 1'b1; val <= wr_data; pos <= occ - (AW+1)'(get); end
        else if (trk && get) begin
            pos <= pos - 1'b1;
            if (pos == '0) trk <= 1'b0;
        end
    end

    always_ff @(posedge clk) if (!first) begin
        // the ports
        a_count: assert (count == occ);
        a_empty: assert (empty == (occ == '0));
        a_ovf:   assert (ovf == lost_q);
        a_word:  assert (!trk || pos != '0 || (!empty && rd_data == val));
        // the registers
        i_occ:   assert (occ <= (AW+1)'(N) && dut.wp - dut.rp == occ);
        i_next:  assert (dut.rp_p1 == dut.rp + 1'b1);
        i_head:  assert (occ == '0 || dut.head == dut.mem[dut.rp[AW-1:0]]);
        i_pos:   assert (!trk || (pos < occ && dut.mem[AW'(dut.rp + pos)] == val));
    end
    always_ff @(posedge clk) if (!first && !rst) begin
        c_full:  cover (occ == (AW+1)'(N) && wr_en && rd_en);
        c_drop:  cover (ovf);
        c_last:  cover (trk && pos == '0 && rd_en && occ == (AW+1)'(1) && wr_en);
        c_wrap:  cover (dut.rp == '1 && rd_en && !empty);
    end
endmodule

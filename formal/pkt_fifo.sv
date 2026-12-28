// mdp_pkt_fifo: words stay hidden until their packet is known to be good.  Same method as fifo.sv.
//
// The marked word is followed from the write on, hidden or not, and also if it goes straight through in the cycle it is written.
module pkt_fifo_props #(
    parameter int W  = 344,
    parameter int AW = 7
) (
    input logic clk, rst, wr_en, wr_commit, wr_abort, rd_en, pick,
    input logic [W-1:0] wr_data
);
    localparam int N = 1 << AW;
    typedef logic [AW+1:0] cnt;                                 // one bit more than needed: a sum of two must not wrap
    logic [W-1:0] rd_data;
    logic         rd_valid, ovf;
    logic [AW:0]  count;
    mdp_pkt_fifo #(.W(W), .AW(AW)) dut (.*);

    logic first = 1'b1;
    always_ff @(posedge clk) first <= 1'b0;
    always_comb begin
        if (first) assume (rst);
        assume (!(wr_commit && wr_abort));                     // a packet is good or damaged.  Proved for the framer in frame_end.sv
    end

    cnt           vis, hid;                                    // stored words of good packets; of the packet that is still open
    logic         trk, lost_q;
    cnt           pos;
    logic [W-1:0] val;
    wire          put   = wr_en && vis + hid != cnt'(N);
    wire cnt      open  = hid + cnt'(put);                     // the open packet with the word of this cycle
    wire cnt      ready = vis + (wr_commit ? open : '0);       // may be read in this cycle
    wire          get   = rd_en && ready != '0;
    wire cnt      left  = ready - cnt'(get);                   // good words that stay
    // the marked word in this cycle
    wire          now   = trk || (put && pick);
    wire cnt      place = trk ? pos : vis + hid;
    wire [W-1:0]  value = trk ? val : wr_data;
    always_ff @(posedge clk) begin
        lost_q <= !rst && wr_en && !put;
        vis    <= rst ? '0 : left;
        hid    <= (rst || wr_commit || wr_abort) ? '0 : open;
        trk    <= !rst && now && !(get && place == '0) && !(wr_abort && place >= vis);      // read, or gone with its packet
        pos    <= place - cnt'(get);
        val    <= value;
    end

    always_ff @(posedge clk) if (!first) begin
        // the ports
        a_valid: assert (rd_valid == (ready != '0));           // no word of an open or damaged packet is offered, no good one withheld
        a_word:  assert (!(now && place == '0 && rd_valid) || rd_data == value);
        a_count: assert (cnt'(count) == vis + hid);
        a_ovf:   assert (ovf == lost_q);
        // the registers
        i_sum:   assert (vis <= cnt'(N) && hid <= cnt'(N) && vis + hid <= cnt'(N));
        i_ptr:   assert ((AW+1)'(dut.wp - dut.rp) == (AW+1)'(vis + hid) && (AW+1)'(dut.cp - dut.rp) == (AW+1)'(vis) && dut.rp_p1 == dut.rp + 1'b1 && dut.rp_p2 == AW'(dut.rp + 2'd2));
        i_flag:  assert (dut.any_q == (vis + hid != '0) && dut.vis_q == (vis != '0));
        i_head:  assert (!dut.any_q || dut.head == dut.mem[dut.rp[AW-1:0]]);
        i_nxt:   assert (vis + hid < cnt'(2) || dut.nxt == dut.mem[dut.rp_p1[AW-1:0]]);
        i_pos:   assert (!trk || (pos < vis + hid && dut.mem[AW'(dut.rp + pos)] == val));
    end
    always_ff @(posedge clk) if (!first && !rst) begin
        c_pass:  cover (rd_valid && rd_en && !dut.any_q);                     // straight through
        c_abort: cover (wr_abort && vis != '0 && hid > cnt'(2) && wr_en && rd_en);
        c_full:  cover (vis + hid == cnt'(N) && hid != '0 && vis != '0 && wr_en);
        c_drop:  cover (ovf && wr_commit);
        c_third: cover (rd_valid && rd_en && wr_en && !wr_abort && vis + hid == cnt'(2));      // the third word comes while the first one goes
        c_mark:  cover (trk && pos == '0 && rd_valid && rd_en && hid != '0);
    end
endmodule

// The hold FIFO before and after commit 34f03d9, side by side, with the same inputs.  Run by prove.py; result: docs/AUDIT.md, "Checked without a finding".
//
// The commit moves the read of the memory: the second oldest word gets a register of its own, so that a read no longer addresses the memory.  It says "No cycle more".
// Its own tests and proofs compare the FIFO with a rule that was written down for it.  Here the reference is the FIFO as it was: if no port differs in any cycle, whatever is known
// about the design with the old one holds with the new one, too.
//
// Promises, fixed before the first run:
//   1  rd_valid, rd_data, count and ovf are the same in every cycle: for every input, a reset in any cycle and of any length included, and also rd_data while rd_valid is low.
//      At the three sizes that are built (344 x 128 one line, 408 x 256 two lines, 69 x 64 answers of the exchange) and at the smallest that the module allows (4 places)
//   2  the only assumption is a reset in the first cycle and that a packet is not good and damaged at once.  What happens without the second one is looked at, not promised
//   3  every situation c_* comes up
//   4  every fault that prove.py plants in the new FIFO shows at the ports (a_*), in a run from the reset on; the one that the commit calls equivalent is proved to be that
// i_* are what the induction rests on.  A statement about "the word at place k" with k free but fixed is one about every place.
module hold_miter #(
    parameter int W  = 344,
    parameter int AW = 7
) (
    input logic          clk, rst, wr_en, wr_commit, wr_abort, rd_en,
    input logic [W-1:0]  wr_data,
    input logic [AW-1:0] k
);
    localparam int N = 1 << AW;
    logic [W-1:0] o_data, n_data;
    logic         o_valid, n_valid, o_ovf, n_ovf;
    logic [AW:0]  o_count, n_count;
    mdp_pkt_fifo_old #(.W(W), .AW(AW)) o (.*, .rd_valid(o_valid), .rd_data(o_data), .count(o_count), .ovf(o_ovf));
    mdp_pkt_fifo     #(.W(W), .AW(AW)) n (.*, .rd_valid(n_valid), .rd_data(n_data), .count(n_count), .ovf(n_ovf));

    logic          first = 1'b1;
    logic [AW-1:0] kq;
    always_ff @(posedge clk) begin
        first <= 1'b0;
        if (first) kq <= k;
    end
    always_comb begin
        if (first) assume (rst);
`ifndef BOTH_ENDS
        assume (!(wr_commit && wr_abort));
`endif
    end

    always_ff @(posedge clk) if (!first) begin
        a_valid: assert (o_valid == n_valid);
        a_data:  assert ((n.any_q && n.rp[AW-1:0] != kq) || o_data == n_data);
        a_count: assert (o_count == n_count);
        a_ovf:   assert (o_ovf == n_ovf);
`ifndef PORTS
        i_same:  assert (o.wp == n.wp && o.cp == n.cp && o.rp == n.rp && o.rp_p1 == n.rp_p1 && o.any_q == n.any_q && o.vis_q == n.vis_q);
        i_next:  assert (n.rp_p1 == (AW+1)'(n.rp + 1'b1) && n.rp_p2 == AW'(n.rp + 2'd2));
        i_order: assert (n_count <= (AW+1)'(N) && (AW+1)'(n.cp - n.rp) <= n_count && n.any_q == (n.wp != n.rp) && n.vis_q == (n.cp != n.rp));
        i_mem:   assert ({1'b0, AW'(kq - n.rp[AW-1:0])} >= n_count || o.mem[kq] == n.mem[kq]);      // only places in use: the others may never have been written
        i_head:  assert (!n.any_q || n.rp[AW-1:0] != kq || (o.head == n.mem[kq] && n.head == n.mem[kq]));
        i_nxt:   assert (n_count < (AW+1)'(2) || n.rp_p1[AW-1:0] != kq || n.nxt == n.mem[kq]);
`endif
    end

    // ---- situations
    logic dead;                                              // nxt holds a word of a damaged packet that is gone
    logic was_full;
    always_ff @(posedge clk) begin
        dead     <= !rst && ((wr_abort && n_count > (AW+1)'(1) && n.cp == n.rp_p1 && !rd_en) || (dead && !wr_en && !rd_en));
        was_full <= !rst && (was_full || n_count == (AW+1)'(N));
    end
    always_ff @(posedge clk) if (!first && !rst) begin
        c_through: cover (n_valid && rd_en && !n.any_q);                                                      // straight through
        c_2nd:     cover (n_valid && rd_en && wr_en && !wr_abort && n_count == (AW+1)'(1));                   // the second word comes while the first one goes
        c_3rd:     cover (n_valid && rd_en && wr_en && !wr_abort && n_count == (AW+1)'(2));                   // the third one does
        c_mem:     cover (n_valid && rd_en && wr_en && n_count > (AW+1)'(2) && n.rp[AW-1:0] == '1);           // one from the memory, over the end of it
        c_dead:    cover (dead && wr_en && n_count == (AW+1)'(1));                                            // a new second word in the place of a damaged one
        c_full:    cover (n_count == (AW+1)'(N) && wr_en && rd_en && n_valid);                                // full, a word is lost while one is read
        c_drain:   cover (was_full && n_count == '0 && n.rp != '0);                                           // full and then empty
    end
    always_ff @(posedge clk) if (!first)
        c_reset:   cover (rst && was_full && n_valid && rd_en && wr_en);                                      // a reset in the middle of everything
endmodule

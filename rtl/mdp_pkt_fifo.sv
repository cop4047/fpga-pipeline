// mdp_pkt_fifo -- single-clock FIFO whose newest words stay hidden until the packet they came in is known to be good.
//
// Words are written one by one while a packet arrives.  In the cycle in which the packet is over, the writer decides about all of
// them at once, a word written in that very cycle included:
//     wr_commit   they become readable, in order, the first one still in this cycle
//     wr_abort    they are forgotten, and their places are free again
// Nothing has to be undone behind this FIFO, because nothing of an undecided packet ever leaves it.
//
// First word falls through.  With nothing stored, a word that comes together with wr_commit goes straight from wr_data to
// rd_data, so the last word of a packet waits for nobody but the words in front of it.
//
// A write while full is dropped and reported on `ovf`, like in mdp_fifo.  Hidden words take places too, so the depth has to cover
// the largest packet: a packet with more words than places loses the rest of them, but cannot block anything, because its end
// does not depend on free places.
//
// Timing: rd_data comes from a head register, and the two questions the reader's side asks ("is anything stored", "may it be
// read") are answered by flops, not by comparing pointers.  See mdp_fifo for the head register.
module mdp_pkt_fifo #(
    parameter int W  = 344,
    parameter int AW = 7
) (
    input  logic          clk,
    input  logic          rst,
    input  logic          wr_en,
    input  logic [W-1:0]  wr_data,
    input  logic          wr_commit,         // the packet is over and good
    input  logic          wr_abort,          // the packet is over and damaged (never together with wr_commit)
    output logic          rd_valid,
    output logic [W-1:0]  rd_data,
    input  logic          rd_en,             // the reader takes rd_data (only counts while rd_valid)
    output logic [AW:0]   count,             // stored words, hidden ones included
    output logic          ovf                // pulse: a word found no place and is lost
);
    logic [W-1:0] mem [0:(1<<AW)-1];
    logic [W-1:0] head;                      // the oldest stored word, hidden or not
    logic [AW:0]  wp, cp, rp, rp_p1;         // next place to write; end of the last good packet; next place to read, and that plus 1
    logic         any_q, vis_q;              // wp != rp: something is stored;  cp != rp: something readable is stored

    assign count    = wp - rp;
    assign rd_valid = vis_q || (wr_commit && (any_q || wr_en));
    assign rd_data  = any_q ? head : wr_data;

    wire full = (count == (AW+1)'(1 << AW));
    wire take = rd_valid && rd_en;
    wire pop  = take && any_q;
    wire put  = wr_en && !full;
    wire push = put && !(take && !any_q);    // a word that goes straight through is not stored

    wire [AW:0]   wp_n  = wp + (AW+1)'(push);
    wire [AW-1:0] rp_n  = pop ? rp_p1[AW-1:0] : rp[AW-1:0];
    // what is left after this cycle, without a compare behind the pointer adders
    wire          any_n = push || (any_q && !(pop && rp_p1 == wp));
    wire          vis_n = vis_q && !(pop && rp_p1 == cp);

    // `put`, not `push`: a word that goes straight through is also written to the free place behind the last word, where it does no harm
    always_ff @(posedge clk) begin
        if (put && (wp[AW-1:0] == rp_n)) head <= wr_data;
        else                             head <= mem[rp_n];
        if (put) mem[wp[AW-1:0]] <= wr_data;
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            wp    <= '0;
            cp    <= '0;
            rp    <= '0;
            rp_p1 <= (AW+1)'(1);
            any_q <= 1'b0;
            vis_q <= 1'b0;
            ovf   <= 1'b0;
        end else begin
            ovf   <= wr_en && full;
            wp    <= wr_abort ? cp : wp_n;
            if (wr_commit) cp <= wp_n;
            any_q <= wr_abort ? vis_n : any_n;
            vis_q <= wr_commit ? any_n : vis_n;
            if (pop) begin
                rp    <= rp_p1;
                rp_p1 <= rp_p1 + 1'b1;
            end
        end
    end

`ifndef SYNTHESIS
    // The rule this FIFO exists for, checked against two counters that know nothing of its pointers: ck_vis words of good packets
    // are unread, ck_hid words belong to the packet that is still open.
    int   ck_vis, ck_hid;
    logic ck_v, ck_lost_q;
    wire  ck_lost = wr_en && (ck_vis + ck_hid == (1 << AW));
    wire int ck_new = ck_hid + 32'(wr_en && !ck_lost);              // of the open packet, this cycle's word included
    wire int ck_rdy = ck_vis + (wr_commit ? ck_new : 0);            // readable in this cycle
    always_ff @(posedge clk) begin
        ck_v      <= !rst;
        ck_lost_q <= !rst && ck_lost;
        ck_vis    <= rst ? 0 : ck_rdy - 32'(rd_valid && rd_en);
        ck_hid    <= (rst || wr_commit || wr_abort) ? 0 : ck_new;
        if (!rst && ck_v) begin
            if (wr_commit && wr_abort)       $fatal(1, "mdp_pkt_fifo: packet both good and damaged");
            if (rd_valid && ck_rdy == 0)     $fatal(1, "mdp_pkt_fifo: a word of an undecided or damaged packet is offered");
            if (!rd_valid && ck_rdy != 0)    $fatal(1, "mdp_pkt_fifo: a word of a good packet is withheld");
            if (32'(count) != ck_vis + ck_hid) $fatal(1, "mdp_pkt_fifo: %0d words stored, expected %0d", count, ck_vis + ck_hid);
            if (any_q != (wp != rp) || vis_q != (cp != rp)) $fatal(1, "mdp_pkt_fifo: flags disagree with the pointers");
            if (any_q && head !== mem[rp[AW-1:0]]) $fatal(1, "mdp_pkt_fifo: head register is not the oldest word");
            if (ovf != ck_lost_q)            $fatal(1, "mdp_pkt_fifo: dropped write not reported, or reported without a drop");
        end
    end
`endif
endmodule

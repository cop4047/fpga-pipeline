// mdp_ab_trust -- one line of two: which of the packets in its hold FIFO are in doubt, and what has become of them.
//
// A packet that does not continue its line (mdp_itch_frame, WITNESS = 1) is stored like any other one, but every word of it carries `in doubt` and a tag.
// What comes behind it on the line, or the other line, decides later, and here is written down how.  So nothing in the FIFO has to be found or changed:
//     pend   not decided yet: the word can neither be used nor say that this line is ahead
//     dead   the packet had a wrong number: the word is thrown away
//
// Tags are given out in turn.  At most 2^TAG_W - 1 can be in the FIFO; `full` says that the next one is not free.  A tag is free again when a word of a later packet
// in doubt has been read, or the FIFO is empty.  A packet that finds no tag is not used at all, which is what one line alone does with a number far ahead.
module mdp_ab_trust #(
    parameter int TAG_W = 3
) (
    input  logic             clk,
    input  logic             rst,
    // from the framer: about the newest packet in doubt, and then there may be a new one
    input  logic             w_yes,
    input  logic             w_no,
    input  logic             w_new,
    output logic [TAG_W-1:0] tag,           // for the packet that is being received
    output logic             full,
    // the word that the FIFO shows
    input  logic             empty,         // the FIFO holds nothing, not even hidden words
    input  logic             h_doubt,
    input  logic [TAG_W-1:0] h_tag,
    input  logic             h_rd,          // it is taken or thrown away
    input  logic             trust,         // the arbiter says that it is right: the other line shows the same, or has lost it for certain (mdp_ab_arb)
    output logic             h_pend,
    output logic             h_dead,
    output logic             ev_dead        // pulse: a packet turned out to have a wrong number
);
    localparam int N = 1 << TAG_W;
    logic [N-1:0]     known, good;          // decided;  and right.  Not decided for every tag that is not in use
    logic [TAG_W-1:0] first;                // no tag in front of this one is in the FIFO any more
    wire  [TAG_W-1:0] last = tag - 1'b1, next = tag + 1'b1;

    assign full   = (next == first);
    assign h_pend = h_doubt && !known[h_tag];
    assign h_dead = h_doubt && known[h_tag] && !good[h_tag];

    always_ff @(posedge clk) begin
        ev_dead <= 1'b0;
        if (rst) begin
            known <= '0; good <= '0; tag <= '0; first <= '0;
        end else begin
            if (trust && !known[h_tag]) begin                  // the line itself may have decided one cycle earlier: a packet has one verdict, not two
                known[h_tag] <= 1'b1;
                good[h_tag]  <= 1'b1;
            end
            if ((w_yes || w_no) && !known[last]) begin
                known[last] <= 1'b1;
                good[last]  <= w_yes;
                ev_dead     <= w_no;
            end
            if (w_new) begin
                tag         <= next;
                known[next] <= 1'b0;
            end
            if (empty)                first <= tag;
            else if (h_doubt && h_rd) first <= h_tag;
        end
    end

`ifndef SYNTHESIS
    always_ff @(posedge clk) if (!rst) begin
        if (w_yes && w_no)                  $fatal(1, "mdp_ab_trust: a packet is both right and wrong");
        if (w_new && full)                  $fatal(1, "mdp_ab_trust: no tag is free for this packet");
        if (trust && !h_doubt)              $fatal(1, "mdp_ab_trust: the arbiter decides about a word that is not in doubt");
        // only the newest one may be open when words of a later packet can be seen: everything else would block the line for good
        if (w_new && !w_yes && !w_no && first != tag && !known[last]) $fatal(1, "mdp_ab_trust: a packet in doubt is left undecided");
    end
`endif
endmodule

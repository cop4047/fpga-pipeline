// mdp_ab_trust -- one line of two: which of the packets in its hold FIFO are in doubt, and what has become of them.
//
// A packet that does not continue its line (mdp_itch_frame, WITNESS = 1) is stored like any other one, but every word of it carries `in doubt` and a tag.
// What comes behind it on the line, or the other line, decides later, and here is written down how.  So nothing in the FIFO has to be found or changed:
//     pend   not decided yet: the word can neither be used nor say that this line is ahead
//     dead   the packet had a wrong number: the word is thrown away
//
// The framer decides about the newest packet in doubt when the next one comes, or puts it off (w_keep).  Those that are put off wait together, in `chain`, and get one verdict.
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
    input  logic             w_keep,
    input  logic             w_all_yes,     // about all packets that were put off
    input  logic             w_all_no,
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
    output logic             h_put,         // with h_pend: put off, so what comes next on the line may not decide either
    output logic [TAG_W:0]   ev_dead        // so many packets have just turned out to have a wrong number
);
    localparam int N = 1 << TAG_W;
    logic [N-1:0]     known, good;          // decided;  and right.  Not decided for every tag that is not in use
    logic [N-1:0]     chain;                // put off
    logic [TAG_W-1:0] first;                // no tag in front of this one is in the FIFO any more
    wire  [TAG_W-1:0] last = tag - 1'b1, next = tag + 1'b1;

    assign full   = (next == first);
    assign h_pend = h_doubt && !known[h_tag];
    assign h_dead = h_doubt && known[h_tag] && !good[h_tag];
    assign h_put  = h_pend && chain[h_tag];

    // what the framer decides now, one bit for each tag.  Nothing for one that the arbiter has decided already: a packet has one verdict
    wire  [N-1:0]     newest   = N'(1) << last;
    wire  [N-1:0]     says_yes = ~known & ((w_yes ? newest : '0) | (w_all_yes ? chain : '0));
    wire  [N-1:0]     says_no  = ~known & ((w_no  ? newest : '0) | (w_all_no  ? chain : '0));

    always_ff @(posedge clk) begin
        if (rst) begin
            known <= '0; good <= '0; tag <= '0; first <= '0; chain <= '0; ev_dead <= '0;
        end else begin
            ev_dead <= (TAG_W+1)'($countones(says_no));
            if (trust && !known[h_tag]) begin                  // the line itself may have decided one cycle earlier: a packet has one verdict, not two
                known[h_tag] <= 1'b1;
                good[h_tag]  <= 1'b1;
            end
            for (int i = 0; i < N; i++)
                if (says_yes[i] || says_no[i]) begin
                    known[i] <= 1'b1;
                    good[i]  <= says_yes[i];
                end
            if (w_all_yes || w_all_no) chain       <= '0;
            else if (w_keep)           chain[last] <= 1'b1;
            if (w_new) begin
                tag         <= next;
                known[next] <= 1'b0;
                chain[next] <= 1'b0;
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
        if (w_all_yes && w_all_no)          $fatal(1, "mdp_ab_trust: packets that wait are both right and wrong");
        if (w_keep && (w_yes || w_no || w_all_yes || w_all_no)) $fatal(1, "mdp_ab_trust: a packet is decided and put off");
        // only the newest one and those that were put off may be open when words of a later packet can be seen: everything else would block the line for good
        if (w_new && !w_yes && !w_no && !w_keep && first != tag && !known[last] && !chain[last]) $fatal(1, "mdp_ab_trust: a packet in doubt is left undecided");
    end
`endif
endmodule

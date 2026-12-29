// mdp_ab_arb -- one stream of messages out of two lines that carry the same ones: whichever copy comes first is used, the other one is not.
//
// Nasdaq sends every packet twice, on lines A and B.  Each line has its own framer and hold FIFO; what arrives here are messages of intact
// packets, each with its number (MoldUDP64 sequence number of the packet + place in it).  On one line the numbers only go up.
// That holds for words that are neither `pend` nor `dead`.  A packet that does not continue its line comes in doubt (mdp_itch_frame, mdp_ab_trust): its number may be wrong,
// and one wrong number must not cost what the other line brings.
//
//   exp_q is the number of the message that is due.  The word at the head of a line is
//     old    in front of exp_q: the other copy was first.  Thrown away, one per cycle and line, also while the output is blocked
//     hit    the one that is due: handed over in the same cycle.  Both lines have it: A's is taken, B's is old one cycle later
//     ahead  behind exp_q: this line has lost the message that is due.  It waits
//     pend   in doubt, and not old: neither a hit nor ahead.  The next packet of the line decides, or the other line: if that one shows the same message under the
//            same number and is in doubt as well (both have lost the same), both are right (*_trust, two cycles)
//     dead   in doubt, and the number was wrong: thrown away like an old one
//     put    in doubt, and the packet behind it on the line has decided nothing (mdp_ab_trust, h_put).  It hides what stands behind it, so the two lines may have brought the same without
//            either of them seeing it: such a word does not wait for its own line only, see the last point below
//
// How long does a line that is ahead wait?
//   * until the other line brings what is missing: then nothing is lost, and the order is kept
//   * if the other line is ahead as well, not at all: numbers only go up, so nobody will bring the message
//   * if the other line has nothing to offer, cfg_hold cycles since the last message was handed over; or less, if its queue fills up (*_press).  Cycles in which the
//     line itself was still in doubt count as well
//   * if the other line shows a word in doubt with a smaller number, cfg_hold cycles from then on: what decides about that word is on its way.  If nothing has come by then
//     it is right (*_trust).  This line has a hole there, and is believed, so the word contradicts nobody.  A line that loses nothing never gets here
//   * if the word in doubt has the same number or a larger one, as if the other line were silent: the clock goes on and does not start again.  That word will not be needed first, and
//     what the other line can still bring in front of it was sent before the word at the head of this line, so it comes less than the distance of the lines later
//   * if both lines show a word in doubt, and one of them was put off, the smaller one is right after cfg_hold cycles, or if a queue fills up.  If they have the same number and not
//     the same text, the one that was put off.  Neither line can bring what is in front of it, unless its number is wrong
// Then exp_q jumps to the smallest number at hand, and the messages in between are lost: ev_jump, and `lost` counts them.
// A line can also say that messages are missing without bringing one: a heartbeat with a later number (*_say).  That is only believed if both lines are empty and say
// the same, or if one line has said it twice, the other one has not sent an intact packet in between, and neither line sends one for cfg_hold cycles more: the first
// two may have come before what the other line brings, and a new number has to be said twice itself.  Then exp_q jumps there as well.
// Without the wait "first copy wins" repairs next to nothing: the line that lost packet N shows N+1 before the other one shows N.
//
// The path from a line's head to the output has no register: with an idle book a message costs no cycle here.  A jump takes one cycle.
module mdp_ab_arb #(
    parameter int W = 344,
    parameter int N = 64,                   // width of the numbers
    parameter int CMP = W                   // the lowest CMP bits of a word are what the exchange has sent: the same on both lines
) (
    input  logic         clk,
    input  logic         rst,
    input  logic [15:0]  cfg_hold,          // cycles; 0: a gap is accepted at once
    input  logic         a_valid,
    input  logic [N-1:0] a_num,
    input  logic [W-1:0] a_data,
    input  logic         a_press,           // the queue of line A needs its places: do not wait any longer
    output logic         a_rd,
    input  logic         a_pend,
    input  logic         a_dead,
    input  logic         a_put,             // with a_pend
    input  logic         a_live,            // pulse: an intact packet of line A is over
    input  logic         a_say,             // pulse: line A has said that the next message is number a_say_num, and has not brought those in front of it ...
    input  logic         a_say_rep,         // ... with a_say: not for the first time ...
    input  logic         a_say_vld,         // ... level: and nothing has come behind that
    input  logic [N-1:0] a_say_num,
    input  logic         b_valid,
    input  logic [N-1:0] b_num,
    input  logic [W-1:0] b_data,
    input  logic         b_press,
    output logic         b_rd,
    input  logic         b_pend,
    input  logic         b_dead,
    input  logic         b_put,
    input  logic         b_live,
    input  logic         b_say,
    input  logic         b_say_rep,
    input  logic         b_say_vld,
    input  logic [N-1:0] b_say_num,
    output logic         a_trust,           // pulse: the head of line A is in doubt no longer.  One cycle late, but such a head stays where it is
    output logic         b_trust,
    output logic         o_valid,
    output logic [W-1:0] o_data,
    input  logic         o_rd,
    // for the counters
    output logic         ev_a,              // a message of line A was handed over
    output logic         ev_b,
    output logic [1:0]   ev_old,            // copies that were thrown away in this cycle
    output logic         ev_jump,           // a gap was accepted, one cycle after the jump
    output logic [N-1:0] lost               // messages lost since the reset
);
    logic [N-1:0] exp_q;
    logic [15:0]  wait_q;

    wire a_use = a_valid && !a_pend && !a_dead;
    wire b_use = b_valid && !b_pend && !b_dead;
    wire a_hit = a_use && (a_num == exp_q);
    wire b_hit = b_use && (b_num == exp_q);
    wire a_old = a_valid && (a_dead || (a_num < exp_q));
    wire b_old = b_valid && (b_dead || (b_num < exp_q));
    wire a_ahead = a_use && !a_hit && !a_old;
    wire b_ahead = b_use && !b_hit && !b_old;
    wire a_open  = a_valid && a_pend && !a_old;
    wire b_open  = b_valid && b_pend && !b_old;

    assign o_valid = a_hit || b_hit;
    assign o_data  = a_hit ? a_data : b_data;
    assign a_rd    = a_old || (a_hit && o_rd);
    assign b_rd    = b_old || (b_hit && o_rd && !a_hit);
    wire   take    = o_valid && o_rd;

    wire         done   = (wait_q >= cfg_hold);
    wire         alone  = ((a_ahead || a_open) && !b_valid) || ((b_ahead || b_open) && !a_valid);      // one line is ahead, or will be, and the other one is silent
    wire         stuck  = a_open && b_open && (a_put || b_put);                                       // both are in doubt, and nothing says that this ends soon
    logic        held_q;
    wire         a_first = (a_num < b_num);
    wire         same    = (a_num == b_num);
    wire         b_first = !a_first && !same;
    wire         held    = (a_ahead && b_open && b_first) || (b_ahead && a_open && a_first) || stuck;  // a word in doubt may be the next one: it gets the whole wait
    wire         behind  = (a_ahead && b_open && !b_first) || (b_ahead && a_open && !a_first);        // the word in doubt is not in front of the certain one
    wire         a_tired = a_ahead && ((!b_valid && done) || (b_open && (held_q || !b_first) && done) || ((!b_valid || b_open) && a_press));   // line A does not wait any longer
    wire         b_tired = b_ahead && ((!a_valid && done) || (a_open && (held_q || !a_first) && done) || ((!a_valid || a_open) && b_press));
    wire         s_tired = stuck && ((held_q && done) || a_press || b_press);
    wire         s_to_a  = a_first || (same && a_put);
    wire         use_a   = (b_tired && a_open && a_first) || (s_tired && s_to_a);                      // but there is a word in doubt in front of its own
    wire         use_b   = (a_tired && b_open && b_first) || (s_tired && !s_to_a);
    wire         jump    = (a_ahead && b_ahead) || (a_tired && !use_b) || (b_tired && !use_a);
    wire         to_a    = a_ahead && (!b_ahead || a_first);

    // What the lines say without a message.  The compares end in registers; behind them only the two valid bits are looked at again.
    logic         a_seen, b_seen, a_solo, b_solo, say_q, solo_q;       // line A has been heard since line B's last word; line A's word counts alone, after the wait
    logic [N-1:0] say_num_q;
    wire          later_a = a_say_vld && (a_say_num > exp_q);
    wire          later_b = b_say_vld && (b_say_num > exp_q);
    wire          both_s  = later_a && b_say_vld && (a_say_num == b_say_num);
    wire          empty   = !a_valid && !b_valid;
    wire          jump_s  = say_q && empty && (!solo_q || done);
    always_ff @(posedge clk) begin
        if (rst) begin
            {a_seen, b_seen, a_solo, b_solo, say_q, solo_q} <= '0;
            say_num_q <= '0;
            a_trust   <= 1'b0;
            b_trust   <= 1'b0;
            held_q    <= 1'b0;
        end else begin
            if (a_live || b_live) {a_solo, b_solo} <= '0;      // *_say comes two cycles behind the *_live of the same packet, so never are both 1
            if (a_say)  a_solo <= a_say_rep && !b_seen && !b_live;
            if (b_say)  b_solo <= b_say_rep && !a_seen && !a_live;
            a_seen <= a_live || (a_seen && !b_say);
            b_seen <= b_live || (b_seen && !a_say);
            say_q     <= (both_s || (later_a && a_solo) || (later_b && b_solo)) && empty && !jump_s;
            solo_q    <= !both_s;
            say_num_q <= (both_s || a_solo) ? a_say_num : b_say_num;
            a_trust   <= use_a || (a_open && b_open && same && (a_data[CMP-1:0] == b_data[CMP-1:0]));
            b_trust   <= use_b || (a_open && b_open && same && (a_data[CMP-1:0] == b_data[CMP-1:0]));
            held_q    <= held;
        end
    end

    logic         jump_q;
    logic [N-1:0] from_q;
    always_ff @(posedge clk) begin
        if (rst) begin
            exp_q  <= N'(1);
            wait_q <= '0;
            jump_q <= 1'b0;
            from_q <= '0; lost <= '0;
        end else begin
            if (take)      exp_q <= exp_q + 1'b1;
            else if (jump) exp_q <= to_a ? a_num : b_num;
            else if (jump_s) exp_q <= say_num_q;
            // the clock stands still while the other line works through its old copies: the message may be right behind them
            if (take || jump || jump_s || (held && !held_q))              wait_q <= '0;
            else if ((alone || held || behind || (say_q && empty)) && wait_q != '1) wait_q <= wait_q + 1'b1;
            else if (!a_ahead && !b_ahead && !a_open && !b_open)          wait_q <= '0;
            // the distance is worked out one cycle later, behind the choice between the lines
            jump_q <= jump || jump_s;
            from_q <= exp_q;
            if (jump_q) lost <= lost + (exp_q - from_q);
        end
    end
    assign ev_jump = jump_q;
    assign ev_a   = a_hit && o_rd;
    assign ev_b   = b_rd && !b_old;
    assign ev_old = 2'(a_old) + 2'(b_old);

`ifndef SYNTHESIS
    // What the book relies on, seen from outside: every message once and in order.
    logic         ck_v;
    logic [N-1:0] ck_last;
    wire  [N-1:0] ck_num = a_hit ? a_num : b_num;
    always_ff @(posedge clk) begin
        ck_v <= !rst && (ck_v || take);
        if (take) ck_last <= ck_num;
        if (!rst) begin
            if (take && ck_v && ck_num <= ck_last)       $fatal(1, "mdp_ab_arb: a message is handed over twice or out of order");
            if (a_rd && !a_valid || b_rd && !b_valid)    $fatal(1, "mdp_ab_arb: a word is taken that is not there");
            if (take && (a_hit ? a_pend || a_dead : b_pend || b_dead))
                                                         $fatal(1, "mdp_ab_arb: a word in doubt is handed over");
            if ((a_pend && a_dead) || (b_pend && b_dead)) $fatal(1, "mdp_ab_arb: a word is both undecided and wrong");
            if ((a_put && !a_pend) || (b_put && !b_pend)) $fatal(1, "mdp_ab_arb: a word that was put off is not in doubt");
            if (a_solo && b_solo)                         $fatal(1, "mdp_ab_arb: each line counts alone");
            if (jump_s && say_num_q <= exp_q)             $fatal(1, "mdp_ab_arb: a heartbeat takes the number back");
        end
    end
`endif
endmodule

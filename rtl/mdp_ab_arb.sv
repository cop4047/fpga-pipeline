// mdp_ab_arb -- one stream of messages out of two lines that carry the same ones: whichever copy comes first is used, the other one is not.
//
// Nasdaq sends every packet twice, on lines A and B.  Each line has its own framer and hold FIFO; what arrives here are messages of intact
// packets, each with its number (MoldUDP64 sequence number of the packet + place in it).  On one line the numbers only go up.
//
//   exp_q is the number of the message that is due.  The word at the head of a line is
//     old    in front of exp_q: the other copy was first.  Thrown away, one per cycle and line, also while the output is blocked
//     hit    the one that is due: handed over in the same cycle.  Both lines have it: A's is taken, B's is old one cycle later
//     ahead  behind exp_q: this line has lost the message that is due.  It waits
//
// How long does a line that is ahead wait?
//   * until the other line brings what is missing: then nothing is lost, and the order is kept
//   * if the other line is ahead as well, not at all: numbers only go up, so nobody will bring the message
//   * if the other line has nothing to offer, cfg_hold cycles since the last message was handed over; or less, if its queue fills up (*_press)
// Then exp_q jumps to the smallest number at hand, and the messages in between are lost: ev_jump, and `lost` counts them.
// Without the wait "first copy wins" repairs next to nothing: the line that lost packet N shows N+1 before the other one shows N.
//
// The path from a line's head to the output has no register: with an idle book a message costs no cycle here.  A jump takes one cycle.
module mdp_ab_arb #(
    parameter int W = 344,
    parameter int N = 64                    // width of the numbers
) (
    input  logic         clk,
    input  logic         rst,
    input  logic [15:0]  cfg_hold,          // cycles; 0: a gap is accepted at once
    input  logic         a_valid,
    input  logic [N-1:0] a_num,
    input  logic [W-1:0] a_data,
    input  logic         a_press,           // the queue of line A needs its places: do not wait any longer
    output logic         a_rd,
    input  logic         b_valid,
    input  logic [N-1:0] b_num,
    input  logic [W-1:0] b_data,
    input  logic         b_press,
    output logic         b_rd,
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

    wire a_hit = a_valid && (a_num == exp_q);
    wire b_hit = b_valid && (b_num == exp_q);
    wire a_old = a_valid && (a_num < exp_q);
    wire b_old = b_valid && (b_num < exp_q);
    wire a_ahead = a_valid && !a_hit && !a_old;
    wire b_ahead = b_valid && !b_hit && !b_old;

    assign o_valid = a_hit || b_hit;
    assign o_data  = a_hit ? a_data : b_data;
    assign a_rd    = a_old || (a_hit && o_rd);
    assign b_rd    = b_old || (b_hit && o_rd && !a_hit);
    wire   take    = o_valid && o_rd;

    wire         done   = (wait_q >= cfg_hold);
    wire         alone  = (a_ahead && !b_valid) || (b_ahead && !a_valid);       // one line is ahead, and the other one is silent
    wire         jump   = (a_ahead && b_ahead) || (a_ahead && !b_valid && (done || a_press)) || (b_ahead && !a_valid && (done || b_press));
    wire         to_a   = a_ahead && (!b_ahead || (a_num < b_num));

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
            // the clock stands still while the other line works through its old copies: the message may be right behind them
            if (take || jump)                 wait_q <= '0;
            else if (alone && wait_q != '1)   wait_q <= wait_q + 1'b1;
            else if (!a_ahead && !b_ahead)    wait_q <= '0;
            // the distance is worked out one cycle later, behind the choice between the lines
            jump_q <= jump;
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
    logic [N-1:0] ck_last, ck_a, ck_b;
    logic         ck_as, ck_bs;
    wire  [N-1:0] ck_num = a_hit ? a_num : b_num;
    always_ff @(posedge clk) begin
        ck_v <= !rst && (ck_v || take);
        if (take) ck_last <= ck_num;
        ck_as <= !rst && (ck_as || a_rd);
        ck_bs <= !rst && (ck_bs || b_rd);
        if (a_rd) ck_a <= a_num;
        if (b_rd) ck_b <= b_num;
        if (!rst) begin
            if (take && ck_v && ck_num <= ck_last)       $fatal(1, "mdp_ab_arb: a message is handed over twice or out of order");
            if (a_rd && !a_valid || b_rd && !b_valid)    $fatal(1, "mdp_ab_arb: a word is taken that is not there");
            if ((a_valid && ck_as && a_num <= ck_a) || (b_valid && ck_bs && b_num <= ck_b))
                                                         $fatal(1, "mdp_ab_arb: the numbers of a line do not go up");
        end
    end
`endif
endmodule

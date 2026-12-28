// mdp_ab_arb: which messages come out of two lines that carry the same ones, for every number, every wait and whatever the reader does.
//
// `x` is any number, fixed for the whole run: a proof for it is one for every message.  Assumed: the lines behave like the read side of mdp_pkt_fifo (a head that is not taken
// stays as it is), and the numbers on one line go up and are never 0, which mdp_itch_frame takes care of (its expected number starts at 1 and never goes back).
module ab_arb_props #(
    parameter int W = 8
) (
    input logic clk, rst, a_valid, b_valid, a_press, b_press, o_rd,
    input logic [63:0] a_num, b_num, x_in,
    input logic [W-1:0] a_data, b_data,
    input logic [15:0] cfg_hold
);
    logic a_rd, b_rd, o_valid, ev_a, ev_b, ev_jump;
    logic [W-1:0] o_data;
    logic [1:0] ev_old;
    logic [63:0] lost;
    mdp_ab_arb #(.W(W)) dut (.*);

    logic first = 1'b1, was_a, was_b, stay_a, stay_b;
    logic [63:0] last_a, last_b, x;
    logic [W-1:0] data_a, data_b;
    logic [15:0] hold;
    always_ff @(posedge clk) begin
        first <= 1'b0;
        if (first) begin x <= x_in; hold <= cfg_hold; end
        was_a  <= !rst && (was_a || a_valid);
        was_b  <= !rst && (was_b || b_valid);
        stay_a <= !rst && a_valid && !a_rd;
        stay_b <= !rst && b_valid && !b_rd;
        if (a_valid) begin last_a <= a_num; data_a <= a_data; end
        if (b_valid) begin last_b <= b_num; data_b <= b_data; end
    end
    always_comb begin
        if (first) assume (rst);
        if (!first) assume (cfg_hold == hold && x != 64'd0);
        if (!first && stay_a) assume (a_valid && a_num == last_a && a_data == data_a);
        if (!first && stay_b) assume (b_valid && b_num == last_b && b_data == data_b);
        if (!first && !stay_a && was_a && a_valid) assume (a_num > last_a);
        if (!first && !stay_b && was_b && b_valid) assume (b_num > last_b);
        if (!first) assume (!(a_valid && a_num == '0) && !(b_valid && b_num == '0));
        assume (dut.exp_q != '1);                              // 2^64 messages are never reached
    end

    // what has become of message x
    logic given, passed;
    wire  take   = o_valid && o_rd;
    wire  give_x = take && dut.exp_q == x;
    wire  jump_x = dut.jump && !take && dut.exp_q <= x && x < (dut.to_a ? a_num : b_num);
    always_ff @(posedge clk) begin
        given  <= !rst && (given || give_x);
        passed <= !rst && (passed || jump_x);
    end
    wire a_x = a_valid && a_num == x, b_x = b_valid && b_num == x;

    logic [15:0] idle;                                         // cycles in which one line was ahead and the other one silent, since the last message or jump
    wire a_later = a_valid && a_num > dut.exp_q, b_later = b_valid && b_num > dut.exp_q;
    always_ff @(posedge clk)
        if (rst || take || dut.jump || (!a_later && !b_later))                             idle <= '0;
        else if (((a_later && !b_valid) || (b_later && !a_valid)) && idle != '1)           idle <= idle + 1'b1;

    // one of the lines is done with everything in front of exp_q: its head is not older, or the last word taken from it was exp_q - 1 or later
    wire a_even = was_a && (stay_a ? last_a >= dut.exp_q : last_a >= dut.exp_q - 1'b1), b_even = was_b && (stay_b ? last_b >= dut.exp_q : last_b >= dut.exp_q - 1'b1);

    always_ff @(posedge clk) if (!first && !rst) begin
        // the ports
        a_once:   assert (!(give_x && (given || passed)));                                 // never twice, and not after it was given up
        a_copy:   assert (!give_x || ((a_x && o_data == a_data) || (b_x && o_data == b_data)));
        a_keep_a: assert (!(a_rd && a_x) || given || passed || give_x);                    // no copy is thrown away unless the message is dealt with
        a_keep_b: assert (!(b_rd && b_x) || given || passed || give_x);
        a_now:    assert (!((a_x || b_x) && dut.exp_q == x) || o_valid);                   // the one that is due is offered in the same cycle
        a_least:  assert (!dut.jump || take || ((!a_valid || a_num >= (dut.to_a ? a_num : b_num)) && (!b_valid || b_num >= (dut.to_a ? a_num : b_num))));    // nothing at hand is jumped over
        a_wait:   assert (!dut.jump || take || (a_later && b_later) || idle >= cfg_hold || (a_later ? a_press : b_press));
        a_goes:   assert (!(idle >= cfg_hold && ((a_later && !b_valid) || (b_later && !a_valid))) || dut.jump);          // and it does not wait longer
        a_reads:  assert (!(a_rd && !a_valid) && !(b_rd && !b_valid));
        a_clear:  assert (!(a_valid && a_num < dut.exp_q) || a_rd);                        // old copies never block a line
        a_clearb: assert (!(b_valid && b_num < dut.exp_q) || b_rd);
        a_two:    assert (!(a_valid && a_num < dut.exp_q && b_valid && b_num < dut.exp_q)); // never old copies on both lines at once
        // the registers
        i_even:   assert (dut.exp_q == 64'd1 || a_even || b_even);
        i_exp:    assert ((given || passed) == (dut.exp_q > x));
        i_one:    assert (!(given && passed));
        i_idle:   assert (dut.wait_q == idle);
    end
    always_ff @(posedge clk) if (!first && !rst) begin
        c_both:   cover (a_x && b_x && give_x);
        c_fill:   cover (a_later && b_x && give_x);                                        // B brings what A has lost
        c_lost:   cover (jump_x && a_later && b_later);
        c_tired:  cover (jump_x && !b_valid && cfg_hold == 16'd3);
        c_press:  cover (jump_x && a_press && !b_valid && idle < cfg_hold);
        c_late:   cover (b_x && passed && b_rd);                                           // the copy comes after the message was given up
    end
endmodule

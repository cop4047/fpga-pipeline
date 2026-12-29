// mdp_ab_arb: which messages come out of two lines that carry the same ones, for every number, every wait and whatever the reader does.
//
// `x` is any number, fixed for the whole run: a proof for it is one for every message.  Assumed: the lines behave like the read side of mdp_pkt_fifo (a head that is not taken
// stays as it is), and the numbers on one line go up and are never 0, which mdp_itch_frame takes care of (its expected number starts at 1 and never goes back).  That holds only
// for words that are not in doubt: one in doubt may have any number.  A word is undecided, wrong or neither; what is decided stays decided while the word is at the head.  A line's
// heartbeat is reported two cycles behind the end of the packet, and packets are at least three cycles apart (they take eight beats).
module ab_arb_props #(
    parameter int W = 8
) (
    input logic clk, rst, a_valid, b_valid, a_press, b_press, o_rd,
    input logic [63:0] a_num, b_num, x_in,
    input logic [W-1:0] a_data, b_data,
    input logic [15:0] cfg_hold,
    input logic a_put, b_put, a_pend, a_dead, a_live, a_say, a_say_rep, a_say_vld, b_pend, b_dead, b_live, b_say, b_say_rep, b_say_vld,
    input logic [63:0] a_say_num, b_say_num
);
    logic a_rd, b_rd, o_valid, ev_a, ev_b, ev_jump, a_trust, b_trust;
    logic [W-1:0] o_data;
    logic [1:0] ev_old;
    logic [63:0] lost;
    mdp_ab_arb #(.W(W)) dut (.*);

    logic first = 1'b1, was_a, was_b, stay_a, stay_b;
    logic [63:0] last_a, last_b, head_a, head_b, x;
    logic [W-1:0] data_a, data_b;
    logic [15:0] hold;
    logic open_a, open_b, bad_a, bad_b;                       // the head was undecided / wrong in the cycle before
    logic [2:0] la = '0, lb = '0;                              // an intact packet ended 1, 2, 3 cycles ago
    wire use_a = a_valid && !a_pend && !a_dead, use_b = b_valid && !b_pend && !b_dead;
    always_ff @(posedge clk) begin
        first <= 1'b0;
        if (first) begin x <= x_in; hold <= cfg_hold; end
        was_a  <= !rst && (was_a || use_a);
        was_b  <= !rst && (was_b || use_b);
        la     <= rst ? '0 : {la[1:0], a_live};
        lb     <= rst ? '0 : {lb[1:0], b_live};
        {open_a, bad_a, open_b, bad_b} <= {a_pend, a_dead, b_pend, b_dead};
        stay_a <= !rst && a_valid && !a_rd;
        stay_b <= !rst && b_valid && !b_rd;
        if (use_a) last_a <= a_num;
        if (use_b) last_b <= b_num;
        head_a <= a_num; data_a <= a_data;
        head_b <= b_num; data_b <= b_data;
    end
    always_comb begin
        if (first) assume (rst);
        if (!first) assume (cfg_hold == hold && x != 64'd0);
        if (!first && stay_a) assume (a_valid && a_num == head_a && a_data == data_a && (open_a || (!a_pend && a_dead == bad_a)));
        if (!first && stay_b) assume (b_valid && b_num == head_b && b_data == data_b && (open_b || (!b_pend && b_dead == bad_b)));
        if (!first && !(stay_a && !open_a) && was_a && use_a) assume (a_num > last_a);
        if (!first && !(stay_b && !open_b) && was_b && use_b) assume (b_num > last_b);
        if (!first) assume (!(a_valid && a_num == '0) && !(b_valid && b_num == '0));
        assume (!(a_pend && a_dead) && !(b_pend && b_dead) && (a_valid || !(a_pend || a_dead)) && (b_valid || !(b_pend || b_dead)));
        assume (!(a_put && !a_pend) && !(b_put && !b_pend));
        assume (!a_say || la[1]);
        assume (!b_say || lb[1]);
        assume (!(a_live && la != '0) && !(b_live && lb != '0));
        assume (dut.exp_q != '1);                              // 2^64 messages are never reached
    end

    // what has become of message x
    logic given, passed;
    wire  take   = o_valid && o_rd;
    wire  give_x = take && dut.exp_q == x;
    wire [63:0] target = dut.jump ? (dut.to_a ? a_num : b_num) : dut.say_num_q;
    wire  jumps  = dut.jump || dut.jump_s;
    wire  jump_x = jumps && !take && dut.exp_q <= x && x < target;
    always_ff @(posedge clk) begin
        given  <= !rst && (given || give_x);
        passed <= !rst && (passed || jump_x);
    end
    wire a_x = use_a && a_num == x, b_x = use_b && b_num == x;

    // cycles in which one line was ahead or in doubt and the other one silent, or one ahead and the other one in doubt, or both in doubt and one of them put off, or a heartbeat alone was
    // believed, since the last message or jump, or since a word in doubt has stood in front of the other line's certain one, or one that was put off next to another in doubt
    logic [15:0] idle;
    logic        held;
    wire a_later = use_a && a_num > dut.exp_q, b_later = use_b && b_num > dut.exp_q, a_open = a_pend && a_num >= dut.exp_q, b_open = b_pend && b_num >= dut.exp_q;
    wire stuck    = a_open && b_open && (a_put || b_put), small_a = (a_num < b_num) || (a_num == b_num && a_put);      // which one of the two is right, if nobody says anything else
    wire hold_now = (a_later && b_open && b_num < a_num) || (b_later && a_open && a_num < b_num) || stuck;
    wire behind   = (a_later && b_open && b_num >= a_num) || (b_later && a_open && a_num >= b_num);
    wire counts   = ((a_later || a_open) && !b_valid) || ((b_later || b_open) && !a_valid) || hold_now || behind || (dut.say_q && !a_valid && !b_valid);
    always_ff @(posedge clk) begin
        held <= !rst && hold_now;
        if (rst || take || jumps || (hold_now && !held) || (!counts && !a_later && !b_later && !a_open && !b_open)) idle <= '0;
        else if (counts && idle != '1)                                                                              idle <= idle + 1'b1;
    end
    wire late_a = a_later && ((!b_valid && idle >= cfg_hold) || (b_open && (held || behind) && idle >= cfg_hold) || ((!b_valid || b_open) && a_press));      // the line has waited long enough
    wire late_b = b_later && ((!a_valid && idle >= cfg_hold) || (a_open && (held || behind) && idle >= cfg_hold) || ((!a_valid || a_open) && b_press));

    wire late_s = stuck && ((held && idle >= cfg_hold) || a_press || b_press);

    always_ff @(posedge clk) if (!first && !rst) begin
        // the ports
        a_once:   assert (!(give_x && (given || passed)));                                 // never twice, and not after it was given up
        a_copy:   assert (!give_x || ((a_x && o_data == a_data) || (b_x && o_data == b_data)));
        a_keep_a: assert (!(a_rd && a_x) || given || passed || give_x);                    // no copy is thrown away unless the message is dealt with
        a_keep_b: assert (!(b_rd && b_x) || given || passed || give_x);
        a_now:    assert (!((a_x || b_x) && dut.exp_q == x) || o_valid);                   // the one that is due is offered in the same cycle
        a_least:  assert (!dut.jump || take || ((!a_valid || a_dead || a_num >= target) && (!b_valid || b_dead || b_num >= target)));    // nothing at hand is jumped over, not even a word in doubt
        a_wait:   assert (!dut.jump || take || (a_later && b_later) || late_a || late_b);
        a_goes:   assert (!(late_a || late_b) || dut.jump || dut.use_a || dut.use_b);     // and it does not wait longer: it goes on, or vouches for the word in doubt in front
        a_stuck:  assert (!late_s || (small_a ? dut.use_a : dut.use_b));                    // two words in doubt, one put off: not longer than that either
        a_doubt:  assert (!take || (dut.a_hit ? use_a : use_b));                           // no word that is undecided or wrong is handed over
        a_vouch:  assert (!(a_trust || b_trust) || $past(a_open && b_open && a_num == b_num && a_data == b_data) || (a_trust && $past(a_open && late_b && a_num < b_num)) || (b_trust && $past(b_open && late_a && b_num < a_num))
                          || (a_trust && !b_trust && $past(late_s && small_a)) || (b_trust && !a_trust && $past(late_s && !small_a)));
        a_stays:  assert (!(a_trust && !(a_valid && stay_a)) && !(b_trust && !(b_valid && stay_b)));      // what is vouched for is still the head
        a_told:   assert (!dut.jump_s || (!a_valid && !b_valid && (!dut.solo_q || idle >= cfg_hold)));     // a heartbeat is only believed while nothing is at hand
        a_dead_a: assert (!a_dead || a_rd);                                                // a wrong one never blocks its line
        a_dead_b: assert (!b_dead || b_rd);
        a_reads:  assert (!(a_rd && !a_valid) && !(b_rd && !b_valid));
        a_clear:  assert (!(a_valid && a_num < dut.exp_q) || a_rd);                        // old copies never block a line
        a_clearb: assert (!(b_valid && b_num < dut.exp_q) || b_rd);
        // the registers
        i_say:    assert (!dut.say_q || (dut.say_num_q > dut.exp_q && dut.say_num_q != '0));
        i_solo:   assert (!(dut.a_solo && dut.b_solo));
        i_held:   assert (dut.held_q == held);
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
        c_vouch:  cover (a_trust && !b_trust);
        c_twins:  cover (a_trust && b_trust);
        c_stuck:  cover (b_trust && !a_trust && $past(late_s && !a_press && !b_press && a_num > b_num) && cfg_hold == 16'd2);
        c_behind: cover (jump_x && a_later && b_open && b_num > a_num && !a_press && !held && cfg_hold == 16'd3);
        c_after:  cover (give_x && a_x && stay_a && open_a);                               // a word that was in doubt is used
        c_wrong:  cover (a_dead && a_num > dut.exp_q && a_rd);
        c_say:    cover (dut.jump_s && !dut.solo_q);
        c_solo:   cover (dut.jump_s && dut.solo_q && cfg_hold == 16'd2);
    end
endmodule

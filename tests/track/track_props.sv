// mdp_order_track against a ledger written down here, for every timing of orders, answers and resets.  Written before the first run, for the RTL of 0d8b971, and
// what belongs to orders that never left (cut_*) and to tokens from before a reset (i_old) before the first run on 5846ea0:
//
// The ledger does one thing at a time, by the table in the head of mdp_order_track.sv:
//   * a record is taken when none was taken in the two cycles before, and counts as one step three cycles later: nothing lost, nothing twice, whatever else happens
//   * an order that leaves is entered as one step, at the first cycle that is not the second or third one behind a taken record, so it waits two cycles at most
//   * an order that never left (cut) goes before the next record, so it waits two cycles at most.  It counts as one step like a record: its open shares go, and nothing else happens, no release, no event, no warning
//   * from then on it has a place until 2^AW others have been entered.  A record for an order without a place, or with a foreign token, only gives ev_unk, and pos_err for all stocks if it is ours and
//     a fill, a broken trade or unreadable.  A token from before a reset counts as ours for this warning, and for nothing else
// One order, any one (`x`), is followed.  In every cycle position, open shares, warnings, release and events have to be what the ledger says; if a record of another order counts in that cycle, `x` could
// have been that one, so nothing is lost by leaving the cycle out.  Any difference is a finding.
//
// What the proof takes for granted:
//   e_apart   orders are at least 3 cycles apart, numbers 1, 2, 3 ... from the reset on.  tx_props.sv proves 12 cycles and the numbers for mdp_ouch_tx
//   e_early   no record names an order in the very cycle in which that order is entered: an answer cannot come before the order has left.  Built with -DEARLY it is not granted, to see what it hides
//   e_cut     cuts are at least 3 cycles apart, name an order that has been entered, and that order still has its place when the cut counts.  In the design they are 12 cycles apart and the TX FIFO holds
//             a handful of the 1,024 orders in the ring.  That is proved in tests/cut, on the real top level; checks in the RTL ("two orders cut within three cycles", "an order that never left is not known") look at it in simulation
//   e_wrap    fewer than 2^32 - 2 orders since the reset
module track_props #(
    parameter int SYM_W = 3,
    parameter int EP_W  = 13,
    parameter int AW    = 10
) (
    input logic             clk, rst,
    input logic             tx_v,
    input logic [SYM_W-1:0] tx_sym,
    input logic [EP_W-1:0]  tx_ep,
    input logic [19:0]      tx_qty,
    input logic             cut_v,
    input logic [31:0]      cut_id,
    input logic             i_valid, i_ours, i_old,
    input logic [2:0]       i_kind,
    input logic [31:0]      i_id, i_shares,
    input logic [31:0]      x
);
    localparam logic [2:0] ACC = 3'd0, DEAD = 3'd1, EXE = 3'd2, CXL = 3'd3, REJ = 3'd4, BRK = 3'd5, ERR = 3'd6, CUT = 3'd7;
    localparam int N = 1 << SYM_W;
    logic             i_rd, rel_v, ev_unk, ev_rej, ev_brk;
    logic [SYM_W-1:0] rel_sym;
    logic [EP_W-1:0]  rel_ep;
    logic [19:0]      rel_sh;
    logic [N*32-1:0]  pos, open;
    logic [N-1:0]     pos_err;
    logic [31:0]      n;                                       // orders since the reset
    wire  [31:0]      tx_id = n + 32'd1;
    mdp_order_track #(.SYM_W(SYM_W), .EP_W(EP_W), .AW(AW)) dut (.*);

    logic ok = 1'b0;                                           // there has been a reset
    logic [31:0] x_l;
    always_ff @(posedge clk) begin
        x_l <= x;
        if (rst) ok <= 1'b1;
    end
    always_comb assume (x == x_l);

    function automatic logic place(input logic [31:0] id, input logic [31:0] last);      // one of the last 2^AW that were entered
        place = id != '0 && id <= last && 33'(id) + 33'(1 << AW) > 33'(last);
    endfunction
    // ---- when things count
    logic a1, a2, a3;                                          // a record was taken 1, 2, 3 cycles ago
    logic s1, s2;                                              // an order left 1, 2 cycles ago
    logic p;                                                   // an order waits to be entered
    logic [31:0]      p_id, sent;
    logic [SYM_W-1:0] p_sym;
    logic [EP_W-1:0]  p_ep;
    logic [19:0]      p_qty;
    logic [2:0]       r_kind;
    logic             r_ours, r_old;
    logic             c, u1, u2;                               // a cut waits for its turn; one came 1, 2 cycles ago
    logic [31:0]      c_id;
    logic [31:0]      r_id, r_sh;
    wire free  = !a1 && !a2;
    wire enter = p && !a2 && !a3;
    always_ff @(posedge clk) begin
        a1 <= free && (i_valid || c) && !rst;
        a2 <= a1 && !rst;
        a3 <= a2 && !rst;
        s1 <= tx_v && !rst;
        s2 <= s1 && !rst;
        u1 <= cut_v && !rst;
        u2 <= u1 && !rst;
        c  <= !rst && (cut_v || (c && !free));
        if (cut_v) c_id <= cut_id;
        p  <= !rst && (tx_v || (p && !enter));
        if (tx_v) begin p_id <= tx_id; p_sym <= tx_sym; p_ep <= tx_ep; p_qty <= tx_qty; end
        if (free && c)            begin r_kind <= CUT;    r_ours <= 1'b1;   r_old <= 1'b0;  r_id <= c_id; r_sh <= i_shares; end
        else if (free && i_valid) begin r_kind <= i_kind; r_ours <= i_ours; r_old <= i_old; r_id <= i_id; r_sh <= i_shares; end
        n    <= rst ? 32'd0 : n + 32'(tx_v);
        sent <= rst ? 32'd0 : enter ? p_id : sent;
    end
    always_comb begin
        e_apart: assume (!(tx_v && (s1 || s2)));
        e_wrap:  assume (n < 32'hFFFF_FFFD);
        e_kind:  assume (i_kind != 3'd7);                      // the receiver has no such record
        e_cut:   assume (!(cut_v && (u1 || u2)) && !(cut_v && (cut_id == '0 || cut_id > sent)) && !(a3 && r_kind == CUT && !place(r_id, sent)));
`ifndef EARLY
        e_early: assume (!(a1 && enter && r_ours && r_id == p_id));
`endif
    end

    // ---- the ledger: order x, and one step of it
    logic [SYM_W-1:0] g_sym;
    logic [EP_W-1:0]  g_ep;
    logic [19:0]      g_live;
    wire has_x = place(x, sent);
    wire unk   = a3 && !(r_ours && place(r_id, sent));
    wire hit   = a3 && r_ours && r_id == x && has_x;
    wire other = a3 && !unk && !hit;
    logic [31:0] fill;
    logic [19:0] back, left;
    logic        bad;
    always_comb begin
        fill = '0; back = '0; left = g_live; bad = 1'b0;
        case (r_kind)
            ACC:       if (r_sh < 32'(g_live)) begin back = 20'(32'(g_live) - r_sh); left = 20'(r_sh); end
            DEAD, REJ: begin back = g_live; left = '0; end
            EXE:       begin fill = r_sh; bad = r_sh > 32'(g_live); left = bad ? 20'd0 : 20'(32'(g_live) - r_sh); end
            CXL:       begin bad = r_sh > 32'(g_live); left = bad ? 20'd0 : 20'(32'(g_live) - r_sh); back = g_live - left; end
            CUT:       left = '0;
            default:   bad = 1'b1;
        endcase
    end
    always_ff @(posedge clk) begin
        if (enter && p_id == x) begin g_sym <= p_sym; g_ep <= p_ep; g_live <= p_qty; end
        else if (hit) g_live <= left;
    end

    // ---- what the ports have to show one cycle later
    logic             w_chk, w_rel, w_unk, w_rej, w_brk;
    logic [SYM_W-1:0] w_sym;
    logic [EP_W-1:0]  w_ep;
    logic [19:0]      w_sh;
    logic [N*32-1:0]  w_pos, w_open;
    logic [N-1:0]     w_err;
    always_ff @(posedge clk) begin
        w_chk <= rst || !other;
        w_rel <= !rst && hit && back != '0;
        w_sym <= g_sym; w_ep <= g_ep; w_sh <= back;
        w_unk <= !rst && unk;
        w_rej <= !rst && hit && r_kind == REJ;
        w_brk <= !rst && hit && r_kind == BRK;
        for (int i = 0; i < N; i++) begin
            w_pos[32*i +: 32]  <= rst ? 32'd0 : pos[32*i +: 32] + ((hit && g_sym == SYM_W'(i)) ? fill : 32'd0);
            w_open[32*i +: 32] <= rst ? 32'd0 : open[32*i +: 32] + ((enter && p_sym == SYM_W'(i)) ? 32'(p_qty) : 32'd0)
                                                                 - ((hit && g_sym == SYM_W'(i)) ? 32'(g_live - left) : 32'd0);
            w_err[i] <= !rst && (pos_err[i] || (hit && bad && g_sym == SYM_W'(i)) || (unk && (r_ours || r_old) && (r_kind == EXE || r_kind == BRK || r_kind == ERR)));
        end
    end
    always_comb if (ok) begin
        a_rd:     assert (i_rd == (free && !c));
        a_cut:    assert (!(c && !u1 && !u2) || free);         // two cycles at most, and then it goes before a record
        a_wait:   assert (!(p && !s1 && !s2) || enter);        // two cycles at most, so there is never a second one waiting
        a_pos:    assert (!w_chk || pos == w_pos);
        a_open:   assert (!w_chk || open == w_open);
        a_err:    assert (!w_chk || pos_err == w_err);
        a_rel:    assert (!w_chk || (rel_v == w_rel && (!rel_v || (rel_sym == w_sym && rel_ep == w_ep && rel_sh == w_sh))));
        a_ev:     assert (!w_chk || (ev_unk == w_unk && ev_rej == w_rej && ev_brk == w_brk));
`ifndef PORTS
        // the registers
        i_step:   assert (32'(a1) + 32'(a2) + 32'(a3) <= 32'd1 && (dut.st == 2'd1) == a1 && (dut.st == 2'd2) == a2 && dut.st != 2'd3 && dut.fin_q == a3);
        i_wait:   assert (dut.t_v == p && dut.sent_q == sent && n == sent + 32'(p) && (!p || p_id == n) && !(p && s2 && a2));
        i_order:  assert (!p || (dut.t_id == p_id && dut.t_sym == p_sym && dut.t_ep == p_ep && dut.t_qty == p_qty));
        i_rec:    assert (free && !a3 || (dut.k_q == r_kind && dut.ours_q == r_ours && dut.old_q == r_old && dut.id_q == r_id && dut.sh_q == r_sh));
        i_cut:    assert (dut.c_v == c && (!c || dut.c_id == c_id));
        i_ring:   assert (!has_x || dut.ring[x[AW-1:0]] == {g_sym, g_ep, g_live});
        i_ram:    assert (!(a2 && r_ours && r_id == x && has_x) || dut.ram_q == {g_sym, g_ep, g_live});
        i_look:   assert (!a3 || dut.known == (r_ours && place(r_id, sent)));
        i_entry:  assert (!hit || (dut.e == {g_sym, g_ep, g_live} && dut.over == (r_sh > 32'(g_live))));
`endif
    end
    always_comb if (ok && !rst) begin
        c_wait2:  cover (enter && !s1 && !s2);                                                  // as long as it can be
        c_wait1:  cover (enter && s2);
        c_given:  cover (a1 && enter && r_ours && r_id != '0 && p_id == r_id + 32'(1 << AW));   // the place is given away while it is read
        c_last:   cover (hit && p && p_id == x + 32'(1 << AW));                                 // the last cycle in which the old order counts
        c_part:   cover (hit && r_kind == ACC && back != '0 && left != '0);
        c_next:   cover (hit && i_valid && i_ours && i_id == x && g_live != left && left != '0);  // the next record for the same order, taken while this one is written
        c_fill:   cover (hit && r_kind == EXE && bad);
        c_cut:    cover (hit && r_kind == CUT && g_live != '0);
        c_first:  cover (c && free && i_valid && !u1 && !u2);                                    // a cut that has waited as long as it can goes before a record
        c_both:   cover (enter && c && a1);                                                     // an order is entered while a record is read and a cut waits
        c_old:    cover (unk && !r_ours && r_old && r_kind == EXE && pos_err == '0);
        c_unk:    cover (unk && r_ours && r_kind == EXE && sent > 32'(1 << AW));
    end
endmodule

// Which order never left?  The way of an order's number in the real mdp_itch_top.sv: from the transmitter through the TX FIFO to the MAC, or out of it by the kill switch, and what the order
// tracker is told about it.  Written before the first run, for the RTL of 1b67452.
//
// tests/track takes this for granted (e_apart and e_cut there): it comes from a counter in the top level (out_id) that no proof has looked at.  If that counter is wrong once, every later kill takes the
// open shares of the wrong order out of pos_open.
//
// Real here: mdp_itch_top with its wiring, mdp_ouch_tx, mdp_tx_fifo, mdp_fifo.  The tracker and the latency statistics are stubs below, whose inputs are looked at.  All other modules are cut out and their outputs
// are free in every cycle: any decision of the book, any order word, any reset.  So is risk_kill, and the MAC takes a beat whenever it likes.
//
// The ledger reads the number of an order from the bytes on m_axis (token digits at 49..56, OUCH 4.2) and follows one order, any one (`x`).  What is promised, from the first reset on:
//   a_num     the tracker is told the numbers 1, 2, 3 ... from the reset on
//   a_apart   at least 12 cycles apart
//   a_known   a cut names an order that the tracker has been told of, at least 11 cycles ago, and of no more than 7 others since (its ring holds 1,024).  The first version said "in an earlier cycle", which is
//             less than tests/track needs: the tracker enters an order up to three cycles after it was told
//   a_capart  cuts are at least 12 cycles apart
//   a_once    an order goes to the MAC once, or is cut once, never both
//   a_all     once 12 cycles have passed since the last order began, no beat waits and none is offered, every order that began has gone to the MAC or was cut
//   a_kill    an order that has begun but not on m_axis when the kill switch is seen (one cycle behind risk_kill) never goes to the MAC, however short the kill was
//   a_why     an order is only cut because of the kill switch: that was on, or held itself, in a cycle in which the order had begun or in the one before.  Added after the first run: a planted fault that
//             throws away the first order behind a kill had passed
//   a_data    the shares and the stock that the tracker was told are those in the frame
//   a_frame   a frame on m_axis has 12 beats, the last one marked, and an offered beat stays until it is taken
//   a_lat     one latency for every frame that goes to the MAC and for no other, in the cycle in which it takes the first beat; its value is the clock one cycle earlier minus this order's own stamp
// Any one that fails is a finding, unless the checker itself is wrong.  Then the correction is named in docs/AUDIT.md.
//
// What the proof takes for granted:
//   e_x       x is any number but 0, and does not change
//   e_cfg     the stock names do not change while running
//   e_wrap    fewer than 2^32 - 16 orders since the reset
//   e_qty     no order has 2^20 shares or more: the gate refuses more than 999,999
`ifdef SIM
`define EACH always @(posedge clk)
`else
`define EACH always_comb
`endif
module mdp_order_track #(parameter int SYM_W = 3, parameter int EP_W = 13, parameter int AW = 10) (
    input logic clk, rst, tx_v, input logic [31:0] tx_id, input logic [SYM_W-1:0] tx_sym, input logic [EP_W-1:0] tx_ep, input logic [19:0] tx_qty, input logic cut_v, input logic [31:0] cut_id,
    input logic i_valid, input logic [2:0] i_kind, input logic i_ours, i_old, input logic [31:0] i_id, i_shares, output logic i_rd, rel_v, output logic [SYM_W-1:0] rel_sym, output logic [EP_W-1:0] rel_ep,
    output logic [19:0] rel_sh, output logic [(1<<SYM_W)*32-1:0] pos, open, output logic [(1<<SYM_W)-1:0] pos_err, output logic ev_unk, ev_rej, ev_brk
);
    assign {i_rd, rel_v, rel_sym, rel_ep, rel_sh, pos, open, pos_err, ev_unk, ev_rej, ev_brk} = '0;
endmodule
module mdp_lat_stats #(parameter int W = 40) (
    input logic clk, rst, clear, valid, input logic [W-1:0] lat, output logic o_valid, output logic [W-1:0] o_lat, s_last, s_min, s_max, output logic [63:0] s_sum, output logic [31:0] s_cnt
);
    assign {o_valid, o_lat, s_last, s_min, s_max, s_sum, s_cnt} = '0;
endmodule

module cut_props #(parameter int ASYNC_CORE = 0, parameter int AB = 0) (
    input logic         clk, clk_core, rst, risk_kill, m_tready,
    input logic [511:0] watch,
    input logic [31:0]  x
);
    localparam int D = 64;
    logic [63:0] m_tdata;
    logic [7:0]  m_tkeep;
    logic        m_tvalid, m_tlast;
    logic [6:0]  waiting;
    mdp_itch_top #(.ASYNC_CORE(ASYNC_CORE), .AB(AB)) dut (
        .clk, .clk_core, .rst, .risk_kill, .m_tready, .m_tdata, .m_tkeep, .m_tvalid, .m_tlast, .dbg_txq_count(waiting), .cfg_watch(watch),
        .cfg_md_dport(16'd1), .cfg_session('0), .cfg_base_px('0), .cfg_buy_px('0), .cfg_qty(32'd100), .cfg_en(1'b1), .cfg_trading('1), .cfg_sig_en(1'b0), .cfg_sig_edge('0), .cfg_x_guard(1'b0),
        .cfg_max_qty(32'd1000), .cfg_max_exp('1), .cfg_col_lo('0), .cfg_col_hi('1), .risk_exp_clr('0), .cfg_dst_mac(48'h020000000001), .cfg_src_mac(48'h020000000002), .cfg_src_ip(32'h0A000002),
        .cfg_dst_ip(32'h0A000003), .cfg_sport(16'd4000), .cfg_odport(16'd5000), .cfg_ip_csum(16'h1234), .cfg_tok_prefix("DAY-1 "), .cfg_tif(32'd99999), .cfg_firm("FIRM"), .cfg_display("Y"),
        .cfg_capacity("P"), .cfg_iso("N"), .cfg_min_qty('0), .cfg_cross("N"), .cfg_customer("N"), .cfg_pos_en(1'b1), .cfg_ox_first(32'd1), .ox_tdata('0), .ox_tkeep('0), .ox_tvalid(1'b0), .ox_tlast(1'b0),
        .ox_tuser(1'b0), .cfg_ptp_inc('0), .cfg_ptp_trim('0), .ptp_set_en(1'b0), .ptp_set_time('0), .stat_clear(1'b0), .s_tdata('0), .s_tkeep('0), .s_tvalid(1'b0), .s_tlast(1'b0), .s_tuser(1'b0),
        .clk_a(1'b0), .clk_b(1'b0), .sb_tdata('0), .sb_tkeep('0), .sb_tvalid(1'b0), .sb_tlast(1'b0), .sb_tuser(1'b0), .cfg_ab_hold('0), .hist_rd_en(1'b0), .hist_rd_bin('0));
    wire         r      = dut.rst_n;                           // the reset as the network domain sees it
    wire         tx_v   = dut.u_track.tx_v;                    // what the tracker is told
    wire  [31:0] tx_id  = dut.u_track.tx_id;
    wire         cut_v  = dut.u_track.cut_v;
    wire  [31:0] cut_id = dut.u_track.cut_id;
    wire         lat_v  = dut.u_lat.valid;
    wire  [39:0] lat    = dut.u_lat.lat;
    wire  [39:0] now    = dut.ts_now;
    wire  [39:0] stamp  = dut.tx_req_word[$bits(dut.tx_req_word)-1 -: 40];

    function automatic logic [7:0] hex(input logic [3:0] n);
        hex = (n < 4'd10) ? 8'h30 + 8'(n) : 8'h41 + 8'(n) - 8'd10;
    endfunction
    function automatic logic [55:0] seven(input logic [31:0] n);      // the first seven digits, the first one in the lowest byte as on the bus
        for (int i = 0; i < 7; i++) seven[8*i +: 8] = hex(n[28 - 4*i +: 4]);
    endfunction
    function automatic logic [63:0] turn(input logic [63:0] d);       // 8 bytes, the first one from the top to the lowest byte
        for (int i = 0; i < 8; i++) turn[8*i +: 8] = d[56 - 8*i +: 8];
    endfunction

    // ---- the ledger
    logic         ok = 1'b0;
    logic [31:0]  x_l, n;                                      // n: orders that the tracker has been told of
    logic [511:0] watch_l;
    logic [3:0]   ago, cago;                                   // cycles since the last order began, since the last cut; stops at 12
    logic [3:0]   beat;                                        // the next beat on m_axis
    logic [55:0]  d6;                                          // digits in beat 6
    logic         has, seen, cut, k1, maybe, doomed;           // order x: begun, its number on m_axis, cut.  k1: the kill switch is seen
    logic         kp, why;                                     // the kill switch, with its hold, was on in the last cycle; there is a reason to cut x
    logic [19:0]  x_qty;
    logic [63:0]  x_name;                                      // as on the bus
    logic [39:0]  x_stamp, l_stamp, ts_l;
    logic [15:0]  name2;                                       // the first two characters of a stock, in beat 7
    logic         is_x;                                        // the open frame is that of x (from beat 8 on)
    logic         h_v;                                         // a beat was offered and not taken
    logic [72:0]  h_beat;
    wire          go   = m_tvalid && m_tready;
    wire          at_x = go && beat == 4'd7 && d6 == seven(x) && m_tdata[7:0] == hex(x[3:0]);
    wire          beg  = tx_v && tx_id == x;
    wire          busy = m_tvalid || beat != 4'd0;
    always_ff @(posedge clk) begin
        x_l <= x; watch_l <= watch; ts_l <= now; kp <= dut.kill_n;
        if (r) begin
            ok <= 1'b1; n <= '0; ago <= 4'd12; cago <= 4'd12; beat <= '0; has <= 1'b0; seen <= 1'b0; cut <= 1'b0; k1 <= 1'b0; maybe <= 1'b0; doomed <= 1'b0; why <= 1'b0; is_x <= 1'b0; h_v <= 1'b0;
        end else begin
            n    <= n + 32'(tx_v);
            ago  <= tx_v  ? 4'd1 : (ago == 4'd12)  ? ago  : ago + 4'd1;
            cago <= cut_v ? 4'd1 : (cago == 4'd12) ? cago : cago + 4'd1;
            k1   <= risk_kill;
            h_v  <= m_tvalid && !m_tready;
            if (go) beat <= m_tlast ? 4'd0 : beat + 4'd1;
            if (beg) has <= 1'b1;
            if ((has || beg) && (dut.kill_n || kp)) why <= 1'b1;
            if (at_x) seen <= 1'b1;
            if (go && beat == 4'd7) is_x <= at_x;
            if (cut_v && cut_id == x) cut <= 1'b1;
            // The frame that is on m_axis when the kill is seen may be that of x: that is known at its end
            if (k1 && (has || beg) && !seen && !at_x) begin
                if (busy && !(go && m_tlast)) maybe <= 1'b1; else begin maybe <= 1'b0; doomed <= 1'b1; end
            end else if (maybe && go && m_tlast) begin
                maybe <= 1'b0;
                if (!seen) doomed <= 1'b1;
            end
        end
        h_beat <= {m_tlast, m_tkeep, m_tdata};
        if (go && beat == 4'd6) d6 <= m_tdata[63:8];
        if (go && beat == 4'd7) name2 <= m_tdata[63:48];
        if (beg) begin x_qty <= dut.u_track.tx_qty; x_name <= turn(watch[64*dut.u_track.tx_sym +: 64]); x_stamp <= stamp; end
        if (lat_v) l_stamp <= ts_l - lat;
    end
`ifndef SIM
    always_comb begin
        e_x:    assume (x == x_l && x != '0);
        e_cfg:  assume (watch == watch_l);
        e_wrap: assume (n < 32'hFFFF_FFF0);
        e_qty:  assume (dut.tx_req_word[31:20] == '0);
    end
`endif
    `EACH if (ok && !r) begin
        a_num:    assert (!tx_v || tx_id == n + 32'd1);
        a_apart:  assert (!tx_v || ago == 4'd12);
        a_known:  assert (!cut_v || (cut_id != '0 && cut_id <= n && n - cut_id <= 32'd7 && (cut_id != n || ago >= 4'd11)));
        a_capart: assert (!cut_v || cago == 4'd12);
        a_once:   assert (!(at_x && (seen || cut || !has)) && !(cut_v && cut_id == x && (seen || cut || at_x)));
        a_all:    assert (!(has && ago == 4'd12 && !tx_v && waiting == '0 && !m_tvalid) || (seen ^ cut));
        a_kill:   assert (!(at_x && doomed));
        a_why:    assert (!(cut_v && cut_id == x) || why);
        a_data:   assert ((!at_x || {m_tdata[23:16], m_tdata[31:24], m_tdata[39:32], m_tdata[47:40]} == 32'(x_qty)) && (!(go && beat == 4'd8 && is_x) || {m_tdata[47:0], name2} == x_name));
        a_frame:  assert ((!m_tvalid || (m_tlast == (beat == 4'd11) && beat <= 4'd11)) && (!h_v || (m_tvalid && h_beat == {m_tlast, m_tkeep, m_tdata})));
        a_lat:    assert (lat_v == (go && beat == 4'd0) && (!at_x || l_stamp == x_stamp));
    end

`ifndef PORTS
    // ---- registers.  Every beat gets a tag {place in its frame, number of its order}; the tags of the beats in the TX FIFO are kept next to it
    typedef struct packed { logic [3:0] i; logic [31:0] n; } tag_t;
    function automatic tag_t succ(input tag_t t);
        succ = (t.i == 4'd11) ? '{i: 4'd0, n: t.n + 32'd1} : '{i: t.i + 4'd1, n: t.n};
    endfunction
    wire [3:0]  c    = dut.u_tx.cnt;
    wire [31:0] seq  = dut.u_tx.seq;
    wire        sv   = dut.tx_tvalid;
    wire [63:0] sd   = dut.tx_tdata;
    wire        dump = dut.u_txq.dump_q;
    wire [6:0]  cntq = dut.u_txq.u_fifo.count;
    wire [6:0]  wp   = dut.u_txq.u_fifo.wp;
    wire [6:0]  rp   = dut.u_txq.u_fifo.rp;
    wire        none = (wp == rp);
    wire tag_t  w    = '{i: (c != 4'd0) ? c - 4'd1 : sv ? 4'd11 : 4'd0, n: (c == 4'd0 && sv) ? seq - 32'd1 : seq};      // the beat behind the transmitter, or its next one
    tag_t       tags [0:D-1];
    wire tag_t  o    = none ? w : tags[rp[5:0]];                                                                        // the beat that leaves next
    always_ff @(posedge clk) if (dut.u_txq.u_fifo.push) tags[wp[5:0]] <= w;

    function automatic logic fits(input tag_t t, input logic [63:0] d);       // what the data of a beat has to be
        fits = (t.i != 4'd6 || d[63:8] == seven(t.n)) && (t.i != 4'd7 || d[7:0] == hex(t.n[3:0]));
    endfunction
    function automatic logic is(input tag_t t, input logic [63:0] d);         // and for order x
        is = t.n != x || ((t.i != 4'd7 || ({d[23:16], d[31:24], d[39:32], d[47:40]} == 32'(x_qty) && d[63:48] == x_name[15:0])) && (t.i != 4'd8 || d[47:0] == x_name[63:16]));
    endfunction
    always_comb if (ok) begin
        i_has:   assert (has == (x <= n) && ago != '0 && ago <= 4'd12 && cago != '0 && cago <= 4'd12);
        i_seq:   assert (c <= 4'd11 && seq == n + 32'(c < 4'd2) && (c == 4'd0 || sv) && (!sv || c != 4'd0 || n != '0));
        i_ago:   assert ((c < 4'd2 || ago == c - 4'd1) && (c != 4'd0 || (sv ? ago == 4'd11 : ago == 4'd12)) && (c != 4'd1 || ago == 4'd12));
        i_dig:   assert (c == 4'd0 || turn(dut.u_tx.seq_hex) == {hex(seq[3:0]), seven(seq)});
        i_order: assert (!(seq == x && c >= 4'd2) || (dut.u_tx.o_qty == 32'(x_qty) && turn(watch[64*dut.u_tx.o_sym +: 64]) == x_name));
        i_stock: assert (!(seq == x && c >= 4'd3) || turn(dut.u_tx.o_stock) == x_name);
        i_beat:  assert (!sv || (dut.tx_tlast == (w.i == 4'd11) && fits(w, sd) && is(w, sd)));
        i_room:  assert ((!dut.tx_room || cntq <= 7'd51) && (c == 4'd0 || 32'(cntq) <= 32'd51 + 32'(c)) && 32'(cntq) + 32'(sv) <= 32'd64);
        i_ptr:   assert (dut.u_txq.u_fifo.rp_p1 == rp + 7'd1);
        i_head:  assert (none || dut.u_txq.u_fifo.head == dut.u_txq.u_fifo.mem[rp[5:0]]);
        i_len:   assert (w.n - o.n <= 32'd6 && 8'(cntq) == 8'd12 * 8'(3'(w.n - o.n)) + 8'(w.i) - 8'(o.i));
        i_next:  assert (none || succ(o) == ((cntq == 7'd1) ? w : tags[6'(rp[5:0] + 6'd1)]));
        i_out:   assert (o.n != '0 && o.n <= w.n && dut.out_id == o.n + 32'(!dump && o.i != 4'd0));
        i_wire:  assert (beat == (dump ? 4'd0 : o.i) && (!h_v || (!dump && m_tvalid && h_beat == {m_tlast, m_tkeep, m_tdata})));
        i_cago:  assert (!dump || cago == 4'd12 || cago > o.i);
        i_fate:  assert ((o.n > x) ? (seen ^ cut) : (!cut && seen == (o.n == x && !dump && o.i > 4'd7)));
        i_open:  assert (dump || ((o.i != 4'd7 || d6 == seven(o.n)) && (o.i <= 4'd7 || is_x == (o.n == x)) && (o.i != 4'd8 || o.n != x || name2 == x_name[15:0])
                                  && (o.i == 4'd0 || o.i > 4'd7 || o.n != x || l_stamp == x_stamp)));
        i_k1:    assert (!k1 || dut.kill_n);
        i_doom:  assert (!((maybe || doomed) && !seen && !cut) || (has && ((o.n == x) ? (dump || (maybe && o.i != 4'd0) || (maybe && m_tvalid)) : (dut.kill_n && cntq != '0)) && !(doomed && o.n == x && !dump)));
        i_maybe: assert (!(maybe && !seen) || busy);
        i_why:   assert ((!(dump && o.i == 4'd0) || kp) && (!(dump && o.n == x && o.i != 4'd0) || why));
        i_not:   assert (!(doomed && seen));
        i_two:   assert (ASYNC_CORE == 0 || !dump || (none ? !sv : dut.kill_n));            // so with two clocks c_through, c_beg and c_end cannot come up
        i_clock: assert (dut.ts_prev == ts_l);
    end
    for (genvar a = 0; a < D; a++) begin : g_a
        wire [5:0]   off = 6'(a) - rp[5:0];
        wire         in  = 7'(off) < cntq;
        wire [113:0] q   = dut.u_txq.u_fifo.mem[a];
        wire tag_t   t   = tags[a];
        always_comb if (ok) begin
            i_tag:  assert (!in || (t.i <= 4'd11 && t.n != '0 && t.n <= n && succ(t) == ((7'(off) + 7'd1 == cntq) ? w : tags[(a + 1) % D])));
            i_word: assert (!in || (q[73] == (t.i == 4'd0) && q[72] == (t.i == 4'd11) && fits(t, q[63:0]) && is(t, q[63:0]) && (t.i != 4'd0 || t.n != x || q[113:74] == x_stamp)));
        end
    end
`endif
    `EACH if (ok && !r) begin
        c_left:   cover (at_x && x == 32'd3);
        c_cut:    cover (cut_v && cut_id == x && x == 32'd2);
        c_second: cover (cut_v && cut_id == x && x == 32'd3 && cago == 4'd12);                 // cut behind another one, or behind one that left
        c_later:  cover (at_x && x == 32'd3 && n == 32'd3 && cago != 4'd12);                   // an order leaves right behind one that was cut
        c_through: cover (cut_v && cut_id == x && waiting == '0);                              // cut while its last beat comes from the transmitter
        c_short:  cover (doomed && cut && !dut.kill_n);                                        // the kill is over and has taken x
        c_shown:  cover (seen && maybe && x == 32'd1);                                         // the frame on m_axis at the kill goes on
        c_full:   cover (waiting > 7'd48);
        c_beg:    cover (cut_v && tx_v);                                                       // one order is cut in the cycle in which another one begins
        c_end:    cover (cut_v && n == cut_id && ago == 4'd11);                                // cut as early as it can be
    end
endmodule

// mdp_itch_frame -- Ethernet/IPv4/UDP + MoldUDP64 screening and ITCH message-block
// extraction from a 64-bit AXI-Stream (byte 0 in tdata[7:0], no back-pressure).
//
// Frame:  Eth 14 | IPv4 20 | UDP 8 | MoldUDP64 20 | blocks (length[2] + message)
// The first block starts at frame byte 62 (beat 7, lane 6); later blocks start
// at arbitrary lanes.  Rules (identical to model/itch50.py):
//   * header checks: ethertype 0x0800, IPv4 IHL 5, UDP, dst port, session; frames
//     shorter than 62 bytes are bad
//   * count 0 = heartbeat, 0xFFFF = end of session: sequence sync only
//   * sequence: message 1 is expected after a reset, and the expected number never goes back, so no message is used twice.
//     seq < expected = the first (expected - seq) messages are duplicates; seq > expected = gap, the packet is used and the
//     expected number goes along; 2^FAR_W ahead or more = the packet is not used (`ev_far`) until the one before it confirms
//     its number, see "sequence tracking".  Otherwise one wrong number would turn everything that follows into duplicates
//   * a block shorter than 12 bytes ends the packet (counted as `ev_trunc`);
//     so does a frame that ends before `count` complete blocks have arrived
//   * a complete, non-duplicate block is presented on m_* for one cycle:
//     m_data holds message bytes in network order (byte 0 = m_data[319:312]);
//     only the first min(m_len, 40) bytes are meaningful.
//   * m_* appears exactly ONE cycle after the beat that holds the message's last byte, for every
//     start lane, with or without idle cycles or further beats after it.
//   * m_num is the number of that message: the packet's sequence number plus its place in the packet
//   * a frame that the MAC flags as damaged (s_tuser with s_tlast: wrong checksum, line error) counts as
//     never received.  The checksum is at the end of the frame, so its messages have been on m_* by then:
//     a message may only be USED once m_commit has come, and must be forgotten on m_abort.  One of the two
//     follows every frame, one cycle after its last beat, which is also the cycle of the last message that
//     can belong to it.  Inside the framer nothing that outlives the frame changes before that verdict: the
//     expected sequence number does not move, so an intact copy that comes next is accepted, a later packet
//     shows up as a gap, and no event is reported.
//   * WITNESS = 1 is for a line that has a second one next to it.  Then a packet is only believed at once if it starts exactly where its line has got to.
//     Any other one is handed over "in doubt" (m_doubt) and waits in the hold FIFO for what comes behind it, or for the other line: see "sequence tracking"
//
// Block tracking: `nb` is the distance (in bytes, from lane 0 of the beat being
// processed) to the end of the newest learned block, which is also the start of
// the next one.  The 2-byte length is read straight from the beat with an 8:1 byte
// mux; at most one block starts per beat because blocks are >= 14 bytes with
// their prefix.  Two mdp_itch_unit instances alternate between blocks.
//
// Timing (Vivado run 04, 4.5 ns: nb_q -> 18-bit compares -> 52-load select -> wleft enable):
// the range tests on nb_q use a small registered copy (nbc_q) and two precomputed flags,
//     nb_z_q    == (nb_q is in 0..15)        left_nz_q == (left_q != 0)
// both derived without waiting for the nb / left adders.  Behaviour is unchanged.
module mdp_itch_frame #(
    parameter int TS_W  = 40,
    parameter int FAR_W = 7,            // 2^FAR_W: more messages than the largest packet has (1,514 bytes: 103), so the packet behind one that is
                                        // lost or not used is never far ahead.  At most 16.  With WITNESS = 1 it only says what ev_far counts
    parameter int WITNESS = 0           // 1: a second line carries the same messages (mdp_ab_arb)
) (
    input  logic         clk,
    input  logic         rst,
    input  logic [15:0]  cfg_dport,
    input  logic [79:0]  cfg_session,
    // AXI-Stream in
    input  logic [63:0]  s_tdata,
    input  logic [7:0]   s_tkeep,       // contiguous from lane 0 (0xFF except on tlast)
    input  logic         s_tvalid,
    input  logic         s_tlast,
    input  logic         s_tuser,       // looked at with s_tlast only: 1 = the MAC found the frame damaged
    // hardware time (mdp_ptp_rtc); a message is stamped in the cycle its last byte is presented
    input  logic [TS_W-1:0] ts_now,
    // extracted messages, not to be used before m_commit
    output logic         m_valid,
    output logic [15:0]  m_len,
    output logic [TS_W-1:0] m_ts,
    output logic [319:0] m_data,
    output logic [63:0]  m_num,         // number of the message; comes from a register
    output logic         m_commit,      // the frame is over and intact: its messages, this cycle's included, are good
    output logic         m_abort,       // the frame is over and damaged: none of them is
    // WITNESS = 1 only, else 0.  Everything but m_doubt is one-cycle pulses about intact packets, two cycles behind m_commit
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic         w_full,        // no tag is free for a packet in doubt: its messages are not handed over
    /* verilator lint_on UNUSEDSIGNAL */
    output logic         m_doubt,       // the messages of this packet are in doubt
    output logic         w_yes,         // the newest packet in doubt is right after all: its number and the one that has come now agree ...
    output logic         w_no,          // ... or wrong: they contradict each other
    output logic         w_keep,        // ... or neither: the one that has come now is so far behind that it proves nothing.  The packet joins those that wait
    output logic         w_all_yes,     // all packets that wait like that are right ...
    output logic         w_all_no,      // ... or wrong
    output logic         w_new,         // the packet that is over now is itself in doubt, and has messages.  It is the newest one from now on
    output logic         w_drop,        // it was not used, because w_full was set
    output logic         w_say,         // it has no message, but says that there are some which this line has not brought; w_num is the next number then
    output logic         w_rep,         // with w_say: the packet in front said the same
    output logic         w_vld,         // level: w_num is what the line says, and no message behind it has come
    output logic [63:0]  w_num,
    // one-cycle event pulses, and message counts that are valid for one cycle; nothing for a damaged frame
    output logic         ev_good,
    output logic         ev_bad,
    output logic         ev_hb,
    output logic         ev_eos,
    output logic         ev_gap,
    output logic         ev_far,        // not used: far ahead, and not confirmed
    output logic         ev_trunc,
    output logic [15:0]  ev_msg,        // new messages in the frame
    output logic [15:0]  ev_dup         // duplicates in the frame
);
    localparam int MIN_BLOCK = 12;

    function automatic logic [7:0] lane(input logic [63:0] d, input logic [2:0] i);
        lane = d[8*i +: 8];
    endfunction

    // ------------------------------------------------------------ beat state
    logic [3:0]  bidx;                 // beat index within frame, saturates at 8
    logic [63:0] prv;
    logic        flush_q;              // cycle after tlast: abandons a block that never completed

    // header accumulation
    logic        ok_q;
    logic [31:0] seq_hi_q;
    logic [63:0] seq_q;
    logic        good_q, hb_q, eos_q;

    // block tracker
    logic signed [17:0] nb_q;
    (* keep = "true" *) logic [3:0] nbc_q;   // copy of nb_q[3:0] for control; nb_q itself drives the byte muxes
    logic        nb_z_q, left_nz_q;
    logic [15:0] left_q, kcnt_q;
    logic        pend_q, infl_q, endu_q, trunc_done_q;
    logic [7:0]  hi_q;

    wire first_b = (bidx == 4'd7);
    wire in_blk  = s_tvalid && (bidx >= 4'd7);

    // beat 7 header completion (combinational, used the same cycle)
    wire [63:0] seq_n   = {seq_hi_q, lane(s_tdata, 3'd0), lane(s_tdata, 3'd1),
                           lane(s_tdata, 3'd2), lane(s_tdata, 3'd3)};
    wire [15:0] count_n = {lane(s_tdata, 3'd4), lane(s_tdata, 3'd5)};
    wire        good7   = ok_q && (!s_tlast || s_tkeep[5]);
    wire        data7   = (count_n != 16'd0) && (count_n != 16'hFFFF);
    wire        good_eff = first_b ? good7 : good_q;

    wire signed [17:0] nb_eff = nb_q;
    wire [15:0] left_eff = first_b ? ((good7 && data7) ? count_n : 16'd0) : left_q;

    wire        left_nz  = first_b ? (good7 && data7) : left_nz_q;        // left_eff != 0

    // range tests on nb_eff
    wire nb_0_6 = nb_z_q && !nbc_q[3] && (nbc_q[2:0] != 3'd7);
    wire nb_7   = nb_z_q && (nbc_q == 4'd7);
    wire nb_1_8 = nb_z_q && (nbc_q[3] ? (nbc_q[2:0] == 3'd0) : (nbc_q[2:0] != 3'd0));
    wire [2:0] nb_m1 = nbc_q[2:0] - 3'd1;                                 // lane of byte nb-1 (nb in 1..8)

    // ---- locate a block start in this beat
    logic               learn, pend_set, dead;
    logic [2:0]         j;
    logic [15:0]        len_n;
    logic signed [17:0] jstart;
    always_comb begin
        learn = 1'b0; pend_set = 1'b0; dead = 1'b0;
        len_n = 16'd0; jstart = 18'sd0; j = nb_eff[2:0];
        if (in_blk && left_nz) begin
            if (pend_q) begin
                if (s_tkeep[0]) begin
                    learn = 1'b1; len_n = {hi_q, lane(s_tdata, 3'd0)}; jstart = -18'sd1;
                end
            end else if (nb_0_6) begin
                if (s_tkeep[j] && s_tkeep[j + 3'd1]) begin
                    learn = 1'b1; len_n = {lane(s_tdata, j), lane(s_tdata, j + 3'd1)};
                    jstart = nb_eff;
                end
            end else if (nb_7) begin
                if (s_tkeep[7]) pend_set = 1'b1;
            end
        end
        if (learn && len_n < 16'(MIN_BLOCK)) dead = 1'b1;
    end
    wire learn_ok = learn && !dead;

    wire [2:0] lk      = pend_q ? 3'd7 : (3'd6 - nbc_q[2:0]);              // 6 - jstart
    logic signed [17:0] nb_n;
    always_comb begin
        // After a dead block nothing looks at nb_q or left_q until the frame ends (left_nz_q, pend_q and infl_q are 0), so the
        // late `dead` stays out of both.
        if (learn)         nb_n = $signed({2'b00, len_n}) - $signed({15'd0, lk});      // jstart + len - 6
        else if (nb_eff <= -18'sd16) nb_n = nb_eff;
        else               nb_n = nb_eff - 18'sd8;
    end

    // nb_n in 0..15, without the adder.  Learning: nb_n = len - k with k = 6 - jstart (0..7), and len >= 12
    // makes it non-negative, so only len < 16 + k matters.  Otherwise nb_n = nb - 8: nb must be in 8..23.
    wire nb_z_learn    = (len_n[15:5] == '0) && (!len_n[4] || (len_n[3:0] < {1'b0, lk}));
    wire nb_z_step     = (nb_q[17:5] == '0) && (nb_q[4] ^ nb_q[3]);
    wire nb_z_n        = learn ? nb_z_learn : nb_z_step;

    // ---- a block's last byte is in this beat (and it is a valid lane)
    // (s_tkeep is contiguous from lane 0, so "nb <= number of valid lanes" is "lane nb-1 is valid")
    wire end_ev = in_blk && infl_q && nb_1_8 && s_tkeep[nb_m1];
    wire infl_n = learn_ok || (infl_q && !end_ev);
    wire [15:0] left_n = learn ? left_eff - 16'd1 : left_eff;
    wire        left_nz_n = !dead && (learn ? (left_eff != 16'd1) : left_nz);         // left_n != 0

    // block -> unit parameters
    wire [2:0] bl = (jstart == -18'sd1) ? 3'd1 : (jstart[2:0] + 3'd2);
    wire       sk = (jstart == 18'sd6);

    // ------------------------------------------------------------ units
    logic [63:0] exp_q;                    // number of the next message that has not been used yet
    logic        sync1_q, sync2_q;
    logic        old_q, gap_q, far_q;      // the packet starts behind exp_q; ahead of it; so far ahead that none of its messages is used
    wire         tick = s_tvalid;
    logic        d0_msg, d0_dup, d1_msg, d1_dup;
    logic [15:0] l0, l1;
    logic [TS_W-1:0] ts0, ts1;
    logic [319:0] msg0, msg1;
    logic [16:0] skip_q;
    // Earliest possible end: a 12..16-byte first block ends in beat 9, the cycle in which the sequence
    // stage 2 (sync2_q) is only just writing skip_q.  Block 0 is not wanted iff the new skip count is not 0,
    // i.e. iff the packet starts behind the expected number or is not used at all, which stage 1 has already registered.
    wire         skip_any = old_q || far_q;

    mdp_itch_unit #(.TS_W(TS_W)) u0 (
        .clk(clk), .rst(rst), .tick(tick), .prv(prv), .cur(s_tdata),
        .load(learn_ok && !kcnt_q[0]), .ld_en(learn && !kcnt_q[0]), .ld_r(bl), .ld_skip1(sk), .ld_len(len_n), .ld_blk(kcnt_q),
        .end_ev(end_ev && !endu_q), .ts_in(ts_now), .clear(flush_q), .skip(skip_q), .skip_new(sync2_q), .skip_any(skip_any),
        .done_msg(d0_msg), .done_dup(d0_dup), .o_len(l0), .o_ts(ts0), .msg(msg0)
    );
    mdp_itch_unit #(.TS_W(TS_W)) u1 (
        .clk(clk), .rst(rst), .tick(tick), .prv(prv), .cur(s_tdata),
        .load(learn_ok && kcnt_q[0]), .ld_en(learn && kcnt_q[0]), .ld_r(bl), .ld_skip1(sk), .ld_len(len_n), .ld_blk(kcnt_q),
        .end_ev(end_ev && endu_q), .ts_in(ts_now), .clear(flush_q), .skip(skip_q), .skip_new(sync2_q), .skip_any(skip_any),
        .done_msg(d1_msg), .done_dup(d1_dup), .o_len(l1), .o_ts(ts1), .msg(msg1)
    );

    assign m_valid = d0_msg | d1_msg;
    assign m_len   = d1_msg ? l1 : l0;
    assign m_ts    = d1_msg ? ts1 : ts0;
    assign m_data  = d1_msg ? msg1 : msg0;

    // ------------------------------------------------------------ sequence tracking
    // exp_q never goes back: old packets may come at any time, late, from a second line or because somebody asked for them again, and none of
    // their messages may be used twice.  So a number that is too high must not be believed too easily.  A packet "fits" a number if it starts
    // there or less than 2^FAR_W messages behind it.  One that is ahead of exp_q and does not fit it is not used.  It only leaves the number
    // behind its last message in cand_q.  If the next packet fits that one, two agree, and exp_q goes along.  Old packets in between do not
    // matter, one that fits exp_q does: cand_q is forgotten.
    // Only a packet with a message can confirm.  One without, a heartbeat for example, ends where it starts: a mere copy of it would fit.
    //
    // While a frame runs its messages are only counted.  Two cycles after the last beat (fin_q) the last message has been counted, and
    // even for the shortest frame (62 bytes, it ends in beat 7) the compare is done.  Only then, and only for a good frame, does the expected
    // number move.  The next frame looks at it one cycle after its own beat 7, at least six cycles later.
    logic        fin_q, fin_ok_q;
    logic [15:0] n_msg_q, n_dup_q;
    logic [63:0] cand_q;
    logic        cand_vld_q, conf_q, many_q;                         // conf_q: far ahead, but the packet fits cand_q
    logic [16:0] low_q;
    wire  [64:0] ahead  = {1'b0, seq_q} - {1'b0, exp_q};             // bit 64: the packet starts in front of exp_q
    wire         far    = !ahead[64] && (ahead[63:FAR_W] != '0);
    /* verilator lint_off UNUSEDSIGNAL */
    wire  [63:0] after  = seq_q - cand_q;                            // a packet in front of cand_q: a very large number
    /* verilator lint_on UNUSEDSIGNAL */
    wire         fits   = cand_vld_q && (after[63:FAR_W] == '0);
    wire  [63:0] seq_e  = (gap_q ? seq_q : exp_q) + 64'(far_q ? n_dup_q : n_msg_q);   // behind the last message of this packet
    wire         unused = far_q || (conf_q && n_msg_q == 16'd0);

    // WITNESS = 1.  Both lines carry the same messages, so there is no hurry to believe a line that does not agree with itself.  A packet that starts exactly at
    // exp_q is good.  So is one with a message that starts exactly at cand_q, behind the packet in doubt in front of it.  Every other one is in doubt, however
    // near it is: a number that is too high would throw away what the other line brings in between, one that is a little too low would pass for a partial
    // repeat, and its last messages would be used under the numbers of others.
    //   ahead of exp_q   what comes next decides.  The numbers of a line go up, so a next packet at cand_q or less than 2^FAR_W behind it agrees: w_yes.  One in front
    //                    of it contradicts: w_no.  If only this packet's number is wrong the next one starts where this one should have ended, so in front of cand_q.
    //                    That takes a line that loses nothing right behind the wrong packet, or less than the number is wrong by
    //   the next one is  2^FAR_W or more behind cand_q: it may stand behind a long outage, or be wrong itself.  Two wrong numbers that go up look just the same, so nothing
    //                    is decided (w_keep): the packet waits, prev_q is the number behind it, and the next one is the packet in doubt now.  What proves that one
    //                    right proves both, since the numbers go up (w_all_yes).  If that one is wrong the packet that shows it is compared with prev_q by the same
    //                    rules.  Only the newest prev_q is kept: all packets that wait share one verdict.  A heartbeat that is said twice counts as proof here
    //   in front of those that wait  (front_q) either this packet's number is too low, or theirs are too high.  Nobody is thrown away yet: the newest packet waits with them, and this one is the packet
    //                    in doubt.  The next one starts exactly at its end: then it is right, and those that wait are wrong.  Or at prev_q or less than 2^FAR_W behind it: then they are right, and it is wrong.
    //                    Or neither: then it is wrong alone, and they go on waiting.  exp_q has not moved while packets wait, so a packet that starts there is no exception: it is in doubt as well
    //   messages in between  the line has brought n messages behind the packet in question, but under a number that is wrong.  Then a right number is at least n behind
    //                    that packet's end, and one that is less far behind contradicts it.  since_q counts them for prev_q, wild_n_q for cand_q (numbers of 2^63 and more)
    //   partly repeated  (low_cand_q) only a next packet exactly at cand_q agrees: if the number is too low the next one starts behind cand_q.  The same for a packet that starts
    //                    in front of the end of the one in doubt: it repeats a part of that one, or its number is too low
    // A number of 2^63 or more is never right.  Such a packet is not used and decides nothing, so no number behind its last message can start again at 0.
    // A repeat without anything new says nothing.  Undecided are at most the last packet that brought something and those that wait in front of it.
    logic        at_q, past_q, big_q, hasm_q, low_cand_q;            // the packet starts at cand_q; behind it; 2^FAR_W ahead or more.  cand_q has messages that are in doubt; they start in front of exp_q
    logic        doubt_q, wild_q;                                    // wild: 2^63 or more
    logic        near_q;                                             // the packet starts at cand_q or less than 2^FAR_W behind it
    logic [63:0] prev_q;                                             // number behind the last message of the newest packet that waits
    logic        prev_vld_q, pat_q, pnear_q, ppast_q;                // there is one; the packet starts at prev_q; there or less than 2^FAR_W behind it; behind it
    logic        front_q;                                            // the packet in doubt starts in front of prev_q: it is right, or those that wait are
    /* verilator lint_off UNUSEDSIGNAL */
    wire  [63:0] after_p = seq_q - prev_q;
    /* verilator lint_on UNUSEDSIGNAL */
    logic [FAR_W:0] since_q, wild_n_q;                               // messages behind prev_q and behind cand_q; stops at 2^FAR_W
    wire         c_in   = (after[63:FAR_W]   == '0) && ({1'b0, after[FAR_W-1:0]}   < wild_n_q);      // too near: there have been more messages than that in between
    wire         p_in   = (after_p[63:FAR_W] == '0) && ({1'b0, after_p[FAR_W-1:0]} < since_q);
    wire  [15:0] n_all  = far_q ? n_dup_q : n_msg_q;                 // messages of this packet, used or not
    wire         sure   = (ahead == '0 && !prev_vld_q) || (cand_vld_q && seq_q == cand_q && !c_in) || (prev_vld_q && seq_q == prev_q && !p_in);
    wire         agree  = cand_vld_q && past_q && !low_cand_q && !old_q;                 // the numbers go up
    wire         news   = (n_msg_q != 16'd0);
    function automatic logic [FAR_W:0] more(input logic [FAR_W:0] a, input logic [15:0] n);
        logic [FAR_W+16:0] s;
        s = (FAR_W+17)'(a) + (FAR_W+17)'(n);
        return (s[FAR_W+16:FAR_W] != '0) ? {1'b1, FAR_W'(0)} : s[FAR_W:0];
    endfunction
    assign m_doubt = doubt_q;
    assign w_vld   = (WITNESS != 0) && cand_vld_q && !hasm_q;
    assign w_num   = cand_q;

    always_ff @(posedge clk) begin
        ev_hb   <= 1'b0;
        ev_eos  <= 1'b0;
        ev_gap  <= 1'b0;
        ev_far  <= 1'b0;
        ev_msg  <= 16'd0;
        ev_dup  <= 16'd0;
        {w_yes, w_no, w_keep, w_all_yes, w_all_no, w_new, w_drop, w_say, w_rep} <= '0;
        sync2_q <= sync1_q;
        fin_q    <= flush_q;
        fin_ok_q <= ev_good;                         // intact, and with a header that is for us
        if (rst) begin
            exp_q <= 64'd1; cand_q <= 64'd0; cand_vld_q <= 1'b0; skip_q <= 17'd0;
            sync2_q <= 1'b0; old_q <= 1'b0; gap_q <= 1'b0; far_q <= 1'b0; conf_q <= 1'b0; many_q <= 1'b0; low_q <= 17'd0;
            fin_q <= 1'b0; fin_ok_q <= 1'b0; n_msg_q <= 16'd0; n_dup_q <= 16'd0;
            at_q <= 1'b0; past_q <= 1'b0; big_q <= 1'b0; wild_q <= 1'b0; hasm_q <= 1'b0; low_cand_q <= 1'b0; doubt_q <= 1'b0;
            near_q <= 1'b0; prev_q <= 64'd0; prev_vld_q <= 1'b0; pat_q <= 1'b0; pnear_q <= 1'b0; ppast_q <= 1'b0;
            since_q <= '0; wild_n_q <= '0; front_q <= 1'b0;
        end else begin
            if (sync1_q) begin                       // stage 1: compare
                old_q  <= ahead[64];
                gap_q  <= !ahead[64] && (ahead[63:0] != '0);
                far_q  <= far && !fits;
                conf_q <= far && fits;
                many_q <= (ahead[64:16] != '1);      // not one of the 65,536 numbers in front of exp_q: then no block of the packet is wanted
                low_q  <= ahead[16:0];
                if (WITNESS != 0) begin
                    doubt_q <= !sure;
                    far_q   <= !sure && (w_full || seq_q[63]);
                    if (!sure && (w_full || seq_q[63])) many_q <= 1'b1;
                    wild_q  <= seq_q[63];
                    at_q    <= cand_vld_q && (seq_q == cand_q) && !c_in;
                    past_q  <= (seq_q > cand_q) && !c_in;
                    near_q  <= fits;
                    pat_q   <= prev_vld_q && (seq_q == prev_q) && !p_in;
                    pnear_q <= prev_vld_q && (after_p[63:FAR_W] == '0) && !p_in;
                    ppast_q <= (seq_q > prev_q) && !p_in;
                    big_q   <= far;
                end
            end
            if (sync2_q)                             // stage 2: how many blocks of this frame are not wanted
                skip_q <= !skip_any ? 17'd0 : many_q ? 17'h1FFFF : -low_q;
            n_msg_q <= fin_q ? 16'd0 : n_msg_q + 16'(m_valid);
            n_dup_q <= fin_q ? 16'd0 : n_dup_q + 16'(d0_dup | d1_dup);
            if (fin_ok_q && WITNESS != 0) begin
                if ((!old_q && !gap_q && !prev_vld_q) || (at_q && (news || hasm_q)) || pat_q) begin     // the line goes on where it was, or where a packet in doubt said
                    exp_q      <= seq_e;
                    cand_vld_q <= 1'b0; hasm_q <= 1'b0; prev_vld_q <= 1'b0; front_q <= 1'b0;
                    w_yes      <= hasm_q && at_q;
                    w_no       <= hasm_q && !at_q;
                    w_all_yes  <= prev_vld_q && (!front_q || pat_q);
                    w_all_no   <= prev_vld_q && front_q && !pat_q;
                end else if (at_q) begin                                         // the same number again, and still no message
                    w_say <= 1'b1; w_rep <= 1'b1;
                    w_all_yes  <= prev_vld_q && !front_q;
                    w_all_no   <= prev_vld_q && front_q;
                    prev_vld_q <= 1'b0; front_q <= 1'b0;
                    if (prev_vld_q && !front_q) exp_q <= prev_q;
                end else if (wild_q) begin                                       // decides nothing, but its messages have been here
                    wild_n_q <= more(wild_n_q, n_all);
                    since_q  <= more(since_q, n_all);
                end else if (gap_q || news || (prev_vld_q && !old_q)) begin      // in doubt
                    if (agree && near_q) begin
                        w_yes      <= hasm_q;
                        w_all_yes  <= prev_vld_q;
                        prev_vld_q <= 1'b0;
                        if (hasm_q)          exp_q <= cand_q;
                        else if (prev_vld_q) exp_q <= prev_q;
                    end else if (agree) begin                                    // too far behind to prove anything
                        w_keep <= hasm_q;
                        if (hasm_q) begin
                            prev_q     <= cand_q;
                            prev_vld_q <= 1'b1;
                        end
                        since_q <= more(hasm_q ? wild_n_q : since_q, n_all);
                    end else if (prev_vld_q && !ppast_q && !front_q) begin       // in front of all that wait.  Its messages are not counted: it may be a copy, or late
                        w_keep  <= hasm_q;
                        front_q <= 1'b1;
                        if (hasm_q) begin
                            prev_q  <= cand_q;
                            since_q <= wild_n_q;
                        end
                    end else begin
                        w_no <= hasm_q;
                        if (front_q ? ppast_q : past_q) since_q <= more(since_q, n_all);      // not for a repeat: those messages have been counted
                        front_q <= front_q && !ppast_q && !pnear_q;
                        if (pnear_q) begin                                       // only the newest one was wrong
                            w_all_yes  <= 1'b1;
                            prev_vld_q <= 1'b0;
                            exp_q      <= prev_q;
                        end
                    end
                    cand_q     <= seq_e;
                    wild_n_q   <= '0;
                    cand_vld_q <= 1'b1; hasm_q <= news; low_cand_q <= old_q || (cand_vld_q && !past_q) || (prev_vld_q && !ppast_q);
                    w_new      <= news;
                    w_say      <= !news;
                end
                w_drop    <= far_q;
                ev_far    <= big_q && !at_q && !pnear_q;
                ev_gap    <= gap_q && !wild_q && !(cand_vld_q && !(front_q ? ppast_q : past_q));               // the packet in doubt has shown this hole already: count it once
                ev_hb     <= hb_q;
                ev_eos    <= eos_q;
                ev_msg    <= n_msg_q;
                ev_dup    <= far_q ? 16'd0 : n_dup_q;
            end else if (fin_ok_q) begin
                if (unused) cand_q <= seq_e;
                else        exp_q  <= seq_e;
                if (!old_q) cand_vld_q <= unused;
                ev_far    <= unused;
                ev_gap    <= gap_q && !unused;
                ev_hb     <= hb_q  && !unused;
                ev_eos    <= eos_q && !unused;
                ev_msg    <= n_msg_q;
                ev_dup    <= far_q ? 16'd0 : n_dup_q;
            end
        end
    end

    // Number of the next message to be presented.  The first one of a packet comes in the cycle behind stage 2 at the earliest: beat 7 + 3.
    logic [63:0] num_q;
    always_ff @(posedge clk) begin
        if (sync2_q)      num_q <= gap_q ? seq_q : exp_q;
        else if (m_valid) num_q <= num_q + 64'd1;
    end
    assign m_num = num_q;

    // ------------------------------------------------------------ frame / header / tracker state
    always_ff @(posedge clk) begin
        ev_good  <= 1'b0;
        ev_bad   <= 1'b0;
        ev_trunc <= 1'b0;
        m_commit <= 1'b0;
        m_abort  <= 1'b0;
        flush_q  <= 1'b0;
        sync1_q  <= 1'b0;
        if (rst) begin
            bidx <= 4'd0; prv <= 64'd0; ok_q <= 1'b1; seq_hi_q <= 32'd0; seq_q <= 64'd0;
            good_q <= 1'b0; hb_q <= 1'b0; eos_q <= 1'b0;
            nb_q <= 18'sd6; left_q <= 16'd0; kcnt_q <= 16'd0; pend_q <= 1'b0; infl_q <= 1'b0;
            nbc_q <= 4'd6; nb_z_q <= 1'b1; left_nz_q <= 1'b0;
            endu_q <= 1'b0; trunc_done_q <= 1'b0; hi_q <= 8'd0;
        end else if (s_tvalid) begin
            prv <= s_tdata;
            if (bidx != 4'd8) bidx <= bidx + 4'd1;
            case (bidx)
                4'd1: ok_q <= ok_q && (s_tdata[47:32] == 16'h0008) && (s_tdata[55:48] == 8'h45);
                4'd2: ok_q <= ok_q && (s_tdata[63:56] == 8'h11);
                4'd4: ok_q <= ok_q && ({s_tdata[39:32], s_tdata[47:40]} == cfg_dport);
                4'd5: ok_q <= ok_q && ({lane(s_tdata, 3'd2), lane(s_tdata, 3'd3), lane(s_tdata, 3'd4),
                                        lane(s_tdata, 3'd5), lane(s_tdata, 3'd6), lane(s_tdata, 3'd7)}
                                       == cfg_session[79:32]);
                4'd6: begin
                    ok_q     <= ok_q && ({lane(s_tdata, 3'd0), lane(s_tdata, 3'd1), lane(s_tdata, 3'd2),
                                          lane(s_tdata, 3'd3)} == cfg_session[31:0]);
                    seq_hi_q <= {lane(s_tdata, 3'd4), lane(s_tdata, 3'd5), lane(s_tdata, 3'd6),
                                 lane(s_tdata, 3'd7)};
                end
                4'd7: begin
                    seq_q   <= seq_n;
                    good_q  <= good7;
                    hb_q    <= (count_n == 16'd0);
                    eos_q   <= (count_n == 16'hFFFF);
                    sync1_q <= good7;
                end
                default: ;
            endcase
            if (in_blk) begin
                left_q  <= left_n;
                nb_q    <= nb_n;
                nbc_q   <= nb_n[3:0];
                nb_z_q  <= nb_z_n;
                left_nz_q <= left_nz_n;
                pend_q  <= pend_set;
                if (pend_set) hi_q <= lane(s_tdata, 3'd7);
                infl_q  <= infl_n;
                if (learn)    kcnt_q <= kcnt_q + 16'd1;             // after a dead block nothing reads it
                if (end_ev)   endu_q <= !endu_q;
                if (dead)     trunc_done_q <= 1'b1;
            end
            if (s_tlast) begin
                flush_q  <= 1'b1;
                m_commit <= !s_tuser;
                m_abort  <= s_tuser;
                ev_good  <= !s_tuser && (bidx >= 4'd7) && good_eff;
                ev_bad   <= !s_tuser && !((bidx >= 4'd7) && good_eff);
                ev_trunc <= !s_tuser && (trunc_done_q || dead || (in_blk && (left_nz_n || pend_set || infl_n)));
                bidx <= 4'd0; ok_q <= 1'b1; nb_q <= 18'sd6; left_q <= 16'd0; kcnt_q <= 16'd0;
                pend_q <= 1'b0; infl_q <= 1'b0; endu_q <= 1'b0; trunc_done_q <= 1'b0; good_q <= 1'b0;
                nbc_q <= 4'd6; nb_z_q <= 1'b1; left_nz_q <= 1'b0;
            end
        end
    end

`ifndef SYNTHESIS
    // the precomputed copies must always equal what they stand for
    always_ff @(posedge clk) begin
        if (!rst && !$isunknown(nb_q)) begin
            if (!trunc_done_q && (nbc_q != nb_q[3:0] || nb_z_q != (nb_q[17:4] == '0) || left_nz_q != (left_q != 16'd0)))
                $fatal(1, "mdp_itch_frame: precomputed tracker flags disagree with nb_q / left_q");
            if (trunc_done_q && (left_nz_q || infl_q || pend_q))
                $fatal(1, "mdp_itch_frame: the tracker is still active after a dead block");
        end
        if (!rst && m_valid && num_q != (gap_q ? seq_q : exp_q) + 64'(n_msg_q)) $fatal(1, "mdp_itch_frame: wrong message number");
        // whatever numbers the packets carry
        if (!rst && fin_ok_q && gap_q && !(seq_q > exp_q)) $fatal(1, "mdp_itch_frame: the expected number would go back");
        if (!rst && WITNESS != 0 && hasm_q && !cand_vld_q)  $fatal(1, "mdp_itch_frame: messages in doubt, but no number behind them");
        if (!rst && prev_vld_q && (!cand_vld_q || prev_q <= exp_q)) $fatal(1, "mdp_itch_frame: packets wait that nothing can decide");
        if (!rst && front_q && !(prev_vld_q && low_cand_q)) $fatal(1, "mdp_itch_frame: a packet stands in front of packets that do not wait, or a later one could confirm it");
        if (!rst && prev_vld_q && !front_q && cand_q < prev_q + 64'(since_q)) $fatal(1, "mdp_itch_frame: more messages behind a packet that waits than there are numbers");
        if (!rst && far_q && m_valid)                      $fatal(1, "mdp_itch_frame: a message of a packet that is too far ahead is handed over");
    end
`endif
endmodule

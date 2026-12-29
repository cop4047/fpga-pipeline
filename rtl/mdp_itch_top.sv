// mdp_itch_top -- ITCH 5.0 / MoldUDP64 market-data -> order pipeline, with a PTP-style
// hardware timestamp clock and an optional clock-domain crossing into the core.
//
//   s_axis -> mdp_itch_frame -> hold FIFO -> mdp_itch_book -> order FIFO -> mdp_ouch_tx -> TX FIFO -> m_axis
//   |_______ network clock `clk` _______|  |__ core clock __|  |____________ network clock `clk` ___________|
//
// AB = 1  two lines that carry the same packets, each on the clock of its own MAC, in front of the same book:
//
//   s_axis  (clk_a) -> mdp_rx_cdc -> mdp_itch_frame -> hold FIFO -\
//                                                                 mdp_ab_arb -> mdp_itch_book -> ...
//   sb_axis (clk_b) -> mdp_rx_cdc -> mdp_itch_frame -> hold FIFO -/
//
//   The first intact copy of every message is used, and what one line loses the other one brings.  A packet that does not continue its own line, because one is lost in
//   front of it or because its number is wrong, waits in the hold FIFO for a second witness: the next packet of the line, or the other line (mdp_ab_trust).  Everything behind mdp_rx_cdc runs on `clk`.
//   A message is stamped behind that crossing, so the latency the hardware reports leaves the crossing out.
//   All clocks have to run while `rst` is high, for at least three periods of the slowest one.
//
// The way back from the exchange, in both builds:
//
//   ox_axis (clk) -> mdp_ouch_rx -> mdp_order_track -> position and open shares per stock
//                                         \-> shares that were cancelled or refused: back to the risk gate of the book (through a FIFO if that has its own clock)
//
//   Without it (cfg_pos_en = 0) the exposure of the risk gate is the number of shares sent.  With it, it is position + open shares + orders that were decided and never left
//   (kill switch, full queue).  No path of the tick-to-trade is longer.
//
// ASYNC_CORE = 0  everything runs on `clk`; both FIFOs are synchronous and bypassed when
//                 empty, so an idle pipeline adds no queueing delay (the v3 behaviour;
//                 `clk_core` is ignored).  An idle transmitter starts the constant header in the cycle
//                 in which the book decides, one cycle before the order request is registered.
// ASYNC_CORE = 1  the book and trigger run on `clk_core`, unrelated to `clk`.  Two Gray-coded
//                 asynchronous FIFOs (mdp_async_fifo), one behind the hold FIFO and one in place of the
//                 order FIFO, are the only places data crosses clocks -- and each domain gets its own
//                 reset synchroniser.
//
// Damaged frames: the Ethernet checksum is the last thing in a frame, so the MAC's verdict (s_tuser) comes with the last beat.  Until
// then the messages wait in the hold FIFO.  After a good verdict they go to the book, after a bad one they are forgotten, so a
// damaged frame changes nothing but cnt_fcs: no book update, no order, no sequence number.  A message waits for the end of its packet and
// for the messages in front of it, and for nothing else: alone in its packet it goes to the book as fast as without the hold FIFO.
//
// The MAC may refuse a beat (m_tready).  The TX FIFO catches it, and is bypassed while the MAC keeps up, so it costs no cycle.  A frame starts only if
// it fits as a whole: a MAC that is not ready makes orders wait in the order FIFO, and what is lost there is counted.
//
// Timestamps: one free-running real-time clock (mdp_ptp_rtc) lives in the network domain.
// Each message is stamped when its last byte is presented on s_axis; the stamp rides with the
// message through the book into the order request and across both FIFOs as ordinary data,
// so no timestamp ever needs a clock crossing.  When the MAC takes the first beat of an order,
// the latency is (clock at the edge that launched it) - (stamp), both from the same clock, and is
// accumulated by mdp_lat_stats.  Latency therefore includes the CDC cost and the wait for the MAC, in real time.
//
// Static configuration (cfg_*) is quasi-static: written while the pipeline is idle and
// read in whichever domain uses it, without synchronisers (constrain as false paths).
// Statistics counters sit in the domain of the event they count and are meant to be read
// when traffic has stopped.
module mdp_itch_top #(
    parameter int SYM_W      = 3,        // 8 symbols
    parameter int LVL_W      = 6,
    parameter int ORD_AW     = 12,       // 4,096 sets ...
    parameter int WAY_W      = 2,        // ... of 4 orders each: 16,384 orders
    parameter int TICK       = 100,
    parameter int MSGQ_AW    = 7,        // 128 messages waiting for the verdict on their frame: see the hold FIFO below
    parameter int XMSG_AW    = 5,        // two clocks: 32 places in the message crossing
    parameter int ORDQ_AW    = 7,        // 128 waiting orders; what that is enough for: see the order FIFO below
    parameter int TXQ_AW     = 6,        // 64 beats of order frames that the MAC has not taken: five frames
    parameter int ASYNC_CORE = 0,
    parameter int AB         = 0,        // 1: two receive lines, see above
    parameter int FAR_W      = 7,        // a packet 2^FAR_W or more messages ahead is not used before the next one confirms it: see mdp_itch_frame
    parameter int TAG_W      = 3,        // AB = 1: 2^TAG_W - 1 packets in doubt can wait on one line, see mdp_ab_trust
    parameter int TS_W       = 40       // timestamp = rtc[63 -: TS_W]: 32 bits of ns + 8 fractional bits
) (
    input  logic        clk,            // network clock (156.25 MHz for 10G)
    input  logic        clk_core,       // core clock (used only when ASYNC_CORE = 1)
    input  logic        rst,            // active high; asynchronous when ASYNC_CORE = 1 or AB = 1
    // configuration (static while running)
    input  logic [15:0] cfg_md_dport,
    input  logic [79:0] cfg_session,
    input  logic [(1<<SYM_W)*64-1:0] cfg_watch,
    input  logic [(1<<SYM_W)*32-1:0] cfg_base_px,   // stock i at [32*i +: 32]: lowest price of its window of 2^LVL_W ticks
    input  logic [(1<<SYM_W)*32-1:0] cfg_buy_px,    // the same way: the trigger buys at this price or below
    input  logic [31:0] cfg_qty,
    input  logic        cfg_en,
    // Does stock i trade when the reset ends?  0: no order before a Trading Action message in the feed says so, which is right for a start before the
    // first message of the day.  1 only for a stock whose state the host knows from elsewhere, for instance from a snapshot.
    input  logic [(1<<SYM_W)-1:0] cfg_trading,
    input  logic        cfg_sig_en,     // microprice signal and risk limits: see mdp_itch_book
    input  logic [3:0]  cfg_sig_edge,
    input  logic        cfg_x_guard,    // 1: no order for a stock whose own book is locked or crossed
    input  logic [31:0] cfg_max_qty,
    input  logic [31:0] cfg_max_exp,
    input  logic [(1<<SYM_W)*32-1:0] cfg_col_lo,    // price collar per stock
    input  logic [(1<<SYM_W)*32-1:0] cfg_col_hi,
    // live risk controls (network domain, may change while running)
    input  logic        risk_kill,      // while high: no new order is decided, queued ones are discarded
    input  logic [(1<<SYM_W)-1:0] risk_exp_clr,   // rising edge: clear the open exposure of symbol i
    input  logic [47:0] cfg_dst_mac,
    input  logic [47:0] cfg_src_mac,
    input  logic [31:0] cfg_src_ip,
    input  logic [31:0] cfg_dst_ip,
    input  logic [15:0] cfg_sport,
    input  logic [15:0] cfg_odport,
    input  logic [15:0] cfg_ip_csum,    // IPv4 header checksum for total length 77
    // OUCH 4.2 Enter Order fields that are the same for every order (see mdp_ouch_tx)
    input  logic [47:0] cfg_tok_prefix,
    input  logic [31:0] cfg_tif,
    input  logic [31:0] cfg_firm,
    input  logic [7:0]  cfg_display,
    input  logic [7:0]  cfg_capacity,
    input  logic [7:0]  cfg_iso,
    input  logic [31:0] cfg_min_qty,
    input  logic [7:0]  cfg_cross,
    input  logic [7:0]  cfg_customer,
    // answers of the exchange to our orders (AXI-Stream on `clk`): OUCH 4.2 in UFO packets, see mdp_ouch_rx.  Not used: tie ox_tvalid to 0
    input  logic        cfg_pos_en,     // 1: shares that are cancelled or refused leave the exposure again
    input  logic [31:0] cfg_ox_first,   // number of the first message to use after a reset: 1 at the start of a session
    input  logic [63:0] ox_tdata,
    input  logic [7:0]  ox_tkeep,
    input  logic        ox_tvalid,
    input  logic        ox_tlast,
    input  logic        ox_tuser,
    output logic [31:0] ox_next,        // number of the next message: all in front of it are in pos_shares, pos_open and pos_err.  While ox_gap is 1 the host has to ask for a
                                        // retransmission from here on, and after a reset the first message to use is the one that this said last
    output logic        ox_gap,
    output logic [(1<<SYM_W)*32-1:0] pos_shares,    // stock i at [32*i +: 32]: shares bought since the reset ...
    output logic [(1<<SYM_W)*32-1:0] pos_open,      // ... and shares of orders on their way or at the exchange
    output logic [(1<<SYM_W)-1:0]    pos_err,       // the position of stock i is not to be trusted: see mdp_order_track
    // hardware clock control (network domain)
    input  logic [39:0] cfg_ptp_inc,    // ns per clock, 8.32 fixed point (156.25 MHz: 0x666666666)
    input  logic signed [31:0] cfg_ptp_trim,   // rate trim, 2^-32 ns per clock
    input  logic        ptp_set_en,     // step the clock to ptp_set_time at this edge
    input  logic [63:0] ptp_set_time,   // 32.32 ns
    input  logic        stat_clear,     // restart the latency statistics
    output logic [63:0] ptp_time,
    // market data in (AXI-Stream, no back-pressure)
    input  logic [63:0] s_tdata,
    input  logic [7:0]  s_tkeep,
    input  logic        s_tvalid,
    input  logic        s_tlast,
    input  logic        s_tuser,        // read with s_tlast: 1 = the MAC found the frame damaged (wrong checksum, line error)
    // AB = 1 only: s_* is line A and belongs to clk_a, sb_* is line B and belongs to clk_b.  With AB = 0 nothing looks at these inputs
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic        clk_a,
    input  logic        clk_b,
    input  logic [63:0] sb_tdata,
    input  logic [7:0]  sb_tkeep,
    input  logic        sb_tvalid,
    input  logic        sb_tlast,
    input  logic        sb_tuser,
    input  logic [15:0] cfg_ab_hold,    // so many cycles of `clk` a line that is ahead waits for the other one: more than one line can lag behind
    /* verilator lint_on UNUSEDSIGNAL */
    // orders out (AXI-Stream).  m_tready has to be connected: left open it is 0 after synthesis, and no order ever leaves
    output logic [63:0] m_tdata,
    output logic [7:0]  m_tkeep,
    output logic        m_tvalid,
    output logic        m_tlast,
    input  logic        m_tready,
    // observability taps (also what the testbench scoreboards against); core domain
    output logic        tap_tob_valid,
    output logic [15:0] tap_tob_sym,
    output logic        tap_tob_bid_vld,
    output logic [31:0] tap_tob_bid_px,
    output logic        tap_tob_ask_vld,
    output logic [31:0] tap_tob_ask_px,
    output logic        tap_drop_valid,
    output logic [3:0]  tap_drop_reason,
    output logic        tap_rej_valid,  // order refused by the risk gate
    output logic [15:0] tap_rej_sym,
    output logic [3:0]  tap_rej_reason, // bit 0 size, 1 collar, 2 exposure, 3 kill
    output logic [(1<<SYM_W)-1:0] tap_trading,    // stock i trades: no order leaves for the others (halted, paused, quotation only)
    // hardware latency measurement (network domain; units of 2^-(TS_W-32) ns)
    output logic        lat_valid,      // one pulse per order
    output logic [TS_W-1:0] lat_value,
    output logic [TS_W-1:0] lat_last,
    output logic [TS_W-1:0] lat_min,
    output logic [TS_W-1:0] lat_max,
    output logic [63:0] lat_sum,
    output logic [31:0] lat_cnt,
    // latency histogram readout (network domain): pulse hist_rd_en, take the count with hist_rd_valid; see mdp_lat_hist
    input  logic        hist_rd_en,
    input  logic [5:0]  hist_rd_bin,
    output logic        hist_rd_valid,
    output logic [31:0] hist_rd_cnt,
    // statistics counters
    output logic [31:0] cnt_frm_good,
    output logic [31:0] cnt_frm_bad,
    output logic [31:0] cnt_fcs,         // frames the MAC flagged as damaged; they are in no other counter
    output logic [31:0] cnt_hb,
    output logic [31:0] cnt_eos,
    output logic [31:0] cnt_gap,
    output logic [31:0] cnt_far,         // intact packets whose sequence number was too far ahead to be believed when they came.  AB = 0: they were not used
    output logic [31:0] cnt_dup,
    output logic [31:0] cnt_trunc,
    output logic [31:0] cnt_msg,
    output logic [31:0] cnt_ign,
    output logic [31:0] cnt_drop,
    output logic [31:0] cnt_ord,
    output logic [31:0] cnt_ovf,
    output logic [31:0] cnt_rej,         // orders refused by the risk gate in the book
    output logic [31:0] cnt_kill,        // orders already queued, here or as a frame in the TX FIFO, when the kill switch discarded them
    // AB = 1 only, else 0.  The counters above add up both lines, but cnt_msg counts messages used, cnt_dup every copy that was not, and cnt_gap
    // the gaps that neither line could fill
    output logic [31:0] cnt_ab_use_a,    // messages used from line A, because its copy was first
    output logic [31:0] cnt_ab_use_b,
    output logic [31:0] cnt_ab_miss_a,   // times line A was found to have lost something (the other one may have had it)
    output logic [31:0] cnt_ab_miss_b,
    output logic [63:0] cnt_ab_lost,     // messages that came on neither line, or too late
    output logic [31:0] cnt_ab_wrong_a,  // intact packets of line A that were not used, because the next one contradicted their number (or, rare, because too many were in doubt)
    output logic [31:0] cnt_ab_wrong_b,
    output logic [31:0] cnt_ab_cut_a,    // frames of line A that did not fit through its crossing (clk_a domain): clk_a is too fast
    output logic [31:0] cnt_ab_cut_b,    // (clk_b domain)
    output logic [31:0] cnt_ox_pkt,      // UFO packets used, heartbeats included
    output logic [31:0] cnt_ox_ahead,    // not used, because something in front of them is missing
    output logic [31:0] cnt_ox_bad,      // for us, but damaged or malformed
    output logic [31:0] cnt_ox_msg,      // messages used, those that say nothing about an order included
    output logic [31:0] cnt_ox_unk,      // about an order that this design has not sent, or too long ago
    output logic [31:0] cnt_ox_rej,      // orders refused by the exchange
    output logic [31:0] cnt_ox_brk,      // broken trades
    output logic        o_ready,         // RAM init sweep done; safe to send traffic
    output logic [MSGQ_AW:0] dbg_msgq_count,        // AB = 1: of the fuller line
    output logic [ORDQ_AW:0] dbg_ordq_count,
    output logic [TXQ_AW:0]  dbg_txq_count      // beats that wait for the MAC
);
    // ---- clocks and resets ------------------------------------------------------
    wire  clk_c = (ASYNC_CORE != 0) ? clk_core : clk;       // clock of the book / core domain
    logic rst_n, rst_c;                              // reset of the network / core domain
    if (ASYNC_CORE == 0 && AB != 0) begin : g_rst
        mdp_rst_sync u_rn (.clk(clk),      .arst(rst), .rst_o(rst_n));
        assign rst_c = rst_n;
    end else if (ASYNC_CORE != 0) begin : g_rst
        mdp_rst_sync u_rn (.clk(clk),      .arst(rst), .rst_o(rst_n));
        mdp_rst_sync u_rc (.clk(clk_core), .arst(rst), .rst_o(rst_c));
    end else begin : g_rst
        assign rst_n = rst;
        assign rst_c = rst;
    end

    // ---- live risk controls -----------------------------------------------------
    // Registered in the network domain, then through two flops into the core domain when that is a separate clock.
    // The bits are independent of each other, so they may arrive in different cycles.
    // The queue is discarded at one order per cycle.  A pulse on risk_kill shorter than that must not let the rest of a
    // burst out as stale orders, so the kill holds itself, in the book too, until the queue is empty.  (Two clocks: orders
    // still inside the crossing are not seen here, so risk_kill has to be held for about 20 network clocks.)  The same holds for whole frames
    // that wait for the MAC in the TX FIFO.
    localparam int N_SYM = 1 << SYM_W;
    logic             kill_n, kill_c, tx_req_valid;
    logic [N_SYM-1:0] clr_n, clr_c;
    always_ff @(posedge clk) begin
        kill_n <= risk_kill || (kill_n && (tx_req_valid || dbg_txq_count != '0));      // stays in force until no order is waiting
        clr_n  <= risk_exp_clr;
    end
    if (ASYNC_CORE != 0) begin : g_risk
        mdp_sync2 #(.W(1 + N_SYM)) u_risk (.clk(clk_core), .d({kill_n, clr_n}), .q({kill_c, clr_c}));
    end else begin : g_risk
        assign {kill_c, clr_c} = {kill_n, clr_n};
    end

    // ---- hardware clock ---------------------------------------------------------
    mdp_ptp_rtc u_rtc (
        .clk(clk), .rst(rst_n), .cfg_inc(cfg_ptp_inc), .cfg_trim(cfg_ptp_trim),
        .set_en(ptp_set_en), .set_time(ptp_set_time), .time_q(ptp_time)
    );
    wire [TS_W-1:0] ts_now = ptp_time[63 -: TS_W];

    // ---- receive side: line A as the framer sees it -------------------------------
    logic [63:0]  a_tdata;
    logic [7:0]   a_tkeep;
    logic         a_tvalid, a_tlast, a_tuser;

    // ---- framing (network domain) ---------------------------------------------------
    logic         f_valid, f_commit, f_abort, ev_good, ev_bad, ev_hb, ev_eos, ev_gap, ev_far, ev_trunc;
    logic [15:0]  f_len, ev_msg, ev_dup;
    logic [TS_W-1:0] f_ts;
    /* verilator lint_off UNUSEDSIGNAL */
    logic [319:0] f_data;          // only bytes 0..35 are used by the book
    logic [63:0]  f_num;           // AB = 1 only, up to here
    logic         f_doubt, fa_yes, fa_no, fa_keep, fa_all_yes, fa_all_no, fa_new, fa_drop, fa_say, fa_rep, fa_vld;
    logic [63:0]  fa_num;
    /* verilator lint_on UNUSEDSIGNAL */
    logic             fa_full;
    logic [TAG_W-1:0] fa_tag;

    mdp_itch_frame #(.TS_W(TS_W), .FAR_W(FAR_W), .WITNESS(AB)) u_frame (
        .clk(clk), .rst(rst_n), .cfg_dport(cfg_md_dport), .cfg_session(cfg_session),
        .s_tdata(a_tdata), .s_tkeep(a_tkeep), .s_tvalid(a_tvalid), .s_tlast(a_tlast), .s_tuser(a_tuser),
        .ts_now(ts_now),
        .m_valid(f_valid), .m_len(f_len), .m_ts(f_ts), .m_data(f_data), .m_num(f_num), .m_commit(f_commit), .m_abort(f_abort),
        .w_full(fa_full), .m_doubt(f_doubt), .w_yes(fa_yes), .w_no(fa_no), .w_keep(fa_keep), .w_all_yes(fa_all_yes), .w_all_no(fa_all_no), .w_new(fa_new), .w_drop(fa_drop),
        .w_say(fa_say), .w_rep(fa_rep), .w_vld(fa_vld), .w_num(fa_num),
        .ev_good(ev_good), .ev_bad(ev_bad), .ev_hb(ev_hb), .ev_eos(ev_eos),
        .ev_gap(ev_gap), .ev_far(ev_far), .ev_trunc(ev_trunc), .ev_msg(ev_msg), .ev_dup(ev_dup)
    );

    // ---- hold FIFO: {timestamp, length, first 36 bytes} ----------------------------
    // Holds the messages of a frame until the MAC has judged it; also the queue in front of a busy book.  It stays in the network domain in
    // both builds, so an undecided message never crosses a clock.
    // Depth: a frame of 1,514 bytes has room for 103 blocks of the shortest legal length (12 + 2 bytes).  While the next frame brings a
    // message at most every 1.75 cycles the book takes one per cycle, so on one clock 128 places are never exceeded.  A jumbo frame
    // with more than 128 messages loses the rest of them, counted in cnt_ovf.
    // AB = 1: twice as deep, because messages also wait here for the other line, and each one brings its number along, and whether that is in doubt.
    localparam int MW = TS_W + 304;
    localparam int HW = (AB != 0) ? MW + 64 + TAG_W + 1 : MW;
    localparam int HQ_AW = (AB != 0) ? MSGQ_AW + 1 : MSGQ_AW;
    logic              mq_ovf, hold_valid, hold_rd;
    logic [MSGQ_AW:0]  hold_count;
    logic              ha_valid, ha_rd;              // line A's hold FIFO; without a second line that is hold_*
    logic [HQ_AW:0]    ha_count;
    logic [HW-1:0]     ha_word;
    logic [MW-1:0]     hold_word, f_word, book_word;
    logic              book_in_valid, book_in_ready;
    assign f_word = {f_ts, f_len, f_data[319:32]};

    mdp_pkt_fifo #(.W(HW), .AW(HQ_AW)) u_hold (
        .clk(clk), .rst(rst_n),
        .wr_en(f_valid), .wr_data(HW'({f_doubt, fa_tag, f_num, f_word})), .wr_commit(f_commit), .wr_abort(f_abort),
        .rd_valid(ha_valid), .rd_data(ha_word), .rd_en(ha_rd),
        .count(ha_count), .ovf(mq_ovf)
    );

    // ---- second line and arbiter ----------------------------------------------------
    logic        bf_commit, bf_abort, bf_ovf, eb_good, eb_bad, eb_hb, eb_eos, eb_far, eb_trunc;      // events of line B's framer
    logic [15:0] eb_dup;
    logic        ab_use_a, ab_use_b, ab_jump;
    logic [1:0]  ab_old;
    if (AB != 0) begin : g_ab
        logic          rst_a, rst_b, cut_a, cut_b, b_tvalid, b_tlast, b_tuser, bf_valid, hb_valid, hb_rd, pa_q, pb_q, eb_gap;
        logic [63:0]   b_tdata, bf_num;
        logic [7:0]    b_tkeep;
        logic [15:0]   bf_len;
        logic [TS_W-1:0] bf_ts;
        logic [HQ_AW:0]  hb_count;
        logic [HW-1:0]   hb_word;
        logic            bf_doubt, fb_yes, fb_no, fb_keep, fb_all_yes, fb_all_no, fb_new, fb_drop, fb_say, fb_rep, fb_vld, fb_full, a_pend, a_dead, a_put, b_pend, b_dead, b_put, a_trust, b_trust;
        logic [TAG_W:0]  wrong_a, wrong_b;             // packets of each line that have just turned out to have a wrong number
        logic [TAG_W-1:0] fb_tag;
        logic [63:0]     fb_num;
        /* verilator lint_off UNUSEDSIGNAL */
        logic [319:0]  bf_data;                      // as f_data
        /* verilator lint_on UNUSEDSIGNAL */
        mdp_rst_sync u_ra (.clk(clk_a), .arst(rst), .rst_o(rst_a));
        mdp_rst_sync u_rb (.clk(clk_b), .arst(rst), .rst_o(rst_b));
        mdp_rx_cdc u_rx_a (
            .rclk(clk_a), .rrst(rst_a), .s_tdata(s_tdata), .s_tkeep(s_tkeep), .s_tvalid(s_tvalid), .s_tlast(s_tlast), .s_tuser(s_tuser), .ovf(cut_a),
            .clk(clk), .rst(rst_n), .m_tdata(a_tdata), .m_tkeep(a_tkeep), .m_tvalid(a_tvalid), .m_tlast(a_tlast), .m_tuser(a_tuser)
        );
        mdp_rx_cdc u_rx_b (
            .rclk(clk_b), .rrst(rst_b), .s_tdata(sb_tdata), .s_tkeep(sb_tkeep), .s_tvalid(sb_tvalid), .s_tlast(sb_tlast), .s_tuser(sb_tuser), .ovf(cut_b),
            .clk(clk), .rst(rst_n), .m_tdata(b_tdata), .m_tkeep(b_tkeep), .m_tvalid(b_tvalid), .m_tlast(b_tlast), .m_tuser(b_tuser)
        );
        /* verilator lint_off PINCONNECTEMPTY */
        mdp_itch_frame #(.TS_W(TS_W), .FAR_W(FAR_W), .WITNESS(1)) u_frame_b (
            .clk(clk), .rst(rst_n), .cfg_dport(cfg_md_dport), .cfg_session(cfg_session),
            .s_tdata(b_tdata), .s_tkeep(b_tkeep), .s_tvalid(b_tvalid), .s_tlast(b_tlast), .s_tuser(b_tuser),
            .ts_now(ts_now),
            .m_valid(bf_valid), .m_len(bf_len), .m_ts(bf_ts), .m_data(bf_data), .m_num(bf_num), .m_commit(bf_commit), .m_abort(bf_abort),
            .w_full(fb_full), .m_doubt(bf_doubt), .w_yes(fb_yes), .w_no(fb_no), .w_keep(fb_keep), .w_all_yes(fb_all_yes), .w_all_no(fb_all_no), .w_new(fb_new), .w_drop(fb_drop),
            .w_say(fb_say), .w_rep(fb_rep), .w_vld(fb_vld), .w_num(fb_num),
            .ev_good(eb_good), .ev_bad(eb_bad), .ev_hb(eb_hb), .ev_eos(eb_eos),
            .ev_gap(eb_gap), .ev_far(eb_far), .ev_trunc(eb_trunc), .ev_msg(), .ev_dup(eb_dup)
        );
        /* verilator lint_on PINCONNECTEMPTY */
        mdp_pkt_fifo #(.W(HW), .AW(HQ_AW)) u_hold_b (
            .clk(clk), .rst(rst_n),
            .wr_en(bf_valid), .wr_data({bf_doubt, fb_tag, bf_num, bf_ts, bf_len, bf_data[319:32]}), .wr_commit(bf_commit), .wr_abort(bf_abort),
            .rd_valid(hb_valid), .rd_data(hb_word), .rd_en(hb_rd),
            .count(hb_count), .ovf(bf_ovf)
        );
        // Room for the largest frame (103 messages) is kept free: from here on a line does not wait for the other one any longer.
        localparam int PRESS = (1 << HQ_AW) - 112;
        always_ff @(posedge clk) begin
            pa_q <= ha_count >= (HQ_AW+1)'(PRESS);
            pb_q <= hb_count >= (HQ_AW+1)'(PRESS);
        end
        // the head word on each line says whether it is in doubt, and by which tag
        mdp_ab_trust #(.TAG_W(TAG_W)) u_trust_a (
            .clk(clk), .rst(rst_n), .w_yes(fa_yes), .w_no(fa_no), .w_keep(fa_keep), .w_all_yes(fa_all_yes), .w_all_no(fa_all_no), .w_new(fa_new), .tag(fa_tag), .full(fa_full),
            .empty(ha_count == '0), .h_doubt(ha_valid && ha_word[HW-1]), .h_tag(ha_word[HW-2 -: TAG_W]), .h_rd(ha_rd), .trust(a_trust),
            .h_pend(a_pend), .h_dead(a_dead), .h_put(a_put), .ev_dead(wrong_a)
        );
        mdp_ab_trust #(.TAG_W(TAG_W)) u_trust_b (
            .clk(clk), .rst(rst_n), .w_yes(fb_yes), .w_no(fb_no), .w_keep(fb_keep), .w_all_yes(fb_all_yes), .w_all_no(fb_all_no), .w_new(fb_new), .tag(fb_tag), .full(fb_full),
            .empty(hb_count == '0), .h_doubt(hb_valid && hb_word[HW-1]), .h_tag(hb_word[HW-2 -: TAG_W]), .h_rd(hb_rd), .trust(b_trust),
            .h_pend(b_pend), .h_dead(b_dead), .h_put(b_put), .ev_dead(wrong_b)
        );
        mdp_ab_arb #(.W(MW), .CMP(MW - TS_W)) u_arb (          // the time stamp in front is that of this line
            .clk(clk), .rst(rst_n), .cfg_hold(cfg_ab_hold),
            .a_valid(ha_valid), .a_num(ha_word[MW +: 64]), .a_data(ha_word[MW-1:0]), .a_press(pa_q), .a_rd(ha_rd),
            .a_pend(a_pend), .a_dead(a_dead), .a_put(a_put), .a_live(ev_good), .a_say(fa_say), .a_say_rep(fa_rep), .a_say_vld(fa_vld), .a_say_num(fa_num),
            .b_valid(hb_valid), .b_num(hb_word[MW +: 64]), .b_data(hb_word[MW-1:0]), .b_press(pb_q), .b_rd(hb_rd),
            .b_pend(b_pend), .b_dead(b_dead), .b_put(b_put), .b_live(eb_good), .b_say(fb_say), .b_say_rep(fb_rep), .b_say_vld(fb_vld), .b_say_num(fb_num),
            .a_trust(a_trust), .b_trust(b_trust),
            .o_valid(hold_valid), .o_data(hold_word), .o_rd(hold_rd),
            .ev_a(ab_use_a), .ev_b(ab_use_b), .ev_old(ab_old), .ev_jump(ab_jump), .lost(cnt_ab_lost)
        );
        // For dbg_msgq_count: the fuller one of the two queues, one cycle late.  They can hold more than the port can say: it stops at the
        // largest value to which the words in the message crossing (two clocks) can still be added.
        localparam logic [HQ_AW:0] SHOW = (HQ_AW+1)'((2 << MSGQ_AW) - 1 - (1 << XMSG_AW));
        logic [HQ_AW:0]   hm;
        logic [MSGQ_AW:0] hm_q;
        assign hm = (ha_count > hb_count) ? ha_count : hb_count;
        always_ff @(posedge clk) hm_q <= rst_n ? '0 : (hm > SHOW) ? SHOW[MSGQ_AW:0] : hm[MSGQ_AW:0];
        assign hold_count = hm_q;
        always_ff @(posedge clk) begin
            if (rst_n) begin
                cnt_ab_use_a <= '0; cnt_ab_use_b <= '0; cnt_ab_miss_a <= '0; cnt_ab_miss_b <= '0; cnt_ab_wrong_a <= '0; cnt_ab_wrong_b <= '0;
            end else begin
                cnt_ab_wrong_a <= cnt_ab_wrong_a + 32'(wrong_a) + 32'(fa_drop);
                cnt_ab_wrong_b <= cnt_ab_wrong_b + 32'(wrong_b) + 32'(fb_drop);
                if (ab_use_a) cnt_ab_use_a  <= cnt_ab_use_a  + 32'd1;
                if (ab_use_b) cnt_ab_use_b  <= cnt_ab_use_b  + 32'd1;
                if (ev_gap)   cnt_ab_miss_a <= cnt_ab_miss_a + 32'd1;
                if (eb_gap)   cnt_ab_miss_b <= cnt_ab_miss_b + 32'd1;
            end
        end
        always_ff @(posedge clk_a)
            if (rst_a)      cnt_ab_cut_a <= '0;
            else if (cut_a) cnt_ab_cut_a <= cnt_ab_cut_a + 32'd1;
        always_ff @(posedge clk_b)
            if (rst_b)      cnt_ab_cut_b <= '0;
            else if (cut_b) cnt_ab_cut_b <= cnt_ab_cut_b + 32'd1;
    end else begin : g_ab
        assign {a_tdata, a_tkeep, a_tvalid, a_tlast, a_tuser} = {s_tdata, s_tkeep, s_tvalid, s_tlast, s_tuser};
        assign hold_valid = ha_valid;
        assign hold_word  = ha_word[MW-1:0];
        assign ha_rd      = hold_rd;
        assign hold_count = (MSGQ_AW+1)'(ha_count);
        assign {bf_commit, bf_abort, bf_ovf, eb_good, eb_bad, eb_hb, eb_eos, eb_far, eb_trunc} = '0;
        assign eb_dup = '0;
        assign {ab_use_a, ab_use_b, ab_jump, ab_old} = '0;
        assign {fa_full, fa_tag} = '0;
        assign {cnt_ab_wrong_a, cnt_ab_wrong_b} = '0;
        assign {cnt_ab_use_a, cnt_ab_use_b, cnt_ab_miss_a, cnt_ab_miss_b, cnt_ab_lost, cnt_ab_cut_a, cnt_ab_cut_b} = '0;
    end

    /* verilator lint_off PINCONNECTEMPTY */
    if (ASYNC_CORE != 0) begin : g_mq
        // network -> core crossing.  It only has to cover its own round trip: when it is full, messages wait in the hold FIFO.
        logic              mq_empty, mq_rd, x_full;
        logic [XMSG_AW:0]  x_count;
        mdp_async_fifo #(.W(MW), .AW(XMSG_AW)) u_msg_fifo (
            .wclk(clk), .wrst(rst_n), .wr_en(hold_valid && !x_full), .wr_data(hold_word),
            .wfull(x_full), .wovf(), .wcount(x_count),
            .rclk(clk_core), .rrst(rst_c), .rd_en(mq_rd), .rd_data(book_word),
            .rempty(mq_empty), .rcount()
        );
        assign hold_rd        = !x_full;
        assign book_in_valid  = !mq_empty;
        assign mq_rd          = !mq_empty && book_in_ready;
        assign dbg_msgq_count = hold_count + (MSGQ_AW+1)'(x_count);
    end else begin : g_mq
        assign hold_rd        = book_in_ready;
        assign book_in_valid  = hold_valid;
        assign book_word      = hold_word;
        assign dbg_msgq_count = hold_count;
    end
    /* verilator lint_on PINCONNECTEMPTY */

    // ---- book + trigger (core domain) -----------------------------------------------
    // Limits of the OUCH 4.2 message, enforced whatever the host configures: shares must be below 1,000,000, and a
    // price of $200,000 or more would be executed as a MARKET order.  They tighten the risk gate's own limits.
    localparam logic [31:0] OUCH_MAX_QTY = 32'd999_999, OUCH_MAX_PX = 32'd1_999_999_900;
    logic [31:0] max_qty_q;
    logic [N_SYM-1:0][31:0] col_hi_q;
    always_ff @(posedge clk_c) begin
        max_qty_q <= (cfg_max_qty > OUCH_MAX_QTY) ? OUCH_MAX_QTY : cfg_max_qty;
        for (int i = 0; i < N_SYM; i++)
            col_hi_q[i] <= (cfg_col_hi[32*i +: 32] > OUCH_MAX_PX) ? OUCH_MAX_PX : cfg_col_hi[32*i +: 32];
    end

    logic        fire_px, fire_sig, fire_neg, ord_valid, ign_valid;
    /* verilator lint_off UNUSEDSIGNAL */
    logic        book_busy;        // for the testbench: a message is in the book's pipeline
    /* verilator lint_on UNUSEDSIGNAL */
    /* verilator lint_off UNUSEDSIGNAL */
    logic [15:0] ord_sym;          // only SYM_W bits can be set
    /* verilator lint_on UNUSEDSIGNAL */
    logic [LVL_W-1:0] ord_lvl;
    logic [31:0] ord_qty, ord_base;
    logic [TS_W-1:0] ord_ts;
    localparam int EP_W = 13;                                // number of a stock's clears that an order takes along: see mdp_itch_book
    logic [EP_W-1:0] ord_ep;
    logic             rel_v;                                 // shares that come back, in the clock domain of the book
    logic [SYM_W-1:0] rel_sym;
    logic [EP_W-1:0]  rel_ep;
    logic [19:0]      rel_sh;

    mdp_itch_book #(.SYM_W(SYM_W), .LVL_W(LVL_W), .ORD_AW(ORD_AW), .WAY_W(WAY_W), .TICK(TICK), .TS_W(TS_W), .EP_W(EP_W)) u_book (
        .clk(clk_c), .rst(rst_c),
        .in_valid(book_in_valid), .in_len(book_word[303:288]), .in_data(book_word[287:0]),
        .in_ts(book_word[MW-1:304]),
        .in_ready(book_in_ready), .ready(o_ready), .busy(book_busy),
        .cfg_base_px(cfg_base_px), .cfg_buy_px(cfg_buy_px),
        .cfg_qty(cfg_qty), .cfg_en(cfg_en), .cfg_trading(cfg_trading), .cfg_watch(cfg_watch),
        .cfg_sig_en(cfg_sig_en), .cfg_sig_edge(cfg_sig_edge), .cfg_x_guard(cfg_x_guard),
        .cfg_max_qty(max_qty_q), .cfg_max_exp(cfg_max_exp), .cfg_col_lo(cfg_col_lo), .cfg_col_hi(col_hi_q),
        .kill(kill_c), .exp_clr(clr_c), .rel_valid(rel_v), .rel_sym(rel_sym), .rel_ep(rel_ep), .rel_sh(rel_sh),
        .rej_valid(tap_rej_valid), .rej_sym(tap_rej_sym), .rej_reason(tap_rej_reason), .trading(tap_trading),
        .fire_px(fire_px), .fire_sig(fire_sig), .fire_neg(fire_neg),
        .ord_valid(ord_valid), .ord_sym(ord_sym), .ord_lvl(ord_lvl), .ord_base(ord_base), .ord_qty(ord_qty), .ord_ts(ord_ts), .ord_ep(ord_ep),
        .drop_valid(tap_drop_valid), .drop_reason(tap_drop_reason), .ign_valid(ign_valid),
        .tob_valid(tap_tob_valid), .tob_sym(tap_tob_sym),
        .tob_bid_vld(tap_tob_bid_vld), .tob_bid_px(tap_tob_bid_px),
        .tob_ask_vld(tap_tob_ask_vld), .tob_ask_px(tap_tob_ask_px)
    );

    // ---- order FIFO: {timestamp, epoch, sym, price, qty} ------------------------------------
    // A frame takes 12 cycles, and queued frames follow each other without an idle beat.  An order needs a false -> true
    // change of its trigger, so in the long run two messages.  The shortest two are Deletes, 21 bytes each with their length
    // prefix: at most one order per 42 bytes = 5.25 cycles of line rate.  The queue then grows by 1 - 5.25/12 = 0.5625 per
    // order, and by about 10 more behind the last frame, whose messages reach the book one per cycle once the frame is known to be good.
    // 128 places hold any burst of up to 213 orders (frames of up to 1,514 bytes; 212 with two clocks, where a freed place is seen later).
    // No depth holds an endless one: cnt_ovf counts what is lost.
    // The word holds price and size as the risk gate approved them, not an index that would be looked up again later.
    localparam int OWD = 72 + EP_W + TS_W;
    wire [31:0]     ord_px   = ord_base + 32'(ord_lvl) * 32'(TICK);
    wire [OWD-1:0]  ord_word = {ord_ts, ord_ep, ord_sym[7:0], ord_px, ord_qty};
    if (SYM_W > 8) begin : g_chk_sym
        $error("mdp_itch_top: the order word has 8 bits for the stock");
    end

    logic           oq_empty, oq_rd, oq_ovf;
    logic [OWD-1:0] oq_data;
    // The transmitter takes an order one cycle after it started the frame (tx_take).  The kill switch also acts here, at
    // the last point before the wire: no waiting order starts a frame, and each one is taken and discarded.  A frame
    // that has already started is finished, never cut, so tx_take goes first.  (If it waits in the TX FIFO, that one takes it out.)
    logic           tx_take;
    wire            tx_drop = kill_n && !tx_take;
    wire            oq_take = tx_take || tx_drop;
    // One clock only: start on the decision itself.  No kill_n here: the book sees the same bit and does not fire.
    // tx_room: the TX FIFO has places for a whole frame.  Without them the order is written to the order FIFO like any other.
    logic           tx_room;
    wire            tx_fire_px  = (ASYNC_CORE == 0) && tx_room && fire_px;
    wire            tx_fire_sig = (ASYNC_CORE == 0) && tx_room && fire_sig;
    logic [OWD-1:0] tx_req_word;

    /* verilator lint_off PINCONNECTEMPTY */
    if (ASYNC_CORE != 0) begin : g_oq
        // core -> network crossing.  The word comes from a register (no cycle later): the order tracker and the stamps in the TX FIFO have no enable that would keep
        // a word away from them that still moves with the other clock
        mdp_async_fifo #(.W(OWD), .AW(ORDQ_AW), .REG_OUT(1)) u_ord_fifo (
            .wclk(clk_core), .wrst(rst_c), .wr_en(ord_valid), .wr_data(ord_word),
            .wfull(), .wovf(oq_ovf), .wcount(),
            .rclk(clk), .rrst(rst_n), .rd_en(oq_rd), .rd_data(oq_data),
            .rempty(oq_empty), .rcount(dbg_ordq_count)
        );
        assign tx_req_valid = !oq_empty;
        assign tx_req_word  = oq_data;
        assign oq_rd        = !oq_empty && oq_take;
    end else begin : g_oq
        logic oq_wr;
        assign tx_req_valid = !oq_empty || ord_valid;
        assign tx_req_word  = oq_empty ? ord_word : oq_data;
        assign oq_rd        = !oq_empty && oq_take;
        assign oq_wr        = ord_valid && !(oq_empty && oq_take);
        mdp_fifo #(.W(OWD), .AW(ORDQ_AW)) u_ord_fifo (
            .clk(clk), .rst(rst_n),
            .wr_en(oq_wr), .wr_data(ord_word),
            .rd_en(oq_rd), .rd_data(oq_data),
            .empty(oq_empty), .count(dbg_ordq_count), .ovf(oq_ovf)
        );
    end

    /* verilator lint_on PINCONNECTEMPTY */

    // ---- order transmitter (network domain) -----------------------------------------
    logic [63:0]     tx_tdata;
    logic [7:0]      tx_tkeep;
    logic            tx_tvalid, tx_tlast, tx_first, tx_dropped;
    logic [TS_W-1:0] tx_stamp;
    logic [31:0]     tx_id;
    mdp_ouch_tx #(.SYM_W(SYM_W)) u_tx (
        .clk(clk), .rst(rst_n),
        .fire_px(tx_fire_px), .fire_sig(tx_fire_sig), .fire_neg(fire_neg), .start(tx_req_valid && !kill_n && tx_room), .take(tx_take), .take_id(tx_id), .req_data({8'd0, tx_req_word[71:0]}),
        .cfg_dst_mac(cfg_dst_mac), .cfg_src_mac(cfg_src_mac),
        .cfg_src_ip(cfg_src_ip), .cfg_dst_ip(cfg_dst_ip),
        .cfg_sport(cfg_sport), .cfg_odport(cfg_odport), .cfg_ip_csum(cfg_ip_csum), .cfg_watch(cfg_watch),
        .cfg_tok_prefix(cfg_tok_prefix), .cfg_tif(cfg_tif), .cfg_firm(cfg_firm), .cfg_display(cfg_display),
        .cfg_capacity(cfg_capacity), .cfg_iso(cfg_iso), .cfg_min_qty(cfg_min_qty), .cfg_cross(cfg_cross),
        .cfg_customer(cfg_customer),
        .m_tdata(tx_tdata), .m_tkeep(tx_tkeep), .m_tvalid(tx_tvalid), .m_tlast(tx_tlast)
    );

    // ---- TX FIFO: beats that the MAC has not taken ------------------------------------
    // On a 10 Gb/s wire a 91-byte frame takes 14.4 cycles with preamble, checksum and gap, and only 12 here.  So behind a MAC that keeps to the wire
    // every queued frame leaves 2.4 beats more in this FIFO, until orders wait in the order FIFO instead.
    mdp_tx_fifo #(.AW(TXQ_AW), .SW(TS_W)) u_txq (
        .clk(clk), .rst(rst_n), .kill(kill_n),
        .s_tdata(tx_tdata), .s_tkeep(tx_tkeep), .s_tvalid(tx_tvalid), .s_tlast(tx_tlast), .s_first(tx_take), .s_stamp(tx_req_word[OWD-1 -: TS_W]),
        .room(tx_room),
        .m_tdata(m_tdata), .m_tkeep(m_tkeep), .m_tvalid(m_tvalid), .m_tlast(m_tlast), .m_tready(m_tready),
        .m_first(tx_first), .m_stamp(tx_stamp), .dropped(tx_dropped), .count(dbg_txq_count)
    );

    // ---- answers of the exchange: position, open shares, shares that come back (network domain) --------------------
    // An order is entered when its frame starts, so before any answer to it can come.  Orders that the kill switch or a full queue takes out are never answered:
    // they stay in the exposure until the host clears it (or a reset).  In pos_open are only those whose frame had been started, and they leave it again: frames leave the TX FIFO in
    // the order of their numbers, to the MAC or to nowhere, so counting them tells which order it was.
    logic [31:0]      out_id;                                  // number of the order that leaves the TX FIFO next
    always_ff @(posedge clk)
        if (rst_n)                       out_id <= 32'd1;
        else if (tx_first || tx_dropped) out_id <= out_id + 32'd1;
    logic             ox_v, ox_ours, ox_old, ox_rd, nrel_v, ox_ev_pkt, ox_ev_ahead, ox_ev_bad, ox_ev_unk, ox_ev_rej, ox_ev_brk;
    logic [2:0]       ox_kind;
    logic [31:0]      ox_id, ox_shares;
    logic [15:0]      ox_ev_msg;
    logic [SYM_W-1:0] nrel_sym;
    logic [EP_W-1:0]  nrel_ep;
    logic [19:0]      nrel_sh;
    logic [31:0]      ox_nxt;                                  // number of the next message that the receiver uses
    mdp_ouch_rx u_ox (
        .clk(clk), .rst(rst_n), .cfg_my_ip(cfg_src_ip), .cfg_ex_ip(cfg_dst_ip), .cfg_my_port(cfg_sport), .cfg_ex_port(cfg_odport),
        .cfg_tok_prefix(cfg_tok_prefix), .cfg_first(cfg_ox_first),
        .s_tdata(ox_tdata), .s_tkeep(ox_tkeep), .s_tvalid(ox_tvalid), .s_tlast(ox_tlast), .s_tuser(ox_tuser),
        .o_valid(ox_v), .o_kind(ox_kind), .o_ours(ox_ours), .o_old(ox_old), .o_id(ox_id), .o_shares(ox_shares), .o_rd(ox_rd),
        .nxt(ox_nxt), .gap(ox_gap), .ev_pkt(ox_ev_pkt), .ev_ahead(ox_ev_ahead), .ev_bad(ox_ev_bad), .ev_msg(ox_ev_msg)
    );
    mdp_order_track #(.SYM_W(SYM_W), .EP_W(EP_W)) u_track (
        .clk(clk), .rst(rst_n),
        .tx_v(tx_take), .tx_id(tx_id), .tx_sym(tx_req_word[64 +: SYM_W]), .tx_ep(tx_req_word[72 +: EP_W]), .tx_qty(tx_req_word[19:0]),
        .cut_v(tx_dropped), .cut_id(out_id),
        .i_valid(ox_v), .i_kind(ox_kind), .i_ours(ox_ours), .i_old(ox_old), .i_id(ox_id), .i_shares(ox_shares), .i_rd(ox_rd),
        .rel_v(nrel_v), .rel_sym(nrel_sym), .rel_ep(nrel_ep), .rel_sh(nrel_sh),
        .pos(pos_shares), .open(pos_open), .pos_err(pos_err), .ev_unk(ox_ev_unk), .ev_rej(ox_ev_rej), .ev_brk(ox_ev_brk)
    );
    // The receiver counts a packet's messages at once, the tracker books their records one every three cycles.  A reset in between throws the rest away, so the host must not be told
    // yet that they are done: ox_next follows when no record waits and the tracker can take one.  What it has in work then is written with the same edge.
    always_ff @(posedge clk)
        if (rst_n)                ox_next <= cfg_ox_first;
        else if (ox_rd && !ox_v)  ox_next <= ox_nxt;
    localparam int RELW = SYM_W + EP_W + 20;
    if (ASYNC_CORE != 0) begin : g_rel
        // network -> core crossing.  A release comes every third cycle at most and one is taken in every cycle of the core, so 16 places are never full.
        logic rf_empty, rf_ovf;
        /* verilator lint_off PINCONNECTEMPTY */
        mdp_async_fifo #(.W(RELW), .AW(4)) u_rel_fifo (
            .wclk(clk), .wrst(rst_n), .wr_en(nrel_v && cfg_pos_en), .wr_data({nrel_sym, nrel_ep, nrel_sh}),
            .wfull(), .wovf(rf_ovf), .wcount(),
            .rclk(clk_core), .rrst(rst_c), .rd_en(rel_v), .rd_data({rel_sym, rel_ep, rel_sh}),
            .rempty(rf_empty), .rcount()
        );
        /* verilator lint_on PINCONNECTEMPTY */
        assign rel_v = !rf_empty;
`ifndef SYNTHESIS
        always_ff @(posedge clk) if (!rst_n && rf_ovf) $fatal(1, "mdp_itch_top: a release is lost in the crossing");
`else
        wire unused_ovf = rf_ovf;
`endif
    end else begin : g_rel
        assign rel_v = nrel_v && cfg_pos_en;
        assign {rel_sym, rel_ep, rel_sh} = {nrel_sym, nrel_ep, nrel_sh};
    end
    always_ff @(posedge clk) begin
        if (rst_n) begin
            cnt_ox_pkt <= '0; cnt_ox_ahead <= '0; cnt_ox_bad <= '0; cnt_ox_msg <= '0; cnt_ox_unk <= '0; cnt_ox_rej <= '0; cnt_ox_brk <= '0;
        end else begin
            cnt_ox_pkt   <= cnt_ox_pkt   + 32'(ox_ev_pkt);
            cnt_ox_ahead <= cnt_ox_ahead + 32'(ox_ev_ahead);
            cnt_ox_bad   <= cnt_ox_bad   + 32'(ox_ev_bad);
            cnt_ox_msg   <= cnt_ox_msg   + 32'(ox_ev_msg);
            cnt_ox_unk   <= cnt_ox_unk   + 32'(ox_ev_unk);
            cnt_ox_rej   <= cnt_ox_rej   + 32'(ox_ev_rej);
            cnt_ox_brk   <= cnt_ox_brk   + 32'(ox_ev_brk);
        end
    end

    // ---- hardware latency: egress time - ingress stamp, same clock ---------------------
    // Egress is the clock value in the cycle whose closing edge launches beat 0.  The order and its stamp are only at
    // hand one cycle later (tx_take), so the clock value is kept for one cycle; `fire` never reaches this logic.
    // If the MAC does not take beat 0 at once, the cycles until it does count as well: egress is one cycle before that one.  An order that the kill
    // switch takes out of the TX FIFO has no latency.
    // Ingress is stamped in the cycle the message's last byte is presented (the edge that follows captures it), so
    // the difference is exactly "capture edge of the last input byte -> launch edge of the first output beat".
    logic [TS_W-1:0] ts_prev;
    always_ff @(posedge clk) ts_prev <= ts_now;
    mdp_lat_stats #(.W(TS_W)) u_lat (
        .clk(clk), .rst(rst_n), .clear(stat_clear),
        .valid(tx_first), .lat(ts_prev - tx_stamp),
        .o_valid(lat_valid), .o_lat(lat_value),
        .s_last(lat_last), .s_min(lat_min), .s_max(lat_max), .s_sum(lat_sum), .s_cnt(lat_cnt)
    );

    // Histogram of the same latencies: fed by the registered copy, so it adds nothing to the subtract or the order path.
    mdp_lat_hist #(.W(TS_W), .UNIT_SH(TS_W - 30)) u_hist (       // unit 4 ns = 2^(TS_W-32+2) timestamp units
        .clk(clk), .rst(rst_n), .clear(stat_clear),
        .valid(lat_valid), .lat(lat_value),
        .rd_en(hist_rd_en), .rd_bin(hist_rd_bin), .rd_valid(hist_rd_valid), .rd_cnt(hist_rd_cnt)
    );

    // ---- statistics ----------------------------------------------------------------
    // Messages that found no place in the hold FIFO (mq_ovf comes one cycle after such a message) count only once their frame is known to be
    // good: a damaged frame has nothing to lose.
    // With two lines the other one may still have the message; cnt_ab_lost counts those that were lost in the end.
    logic        good_q, over_q, goodb_q, overb_q;
    logic [15:0] lost_q, lostb_q;
    always_ff @(posedge clk) begin
        good_q <= f_commit;
        over_q <= f_commit || f_abort;
        lost_q <= (rst_n || over_q) ? 16'd0 : lost_q + 16'(mq_ovf);
        goodb_q <= bf_commit;
        overb_q <= bf_commit || bf_abort;
        lostb_q <= (rst_n || overb_q) ? 16'd0 : lostb_q + 16'(bf_ovf);
    end

    logic [31:0] cnt_ovf_n, cnt_ovf_c;
    always_ff @(posedge clk) begin
        if (rst_n) begin
            cnt_frm_good <= '0; cnt_frm_bad <= '0; cnt_hb   <= '0; cnt_eos  <= '0;
            cnt_gap      <= '0; cnt_far     <= '0; cnt_dup   <= '0; cnt_trunc <= '0; cnt_msg <= '0;
            cnt_ovf_n    <= '0; cnt_kill    <= '0; cnt_fcs   <= '0;
        end else begin
            if (ev_good)        cnt_frm_good <= cnt_frm_good + 32'd1;
            if (ev_bad)         cnt_frm_bad  <= cnt_frm_bad  + 32'd1;
            if (ev_hb)          cnt_hb       <= cnt_hb       + 32'd1;
            if (ev_eos)         cnt_eos      <= cnt_eos      + 32'd1;
            if (ev_gap)         cnt_gap      <= cnt_gap      + 32'd1;
            if (ev_far)         cnt_far      <= cnt_far      + 32'd1;
            cnt_dup <= cnt_dup + 32'(ev_dup);
            cnt_msg <= cnt_msg + 32'(ev_msg);
            if (ev_trunc)       cnt_trunc    <= cnt_trunc    + 32'd1;
            if (f_abort)        cnt_fcs      <= cnt_fcs      + 32'd1;
            cnt_kill <= cnt_kill + 32'(tx_req_valid && tx_drop) + 32'(tx_dropped);
            if (good_q)         cnt_ovf_n    <= cnt_ovf_n    + 32'(lost_q) + 32'(mq_ovf);
            if (AB != 0) begin                       // both lines; these assignments replace the ones above
                cnt_frm_good <= cnt_frm_good + 32'(ev_good)  + 32'(eb_good);
                cnt_frm_bad  <= cnt_frm_bad  + 32'(ev_bad)   + 32'(eb_bad);
                cnt_hb       <= cnt_hb       + 32'(ev_hb)    + 32'(eb_hb);
                cnt_eos      <= cnt_eos      + 32'(ev_eos)   + 32'(eb_eos);
                cnt_far      <= cnt_far      + 32'(ev_far)   + 32'(eb_far);
                cnt_trunc    <= cnt_trunc    + 32'(ev_trunc) + 32'(eb_trunc);
                cnt_fcs      <= cnt_fcs      + 32'(f_abort)  + 32'(bf_abort);
                cnt_gap      <= cnt_gap      + 32'(ab_jump);
                cnt_dup      <= cnt_dup      + 32'(ev_dup)   + 32'(eb_dup) + 32'(ab_old);
                cnt_msg      <= cnt_msg      + 32'(ab_use_a) + 32'(ab_use_b);
                cnt_ovf_n    <= cnt_ovf_n    + (good_q ? 32'(lost_q) + 32'(mq_ovf) : 32'd0) + (goodb_q ? 32'(lostb_q) + 32'(bf_ovf) : 32'd0);
            end
        end
    end
    // order-FIFO overflow is counted where the write happens: the core domain (network when synchronous)
    wire clk_oq = (ASYNC_CORE != 0) ? clk_core : clk;
    always_ff @(posedge clk_oq) begin
        if (rst_c) begin
            cnt_ign <= '0; cnt_drop <= '0; cnt_ord <= '0; cnt_ovf_c <= '0; cnt_rej <= '0;
        end else begin
            if (ign_valid)      cnt_ign      <= cnt_ign      + 32'd1;
            if (tap_drop_valid) cnt_drop     <= cnt_drop     + 32'd1;
            if (ord_valid)      cnt_ord      <= cnt_ord      + 32'd1;
            if (tap_rej_valid)  cnt_rej      <= cnt_rej      + 32'd1;
            if (oq_ovf)         cnt_ovf_c    <= cnt_ovf_c    + 32'd1;
        end
    end
    assign cnt_ovf = cnt_ovf_n + cnt_ovf_c;       // read when quiescent

`ifndef SYNTHESIS
    // A frame that was started on the bare decision must find its order one cycle later.
    always_ff @(posedge clk)
        if (!rst_n && tx_take && !tx_req_valid) $fatal(1, "mdp_itch_top: frame started without an order");
    // On one clock the book takes messages faster than the wire can deliver them, and the messages of a 1,514-byte frame (190 beats) fit into
    // the hold FIFO.  So once the RAMs are cleared no message is lost, unless a longer frame came.  With a separate core clock that depends
    // on the clock ratio, and the ORDER FIFO can overflow in either build (a frame takes 12 cycles): both are counted in cnt_ovf, not asserted.
    logic ck_rdy, ck_long;
    int   ck_beats;                                  // of the open frame
    always_ff @(posedge clk) begin
        ck_rdy   <= !rst_n && o_ready;
        ck_beats <= (rst_n || (a_tvalid && a_tlast)) ? 0 : ck_beats + 32'(a_tvalid);
        ck_long  <= !rst_n && (ck_long || ck_beats >= 190);
        if (ASYNC_CORE == 0 && ck_rdy && !rst_n && mq_ovf && !ck_long) $fatal(1, "mdp_itch_top: message FIFO overflow on one clock");
    end
`endif
endmodule

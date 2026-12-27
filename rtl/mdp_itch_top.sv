// mdp_itch_top -- ITCH 5.0 / MoldUDP64 market-data -> order pipeline, with a PTP-style
// hardware timestamp clock and an optional clock-domain crossing into the core.
//
//   s_axis -> mdp_itch_frame -> hold FIFO -> mdp_itch_book -> order FIFO -> mdp_ouch_tx -> TX FIFO -> m_axis
//   |_______ network clock `clk` _______|  |__ core clock __|  |____________ network clock `clk` ___________|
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
    parameter int FAR_W      = 7,        // a packet 2^FAR_W or more messages ahead is not used before the next one confirms it: see mdp_itch_frame
    parameter int TS_W       = 40       // timestamp = rtc[63 -: TS_W]: 32 bits of ns + 8 fractional bits
) (
    input  logic        clk,            // network clock (156.25 MHz for 10G)
    input  logic        clk_core,       // core clock (used only when ASYNC_CORE = 1)
    input  logic        rst,            // active high; asynchronous when ASYNC_CORE = 1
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
    output logic [31:0] cnt_far,         // intact packets that were not used, because their sequence number was too far ahead to be believed
    output logic [31:0] cnt_dup,
    output logic [31:0] cnt_trunc,
    output logic [31:0] cnt_msg,
    output logic [31:0] cnt_ign,
    output logic [31:0] cnt_drop,
    output logic [31:0] cnt_ord,
    output logic [31:0] cnt_ovf,
    output logic [31:0] cnt_rej,         // orders refused by the risk gate in the book
    output logic [31:0] cnt_kill,        // orders already queued, here or as a frame in the TX FIFO, when the kill switch discarded them
    output logic        o_ready,         // RAM init sweep done; safe to send traffic
    output logic [MSGQ_AW:0] dbg_msgq_count,
    output logic [ORDQ_AW:0] dbg_ordq_count,
    output logic [TXQ_AW:0]  dbg_txq_count      // beats that wait for the MAC
);
    // ---- clocks and resets ------------------------------------------------------
    wire  clk_c = (ASYNC_CORE != 0) ? clk_core : clk;       // clock of the book / core domain
    logic rst_n, rst_c;                              // reset of the network / core domain
    if (ASYNC_CORE != 0) begin : g_rst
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

    // ---- framing (network domain) ---------------------------------------------------
    logic         f_valid, f_commit, f_abort, ev_good, ev_bad, ev_hb, ev_eos, ev_gap, ev_far, ev_trunc;
    logic [15:0]  f_len, ev_msg, ev_dup;
    logic [TS_W-1:0] f_ts;
    /* verilator lint_off UNUSEDSIGNAL */
    logic [319:0] f_data;          // only bytes 0..35 are used by the book
    /* verilator lint_on UNUSEDSIGNAL */

    mdp_itch_frame #(.TS_W(TS_W), .FAR_W(FAR_W)) u_frame (
        .clk(clk), .rst(rst_n), .cfg_dport(cfg_md_dport), .cfg_session(cfg_session),
        .s_tdata(s_tdata), .s_tkeep(s_tkeep), .s_tvalid(s_tvalid), .s_tlast(s_tlast), .s_tuser(s_tuser),
        .ts_now(ts_now),
        .m_valid(f_valid), .m_len(f_len), .m_ts(f_ts), .m_data(f_data), .m_commit(f_commit), .m_abort(f_abort),
        .ev_good(ev_good), .ev_bad(ev_bad), .ev_hb(ev_hb), .ev_eos(ev_eos),
        .ev_gap(ev_gap), .ev_far(ev_far), .ev_trunc(ev_trunc), .ev_msg(ev_msg), .ev_dup(ev_dup)
    );

    // ---- hold FIFO: {timestamp, length, first 36 bytes} ----------------------------
    // Holds the messages of a frame until the MAC has judged it; also the queue in front of a busy book.  It stays in the network domain in
    // both builds, so an undecided message never crosses a clock.
    // Depth: a frame of 1,514 bytes has room for 103 blocks of the shortest legal length (12 + 2 bytes).  While the next frame brings a
    // message at most every 1.75 cycles the book takes one per cycle, so on one clock 128 places are never exceeded.  A jumbo frame
    // with more than 128 messages loses the rest of them, counted in cnt_ovf.
    localparam int MW = TS_W + 304;
    logic              mq_ovf, hold_valid, hold_rd;
    logic [MSGQ_AW:0]  hold_count;
    logic [MW-1:0]     hold_word, f_word, book_word;
    logic              book_in_valid, book_in_ready;
    assign f_word = {f_ts, f_len, f_data[319:32]};

    mdp_pkt_fifo #(.W(MW), .AW(MSGQ_AW)) u_hold (
        .clk(clk), .rst(rst_n),
        .wr_en(f_valid), .wr_data(f_word), .wr_commit(f_commit), .wr_abort(f_abort),
        .rd_valid(hold_valid), .rd_data(hold_word), .rd_en(hold_rd),
        .count(hold_count), .ovf(mq_ovf)
    );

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
    logic [15:0] ord_sym;
    logic [LVL_W-1:0] ord_lvl;
    logic [31:0] ord_qty, ord_base;
    logic [TS_W-1:0] ord_ts;

    mdp_itch_book #(.SYM_W(SYM_W), .LVL_W(LVL_W), .ORD_AW(ORD_AW), .WAY_W(WAY_W), .TICK(TICK), .TS_W(TS_W)) u_book (
        .clk(clk_c), .rst(rst_c),
        .in_valid(book_in_valid), .in_len(book_word[303:288]), .in_data(book_word[287:0]),
        .in_ts(book_word[MW-1:304]),
        .in_ready(book_in_ready), .ready(o_ready), .busy(book_busy),
        .cfg_base_px(cfg_base_px), .cfg_buy_px(cfg_buy_px),
        .cfg_qty(cfg_qty), .cfg_en(cfg_en), .cfg_trading(cfg_trading), .cfg_watch(cfg_watch),
        .cfg_sig_en(cfg_sig_en), .cfg_sig_edge(cfg_sig_edge), .cfg_x_guard(cfg_x_guard),
        .cfg_max_qty(max_qty_q), .cfg_max_exp(cfg_max_exp), .cfg_col_lo(cfg_col_lo), .cfg_col_hi(col_hi_q),
        .kill(kill_c), .exp_clr(clr_c),
        .rej_valid(tap_rej_valid), .rej_sym(tap_rej_sym), .rej_reason(tap_rej_reason), .trading(tap_trading),
        .fire_px(fire_px), .fire_sig(fire_sig), .fire_neg(fire_neg),
        .ord_valid(ord_valid), .ord_sym(ord_sym), .ord_lvl(ord_lvl), .ord_base(ord_base), .ord_qty(ord_qty), .ord_ts(ord_ts),
        .drop_valid(tap_drop_valid), .drop_reason(tap_drop_reason), .ign_valid(ign_valid),
        .tob_valid(tap_tob_valid), .tob_sym(tap_tob_sym),
        .tob_bid_vld(tap_tob_bid_vld), .tob_bid_px(tap_tob_bid_px),
        .tob_ask_vld(tap_tob_ask_vld), .tob_ask_px(tap_tob_ask_px)
    );

    // ---- order FIFO: {timestamp, sym, price, qty} ------------------------------------
    // A frame takes 12 cycles, and queued frames follow each other without an idle beat.  An order needs a false -> true
    // change of its trigger, so in the long run two messages.  The shortest two are Deletes, 21 bytes each with their length
    // prefix: at most one order per 42 bytes = 5.25 cycles of line rate.  The queue then grows by 1 - 5.25/12 = 0.5625 per
    // order, and by about 10 more behind the last frame, whose messages reach the book one per cycle once the frame is known to be good.
    // 128 places hold any burst of up to 213 orders (frames of up to 1,514 bytes; 212 with two clocks, where a freed place is seen later).
    // No depth holds an endless one: cnt_ovf counts what is lost.
    // The word holds price and size as the risk gate approved them, not an index that would be looked up again later.
    localparam int OWD = 80 + TS_W;
    wire [31:0]     ord_px   = ord_base + 32'(ord_lvl) * 32'(TICK);
    wire [OWD-1:0]  ord_word = {ord_ts, ord_sym, ord_px, ord_qty};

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
        // core -> network crossing
        mdp_async_fifo #(.W(OWD), .AW(ORDQ_AW)) u_ord_fifo (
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
    mdp_ouch_tx #(.SYM_W(SYM_W)) u_tx (
        .clk(clk), .rst(rst_n),
        .fire_px(tx_fire_px), .fire_sig(tx_fire_sig), .fire_neg(fire_neg), .start(tx_req_valid && !kill_n && tx_room), .take(tx_take), .req_data(tx_req_word[79:0]),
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
        .s_tdata(tx_tdata), .s_tkeep(tx_tkeep), .s_tvalid(tx_tvalid), .s_tlast(tx_tlast), .s_first(tx_take), .s_stamp(tx_req_word[OWD-1:80]),
        .room(tx_room),
        .m_tdata(m_tdata), .m_tkeep(m_tkeep), .m_tvalid(m_tvalid), .m_tlast(m_tlast), .m_tready(m_tready),
        .m_first(tx_first), .m_stamp(tx_stamp), .dropped(tx_dropped), .count(dbg_txq_count)
    );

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
    logic        good_q, over_q;
    logic [15:0] lost_q;
    always_ff @(posedge clk) begin
        good_q <= f_commit;
        over_q <= f_commit || f_abort;
        lost_q <= (rst_n || over_q) ? 16'd0 : lost_q + 16'(mq_ovf);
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
        ck_beats <= (rst_n || (s_tvalid && s_tlast)) ? 0 : ck_beats + 32'(s_tvalid);
        ck_long  <= !rst_n && (ck_long || ck_beats >= 190);
        if (ASYNC_CORE == 0 && ck_rdy && !rst_n && mq_ovf && !ck_long) $fatal(1, "mdp_itch_top: message FIFO overflow on one clock");
    end
`endif
endmodule

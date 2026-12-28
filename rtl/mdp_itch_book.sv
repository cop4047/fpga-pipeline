// mdp_itch_book -- ITCH 5.0 order book + trigger, fully pipelined: one message per cycle.
//
// Takes one framed ITCH message (first 36 bytes, network order, byte 0 at the
// top; see mdp_itch_frame) and applies the rules in docs/ITCH50.md exactly as
// model/itch50.py does:
//   A/F add, E/C/X reduce, D delete, U replace; H says whether a stock trades; every other type has no effect.
//
// Data structures
//   ord_mem : order table, 2^ORD_AW sets of 2^WAY_W orders.  The set is ref[ORD_AW-1:0]; an order may rest in any place (way) of
//             it.  Each entry holds {valid, tag = ref[63:ORD_AW], sym, side, level, remaining}, so a lookup is exact on the full
//             64-bit reference.  One way (direct-mapped) lost 35 % of the new orders on real messages, see docs/FIXES.md, 3.
//   lvl     : aggregate shares per level, one 2^LVL_W-deep bank per {symbol, side}, wide enough never to wrap,
//             and next to it the number of orders on the level (cnt_t), which tells when a level becomes empty.
//   mask    : occupancy bit per level per {symbol, side} (flops).
//   c1 .. c4: the four best levels per {symbol, side} (flops), c1 to c3 with their sizes and counts, so the new top of
//             book needs no priority encode and no RAM read in the decision path.
//
// Trigger: best ask <= cfg_buy_px of the stock, and with cfg_sig_en also "the ask is within
// cfg_sig_edge/16 tick of the size-weighted microprice" (exact, no divider).
// While a stock is halted, paused or only quoted, the condition is false, whatever its book says.  With cfg_x_guard it is also false while the own
// best bid is at or above the own best ask: an exchange that trades has no such book, so what it offers is not there any more.
// A trigger then has to pass the pre-trade risk gate (order size, price collar, open
// exposure per symbol, kill switch) in the same cycle, or it is reported on rej_*.
// Prices live in a window of N_LVL ticks (TICK price units each), and every stock has its own: from cfg_base_px[32*i +: 32] on.
//
// Pipeline, cycles counted from the cycle the message is accepted:
//   accept   capture the message, issue the order-table read of its set                 (cycle 0)
//   DX       decode; price -> level in the window of every stock, then the stock picks its one; order-table
//            entry with the results of the three messages ahead forwarded into it; remaining -
//            shares; a place for a new order; a replace issues the read for its new order   (cycle 1)
//   RD       final accept/drop decision; level read; new best bid/ask, sizes, spread      (cycle 2)
//   WR       every table is written; microprice, price test, risk gate -> order request   (cycle 3)
// No hazard ever stalls.  A message can be accepted in every cycle, except in the one after a replace, which is two
// steps (remove the old order, add the new one) and takes two slots.  On the wire a replace is 37 bytes (4.6 beats) and
// the shortest block 14 bytes (1.75 beats), so 64 bits per cycle cannot outrun this.
// The exchange has cancelled the old order in any case, so it always goes, even if the new one cannot be stored (reported as a drop
// with its reason).  The book may lack orders that the exchange has, but it never holds one that is gone.
//
// Read-after-write hazards, all solved by forwarding (d = how many slots ahead the older message is):
//   order table   read in accept, written at the end of WR.  d = 1: result taken from RD, d = 2: from WR,
//                 d = 3: from a copy of the last write (block RAM returns old data on a collision).
//                 Two things are forwarded: the entry, to whoever has the same reference, and "this place is now taken / free",
//                 to every new order of the same set.  The two steps of a replace are ordinary steps here
//   level RAM     read in RD, written at the end of WR: d = 1, the sum itself is forwarded
//   c1, sizes     computed in RD: d = 1 from the RD/WR registers (n_*)
//   c2            d = 1: from the c2 update in WR, all four possible results prepared, selected last
//   row for WR    c1 to c4, sizes, counts and occupancy of the touched side are read in RD and handed to WR in registers (k*);
//                 d = 1: from the values WR is just writing.  Only WR uses c3, c4 and the encoders that refill c4, one
//                 message at a time, so "remove the best level" is possible in every cycle
module mdp_itch_book #(
    parameter int SYM_W  = 3,
    parameter int LVL_W  = 6,
    parameter int ORD_AW = 12,          // order table: 2^ORD_AW sets ...
    parameter int WAY_W  = 2,           // ... of 2^WAY_W orders each
    parameter int TICK   = 100,
    parameter int TS_W   = 40,
    parameter int EP_W   = 13,          // bits of the number of a stock's clears that an order takes along
    parameter int SIG_QW = 24           // microprice signal only while bid + ask size < 2^SIG_QW shares
) (
    input  logic         clk,
    input  logic         rst,
    // message input (valid/ready); only the first 36 bytes are needed
    input  logic         in_valid,
    input  logic [15:0]  in_len,
    input  logic [287:0] in_data,
    input  logic [TS_W-1:0] in_ts,      // ingress timestamp of this message (carried to the order)
    output logic         in_ready,
    output logic         ready,        // init sweep finished (RAMs cleared)
    output logic         busy,         // a message is in the pipeline
    // configuration (static while running)
    input  logic [(1<<SYM_W)*32-1:0] cfg_base_px,    // prices of stock i at [32*i +: 32]: lowest price of its window ...
    input  logic [(1<<SYM_W)*32-1:0] cfg_buy_px,     // ... and the most the trigger pays
    input  logic [31:0]  cfg_qty,
    input  logic         cfg_en,
    input  logic [(1<<SYM_W)-1:0] cfg_trading,   // taken over while rst is high: stock i trades already.  0: not before the feed says so
    input  logic         cfg_sig_en,    // 1: the microprice condition must hold as well
    input  logic [3:0]   cfg_sig_edge,  // largest (best ask - microprice), in 1/16 tick; 0 never fires
    input  logic         cfg_x_guard,   // 1: no order for a stock whose own book is locked or crossed
    input  logic [31:0]  cfg_max_qty,   // risk: largest order size (an order of 0 shares is always refused)
    input  logic [31:0]  cfg_max_exp,   // risk: most shares sent per symbol since its last clear
    input  logic [(1<<SYM_W)*32-1:0] cfg_col_lo,     // risk: price collar per stock, inclusive
    input  logic [(1<<SYM_W)*32-1:0] cfg_col_hi,
    // live controls, synchronous to clk
    input  logic         kill,          // while high no order leaves
    input  logic [(1<<SYM_W)-1:0] exp_clr,   // rising edge: open exposure of symbol i back to 0
    // shares of an earlier order that will not be executed any more (one-cycle pulse, from mdp_order_track): the exposure of the stock goes down by rel_sh, if the
    // order was counted since the last clear, which its epoch tells.  0 for good: the exposure only counts shares sent
    input  logic             rel_valid,
    input  logic [SYM_W-1:0] rel_sym,
    input  logic [EP_W-1:0]  rel_ep,
    input  logic [19:0]      rel_sh,
    input  logic [(1<<SYM_W)*64-1:0] cfg_watch,   // 8-byte stock names, symbol i at [64*i +: 64]
    // order request out (one-cycle pulse); price = ord_base + ord_lvl * TICK
    // the same decision one cycle earlier, NOT registered: ord_valid rises at the next edge if
    // fire_px || (fire_sig && fire_neg).  Kept in parts because fire_neg, the microprice sign, arrives last.
    output logic         fire_px, fire_sig, fire_neg,
    output logic         ord_valid,
    output logic [15:0]  ord_sym,
    output logic [LVL_W-1:0] ord_lvl,
    output logic [31:0]  ord_base,      // cfg_base_px of the stock
    output logic [31:0]  ord_qty,
    output logic [EP_W-1:0] ord_ep,     // epoch of the stock's exposure in which the order was counted
    output logic [TS_W-1:0] ord_ts,     // ingress timestamp of the message that triggered the order
    // order refused by the risk gate (one-cycle pulse); reason bits: 0 size, 1 collar, 2 exposure, 3 kill
    output logic         rej_valid,
    output logic [15:0]  rej_sym,
    output logic [3:0]   rej_reason,
    output logic [(1<<SYM_W)-1:0] trading,       // what the last Trading Action message said about each stock
    // message dropped / ignored (one-cycle pulses)
    output logic         drop_valid,
    output logic [3:0]   drop_reason,
    output logic         ign_valid,
    // top-of-book after every accepted update (one-cycle pulse)
    output logic         tob_valid,
    output logic [15:0]  tob_sym,
    output logic         tob_bid_vld,
    output logic [31:0]  tob_bid_px,
    output logic         tob_ask_vld,
    output logic [31:0]  tob_ask_px
);
`ifdef MDP_CDC_SIM
    timeunit 1ps;
    timeprecision 1ps;
`endif
    localparam int N_SYM  = 1 << SYM_W;
    localparam int N_LVL  = 1 << LVL_W;
    localparam int TAG_W  = 64 - ORD_AW;
    localparam int LAW    = SYM_W + 1 + LVL_W;                    // level-RAM address
    localparam int DW     = $clog2(N_LVL * TICK);                 // bits of (px - base) that matter
    localparam int N_WAY  = 1 << WAY_W;
    localparam int OC_W   = ORD_AW + WAY_W;                       // the table holds 2^OC_W orders
    localparam int LQ_W   = 32 + OC_W;                            // level total: every order at 2^32-1 still fits
    // The way that holds an order is picked by KEY_W bits of its tag: two LUTs behind the block RAM, not the four of a 52-bit compare, which runs next
    // to it and only decides whether the lookup counts.  So the references in a set must differ in these bits, and a new order that has the same
    // ones as a stored one is refused like an order for a full set: 2 of 49,387 new orders in eight real windows (make -C tests/l2 tables).
    localparam int KEY_W  = 12;
    // T = best bid size + best ask size, kept modulo 2^SIG_QW; the full 45-bit sum was the worst path of run 22.  Only the
    // microprice reads it.  No signal is allowed for T >= 2^SIG_QW, and none can come out: sig_usable requires both sizes below
    // 2^SIG_QW, so a sum that wraps reads T' = T - 2^SIG_QW < ask size A, and E*T' < 16*A <= 16*S*A because E <= 15 and S >= 1.
    localparam int TQ_W   = SIG_QW;

    // How many orders rest on a level, kept next to its total and moved together with it.  "This removal empties the level" is then
    // "a whole order goes, and `one` was set": one LUT.  Comparing the order with the total gives the same answer
    // (every order holds at least one share) but was the worst path (run 17).
    // n is modulo 2^OC_W: a full table on one level reads 0, and nothing can be added then.
    typedef struct packed {
        logic            one;                                     // exactly one order
        logic [OC_W-1:0] n;
    } cnt_t;
    localparam cnt_t CNT_ONE = {1'b1, OC_W'(1)};
    function automatic cnt_t cnt_upd(input cnt_t c, input logic sub, input logic ord);    // ord: an order comes or goes
        cnt_upd = c;
        if (ord) begin
            cnt_upd.n   = sub ? (c.n - 1'b1) : (c.n + 1'b1);
            cnt_upd.one = sub ? (c.n == OC_W'(2)) : (c.n == '0);
        end
    endfunction

    localparam logic [3:0] R_BAD_LEN = 4'd1, R_BAD_SIDE = 4'd2, R_NOT_WATCHED = 4'd3,
                           R_BAD_PRICE = 4'd4, R_BAD_QTY = 4'd5, R_COLLISION = 4'd6,
                           R_DUP_REF = 4'd7, R_UNK_REF = 4'd8;

    if (LVL_W < 5) begin : g_chk_lvl
        $error("mdp_itch_book: the spread check needs LVL_W >= 5");
    end
    if (ORD_AW < LAW) begin : g_chk
        $error("mdp_itch_book: ORD_AW must be >= SYM_W+1+LVL_W so one sweep clears both RAMs");
    end
    if (WAY_W < 1 || TAG_W <= KEY_W) begin : g_chk_way
        $error("mdp_itch_book: the order table needs at least two ways and a tag longer than its key");
    end

    // ------------------------------------------------------------------ pipeline control
    //   dx_*: message in DX.   a_*: step in RD.   w_*: step in WR (accepted steps only).   z_v..: the last write
    logic              dx_v, dx_u, dx_ph;                      // dx_u: a well-formed U.  dx_ph: second step of a replace
    logic              a_v, a_ph, w_v, w_half;                 // w_half: first step of a replace, the second one follows
    logic [ORD_AW-1:0] init_cnt;
    logic              init_busy;
    assign ready    = !init_busy;
    wire   dx_first = dx_v && dx_u && !dx_ph;                  // a replace stays in DX for a second cycle
    assign in_ready = !init_busy && !dx_first;
    wire   accept   = in_valid && in_ready;
    assign busy     = dx_v || a_v || w_v;

    // ------------------------------------------------------- captured message
    //   byte k of the message is raw[287-8k -: 8]
    /* verilator lint_off UNUSEDSIGNAL */
    logic [287:0] raw;             // bytes 1..10 (locate, tracking, timestamp) are never used, the reference is in k_ref
    /* verilator lint_on UNUSEDSIGNAL */
    logic [15:0]  raw_len;
    logic [TS_W-1:0] raw_ts, a_ts, w_ts;
    wire  [7:0]   r_type  = raw[287:280];
    wire  [63:0]  r_ref2  = raw[135:72];                       // U: new reference, bytes 19..26

    // The reference that the step in DX looks up: that of the message (bytes 11..18 in all types), in the second step of a replace the new one.
    logic [63:0]  k_ref;
    always_ff @(posedge clk) if (accept || dx_first) k_ref <= dx_first ? r_ref2 : in_data[199:136];
    wire  [ORD_AW-1:0] k_idx = k_ref[ORD_AW-1:0];
    wire  [TAG_W-1:0]  k_tag = k_ref[63:ORD_AW];

    // live (not yet captured) index for the order-table read issued at accept
    wire  [ORD_AW-1:0] in_idx = in_data[136 +: ORD_AW];        // low bits of ref (bytes 11..18)

    // ---------------------------------------------------------- order table
    // Block RAM: distributed RAM gave a 144-load read address and a 1024:1 LUT read mux on the critical path
    // (-0.545 ns @ 250 MHz).  Registered read, read-first: a same-cycle write is not seen.
    typedef struct packed {
        logic             vld;
        logic [TAG_W-1:0] tag;
        logic [SYM_W-1:0] sym;
        logic             side;
        logic [LVL_W-1:0] lvl;
        logic [31:0]      rem;
    } ord_t;
    localparam int OW = $bits(ord_t);
    typedef logic [WAY_W-1:0] way_t;
    ord_t              w_ent, l_ent;                           // entry written by WR; copy of the last write
    logic [ORD_AW-1:0] w_idx, l_idx;
    way_t              w_way, l_way;                           // the place it went to
    logic              l_v;

    // ---------------------------------------------------------------- DX: decode
    wire is_a = (r_type == 8'h41), is_f = (r_type == 8'h46), is_e = (r_type == 8'h45),
         is_c = (r_type == 8'h43), is_x = (r_type == 8'h58), is_d = (r_type == 8'h44),
         is_u = (r_type == 8'h55);
    wire len_c = (is_a && raw_len == 16'd36) || (is_f && raw_len == 16'd40) ||
                 (is_e && raw_len == 16'd31) || (is_c && raw_len == 16'd36) ||
                 (is_x && raw_len == 16'd23) || (is_d && raw_len == 16'd19) ||
                 (is_u && raw_len == 16'd35);

    wire [7:0]  r_side = raw[135:128];
    wire [31:0] r_shs_a = raw[127:96];     // A/F  bytes 20..23
    wire [31:0] r_shs_r = raw[135:104];    // E/C/X bytes 19..22
    wire [31:0] r_shs_u = raw[71:40];      // U    bytes 27..30

    // Price -> level.  Every stock has a window of its own, and which stock it is turns out only at the end of DX (from the name), or in RD (a replace: from
    // the order it replaces).  So the level is worked out for every stock at the same time and selected last.  At the capture edge the low DW bits of
    // the base price are subtracted, one short carry chain per stock; DX compares the difference with the N_LVL multiples of TICK, which are
    // constants, and the upper bits of the price with those of the base, plus 1 if the subtraction borrowed.  Off-tick prices and prices outside the
    // window match nothing.
    logic [N_SYM-1:0][31:0] base_q;
    always_ff @(posedge clk) base_q <= cfg_base_px;

    // Only A, F and U carry a price that is used: bytes 32..35 of an A or F, 31..34 of a U.  Type bit 4 alone tells U (0x55) from
    // A (0x41) and F (0x46).  Selected while the message is captured, and the low part is already compared with the table there, 3 bits
    // per LUT: DX only ANDs the results (run 22 with better placement: price register -> match -> encode -> a_lvl, -0.116 ns).
    wire  [31:0]  in_px = in_data[284] ? in_data[39:8] : in_data[31:0];
    logic [31:DW] px_c;
    always_ff @(posedge clk) if (accept) px_c <= in_px[31:DW];
    logic [N_SYM-1:0]            px_ok_s;    // the price is a level of stock i ...
    logic [N_SYM-1:0][LVL_W-1:0] px_lvl_s;   // ... this one
    for (genvar i = 0; i < N_SYM; i++) begin : g_px
        logic [31-DW:0]   base_hi, base_hi1;
        logic             base_top;          // base_hi + 1 would pass 2^32: such levels do not exist
        logic [DW:0]      off;               // price - base, low part; bit DW: borrow
        logic             on_tick;
        logic [LVL_W-1:0] lvl_i;
        always_ff @(posedge clk) begin
            base_hi  <= base_q[i][31:DW];
            base_hi1 <= base_q[i][31:DW] + 1'b1;
            base_top <= &base_q[i][31:DW];
            if (accept) off <= {1'b0, in_px[DW-1:0]} - {1'b0, base_q[i][DW-1:0]};
        end
        wire px_hi0 = (px_c == base_hi);
        wire px_hi1 = (px_c == base_hi1) && !base_top;
        always_comb begin
            on_tick = 1'b0;
            lvl_i   = '0;
            for (int k = 0; k < N_LVL; k++) if (off[DW-1:0] == DW'(k * TICK)) begin       // at most one matches
                on_tick = 1'b1;
                lvl_i  |= LVL_W'(k);
            end
        end
        assign px_ok_s[i]  = on_tick && (off[DW] ? px_hi1 : px_hi0);
        assign px_lvl_s[i] = lvl_i;
    end

    // Stock name against the watch list, split over the capture edge: 3 name bits against 3 list bits are one LUT in front of a
    // register, DX only ANDs the 22 results (run 22: a carry-chain compare in DX, then the encoder, then the loads of a_sym).
    logic [N_SYM-1:0] hit_c;
    for (genvar i = 0; i < N_SYM; i++) begin : g_stk
        wire  [65:0] diff = {2'b00, in_data[95:32] ^ cfg_watch[64*i +: 64]};
        logic [21:0] eq;
        for (genvar k = 0; k < 22; k++) begin : g_eq
            always_ff @(posedge clk) if (accept) eq[k] <= (diff[3*k +: 3] == 3'd0);
        end
        assign hit_c[i] = &eq;
    end
    logic [SYM_W-1:0] idx_c;
    always_comb begin
        idx_c = '0;
        for (int i = N_SYM-1; i >= 0; i--) if (hit_c[i]) idx_c = SYM_W'(i);   // lowest index wins
    end
    // The level of an A or F, one-hot by the same rule: a name that is in the list twice may have two windows, and the lower index counts.
    logic             px_ok_c;
    logic [LVL_W-1:0] lvl_c;                 // meaningful only when px_ok_c
    logic             hit_seen;
    always_comb begin
        px_ok_c  = 1'b0;
        lvl_c    = '0;
        hit_seen = 1'b0;
        for (int i = 0; i < N_SYM; i++) begin
            if (hit_c[i] && !hit_seen) begin
                px_ok_c |= px_ok_s[i];
                lvl_c   |= px_lvl_s[i];
            end
            hit_seen |= hit_c[i];
        end
    end

    // Trading Action (H, 25 bytes): the stock is in bytes 11..18, where the other types have their reference, so it is in k_ref; the new state is byte
    // 19.  Only "T" is trading.  Halted, paused, quotation only and whatever else may come are not.  Compared in DX, 3 bits per LUT as above, and
    // written at the end of RD.  The step behind it reads the bit in RD, one cycle later, the one in front has read it one cycle earlier: every
    // message meets the state that is right for its place in the feed, and nothing has to be forwarded or to wait.
    logic       ta_v, ta_t;
    always_ff @(posedge clk) begin
        ta_v <= !rst && dx_v && r_type == 8'h48 && raw_len == 16'd25;     // !rst: or a message in DX outlives a reset of one cycle and replaces cfg_trading
        ta_t <= r_side == 8'h54;
    end
    for (genvar i = 0; i < N_SYM; i++) begin : g_ta
        wire  [65:0] diff = {2'b00, k_ref ^ cfg_watch[64*i +: 64]};
        logic [21:0] eq;
        for (genvar k = 0; k < 22; k++) begin : g_eq
            always_ff @(posedge clk) eq[k] <= (diff[3*k +: 3] == 3'd0);
        end
        always_ff @(posedge clk)
            if (rst)                trading[i] <= cfg_trading[i];
            else if (ta_v && (&eq)) trading[i] <= ta_t;
    end

    wire [31:0] shs_c = (is_a || is_f) ? r_shs_a : (is_u ? r_shs_u : r_shs_r);

    // ------------------------------------------------------------- DX -> RD registers
    logic              t_add, t_red, t_del, t_ign, t_rep, len_ok;
    logic              side_ok, w_hit, px_ok_r, n_shs_z;
    logic [N_SYM-1:0]  u_ok;                                   // a replace: is the new price a level of stock i?  Its stock comes out of the order table
    logic              e_hit;                                  // the table has this order
    logic              e_occ;                                  // the table cannot take this order: its key is in use or its set is full
    logic [ORD_AW-1:0] a_idx;
    logic [TAG_W-1:0]  a_tag;
    way_t              a_way;                                  // where it is, or where it will go
    logic [SYM_W-1:0]  a_sym;
    logic              a_side, a_sub;
    logic [LVL_W-1:0]  a_lvl;
    logic [31:0]       a_delta;                                // shares added, or the whole order that is removed
    logic [31:0]       x_diff, x_shs;
    logic              x_borrow, x_ne;
    logic              a_ok;                                   // RD: this step is accepted (defined below)

    // What the step in RD leaves behind.  An execute / cancel removes x_shs, unless that exceeds the order.
    wire               part   = t_red && !x_borrow;            // reduce by x_shs, x_diff stays (may be 0)
    ord_t              a_ent;
    always_comb begin
        a_ent.vld  = part ? x_ne : !a_sub;
        a_ent.tag  = a_tag;
        a_ent.sym  = a_sym;
        a_ent.side = a_side;
        a_ent.lvl  = a_lvl;
        a_ent.rem  = part ? x_diff : (a_sub ? 32'd0 : a_delta);
    end

    // The set as the block RAM has it.  q_key: this way holds an order with the wanted key, at most one does.
    logic [N_WAY-1:0]          q_vld, q_key, q_tag, q_ne;
    logic [N_WAY-1:0][OW-1:0]  q_ent;
    (* keep = "true" *) logic [N_WAY-1:0][32:0] q_diff;        // remaining - shares, bit 32: shares > remaining
    ord_t                      m_ent;                          // the way with the wanted key; all 0 if there is none
    logic [32:0]               m_diff;
    way_t                      m_way;
    always_comb begin
        m_ent  = '0;
        m_diff = '0;
        m_way  = '0;
        for (int i = 0; i < N_WAY; i++) begin
            m_ent  |= {OW{q_key[i]}} & q_ent[i];
            m_diff |= {33{q_key[i]}} & q_diff[i];
            m_way  |= {WAY_W{q_key[i]}} & WAY_W'(i);
        end
    end

    // Order-table entry as it will be when this message gets its turn.  Newest first: RD, WR, last write, RAM.
    // The RD result arrives late (it waits for the accept decision), so everything derived from the entry is
    // computed for both cases and selected last.
    //   s_*: a step in front works on the same set   k_*: and with the same key, so on the same order or on one that shuts this one out
    wire               s_a = (a_idx == k_idx);
    wire               s_w = w_v && (w_idx == k_idx);
    wire               s_l = l_v && (l_idx == k_idx);
    wire               k_a = s_a && (a_tag[KEY_W-1:0] == k_tag[KEY_W-1:0]);
    wire               f_a = a_ok && k_a;
    wire               f_w = s_w  && (w_ent.tag[KEY_W-1:0] == k_tag[KEY_W-1:0]);
    wire               f_l = s_l  && (l_ent.tag[KEY_W-1:0] == k_tag[KEY_W-1:0]);
    /* verilator lint_off UNUSEDSIGNAL */
    ord_t              o_old, o_ent;                           // the tags are compared per source, below
    /* verilator lint_on UNUSEDSIGNAL */
    assign o_old = f_w ? w_ent : (f_l ? l_ent : m_ent);
    assign o_ent = f_a ? a_ent : o_old;
    // One subtractor per source.
    (* keep = "true" *) wire [32:0] diff_w = {1'b0, f_w ? w_ent.rem : l_ent.rem} - {1'b0, r_shs_r};
    (* keep = "true" *) wire [32:0] diff_a = {1'b0, a_ent.rem} - {1'b0, r_shs_r};
    wire               f_q  = !f_a && !f_w && !f_l;
    wire [32:0]        diff_fw = ({33{f_a}} & diff_a) | ({33{!f_a && !f_q}} & diff_w);
    // The same reference, not only the same key?
    wire               hit_a = a_ent.vld && (a_tag == k_tag);
    wire               hit_o = f_w ? (w_ent.vld && w_ent.tag == k_tag) : (f_l ? (l_ent.vld && l_ent.tag == k_tag) : |(q_key & q_tag));
    wire               ne_o  = f_w ? (w_ent.rem != r_shs_r) : (f_l ? (l_ent.rem != r_shs_r) : |(q_key & q_ne));

    // A place for a new order.  u0: which ways are in use after WR and the last write, u1: after the step in RD, too.
    logic [N_WAY-1:0]  u0, u1;
    always_comb begin
        for (int i = 0; i < N_WAY; i++) begin
            u0[i] = (s_w && w_way == WAY_W'(i)) ? w_ent.vld : ((s_l && l_way == WAY_W'(i)) ? l_ent.vld : q_vld[i]);
            u1[i] = (s_a && a_way == WAY_W'(i)) ? a_ent.vld : u0[i];
        end
    end
    function automatic way_t free_way(input logic [N_WAY-1:0] u);                   // the first free one; any would do
        free_way = '0;
        for (int i = N_WAY-1; i >= 0; i--) if (!u[i]) free_way = WAY_W'(i);
    endfunction
    wire               occ_0 = o_old.vld || (&u0);
    wire               occ_1 = (k_a ? a_ent.vld : o_old.vld) || (&u1);

    always_ff @(posedge clk) begin
        t_add     <= is_a || is_f;
        t_red     <= is_e || is_c || is_x;
        t_del     <= is_d;
        t_rep     <= is_u;
        t_ign     <= !(is_a || is_f || is_e || is_c || is_x || is_d || is_u);
        len_ok    <= len_c;
        side_ok   <= (r_side == 8'h42) || (r_side == 8'h53);
        w_hit     <= |hit_c;
        px_ok_r   <= px_ok_c;
        u_ok      <= px_ok_s;
        n_shs_z   <= (shs_c == 32'd0);
        e_hit     <= f_a ? hit_a : hit_o;
        e_occ     <= a_ok ? occ_1 : occ_0;
        {x_borrow, x_diff} <= diff_fw | ({33{f_q}} & m_diff);
        x_ne      <= f_a ? (a_ent.rem != r_shs_r) : ne_o;
        x_shs     <= r_shs_r;
        a_idx     <= k_idx;
        a_tag     <= k_tag;
        if (dx_ph || is_a || is_f) a_way <= a_ok ? free_way(u1) : free_way(u0);
        else                       a_way <= f_a ? a_way : (f_w ? w_way : (f_l ? l_way : m_way));
        a_ts      <= raw_ts;
        if (dx_ph) begin                                       // the replacement: symbol and side stay, and the symbol is in a_sym by now
            a_lvl   <= px_lvl_s[a_sym];
            a_delta <= r_shs_u;
            a_sub   <= 1'b0;
        end else if (is_a || is_f) begin
            a_sym   <= idx_c;
            a_side  <= (r_side == 8'h53);
            a_lvl   <= lvl_c;
            a_delta <= r_shs_a;
            a_sub   <= 1'b0;
        end else begin                                         // remove the whole order, or a part of it (see `part`)
            a_sym   <= o_ent.sym;
            a_side  <= o_ent.side;
            a_lvl   <= o_ent.lvl;
            a_delta <= o_ent.rem;
            a_sub   <= 1'b1;
        end
    end

    // ------------------------------------------------------- final decision (RD)
    // While the first step of a replace is here, the second one is in DX and looks up the new reference.  occ_1 is its answer for the case
    // that this step takes the old order out, which it does whenever that answer matters.
    logic       dec_drop, dec_new;                         // dec_new: the reason depends on the tag the new reference finds
    logic [3:0] dec_reason;
    wire        occ_new  = occ_1;
    wire        tag_new  = !k_a && hit_o;
    always_comb begin
        dec_drop   = 1'b0;
        dec_new    = 1'b0;
        dec_reason = 4'd0;
        if (!a_ph) begin
            if (t_add) begin
                if      (!side_ok)  begin dec_drop = 1'b1; dec_reason = R_BAD_SIDE;    end
                else if (!w_hit)    begin dec_drop = 1'b1; dec_reason = R_NOT_WATCHED; end
                else if (!px_ok_r)  begin dec_drop = 1'b1; dec_reason = R_BAD_PRICE;   end
                else if (n_shs_z)   begin dec_drop = 1'b1; dec_reason = R_BAD_QTY;     end
                else if (e_occ)     begin dec_drop = 1'b1; dec_reason = e_hit ? R_DUP_REF : R_COLLISION; end
            end else if (t_red) begin
                if      (n_shs_z)   begin dec_drop = 1'b1; dec_reason = R_BAD_QTY;     end
                else if (!e_hit)    begin dec_drop = 1'b1; dec_reason = R_UNK_REF;     end
            end else if (t_del) begin
                if (!e_hit)         begin dec_drop = 1'b1; dec_reason = R_UNK_REF;     end
            end else begin                                    // replace
                if      (!e_hit)      begin dec_drop = 1'b1; dec_reason = R_UNK_REF;   end    // first: without the order the stock is not known, nor its window
                else if (!u_ok[a_sym]) begin dec_drop = 1'b1; dec_reason = R_BAD_PRICE; end
                else if (n_shs_z)   begin dec_drop = 1'b1; dec_reason = R_BAD_QTY;     end
                else if (occ_new)   begin dec_drop = 1'b1; dec_reason = R_COLLISION; dec_new = 1'b1; end
            end
        end
    end

    // A replace takes the old order out whenever the table has it.  Whether the new one can be stored decides only if the second step
    // follows (w_half, now in WR); if not, that slot is a bubble and the removal is the last step.  So the block RAM (the check
    // for the new order) ends in w_half and is in no path to a_ok.
    wire   ok_add = side_ok && w_hit && px_ok_r && !n_shs_z && !e_occ;
    wire   ok_rem = e_hit && !(t_red && n_shs_z);
    assign a_ok   = a_v && (a_ph ? w_half : (len_ok && ((t_add && ok_add) || ((t_red || t_del || t_rep) && ok_rem))));

    // ------------------------------------------------------------- level RAM
    // One bank per {symbol, side}, distributed RAM: one read port for the update, one for the size of c4.
    logic [LQ_W-1:0]  lvl_rd;
    (* keep = "true" *) logic [LQ_W-1:0] new_q;
    cnt_t             lvl_ct, new_ct;
    logic             w_ord;                               // WR: a whole order comes or goes
    logic [SYM_W-1:0] w_sym;
    logic             w_side, w_sub;
    logic [LVL_W-1:0] w_lvl;
    logic [31:0]      w_delta;
    logic             w_better, w_gone;                    // WR: in front of the best level / empties it
    (* max_fanout = 200 *) logic [2*N_SYM-1:0] w_row;      // {w_sym, w_side} decoded one cycle early: selects the row to write
    wire  [SYM_W:0]   t_ix = {a_sym, a_side};                  // side touched by the step in RD
    wire              f_sym  = w_v && (w_sym == a_sym);        // WR updates the symbol that RD looks at ...
    wire              f_side = f_sym && (w_side == a_side);    // ... and the same side ...
    wire              f_lvl  = f_side && (w_lvl == a_lvl);     // ... and the same level

    logic [N_LVL-1:0]   mask [0:2*N_SYM-1];                    // occupancy
    logic [2*N_SYM-1:0] c1_vld, c2_vld, c3_vld, c4_vld;
    logic [LVL_W-1:0]   c1_lvl [0:2*N_SYM-1], c2_lvl [0:2*N_SYM-1], c3_lvl [0:2*N_SYM-1], c4_lvl [0:2*N_SYM-1];
    logic [LQ_W-1:0]    bk_rd [0:2*N_SYM-1], bk_s4 [0:2*N_SYM-1];
    cnt_t               bc_rd [0:2*N_SYM-1], bc_s4 [0:2*N_SYM-1];
    for (genvar g = 0; g < 2*N_SYM; g++) begin : g_bank
        (* ram_style = "distributed" *) logic [LQ_W-1:0] mem [0:N_LVL-1];
        (* ram_style = "distributed" *) logic [OC_W:0] cmem [0:N_LVL-1];           // cnt_t
        wire             we = init_busy | (w_v && w_row[g]);
        wire [LVL_W-1:0] wa = init_busy ? init_cnt[LVL_W-1:0] : w_lvl;
        wire [LQ_W-1:0]  wd = init_busy ? '0 : new_q;
        wire [OC_W:0]    wc = init_busy ? '0 : new_ct;
        initial for (int i = 0; i < N_LVL; i++) begin
            mem[i]  = '0;
            cmem[i] = '0;
        end
        always_ff @(posedge clk) if (we) begin
            mem[wa]  <= wd;
            cmem[wa] <= wc;
        end
        assign bk_rd[g] = mem[a_lvl];
        assign bk_s4[g] = mem[c4_lvl[g]];
        assign bc_rd[g] = cmem[a_lvl];
        assign bc_s4[g] = cmem[c4_lvl[g]];
    end

    wire [LQ_W-1:0] delta_x = LQ_W'(w_delta);
    // keep: Vivado moved the forwarding select of lvl_rd in front of this carry chain
    assign          new_q   = w_sub ? (lvl_rd - delta_x) : (lvl_rd + delta_x);
    assign          new_ct  = cnt_upd(lvl_ct, w_sub, w_ord);
    always_ff @(posedge clk) begin
        lvl_rd <= f_lvl ? new_q : bk_rd[t_ix];
        lvl_ct <= f_lvl ? new_ct : bc_rd[t_ix];
    end

    // "Is the level still in use after this update?"  No compare and no carry chain in front of the caches.
    wire            lvl_nz  = !(w_sub && w_ord && lvl_ct.one);

    // ---------------------------------------------- memory writes and the order-table read port
    // One cycle after accept the port fetches the set of a replace's new reference; in_ready is low then.
    wire [ORD_AW-1:0] ord_raddr   = dx_first ? r_ref2[ORD_AW-1:0] : in_idx;
    // Read only when there is something to read.  With a separate core clock in_idx comes straight from the asynchronous FIFO, and
    // while that is empty it moves with the OTHER clock.  A block RAM whose address changes inside the setup window of an
    // enabled port may lose stored data, even on a read; with the port disabled the address does not matter.
    wire              ord_rd_en   = accept || dx_first;
    // Exactly ONE write port and ONE read port per way (run 02: a separate clear branch cost the block RAM).
    wire [ORD_AW-1:0] ord_wr_addr = init_busy ? init_cnt : w_idx;
    wire [OW-1:0]     ord_wr_data = init_busy ? '0       : w_ent;
    for (genvar w = 0; w < N_WAY; w++) begin : g_way
        (* ram_style = "block" *) logic [OW-1:0] ord_mem [0:(1<<ORD_AW)-1];
        ord_t ord_q;
        wire  ord_wr_en = init_busy | (w_v && w_way == WAY_W'(w));
        initial for (int i = 0; i < (1<<ORD_AW); i++) ord_mem[i] = '0;
        always_ff @(posedge clk) begin
            if (ord_rd_en) ord_q <= ord_mem[ord_raddr];
            if (ord_wr_en) ord_mem[ord_wr_addr] <= ord_wr_data;
        end
        assign q_ent[w]  = ord_q;
        assign q_vld[w]  = ord_q.vld;
        assign q_key[w]  = ord_q.vld && (ord_q.tag[KEY_W-1:0] == k_tag[KEY_W-1:0]);
        assign q_tag[w]  = (ord_q.tag[TAG_W-1:KEY_W] == k_tag[TAG_W-1:KEY_W]);
        assign q_ne[w]   = (ord_q.rem != r_shs_r);
        assign q_diff[w] = {1'b0, ord_q.rem} - {1'b0, r_shs_r};
    end
    always_ff @(posedge clk) begin
        l_v   <= w_v && !rst;
        l_idx <= w_idx;
        l_way <= w_way;
        l_ent <= w_ent;
    end

    // --------------------------------------- cached top of book: best four levels per {symbol, side}
    // The microprice needs the SIZES at the best levels, so the best one has its size in flops.  Whatever a step
    // does to the top is one of:
    //   better : an add in front of the best level  -> new best = (a_lvl, a_delta)  (that level was empty)
    //   gone   : the best level loses its last order -> new best = second best
    //   hit    : the best level only changes size   -> size +/- delta
    //   else   : unchanged
    // Flops, not distributed RAM (which Vivado picks on its own): the read is in the RD path.
    (* ram_style = "registers" *) logic [LQ_W-1:0] c1_sz [0:2*N_SYM-1];
    (* ram_style = "registers" *) logic [OC_W:0]   c1_ct [0:2*N_SYM-1];    // cnt_t
    (* ram_style = "registers" *) logic [LQ_W-1:0] c2_sz [0:2*N_SYM-1];
    (* ram_style = "registers" *) logic [OC_W:0]   c2_ct [0:2*N_SYM-1];    // cnt_t
    (* ram_style = "registers" *) logic [LQ_W-1:0] c3_sz [0:2*N_SYM-1];
    (* ram_style = "registers" *) logic [OC_W:0]   c3_ct [0:2*N_SYM-1];    // cnt_t
    (* ram_style = "registers" *) logic [TQ_W-1:0] c_tot [0:N_SYM-1];    // best bid size + best ask size mod 2^TQ_W (meaningful when both exist)

    // RD -> WR registers: the top of book after the step
    logic              n_bid_vld, n_ask_vld;
    logic [LVL_W-1:0]  n_bid_lvl, n_ask_lvl;
    logic [LQ_W-1:0]   n_bid_sz, n_ask_sz;
    cnt_t              n_bid_ct, n_ask_ct;
    logic [TQ_W-1:0]   n_tot;
    (* max_fanout = 20 *) logic [LVL_W:0] n_spr;          // selects 35-bit rows in WR

    // Cached state of the symbol in RD, read in two steps: symbol first, for both sides, then side.  Both sides are needed anyway (the
    // touched one and the other one), so this takes half the multiplexers of two reads by {symbol, side}, and the
    // side select fits into the LUT that follows.  keep: otherwise Vivado builds the 2*N_SYM:1 multiplexers again (run 16).
    //   rb*, ra*: bid and ask row.   q*: touched side.   p1: other side.
    (* keep = "true" *) wire rb1_vld = c1_vld[{a_sym, 1'b0}], ra1_vld = c1_vld[{a_sym, 1'b1}];
    (* keep = "true" *) wire rb2_vld = c2_vld[{a_sym, 1'b0}], ra2_vld = c2_vld[{a_sym, 1'b1}];
    (* keep = "true" *) wire rb3_vld = c3_vld[{a_sym, 1'b0}], ra3_vld = c3_vld[{a_sym, 1'b1}];
    (* keep = "true" *) wire rb4_vld = c4_vld[{a_sym, 1'b0}], ra4_vld = c4_vld[{a_sym, 1'b1}];
    (* keep = "true" *) wire [LVL_W-1:0] rb1_lvl = c1_lvl[{a_sym, 1'b0}], ra1_lvl = c1_lvl[{a_sym, 1'b1}];
    (* keep = "true" *) wire [LVL_W-1:0] rb2_lvl = c2_lvl[{a_sym, 1'b0}], ra2_lvl = c2_lvl[{a_sym, 1'b1}];
    (* keep = "true" *) wire [LVL_W-1:0] rb3_lvl = c3_lvl[{a_sym, 1'b0}], ra3_lvl = c3_lvl[{a_sym, 1'b1}];
    (* keep = "true" *) wire [LVL_W-1:0] rb4_lvl = c4_lvl[{a_sym, 1'b0}], ra4_lvl = c4_lvl[{a_sym, 1'b1}];
    (* keep = "true" *) wire [LQ_W-1:0]  rb1_sz  = c1_sz[{a_sym, 1'b0}],  ra1_sz  = c1_sz[{a_sym, 1'b1}];
    (* keep = "true" *) wire [LQ_W-1:0]  rb2_sz  = c2_sz[{a_sym, 1'b0}],  ra2_sz  = c2_sz[{a_sym, 1'b1}];
    (* keep = "true" *) cnt_t rb1_ct, ra1_ct, rb2_ct, ra2_ct;
    assign rb1_ct = c1_ct[{a_sym, 1'b0}];
    assign ra1_ct = c1_ct[{a_sym, 1'b1}];
    assign rb2_ct = c2_ct[{a_sym, 1'b0}];
    assign ra2_ct = c2_ct[{a_sym, 1'b1}];
    (* keep = "true" *) wire [LQ_W-1:0]  rb3_sz  = c3_sz[{a_sym, 1'b0}],  ra3_sz  = c3_sz[{a_sym, 1'b1}];
    (* keep = "true" *) wire [N_LVL-1:0] rb_mask = mask[{a_sym, 1'b0}],   ra_mask = mask[{a_sym, 1'b1}];
    wire              q1_vld = a_side ? ra1_vld : rb1_vld, q2_vld = a_side ? ra2_vld : rb2_vld;
    wire              q3_vld = a_side ? ra3_vld : rb3_vld, q4_vld = a_side ? ra4_vld : rb4_vld;
    wire [LVL_W-1:0]  q1_lvl = a_side ? ra1_lvl : rb1_lvl, q2_lvl = a_side ? ra2_lvl : rb2_lvl;
    wire [LVL_W-1:0]  q3_lvl = a_side ? ra3_lvl : rb3_lvl, q4_lvl = a_side ? ra4_lvl : rb4_lvl;
    wire [LQ_W-1:0]   q1_sz  = a_side ? ra1_sz  : rb1_sz,  q2_sz  = a_side ? ra2_sz  : rb2_sz;
    wire cnt_t        q1_ct  = a_side ? ra1_ct  : rb1_ct,  q2_ct  = a_side ? ra2_ct  : rb2_ct;
    wire [LVL_W-1:0]  p1_lvl = a_side ? rb1_lvl : ra1_lvl;
    wire [TQ_W-1:0]   p1_t   = a_side ? TQ_W'(rb1_sz) : TQ_W'(ra1_sz);     // the total needs no more of the size

    // The row of the touched side as the step finds it, handed to WR in registers (k*), so that WR starts without a multiplexer.
    logic             k1_vld, k2_vld, k3_vld, k4_vld;
    logic [LVL_W-1:0] k1_lvl, k2_lvl, k3_lvl, k4_lvl;
    logic [LQ_W-1:0]  k1_sz, k2_sz, k3_sz;
    cnt_t             k1_ct, k2_ct, k3_ct;
    logic [N_LVL-1:0] k_mask;

    // Top of book in front of the step in RD: from the step in WR if that is the same symbol.
    // Second best level and its size: decided in WR below, both cases.
    wire              t1_vld = f_sym ? (a_side ? n_ask_vld : n_bid_vld) : q1_vld;
    wire [LVL_W-1:0]  t1_lvl = f_sym ? (a_side ? n_ask_lvl : n_bid_lvl) : q1_lvl;
    wire [LQ_W-1:0]   t1_sz  = f_sym ? (a_side ? n_ask_sz  : n_bid_sz)  : q1_sz;
    wire cnt_t        t1_ct  = f_sym ? (a_side ? n_ask_ct  : n_bid_ct)  : q1_ct;
    wire [TQ_W-1:0]   tot    = f_sym ? n_tot : c_tot[a_sym];
    // Second best level in front of the step in RD.  If WR touches the same side it is one of four, and which one is only
    // known late (it waits for "is the level empty now?").  So whatever RD needs from it is computed for each
    // candidate and selected last:  1: old best (WR adds a better one), W: the level WR adds, 3: old third, 2: unchanged.
    logic             eq2, in2;                            // WR: step at the second best level / becomes the second best
    logic             up2;                                 // WR: the third moves up to second
    logic [LQ_W-1:0]  s2_sz;
    cnt_t             s2_ct;
    wire              from1  = f_side && w_better;
    wire              fromw  = f_side && in2;
    wire              from3  = f_side && up2;
    wire              t2_vld = from1 ? k1_vld : (fromw || (from3 ? k3_vld : q2_vld));
    wire [LVL_W-1:0]  t2_lvl = from1 ? k1_lvl : (fromw ? w_lvl : (from3 ? k3_lvl : q2_lvl));
    wire [LQ_W-1:0]   t2_sz  = f_side ? s2_sz : q2_sz;
    wire cnt_t        t2_ct  = f_side ? s2_ct : q2_ct;

    // The step in RD against that level: at it, or in front of it.  Registered for its own cycle in WR.
    function automatic logic ahead(input logic side, input logic [LVL_W-1:0] l, o);
        return side ? (l < o) : (l > o);
    endfunction
    wire              eq2_n  = from1 ? (k1_vld && a_lvl == k1_lvl) : (fromw ? (a_lvl == w_lvl) :
                               (from3 ? (k3_vld && a_lvl == k3_lvl) : (q2_vld && a_lvl == q2_lvl)));
    wire              ah2_n  = from1 ? (!k1_vld || ahead(a_side, a_lvl, k1_lvl)) : (fromw ? ahead(a_side, a_lvl, w_lvl) :
                               (from3 ? (!k3_vld || ahead(a_side, a_lvl, k3_lvl)) :
                                        (!q2_vld || ahead(a_side, a_lvl, q2_lvl))));

    wire [31:0]       d_c    = part ? x_shs : a_delta;                       // what this step adds or removes
    wire              whole  = a_sub && !(part && x_ne);                     // the entire order goes
    // Meaningful only for an accepted message: then a removal always finds its level occupied, so it is never "better",
    // and "hit" on an empty side cannot matter because an add there is always "better".
    // Everything that decides is computed for both sources, _f: forwarded from WR (n_*), _c: cached (c1_*), and f_sym selects last.
    wire [LVL_W-1:0]  no_lvl   = a_side ? n_bid_lvl : n_ask_lvl;
    wire [TQ_W-1:0]   no_t     = a_side ? TQ_W'(n_bid_sz) : TQ_W'(n_ask_sz);
    // a_lvl against the best level, once per side and source ([0] bid, [1] ask: cached; [2] bid, [3] ask: from WR).  In halves of three bits, one LUT
    // each: Vivado builds a 6-bit magnitude compare as a ripple.  A side's own registers use its own compare, without a side select.
    localparam int HL = LVL_W / 2;
    wire [LVL_W-1:0]  s_lvl [0:3];
    wire [3:0]        s_vld = {n_ask_vld, n_bid_vld, ra1_vld, rb1_vld};
    wire [3:0]        s_one = {n_ask_ct.one, n_bid_ct.one, ra1_ct.one, rb1_ct.one};
    wire [3:0]        s_better, s_same, s_chg, s_gone;                       // s_chg: better or same, the best level changes
    assign s_lvl[0] = rb1_lvl;
    assign s_lvl[1] = ra1_lvl;
    assign s_lvl[2] = n_bid_lvl;
    assign s_lvl[3] = n_ask_lvl;
    for (genvar g = 0; g < 4; g++) begin : g_cmp
        (* keep = "true" *) wire hi_a = (g % 2 == 1) ? (a_lvl[LVL_W-1:HL] < s_lvl[g][LVL_W-1:HL]) : (a_lvl[LVL_W-1:HL] > s_lvl[g][LVL_W-1:HL]);
        (* keep = "true" *) wire lo_a = (g % 2 == 1) ? (a_lvl[HL-1:0] < s_lvl[g][HL-1:0]) : (a_lvl[HL-1:0] > s_lvl[g][HL-1:0]);
        (* keep = "true" *) wire hi_e = (a_lvl[LVL_W-1:HL] == s_lvl[g][LVL_W-1:HL]);
        (* keep = "true" *) wire lo_e = (a_lvl[HL-1:0] == s_lvl[g][HL-1:0]);
        assign s_better[g] = !s_vld[g] || hi_a || (hi_e && lo_a);
        assign s_same[g]   = hi_e && lo_e;
        assign s_chg[g]    = !s_vld[g] || hi_a || (hi_e && (lo_a || lo_e));
        assign s_gone[g]   = s_same[g] && whole && s_one[g];                 // it is the only order there
    end
    // the touched side
    wire              better_f = a_side ? s_better[3] : s_better[2], better_c = a_side ? s_better[1] : s_better[0];
    wire              gone_f   = a_side ? s_gone[3]   : s_gone[2],   gone_c   = a_side ? s_gone[1]   : s_gone[0];
    wire              chg_f    = a_side ? s_chg[3]    : s_chg[2],    chg_c    = a_side ? s_chg[1]    : s_chg[0];
    wire              hit      = f_sym ? (a_side ? s_same[3] : s_same[2]) : (a_side ? s_same[1] : s_same[0]);
    wire              better   = f_sym ? better_f : better_c;
    wire              gone     = f_sym ? gone_f : gone_c;

    wire              ord_c   = !a_sub || whole;                              // a whole order comes or goes
    // New best sizes.  One adder per side and source, each fed by a register or by the symbol multiplexer directly, so the 46-bit
    // carry chain has no select in front of it, and the sums meet in the last LUT (run 22: two selects before and two after).
    // keep: otherwise Vivado shares one adder behind a multiplexer again.
    function automatic logic [LQ_W-1:0] moved(input logic sub, input logic [LQ_W-1:0] q, input logic [31:0] d);
        return sub ? (q - LQ_W'(d)) : (q + LQ_W'(d));
    endfunction
    (* keep = "true" *) wire [LQ_W-1:0] upd_bc = moved(a_sub, rb1_sz,   d_c);     // bid, cached
    (* keep = "true" *) wire [LQ_W-1:0] upd_ac = moved(a_sub, ra1_sz,   d_c);     // ask, cached
    (* keep = "true" *) wire [LQ_W-1:0] upd_bf = moved(a_sub, n_bid_sz, d_c);     // bid, from WR
    (* keep = "true" *) wire [LQ_W-1:0] upd_af = moved(a_sub, n_ask_sz, d_c);     // ask, from WR
    // Which of them a side takes, one-hot.  Every select is one LUT behind better / gone / chg of the two sources, the data one more, and the
    // sums join in the last.  In an accepted step "better" and "gone" exclude each other: a removal finds its level occupied.
    wire              nq     = f_side && eq2 && !from3;                      // the second best is the level WR is just changing
    wire              b_uc   = !a_side && !f_sym && s_same[0] && s_vld[0] && !s_gone[0];   // it changes, cached
    wire              a_uc   =  a_side && !f_sym && s_same[1] && s_vld[1] && !s_gone[1];
    wire              b_uf   = !a_side &&  f_sym && s_same[2] && s_vld[2] && !s_gone[2];   // it changes, from WR
    wire              a_uf   =  a_side &&  f_sym && s_same[3] && s_vld[3] && !s_gone[3];
    (* keep = "true" *) wire b_old = a_side  || !(f_sym ? s_chg[2] : s_chg[0]);            // unchanged
    (* keep = "true" *) wire a_old = !a_side || !(f_sym ? s_chg[3] : s_chg[1]);
    (* keep = "true" *) wire b_new = !a_side && (f_sym ? s_better[2] : s_better[0]);       // the new order
    (* keep = "true" *) wire a_new =  a_side && (f_sym ? s_better[3] : s_better[1]);
    (* keep = "true" *) wire b_sec = !a_side && (f_sym ? s_gone[2] : s_gone[0]) && !nq;    // the second best
    (* keep = "true" *) wire a_sec =  a_side && (f_sym ? s_gone[3] : s_gone[1]) && !nq;
    wire              b_nq   = !a_side && f_sym && s_gone[2] && nq;                        // it takes over with the sum of WR
    wire              a_nq   =  a_side && f_sym && s_gone[3] && nq;
    wire [LQ_W-1:0]   t2_szr = from1 ? k1_sz : (fromw ? delta_x : (from3 ? k3_sz : q2_sz));    // t2_sz without the sum of WR
    wire [LQ_W-1:0]   old_b  = f_sym ? n_bid_sz : rb1_sz, old_a = f_sym ? n_ask_sz : ra1_sz;
    (* keep = "true" *) wire [LQ_W-1:0] rest_b = ({LQ_W{b_old}} & old_b) | ({LQ_W{b_new}} & LQ_W'(a_delta)) | ({LQ_W{b_sec}} & t2_szr);
    (* keep = "true" *) wire [LQ_W-1:0] rest_a = ({LQ_W{a_old}} & old_a) | ({LQ_W{a_new}} & LQ_W'(a_delta)) | ({LQ_W{a_sec}} & t2_szr);
    (* keep = "true" *) wire [LQ_W-1:0] late_b = ({LQ_W{b_uf}} & upd_bf) | ({LQ_W{b_nq}} & new_q);
    (* keep = "true" *) wire [LQ_W-1:0] late_a = ({LQ_W{a_uf}} & upd_af) | ({LQ_W{a_nq}} & new_q);

    // New size total, modulo 2^TQ_W.
    function automatic logic [TQ_W-1:0] moved_t(input logic sub, input logic [TQ_W-1:0] q, d);
        return sub ? (q - d) : (q + d);
    endfunction
    (* keep = "true" *) wire [TQ_W-1:0] upd_tc = moved_t(a_sub, c_tot[a_sym], TQ_W'(d_c));    // cached
    (* keep = "true" *) wire [TQ_W-1:0] upd_tf = moved_t(a_sub, n_tot, TQ_W'(d_c));           // from WR
    // Otherwise: opposite size + size of the new best.  d=1: one sum per candidate for the new best, from registers wherever there is one, and
    // the forwarding selects come after the carry chains (with them in front: -0.442 ns after synthesis).  If WR has just
    // put a new best in front of the old one, removing it again gives the total of before that step: k_tot, no adder at all.
    (* keep = "true" *) wire [TQ_W-1:0] tot_c = p1_t + (a_sub ? TQ_W'(q2_sz) : TQ_W'(a_delta));    // cached
    (* keep = "true" *) wire [TQ_W-1:0] tot_a = no_t + TQ_W'(a_delta);       // the new order
    (* keep = "true" *) wire [TQ_W-1:0] tot_x = no_t + TQ_W'(delta_x);       // the level WR is adding
    (* keep = "true" *) wire [TQ_W-1:0] tot_3 = no_t + TQ_W'(k3_sz);         // the old third
    (* keep = "true" *) wire [TQ_W-1:0] tot_2 = no_t + TQ_W'(q2_sz);         // the second best as it is stored, or as WR is changing it:
    (* keep = "true" *) wire [TQ_W-1:0] tot_w = w_sub ? (no_t + TQ_W'(lvl_rd) - TQ_W'(delta_x)) : (no_t + TQ_W'(lvl_rd) + TQ_W'(delta_x));
    logic [TQ_W-1:0]  k_tot;                                                 // total in front of the step in WR
    // One of them, picked by what WR is doing; then one-hot: new sum cached (tt_c), size changes (tt_uc, tt_uf), unchanged (tt_o), new
    // order (tt_a), second best takes over (tt_g).
    (* keep = "true" *) wire [TQ_W-1:0] tot_g = from1 ? k_tot : (fromw ? tot_x : (from3 ? tot_3 : (nq ? tot_w : tot_2)));
    wire              tt_c   = !f_sym && (better_c || gone_c);
    wire              tt_uc  = b_uc || a_uc;
    wire              tt_uf  = b_uf || a_uf;
    wire              tt_o   = f_sym ? !chg_f : !chg_c;
    wire              tt_a   = f_sym && better_f;
    wire              tt_g   = f_sym && gone_f;
    (* keep = "true" *) wire [TQ_W-1:0] tot_f = ({TQ_W{tt_o}} & tot) | ({TQ_W{tt_a}} & tot_a) | ({TQ_W{tt_g}} & tot_g);
    (* keep = "true" *) wire [TQ_W-1:0] tot_u = ({TQ_W{tt_uc}} & upd_tc) | ({TQ_W{tt_uf}} & upd_tf);
    // Level, valid bit and count of each side: the new order, the second best, or what was there.  "What was there" depends only on the
    // register's own side, so no side multiplexer is needed; the two selects of each side meet the data in the last LUT.
    wire              b_2nd = !a_side && (f_sym ? s_gone[2] : s_gone[0]);
    wire              a_2nd =  a_side && (f_sym ? s_gone[3] : s_gone[1]);
    wire              old_bv = f_sym ? n_bid_vld : rb1_vld,  old_av = f_sym ? n_ask_vld : ra1_vld;
    wire [LVL_W-1:0]  old_bl = f_sym ? n_bid_lvl : rb1_lvl,  old_al = f_sym ? n_ask_lvl : ra1_lvl;
    wire cnt_t        old_bc = f_sym ? n_bid_ct  : rb1_ct;
    wire cnt_t        old_ac = f_sym ? n_ask_ct  : ra1_ct;
    wire cnt_t        upd_bk = cnt_upd(old_bc, a_sub, ord_c && !a_side && hit);
    wire cnt_t        upd_ak = cnt_upd(old_ac, a_sub, ord_c &&  a_side && hit);

    // spread in ticks (signed) for each possible new best level
    function automatic logic signed [LVL_W:0] spread(input logic side, input logic [LVL_W-1:0] l, o);
        return side ? ($signed({1'b0, l}) - $signed({1'b0, o})) : ($signed({1'b0, o}) - $signed({1'b0, l}));
    endfunction
    // keep: without it Vivado shares one subtractor or adder behind a multiplexer, which puts the late selects first (run 14)
    (* keep = "true" *) wire signed [LVL_W:0] spr_21 = spread(a_side, k1_lvl, no_lvl);
    (* keep = "true" *) wire signed [LVL_W:0] spr_2w = spread(a_side, w_lvl,  no_lvl);
    (* keep = "true" *) wire signed [LVL_W:0] spr_23 = spread(a_side, k3_lvl, no_lvl);
    (* keep = "true" *) wire signed [LVL_W:0] spr_22 = spread(a_side, q2_lvl, no_lvl);
    (* keep = "true" *) wire signed [LVL_W:0] spr_fa = spread(a_side, a_lvl,  no_lvl);
    (* keep = "true" *) wire signed [LVL_W:0] spr_ca = spread(a_side, a_lvl,  p1_lvl);
    (* keep = "true" *) wire signed [LVL_W:0] spr_c2 = spread(a_side, q2_lvl, p1_lvl);
    (* keep = "true" *) wire signed [LVL_W:0] spr_c1 = spread(a_side, q1_lvl, p1_lvl);
    wire signed [LVL_W:0] spr_2  = from1 ? spr_21 : (fromw ? spr_2w : (from3 ? spr_23 : spr_22));
    wire signed [LVL_W:0] spr_f  = better_f ? spr_fa : (gone_f ? spr_2 : n_spr);     // unchanged: as it is
    wire signed [LVL_W:0] spr_c  = better_c ? spr_ca : (gone_c ? spr_c2 : spr_c1);

    logic w_new;                                           // WR: an add behind the best level
    always_ff @(posedge clk) begin
        n_bid_vld <= b_new || (b_2nd ? t2_vld : old_bv);
        n_bid_lvl <= b_new ? a_lvl : (b_2nd ? t2_lvl : old_bl);
        n_bid_sz  <= rest_b | late_b | ({LQ_W{b_uc}} & upd_bc);
        n_bid_ct  <= b_new ? CNT_ONE : (b_2nd ? t2_ct : upd_bk);
        n_ask_vld <= a_new || (a_2nd ? t2_vld : old_av);
        n_ask_lvl <= a_new ? a_lvl : (a_2nd ? t2_lvl : old_al);
        n_ask_sz  <= rest_a | late_a | ({LQ_W{a_uc}} & upd_ac);
        n_ask_ct  <= a_new ? CNT_ONE : (a_2nd ? t2_ct : upd_ak);
        w_ord     <= ord_c;
        n_tot     <= ({TQ_W{tt_c}} & tot_c) | tot_u | tot_f;
        n_spr     <= f_sym ? spr_f : spr_c;
        w_better  <= better;
        w_gone    <= gone;
        w_new     <= !a_sub && !better && !hit;
        in2       <= !a_sub && !better && !hit && ah2_n;
        eq2       <= eq2_n;
        if (rst) begin
            c1_vld <= '0;
        end else if (w_v) begin
            c1_vld[{w_sym, 1'b0}] <= n_bid_vld;
            c1_vld[{w_sym, 1'b1}] <= n_ask_vld;
        end
        if (w_v) begin
            c1_lvl[{w_sym, 1'b0}] <= n_bid_lvl;
            c1_lvl[{w_sym, 1'b1}] <= n_ask_lvl;
            c1_sz[{w_sym, 1'b0}]  <= n_bid_sz;
            c1_sz[{w_sym, 1'b1}]  <= n_ask_sz;
            c1_ct[{w_sym, 1'b0}]  <= n_bid_ct;
            c1_ct[{w_sym, 1'b1}]  <= n_ask_ct;
            c_tot[w_sym]          <= n_tot;
        end
    end

    // Second to fourth best of the side touched by the step in WR.  c1..c4, the mask and the level RAM still hold the
    // state before the step here.  A removal moves everything up by at most one place, so
    //   - the only level that has to be searched for is the fifth best: the best occupied one behind c4.  k_mask is the occupancy
    //     of the row in WR, so one encoder per direction serves all symbols;
    //   - a size is read from the RAM when its level moves from fourth to third, one move before an adder can need it.
    logic             c5_vld;
    logic [LVL_W-1:0] c5_lvl, c5_a, c5_b;
    logic [N_LVL-1:0] m5_a, m5_b;
    always_comb begin
        c5_a = '0;
        c5_b = '0;
        for (int i = 0; i < N_LVL; i++) begin
            m5_a[i] = k_mask[i] && (LVL_W'(i) > k4_lvl);
            m5_b[i] = k_mask[i] && (LVL_W'(i) < k4_lvl);
        end
        for (int i = N_LVL-1; i >= 0; i--) if (m5_a[i]) c5_a = LVL_W'(i);      // asks: lowest
        for (int i = 0; i < N_LVL; i++)    if (m5_b[i]) c5_b = LVL_W'(i);      // bids: highest
        c5_vld = k4_vld && (w_side ? (|m5_a) : (|m5_b));
        c5_lvl = w_side ? c5_a : c5_b;
    end

    // An add behind the second best level: at c3 or c4 (only sizes change), or a new level there.  A removal that empties
    // a level finds it among the valid ones, or up2 is set anyway, so a stale level in an invalid entry does no harm.
    wire              eq3    = (w_lvl == k3_lvl);
    wire              eq4    = (w_lvl == k4_lvl);
    wire              w_low  = w_new && !in2 && !eq2;
    wire              in3    = w_low && (!k3_vld || ahead(w_side, w_lvl, k3_lvl));
    wire              in4    = w_low && !in3 && !eq3 && (!k4_vld || ahead(w_side, w_lvl, k4_lvl));
    assign            up2    = w_gone || (eq2 && !lvl_nz);                   // third moves up to second
    wire              up3    = up2 || (eq3 && !lvl_nz);                      // fourth moves up to third
    wire              up4    = up3 || (eq4 && !lvl_nz);                      // fifth moves up to fourth
    wire              down3  = w_better || in2;                              // second moves down to third
    wire              down4  = down3 || in3;                                 // third moves down to fourth
    logic             s2_vld, s3_vld, s4_vld;                                // s3, s4: without the moves up, selected below
    logic [LVL_W-1:0] s2_lvl, s3_lvl, s4_lvl;
    logic [LQ_W-1:0]  s3_sz;
    cnt_t             s3_ct;
    always_comb begin
        if (w_better)  begin s2_vld = k1_vld; s2_lvl = k1_lvl; s2_sz = k1_sz; end
        else if (in2)  begin s2_vld = 1'b1;   s2_lvl = w_lvl;  s2_sz = delta_x;     end
        else if (up2)  begin s2_vld = k3_vld; s2_lvl = k3_lvl; s2_sz = k3_sz; end
        else           begin s2_vld = k2_vld; s2_lvl = k2_lvl; s2_sz = eq2 ? new_q : k2_sz; end
        if (down3)     begin s3_vld = k2_vld; s3_lvl = k2_lvl; s3_sz = k2_sz; end
        else if (in3)  begin s3_vld = 1'b1;   s3_lvl = w_lvl;  s3_sz = delta_x;     end
        else           begin s3_vld = k3_vld; s3_lvl = k3_lvl; s3_sz = eq3 ? new_q : k3_sz; end
        s2_ct = w_better ? k1_ct : (in2 ? CNT_ONE : (up2 ? k3_ct : (eq2 ? new_ct : k2_ct)));      // the counts go with the sizes
        s3_ct = down3    ? k2_ct : (in3 ? CNT_ONE : (eq3 ? new_ct : k3_ct));
        if (down4)     begin s4_vld = k3_vld; s4_lvl = k3_lvl; end
        else if (in4)  begin s4_vld = 1'b1;   s4_lvl = w_lvl;  end
        else           begin s4_vld = k4_vld; s4_lvl = k4_lvl; end
    end
    // the row after the step in WR: to the cache, and to the step in RD if that touches the same side
    wire              u3_vld = up3 ? k4_vld : s3_vld;
    wire [LVL_W-1:0]  u3_lvl = up3 ? k4_lvl : s3_lvl;
    wire              u4_vld = up4 ? c5_vld : s4_vld;
    wire [LVL_W-1:0]  u4_lvl = up4 ? c5_lvl : s4_lvl;
    logic [N_LVL-1:0] u_mask;
    always_comb begin
        u_mask        = k_mask;
        u_mask[w_lvl] = lvl_nz;
    end
    always_ff @(posedge clk) begin
        k1_vld <= t1_vld;
        k1_lvl <= t1_lvl;
        k1_sz  <= t1_sz;
        k1_ct  <= t1_ct;
        k_tot  <= tot;
        k2_vld <= t2_vld;
        k2_lvl <= t2_lvl;
        k2_sz  <= t2_sz;
        k2_ct  <= t2_ct;
        k3_vld <= f_side ? u3_vld : q3_vld;
        k3_lvl <= f_side ? u3_lvl : q3_lvl;
        k3_sz  <= f_side ? (up3 ? bk_s4[t_ix] : s3_sz) : (a_side ? ra3_sz : rb3_sz);      // f_side: t_ix is the row in WR
        k3_ct  <= f_side ? (up3 ? bc_s4[t_ix] : s3_ct) : c3_ct[t_ix];
        k4_vld <= f_side ? u4_vld : q4_vld;
        k4_lvl <= f_side ? u4_lvl : q4_lvl;
        k_mask <= f_side ? u_mask : (a_side ? ra_mask : rb_mask);
    end
    for (genvar g = 0; g < 2*N_SYM; g++) begin : g_c234
        wire wr = w_v && w_row[g];
        always_ff @(posedge clk) begin
            if (rst) begin
                c2_vld[g] <= 1'b0;
                c3_vld[g] <= 1'b0;
                c4_vld[g] <= 1'b0;
            end else if (wr) begin
                c2_vld[g] <= s2_vld;
                c3_vld[g] <= u3_vld;
                c4_vld[g] <= u4_vld;
            end
            if (wr) begin
                c2_lvl[g] <= s2_lvl;
                c2_sz[g]  <= s2_sz;
                c2_ct[g]  <= s2_ct;
                c3_lvl[g] <= u3_lvl;
                c3_sz[g]  <= up3 ? bk_s4[g]  : s3_sz;
                c3_ct[g]  <= up3 ? bc_s4[g]  : s3_ct;
                c4_lvl[g] <= u4_lvl;
            end
        end
    end

    // ------------------------------------------------ trigger threshold and price collar (level domain)
    // One bit per stock and level each: is the price of this level at or below cfg_buy_px, and is it inside the collar?  One walk over all stocks and
    // levels keeps them up to date, one level per cycle, so a changed setting is in force after at most two walks (2*N_SYM*N_LVL cycles and a few).
    // The sweep after a reset is at least that long.  A finished row of a stock goes into distributed RAM.  RD reads the row of its stock into registers,
    // so WR has only a level to select, as with one threshold for all stocks.
    logic [SYM_W+LVL_W-1:0] wk, wk1, wk2;                  // {stock, level}
    logic [32:0]            wk_px, wk_px1;                 // price of that level; bit 32: it does not exist
    logic [31:0]            wk_buy, wk_lo, wk_hi;
    logic                   wk_thr, wk_ge, wk_le;
    logic [N_LVL-1:0]       row_thr, row_col;              // the row that is being put together
    logic [N_LVL-1:0]       w_thr, w_col;                  // the row of the stock in WR
    (* ram_style = "distributed" *) logic [2*N_LVL-1:0] lim_mem [0:N_SYM-1];              // {collar, threshold}
    initial for (int i = 0; i < N_SYM; i++) lim_mem[i] = '0;
    wire [SYM_W-1:0]        wk_s   = wk[LVL_W +: SYM_W];
    wire                    wk_end = &wk[LVL_W-1:0];
    logic                   row_done;
    logic [SYM_W-1:0]       row_s;
    always_ff @(posedge clk) begin
        if (rst) begin
            wk       <= '0;
            wk_px    <= {1'b0, cfg_base_px[31:0]};
        end else begin
            wk       <= wk + 1'b1;
            wk_px    <= wk_end ? {1'b0, cfg_base_px[32*(SYM_W'(wk_s + 1'b1)) +: 32]} : wk_px + 33'(TICK);
        end
        wk1    <= wk;
        wk_px1 <= wk_px;
        wk_buy <= cfg_buy_px[32*wk_s +: 32];
        wk_lo  <= cfg_col_lo[32*wk_s +: 32];
        wk_hi  <= cfg_col_hi[32*wk_s +: 32];
        wk2    <= wk1;
        wk_thr <= (wk_px1 <= {1'b0, wk_buy});
        wk_ge  <= (wk_px1 >= {1'b0, wk_lo});
        wk_le  <= (wk_px1 <= {1'b0, wk_hi});
        row_thr[wk2[LVL_W-1:0]] <= wk_thr;
        row_col[wk2[LVL_W-1:0]] <= wk_ge && wk_le;
        row_done <= &wk2[LVL_W-1:0];
        row_s    <= wk2[LVL_W +: SYM_W];
        if (row_done) lim_mem[row_s] <= {row_col, row_thr};
        {w_col, w_thr} <= lim_mem[a_sym];
    end

    // ------------------------------------------------------------------ microprice test (WR)
    //   micro = (bid_px*ask_sz + ask_px*bid_sz) / (bid_sz + ask_sz)
    //   ask_px - micro <= E/16 tick   <=>   16*S*A <= E*T      S = spread in ticks, A = ask size, T = bid + ask size
    // Cross-multiplied, so there is nothing to divide or approximate.  Evaluated as the sign of
    //   Z = 16*S*A + E*(~T) + (E-1)  =  16*S*A - E*T - 1
    // S has 5 bits and E 4, i.e. 9 partial products: three LUT6-sized 3:2 compressors (each needs 6 inputs per bit,
    // AND gates included), one 6:3 compressor, one ternary add.  E-1 goes into the empty low bits of the first row.
    localparam int ZW = SIG_QW + 11;
    typedef logic [ZW-1:0] z_t;
    function automatic z_t maj3(input z_t a, b, c);
        return ((a & b) | (a & c) | (b & c)) << 1;
    endfunction
    logic       en_q, sig_en_q, x_guard_q;
    logic       w_on;                                      // the stock in WR trades, and orders are enabled
    logic [3:0] edge_q, edge_m1_q;
    always_ff @(posedge clk) begin
        en_q      <= cfg_en;
        w_on      <= en_q && trading[a_sym];
        sig_en_q  <= cfg_sig_en;
        x_guard_q <= cfg_x_guard;
        edge_q    <= cfg_sig_edge;
        edge_m1_q <= cfg_sig_edge - 4'd1;
    end
    z_t z_a, z_nt, z1, z2, z3, z4, z5, z6, z_s, z_c, z_d;
    /* verilator lint_off UNUSEDSIGNAL */
    z_t z_sum;                                             // only the sign is used
    /* verilator lint_on UNUSEDSIGNAL */
    logic [2:0] z_n;
    always_comb begin
        z_a  = z_t'(n_ask_sz[SIG_QW-1:0]);
        z_nt = ~z_t'(n_tot[SIG_QW-1:0]);
        z1 = ({ZW{n_spr[0]}} & (z_a << 4)) ^ ({ZW{n_spr[1]}} & (z_a << 5)) ^ ({ZW{n_spr[2]}} & (z_a << 6));
        z2 = maj3({ZW{n_spr[0]}} & (z_a << 4), {ZW{n_spr[1]}} & (z_a << 5), {ZW{n_spr[2]}} & (z_a << 6));
        z1[3:0] = edge_m1_q;
        z3 = ({ZW{edge_q[0]}} & z_nt) ^ ({ZW{edge_q[1]}} & (z_nt << 1)) ^ ({ZW{edge_q[2]}} & (z_nt << 2));
        z4 = maj3({ZW{edge_q[0]}} & z_nt, {ZW{edge_q[1]}} & (z_nt << 1), {ZW{edge_q[2]}} & (z_nt << 2));
        z5 = ({ZW{n_spr[3]}} & (z_a << 7)) ^ ({ZW{n_spr[4]}} & (z_a << 8)) ^ ({ZW{edge_q[3]}} & (z_nt << 3));
        z6 = maj3({ZW{n_spr[3]}} & (z_a << 7), {ZW{n_spr[4]}} & (z_a << 8), {ZW{edge_q[3]}} & (z_nt << 3));
        for (int i = 0; i < ZW; i++) begin
            z_n = 3'(z1[i]) + 3'(z2[i]) + 3'(z3[i]) + 3'(z4[i]) + 3'(z5[i]) + 3'(z6[i]);
            {z_d[i], z_c[i], z_s[i]} = z_n;
        end
        z_sum = z_s + (z_c << 1) + (z_d << 2);
    end
    // no signal: one side empty, locked or crossed, spread over 31 ticks, sizes over the limit.  (E = 0 needs no check:
    // then Z = 16*S*A + 15, which is never negative.)
    wire sig_usable = n_bid_vld && (n_spr[LVL_W:5] == '0) && (n_spr[4:0] != 5'd0) &&
                      (n_bid_sz[LQ_W-1:SIG_QW] == '0) && (n_ask_sz[LQ_W-1:SIG_QW] == '0);
    // The sign of Z is the last thing to arrive, so the trigger condition is kept as  c_px | (c_sig & sign).
    wire crossed    = n_bid_vld && n_ask_vld && (n_spr[LVL_W] || n_spr == '0);        // or locked
    wire px_ok      = w_on && n_ask_vld && w_thr[n_ask_lvl] && !(x_guard_q && crossed);
    wire c_px       = px_ok && !sig_en_q;                  // price-only mode
    wire c_sig      = px_ok &&  sig_en_q && sig_usable;    // the microprice decides
    wire z_neg      = z_sum[ZW-1];

    // ------------------------------------------------------------------ pre-trade risk gate
    // Every limit is reduced to one registered bit before the decision, so the gate only adds an AND to WR.
    // Exposure: a symbol can fire again two cycles after it fired (off in between), and ord_valid is only registered
    // in the cycle between.  So the test for the NEXT order includes the order that is just being added:
    //   exposure + (sent now ? qty : 0) + qty <= limit, evaluated as one three-operand sum against limit - qty.
    logic             qty_bad_q;
    logic [N_SYM-1:0] exp_ok, exp_clr_q;
    logic [31:0]      exposure [0:N_SYM-1];
    // Shares come back (rel_*).  They are taken off one cycle after they have arrived, and exp_ok sees the lower value another cycle later: never too early, and the compare in
    // front of exp_ok gets no fourth operand.
    // A clear starts to count again from 0.  An order from before it is not in the new count, so its shares must not come off it: every clear starts a new epoch, an order
    // takes the number of its epoch along, and a release from another epoch is ignored.  The number never comes round: it stops at the last one, 2^EP_W - 1, and orders of that
    // epoch give nothing back.  After so many clears of one stock without a reset only the host's clears bring its exposure down: too strict, never too loose.
    logic             rl_v;
    logic [SYM_W-1:0] rl_sym;
    logic [EP_W-1:0]  rl_ep;
    logic [19:0]      rl_sh;
    logic [N_SYM-1:0][EP_W-1:0] ep_now;                         // epoch in this cycle, a clear in this very cycle included
    always_ff @(posedge clk) begin
        rl_v <= rel_valid && !rst;                          // rel_ep is not looked at here: with two clocks it comes out of a FIFO's memory, and only flops with an enable may see that
        if (rel_valid) begin
            rl_sym <= rel_sym; rl_ep <= rel_ep; rl_sh <= rel_sh;
        end
    end
    assign ord_ep = ep_now[ord_sym[SYM_W-1:0]];
    logic signed [33:0] exp_room;                          // limit - qty (negative: not even one order fits)
    always_ff @(posedge clk) begin
        qty_bad_q <= (cfg_qty == 32'd0) || (cfg_qty > cfg_max_qty);
        exp_clr_q <= exp_clr;
        exp_room  <= $signed({2'b00, cfg_max_exp}) - $signed({2'b00, cfg_qty});
    end
    for (genvar i = 0; i < N_SYM; i++) begin : g_exp
        wire        clr  = exp_clr[i] && !exp_clr_q[i];
        wire        sent = ord_valid && ord_sym == 16'(i);
        wire [31:0] base = clr  ? 32'd0   : exposure[i];
        wire [31:0] inc  = sent ? cfg_qty : 32'd0;
        logic [EP_W-1:0] ep_q;
        logic       last_q;                                 // ep_q is the last number
        wire        back = rl_v && !last_q && rl_sym == SYM_W'(i) && rl_ep == ep_q && !clr;
        wire [31:0] dec  = back ? 32'(rl_sh) : 32'd0;
        assign ep_now[i] = ep_q + EP_W'(clr && !last_q);
        always_ff @(posedge clk) begin
            ep_q   <= rst ? '0 : ep_now[i];
            last_q <= !rst && ep_now[i] == '1;
        end
        always_ff @(posedge clk) begin
            exp_ok[i] <= ($signed({2'b00, base}) + $signed({2'b00, inc}) <= exp_room);
            if (rst) exposure[i] <= '0;
            else     exposure[i] <= base + inc - dec;
`ifndef SYNTHESIS
            if (!rst && back && exposure[i] < 32'(rl_sh)) $fatal(1, "mdp_itch_book: more shares come back than were sent");
`endif
        end
    end
    wire [3:0] rj_c = {kill, !exp_ok[w_sym], !w_col[n_ask_lvl], qty_bad_q};

    // ------------------------------------------------------------------ fire decision
    // fired[s] = the condition was true after the last update of s, so an order needs a false -> true change.  It is set
    // also when the risk gate refuses the order: a blocked trigger must not fire later.  An update during a halt clears it, so the first one after
    // the halt can fire.
    // Everything except z_neg is combined first and kept that way: one LUT between the sign and each register (run 08
    // had four in series, -0.423 ns at 250 MHz).
    logic [N_SYM-1:0] fired;
    wire fin   = w_v && !w_half;                            // last step of an accepted message
    wire armed = fin && !fired[w_sym];
    wire pass  = (rj_c == 4'd0);
    (* keep = "true" *) wire go_px   = armed &&  pass && c_px;
    (* keep = "true" *) wire go_sig  = armed &&  pass && c_sig;
    (* keep = "true" *) wire rej_px  = armed && !pass && c_px;
    (* keep = "true" *) wire rej_sig = armed && !pass && c_sig;
    (* keep = "true" *) wire cond_px  = c_px;
    (* keep = "true" *) wire cond_sig = c_sig;
    (* keep = "true" *) logic [N_SYM-1:0] fin_sym;
    always_comb for (int i = 0; i < N_SYM; i++) fin_sym[i] = fin && (w_sym == SYM_W'(i));
    assign fire_px  = go_px;
    assign fire_sig = go_sig;
    assign fire_neg = z_neg;
    always_ff @(posedge clk) begin
        if (rst) begin
            ord_valid <= 1'b0;
            rej_valid <= 1'b0;
            fired     <= '0;
        end else begin
            ord_valid <= go_px  || (go_sig  && z_neg);
            rej_valid <= rej_px || (rej_sig && z_neg);
            for (int i = 0; i < N_SYM; i++) if (fin_sym[i]) fired[i] <= cond_px || (cond_sig && z_neg);
        end
    end


    logic [3:0]       drop_reas_q;
    logic             drop_dup_q;
    assign drop_reason = drop_dup_q ? R_DUP_REF : drop_reas_q;

    // top-of-book tap: registered levels, price formed on the way out
    logic [31:0]      w_base;                               // window of the stock in WR
    logic             tb_bid_vld_q, tb_ask_vld_q;
    logic [LVL_W-1:0] tb_bid_lvl_q, tb_ask_lvl_q;
    assign tob_bid_vld = tb_bid_vld_q;
    assign tob_ask_vld = tb_ask_vld_q;
    assign tob_bid_px  = tb_bid_vld_q ? (ord_base + 32'(tb_bid_lvl_q) * 32'(TICK)) : 32'd0;
    assign tob_ask_px  = tb_ask_vld_q ? (ord_base + 32'(tb_ask_lvl_q) * 32'(TICK)) : 32'd0;

    // --------------------------------------------------------------- pipeline registers and results
    always_ff @(posedge clk) begin
        if (accept) begin
            raw     <= in_data;
            raw_len <= in_len;
            raw_ts  <= in_ts;
            dx_u    <= (in_data[287:280] == 8'h55) && (in_len == 16'd35);   // a malformed U is dropped in one slot
        end
        // RD -> WR
        w_idx   <= a_idx;
        w_way   <= a_way;
        w_ent   <= a_ent;
        w_sym   <= a_sym;
        w_side  <= a_side;
        for (int i = 0; i < 2*N_SYM; i++) w_row[i] <= (t_ix == (SYM_W+1)'(i));
        w_lvl   <= a_lvl;
        w_sub   <= a_sub;
        w_delta <= d_c;
        w_half  <= t_rep && !a_ph && !dec_drop;
        w_ts    <= a_ts;
        w_base  <= base_q[a_sym];
        // results
        drop_reas_q  <= len_ok ? dec_reason : R_BAD_LEN;
        drop_dup_q   <= len_ok && dec_new && tag_new;       // block RAM -> 52-bit compare ends here
        tob_sym      <= 16'(w_sym);
        tb_bid_vld_q <= n_bid_vld;
        tb_bid_lvl_q <= n_bid_lvl;
        tb_ask_vld_q <= n_ask_vld;
        tb_ask_lvl_q <= n_ask_lvl;
        ord_sym      <= 16'(w_sym);
        ord_lvl      <= n_ask_lvl;
        ord_base     <= w_base;                              // also for the top-of-book tap: its registers are written every cycle, like these
        ord_qty      <= cfg_qty;
        ord_ts       <= w_ts;
        rej_sym      <= 16'(w_sym);
        rej_reason   <= rj_c;
        if (rst) begin
            init_busy  <= 1'b1;
            init_cnt   <= '0;
            dx_v       <= 1'b0;
            dx_ph      <= 1'b0;
            a_v        <= 1'b0;
            a_ph       <= 1'b0;
            w_v        <= 1'b0;
            drop_valid <= 1'b0;
            ign_valid  <= 1'b0;
            tob_valid  <= 1'b0;
            for (int i = 0; i < 2*N_SYM; i++) mask[i] <= '0;
        end else begin
            if (init_busy) begin
                init_cnt <= init_cnt + 1'b1;
                if (&init_cnt) init_busy <= 1'b0;
            end
            dx_v       <= accept || dx_first;
            dx_ph      <= dx_first;
            a_v        <= dx_v;
            a_ph       <= dx_ph;
            w_v        <= a_ok;
            ign_valid  <= a_v && !a_ph && t_ign;
            drop_valid <= a_v && !a_ph && !t_ign && (!len_ok || dec_drop);
            tob_valid  <= w_v && !w_half;
            for (int i = 0; i < 2*N_SYM; i++) if (w_v && w_row[i]) mask[i][w_lvl] <= lvl_nz;
        end
    end

`ifdef MDP_CDC_SIM
    // The same aperture as in mdp_sync2, for the one block RAM address that comes from another clock domain.
    real ck_t_addr = -1.0e12;
    always @(ord_raddr) ck_t_addr = $realtime;
    always @(posedge clk)
        if (!rst && ord_rd_en && ($realtime - ck_t_addr) < 1000.0) $fatal(1, "mdp_itch_book: order table enabled while its address changes");
`endif
`ifndef SYNTHESIS
    // No order, sent or refused, for a stock that does not trade.  The state is kept a second time, with a plain compare and one cycle later, when the
    // step behind the message is in WR: an order that is reported now was decided one cycle ago.  The two must agree in every cycle, or a stock would
    // stay halted, or trade, without an order that shows it.
    logic [1:0]       ck_ta;
    logic [71:0]      ck_ta1, ck_ta2;
    logic [N_SYM-1:0] ck_trading, ck_state;
    logic             ck_cmp;
    always_ff @(posedge clk) begin
        ck_ta  <= rst ? 2'b00 : {ck_ta[0], dx_v && !dx_ph && r_type == "H" && raw_len == 16'd25};
        ck_ta1 <= raw[199:128];
        ck_ta2 <= ck_ta1;
        for (int i = 0; i < N_SYM; i++)
            if (rst) ck_trading[i] <= cfg_trading[i];
            else if (ck_ta[1] && ck_ta2[71:8] == cfg_watch[64*i +: 64]) ck_trading[i] <= (ck_ta2[7:0] == "T");
        ck_state <= trading;
        ck_cmp   <= !rst;
        if (!rst && ck_cmp && ck_state !== ck_trading) $fatal(1, "mdp_itch_book: the trading state is not what the last Trading Action said");
        if (!rst && ((ord_valid && !ck_trading[ord_sym[SYM_W-1:0]]) || (rej_valid && !ck_trading[rej_sym[SYM_W-1:0]])))
            $fatal(1, "mdp_itch_book: an order for a stock that does not trade");
    end
    // Applied or reported as dropped, never neither, and both only for a replace whose old order goes alone.
    always_ff @(posedge clk) if (!rst && a_v && !a_ph && !t_ign)
        if (a_ok !== (len_ok && (!dec_drop || (t_rep && e_hit)))) $fatal(1, "mdp_itch_book: what is done and what is reported disagree");
    // The order table.  In WR all steps in front have been written, so the RAM itself can be asked: a new order goes to a free place of its set, and no
    // other place there has its key; an order that changes or goes is the one stored in that place.
    for (genvar w = 0; w < N_WAY; w++) begin : g_ord
        wire [TAG_W:0] ck_o = g_way[w].ord_mem[w_idx][OW-1 -: TAG_W+1];                 // {vld, tag}
        always_ff @(posedge clk) if (!rst && w_v) begin
            if (!w_sub && ck_o[TAG_W] && (w_way == WAY_W'(w) || ck_o[KEY_W-1:0] == w_ent.tag[KEY_W-1:0]))
                $fatal(1, "mdp_itch_book: a new order on top of another one, or next to one with its key");
            if (w_sub && w_way == WAY_W'(w) && ck_o != {1'b1, w_ent.tag})
                $fatal(1, "mdp_itch_book: the order that changes is not in the place that is written");
        end
    end
    // Occupancy bit == (level total != 0), for what is STORED, on every level and not only on the one just written: one level of
    // all rows per cycle, so the whole book every N_LVL cycles, and the written level in the cycle after the write.
    // Both sides change at the same edge, so this holds in every cycle once the RAMs are cleared.
    logic [LVL_W-1:0] ck_lvl, ck_wl;
    logic             ck_run;
    always_ff @(posedge clk) begin
        ck_run <= !rst && !init_busy;
        ck_lvl <= rst ? '0 : ck_lvl + 1'b1;
        ck_wl  <= w_lvl;
    end
    for (genvar g = 0; g < 2*N_SYM; g++) begin : g_occ
        always_ff @(posedge clk) if (!rst && ck_run) begin
            if (mask[g][ck_lvl] !== (g_bank[g].mem[ck_lvl] != '0))
                $fatal(1, "mdp_itch_book: occupancy bit of side %0d level %0d does not match its total", g, ck_lvl);
            if (mask[g][ck_wl] !== (g_bank[g].mem[ck_wl] != '0))
                $fatal(1, "mdp_itch_book: occupancy bit of side %0d level %0d is wrong after a write", g, ck_wl);
            if (g_bank[g].cmem[ck_lvl][OC_W] !== (g_bank[g].cmem[ck_lvl][OC_W-1:0] == OC_W'(1)))
                $fatal(1, "mdp_itch_book: order count of side %0d level %0d is inconsistent", g, ck_lvl);
        end
    end
    // The caches must equal what the occupancy bits and the level RAM say, checked in the cycle after every write.
    function automatic logic [LVL_W:0] best_of(input logic [N_LVL-1:0] m, input logic side);
        best_of = '0;
        for (int i = 0; i < N_LVL; i++)
            if (m[i] && (!side || !best_of[LVL_W])) best_of = {1'b1, LVL_W'(i)};
    endfunction
    for (genvar g = 0; g < 2*N_SYM; g++) begin : g_ck       // (as one always_comb loop, Icarus 12 emits a broken netlist)
        wire [LVL_W:0]   e1 = best_of(mask[g], g[0]);
        wire [N_LVL-1:0] m2 = mask[g] & ~(N_LVL'(1) << e1[LVL_W-1:0]);
        wire [LVL_W:0]   e2 = best_of(m2, g[0]);
        wire [N_LVL-1:0] m3 = m2 & ~(N_LVL'(1) << e2[LVL_W-1:0]);
        wire [LVL_W:0]   e3 = best_of(m3, g[0]);
        wire [N_LVL-1:0] m4 = m3 & ~(N_LVL'(1) << e3[LVL_W-1:0]);
        wire [LVL_W:0]   e4 = best_of(m4, g[0]);
        always_ff @(posedge clk) if (!rst && !init_busy && l_v) begin
            if (c1_vld[g] !== e1[LVL_W] || (e1[LVL_W] && (c1_lvl[g] !== e1[LVL_W-1:0] ||
                c1_sz[g] !== g_bank[g].mem[e1[LVL_W-1:0]] || c1_ct[g] !== g_bank[g].cmem[e1[LVL_W-1:0]] || c1_sz[g] === '0)))
                $fatal(1, "mdp_itch_book: cached best of side %0d is wrong", g);
            if (c2_vld[g] !== e2[LVL_W] || (e2[LVL_W] && (c2_lvl[g] !== e2[LVL_W-1:0] || c2_sz[g] !== g_bank[g].mem[e2[LVL_W-1:0]] || c2_ct[g] !== g_bank[g].cmem[e2[LVL_W-1:0]])))
                $fatal(1, "mdp_itch_book: cached second best of side %0d is wrong", g);
            if (c3_vld[g] !== e3[LVL_W] || (e3[LVL_W] && (c3_lvl[g] !== e3[LVL_W-1:0] || c3_sz[g] !== g_bank[g].mem[e3[LVL_W-1:0]] || c3_ct[g] !== g_bank[g].cmem[e3[LVL_W-1:0]])))
                $fatal(1, "mdp_itch_book: cached third best of side %0d is wrong", g);
            if (c4_vld[g] !== e4[LVL_W] || (e4[LVL_W] && c4_lvl[g] !== e4[LVL_W-1:0]))
                $fatal(1, "mdp_itch_book: cached fourth best of side %0d is wrong", g);
        end
    end
    // The row handed from RD to WR must be the cached one, whatever the step in front did to it.
    wire [SYM_W:0] ck_ix = {w_sym, w_side};
    always_ff @(posedge clk) if (!rst && w_v) begin
        if ({k1_vld, k2_vld, k3_vld, k4_vld} !== {c1_vld[ck_ix], c2_vld[ck_ix], c3_vld[ck_ix], c4_vld[ck_ix]} || k_mask !== mask[ck_ix] ||
            (k1_vld && (k1_lvl !== c1_lvl[ck_ix] || k1_sz !== c1_sz[ck_ix])) || (k2_vld && (k2_lvl !== c2_lvl[ck_ix] || k2_sz !== c2_sz[ck_ix])) ||
            (k3_vld && (k3_lvl !== c3_lvl[ck_ix] || k3_sz !== c3_sz[ck_ix] || k3_ct !== c3_ct[ck_ix])) ||
            (k1_vld && k1_ct !== c1_ct[ck_ix]) || (k2_vld && k2_ct !== c2_ct[ck_ix]) || (k4_vld && k4_lvl !== c4_lvl[ck_ix]))
            $fatal(1, "mdp_itch_book: the row in WR is not the cached row");
        if (lvl_nz !== (new_q != '0) || new_ct.one !== (new_ct.n == OC_W'(1))) $fatal(1, "mdp_itch_book: order count and level total disagree");
        if (w_row !== (2*N_SYM)'(1) << ck_ix) $fatal(1, "mdp_itch_book: wrong row selected for writing");
    end
    always_ff @(posedge clk)
        if (!rst && w_v && sig_usable && n_ask_vld && z_neg && ({1'b0, n_bid_sz} + {1'b0, n_ask_sz} >= (LQ_W+1)'(1) << SIG_QW))
            $fatal(1, "mdp_itch_book: microprice signal although the size total is over its limit");
    always_ff @(posedge clk)
        if (!rst && w_v && n_bid_vld && n_ask_vld && n_spr !== {1'b0, n_ask_lvl} - {1'b0, n_bid_lvl})
            $fatal(1, "mdp_itch_book: spread is wrong");
    always_ff @(posedge clk)
        if (!rst && !init_busy && l_v)
            for (int i = 0; i < N_SYM; i++)
                if (c1_vld[2*i] && c1_vld[2*i+1] && c_tot[i] !== TQ_W'(c1_sz[2*i]) + TQ_W'(c1_sz[2*i+1]))
                    $fatal(1, "mdp_itch_book: cached size total of symbol %0d is wrong", i);
`endif
endmodule

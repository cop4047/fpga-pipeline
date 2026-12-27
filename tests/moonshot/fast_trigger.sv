// Shadow trigger (experiment, simulation only, not synthesised).  It decides in the cycle in which the book takes the message, for a
// message alone in its packet the FIRST cycle after the beat with its last byte, and is compared with what mdp_itch_book decides
// 3 (A, F) or 4 (U) cycles later.  It drives nothing.
//
// The messages of one packet reach the book one per cycle, because all of them wait for the packet's checksum.  What the one or two in
// front change can only be seen when they are in WR.  So while one of them is still in DX or RD, the decision comes two cycles later, one
// (A, F) or two (U) before the book's.  It then has to count an order that is only just being sent, too (exp_ok).
//
// Claim under test, for the price-only trigger (cfg_sig_en = 0):
//   fired[s] always equals "the best ask of s is at or below the threshold".  So an order needs a message that puts a sell
//   order at or below the threshold while no other is there: an accepted sell Add, or a Replace of a sell order.  The new best
//   ask is then that message's own price.  Neither the level totals nor the best-price logic are needed for the decision:
//   the message, one bit per symbol and one or two sets of the order table are enough.
// Not true for the first message of a stock after cfg_en or the threshold has changed over a filled book: `fired` is out of date
// until then (`make enable`).  The same goes for the first one after a halt, and during a halt there is no order at all: this experiment
// knows no halts, so it is only right for a feed without them.  A real version has to leave these decisions to the book.
//
// Everything used here is in a register in that cycle, or is forwarded from the book's WR stage.  The table lookups would have to be
// issued earlier than today: the reference of an A, F or U is complete 16 or more bytes before the message ends, the new
// reference of a U 8 bytes before.
// BREAK plants one fault, to show that the comparison notices it:
//   1 no forwarding of `fired`   2 no room for the order ignored   3 side ignored   4 no forwarding of the table entry
module fast_trigger #(
    parameter int SYM_W = 3, LVL_W = 6, ORD_AW = 12, WAY_W = 2, KEY_W = 12, TICK = 100,
    localparam int TAG_W = 64 - ORD_AW, N_SYM = 1 << SYM_W, N_LVL = 1 << LVL_W, N_WAY = 1 << WAY_W, EW = 1 + TAG_W + SYM_W + 1
) (
    input  logic               clk, rst,
    input  logic [2:0]         BREAK,
    input  logic               v_in,         // the book takes a message
    input  logic [15:0]        len_in,
    input  logic [287:0]       m_in,         // first 36 bytes, byte 0 on top
    input  logic               en,
    input  logic [N_SYM*32-1:0] base_px,     // stock i at [32*i +: 32]
    input  logic [N_SYM*64-1:0] watch,
    input  logic [2*N_LVL-1:0] lim [0:N_SYM-1],       // per stock: {level is inside the collar, level is at or below the threshold}
    input  logic [N_SYM-1:0]   fired, exp_ok,
    input  logic               kill, qty_bad,
    // the sets of the first and the second reference in the order table, {valid, tag, symbol, side} of every place
    output logic [ORD_AW-1:0]  idx1, idx2,
    input  logic [N_WAY-1:0][EW-1:0] set1, set2,
    // WR stage of the book: the write that is only just happening, and the state bit it leaves
    input  logic               w_v, w_fin, w_cond,
    input  logic [ORD_AW-1:0]  w_idx,
    input  logic [WAY_W-1:0]   w_way,
    input  logic [EW-1:0]      w_ent,
    input  logic [SYM_W-1:0]   w_sym,
    input  logic               older,        // the book still has an older message in DX or RD
    // what the book decides
    input  logic               b_fire, b_rej,
    input  logic [SYM_W-1:0]   b_sym,
    input  logic [LVL_W-1:0]   b_lvl,
    output logic [31:0]        n_same, n_missed, n_false, n_other, n_older
);
    // the message that is decided in this cycle: a new one, or the one of two cycles ago (then `older` is high, so never both)
    logic         wait_q, late;
    logic [303:0] msg_q, msg_q2;
    always_ff @(posedge clk) begin
        wait_q <= !rst && v_in && older;
        late   <= !rst && wait_q;
        msg_q  <= {len_in, m_in};
        msg_q2 <= msg_q;
    end
    wire         v = late || (v_in && !older);
    logic [15:0]  len;
    logic [287:0] m;
    assign {len, m} = late ? msg_q2 : {len_in, m_in};

    wire [7:0]  t    = m[287:280];
    wire        af   = (t == 8'h41 && len == 16'd36) || (t == 8'h46 && len == 16'd40);
    wire        u    = (t == 8'h55 && len == 16'd35);
    wire [63:0] ref1 = m[199:136], ref2 = m[135:72];
    wire [31:0] shs  = u ? m[71:40] : m[127:96];
    wire [31:0] px   = u ? m[39:8]  : m[31:0];
    assign idx1 = ref1[ORD_AW-1:0];
    assign idx2 = ref2[ORD_AW-1:0];

    // price -> level, in the window of the stock
    logic [SYM_W-1:0] sym;
    logic             px_ok;
    logic [LVL_W-1:0] lvl;
    wire [31:0]       base = base_px[32*sym +: 32];
    always_comb begin
        px_ok = 1'b0;
        lvl   = '0;
        for (int k = 0; k < N_LVL; k++) if ({1'b0, px} == {1'b0, base} + 33'(k * TICK)) begin px_ok = 1'b1; lvl = LVL_W'(k); end
    end
    logic             hit;
    logic [SYM_W-1:0] a_sym;
    always_comb begin
        hit   = 1'b0;
        a_sym = '0;
        for (int i = N_SYM-1; i >= 0; i--) if (m[95:32] == watch[64*i +: 64]) begin hit = 1'b1; a_sym = SYM_W'(i); end
    end

    // both sets, the write of this cycle forwarded.  An order fits if its set has a free place and no order with the same KEY_W bits
    typedef struct packed {
        logic             vld;
        logic [TAG_W-1:0] tag;
        logic [SYM_W-1:0] sym;
        logic             side;
    } ent_t;
    ent_t             e1 [0:N_WAY-1], e2 [0:N_WAY-1];
    ent_t             old;                                                   // the order of the set that has the key of ref1
    logic [N_WAY-1:0] v1, k1, v2, k2;                                        // place in use, key in use; v2, k2 after the old order of a U has left
    always_comb begin
        old = '0;
        for (int i = 0; i < N_WAY; i++) begin
            e1[i] = (BREAK != 4 && w_v && w_idx == idx1 && w_way == WAY_W'(i)) ? w_ent : set1[i];
            e2[i] = (BREAK != 4 && w_v && w_idx == idx2 && w_way == WAY_W'(i)) ? w_ent : set2[i];
            v1[i] = e1[i].vld;
            k1[i] = v1[i] && e1[i].tag[KEY_W-1:0] == ref1[ORD_AW +: KEY_W];
            v2[i] = e2[i].vld && !(idx1 == idx2 && k1[i]);
            k2[i] = v2[i] && e2[i].tag[KEY_W-1:0] == ref2[ORD_AW +: KEY_W];
            if (k1[i]) old = e1[i];
        end
    end
    wire room1 = !(&v1) && !(|k1), room2 = !(&v2) && !(|k2);
    wire hit1  = old.vld && old.tag == ref1[63:ORD_AW];

    wire add_ok = af && hit && (m[135:128] == 8'h53 || (BREAK == 3 && m[135:128] == 8'h42)) && (room1 || BREAK == 2);
    wire rep_ok = u && hit1 && old.side && room2;
    assign sym = u ? old.sym : a_sym;
    wire [2*N_LVL-1:0] row = lim[sym];
    wire armed  = !((BREAK != 1 && w_fin && w_sym == sym) ? w_cond : fired[sym]);
    wire go     = v && en && (add_ok || rep_ok) && px_ok && shs != 0 && row[{1'b0, lvl}] && armed;
    wire pass   = !kill && exp_ok[sym] && row[{1'b1, lvl}] && !qty_bad;

    typedef struct packed {
        logic             fire, rej;
        logic [SYM_W-1:0] sym;
        logic [LVL_W-1:0] lvl;
    } dec_t;
    localparam int W = $bits(dec_t);
    dec_t now, af1, af2, af3, u1, u2, u3, u4, x;
    assign now = {go && pass, go && !pass, sym, lvl};
    assign x   = (u4.fire || u4.rej) ? u4 : af3;
    wire   sx = x.fire || x.rej, sb = b_fire || b_rej;
    always_ff @(posedge clk) begin
        af1 <= (u || late) ? W'(0) : now;
        af2 <= af1;
        af3 <= (!u && late) ? now : af2;
        u1  <= (u && !late) ? now : W'(0);
        u2  <= u1;
        u3  <= (u && late) ? now : u2;
        u4  <= u3;
        if (rst) begin
            {af1, af2, af3, u1, u2, u3, u4} <= '0;
            {n_same, n_missed, n_false, n_other, n_older} <= '0;
        end else begin
            n_same   <= n_same   + 32'(sx && sb && x == {b_fire, b_rej, b_sym, b_lvl});
            n_other  <= n_other  + 32'(sx && sb && x != {b_fire, b_rej, b_sym, b_lvl});
            n_missed <= n_missed + 32'(sb && !sx);
            n_false  <= n_false  + 32'(sx && !sb);
            n_older  <= n_older  + 32'(late && (af || u));
        end
    end
endmodule

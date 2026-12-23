// mdp_itch_book -- ITCH 5.0 order book + trigger (one message in flight).
//
// Takes one framed ITCH message (first 36 bytes, network order, byte 0 at the
// top; see mdp_itch_frame) and applies the rules in docs/ITCH50.md exactly as
// model/itch50.py does:
//   A/F add, E/C/X reduce, D delete, U replace, every other type is "ignored".
//
// Data structures
//   ord_mem : direct-mapped order table indexed by ref[ORD_AW-1:0].  Each entry
//             holds {valid, tag = ref[63:ORD_AW], sym, side, level, remaining}
//             so a lookup is exact on the full 64-bit reference.
//   lvl_mem : aggregate shares per {symbol, side, level}, wide enough never to wrap.
//   mask    : occupancy bit per level per {symbol, side} (flops).
//   c1 / c2 : best and second-best level WITH its size per {symbol, side} (flops), so
//             the new top of book and its sizes need no RAM read and no priority encode
//             in the decision path.  c2 is refreshed in the background after each update.
//
// Trigger: best ask <= cfg_buy_px, and with cfg_sig_en also "the ask is within
// cfg_sig_edge/16 tick of the size-weighted microprice" (exact, no divider).
// A trigger then has to pass the pre-trade risk gate (order size, price collar, open
// exposure per symbol, kill switch) in the same cycle, or it is reported on rej_*.
// Prices live in a window of N_LVL ticks (TICK price units each) from cfg_base_px.
//
// Pipeline (states), cycles counted from the cycle the message is accepted:
//   IDLE     accept: capture the message, issue the order-table read (cycle 0)
//   DX       decode and execute maths: type, length, side, watchlist match,
//            price -> level (equality against a registered price table, no
//            subtract), order-table hit/tag compare, remaining - shares,
//            entry fields; issue the read of a replace's new slot      (cycle 1)
//   RD       final accept/drop decision (all checks, priority as in the model;
//            unknown types and wrong lengths leave here); issue the level-RAM
//            read; clamp of an execute/cancel; new best bid/ask, their
//            sizes and the spread from c1 / c2                          (cycle 2)
//   WR       level RAM + occupancy + order table + c1 update; microprice
//            test, price test, risk gate -> order request, top-of-book  (cycle 3)
//            (a replace runs RD/WR twice: remove old, add new)
// An Add therefore leaves the book 4 cycles after accept (order_valid visible in
// cycle 4), and back-to-back Adds are accepted every 4 cycles.
module mdp_itch_book #(
    parameter int SYM_W  = 2,
    parameter int LVL_W  = 6,
    parameter int ORD_AW = 10,
    parameter int TICK   = 100,
    parameter int TS_W   = 40,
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
    // configuration (static while running)
    input  logic [31:0]  cfg_base_px,
    input  logic [31:0]  cfg_buy_px,
    input  logic [31:0]  cfg_qty,
    input  logic         cfg_en,
    input  logic         cfg_sig_en,    // 1: the microprice condition must hold as well
    input  logic [3:0]   cfg_sig_edge,  // largest (best ask - microprice), in 1/16 tick; 0 never fires
    input  logic [31:0]  cfg_max_qty,   // risk: largest order size (an order of 0 shares is always refused)
    input  logic [31:0]  cfg_max_exp,   // risk: most shares sent per symbol since its last clear
    input  logic [31:0]  cfg_col_lo,    // risk: price collar, inclusive
    input  logic [31:0]  cfg_col_hi,
    // live controls, synchronous to clk
    input  logic         kill,          // while high no order leaves
    input  logic [(1<<SYM_W)-1:0] exp_clr,   // rising edge: open exposure of symbol i back to 0
    input  logic [(1<<SYM_W)*64-1:0] cfg_watch,   // 8-byte stock names, symbol i at [64*i +: 64]
    // order request out (one-cycle pulse); price = cfg_base_px + ord_lvl * TICK
    // the same decision one cycle earlier, NOT registered: ord_valid rises at the next edge if
    // fire_px || (fire_sig && fire_neg).  Kept in parts because fire_neg, the microprice sign, arrives last.
    output logic         fire_px, fire_sig, fire_neg,
    output logic         ord_valid,
    output logic [15:0]  ord_sym,
    output logic [LVL_W-1:0] ord_lvl,
    output logic [31:0]  ord_qty,
    output logic [TS_W-1:0] ord_ts,     // ingress timestamp of the message that triggered the order
    // order refused by the risk gate (one-cycle pulse); reason bits: 0 size, 1 collar, 2 exposure, 3 kill
    output logic         rej_valid,
    output logic [15:0]  rej_sym,
    output logic [3:0]   rej_reason,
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
    localparam int N_SYM  = 1 << SYM_W;
    localparam int N_LVL  = 1 << LVL_W;
    localparam int TAG_W  = 64 - ORD_AW;
    localparam int OW     = 1 + TAG_W + SYM_W + 1 + LVL_W + 32;   // order-table entry
    localparam int LAW    = SYM_W + 1 + LVL_W;                    // level-RAM address
    localparam int DW     = $clog2(N_LVL * TICK);                 // bits of (px - base) that matter
    localparam int LQ_W   = 32 + ORD_AW;                          // level total: every order at 2^32-1 still fits

    localparam logic [1:0] S_IDLE = 2'd0, S_DX = 2'd1, S_RD = 2'd2, S_WR = 2'd3;

    localparam logic [3:0] R_BAD_LEN = 4'd1, R_BAD_SIDE = 4'd2, R_NOT_WATCHED = 4'd3,
                           R_BAD_PRICE = 4'd4, R_BAD_QTY = 4'd5, R_COLLISION = 4'd6,
                           R_DUP_REF = 4'd7, R_UNK_REF = 4'd8;

    if (LVL_W < 5) begin : g_chk_lvl
        $error("mdp_itch_book: the spread check needs LVL_W >= 5");
    end
    if (ORD_AW < LAW) begin : g_chk
        $error("mdp_itch_book: ORD_AW must be >= SYM_W+1+LVL_W so one sweep clears both RAMs");
    end

    logic [1:0]        state;
    logic [ORD_AW-1:0] init_cnt;
    logic              init_busy;
    assign ready    = !init_busy;
    wire   live     = (state == S_IDLE);                       // may accept a message
    assign in_ready = live && !init_busy;
    wire   accept   = in_valid && in_ready;

    // ------------------------------------------------------- captured message
    //   byte k of the message is raw[287-8k -: 8]
    /* verilator lint_off UNUSEDSIGNAL */
    logic [287:0] raw;             // bytes 1..10 (locate, tracking, timestamp) are never used
    /* verilator lint_on UNUSEDSIGNAL */
    logic [15:0]  raw_len;
    logic [TS_W-1:0] raw_ts;
    wire  [7:0]   r_type  = raw[287:280];
    wire  [63:0]  r_ref   = raw[199:136];                      // bytes 11..18 (all types)
    wire  [63:0]  r_ref2  = raw[135:72];                       // U: new reference, bytes 19..26
    wire  [ORD_AW-1:0] r_idx1 = r_ref[ORD_AW-1:0];
    wire  [ORD_AW-1:0] r_idx2 = r_ref2[ORD_AW-1:0];
    wire  [TAG_W-1:0]  r_tag1 = r_ref[63:ORD_AW];
    wire  [TAG_W-1:0]  r_tag2 = r_ref2[63:ORD_AW];

    // live (not yet captured) index for the order-table read issued at accept
    wire  [ORD_AW-1:0] in_idx = in_data[136 +: ORD_AW];        // low bits of ref (bytes 11..18)

    // ---------------------------------------------------------- order table
    // Timing: Vivado 2026.1 put this in distributed RAM (LUTRAM), which gave a 144-load read address and a
    // 1024:1 LUT read mux on the critical path (-0.545 ns @ 250 MHz).  Block RAM has a registered read inside
    // the RAM and no mux tree.  Same behaviour: the read is registered (ord_q) and a same-cycle write is
    // read-first (old data), which is what the testbench already checks.
    (* ram_style = "block" *) logic [OW-1:0] ord_mem [0:(1<<ORD_AW)-1];
    logic [OW-1:0] ord_q;
    logic          ord_we;
    logic [ORD_AW-1:0] ord_waddr;
    logic [OW-1:0] ord_wdata;
    logic [ORD_AW-1:0] ord_raddr;

    wire               oq_valid = ord_q[OW-1];
    wire [TAG_W-1:0]   oq_tag   = ord_q[33+LVL_W+SYM_W +: TAG_W];
    wire [SYM_W-1:0]   oq_sym   = ord_q[33+LVL_W +: SYM_W];
    wire               oq_side  = ord_q[32+LVL_W];
    wire [LVL_W-1:0]   oq_lvl   = ord_q[32 +: LVL_W];
    wire [31:0]        oq_rem   = ord_q[31:0];

    // ------------------------------------------------------------- level RAM
    // Distributed RAM on purpose: lvl_rd now feeds the empty test AND the order request in one cycle, and a
    // block RAM without output register spends about 1.8 ns of it on clock-to-out (runs 03/04).  The read
    // is still registered, so lvl_rd comes straight from flops.
    (* ram_style = "distributed" *) logic [LQ_W-1:0] lvl_mem [0:(1<<LAW)-1];
    logic [LQ_W-1:0] lvl_rd;
    logic [LAW-1:0] lvl_raddr, lvl_waddr;
    logic           lvl_we;
    logic [LQ_W-1:0] lvl_wdata;

    // -------------------------------------------------------- DX: decode registers
    logic              t_add, t_red, t_del, t_ign, t_rep, len_ok;
    logic              side_ok, w_hit, px_ok_r, n_shs_z, e_occ, e_tag_eq, same_slot;

    wire is_a = (r_type == 8'h41), is_f = (r_type == 8'h46), is_e = (r_type == 8'h45),
         is_c = (r_type == 8'h43), is_x = (r_type == 8'h58), is_d = (r_type == 8'h44),
         is_u = (r_type == 8'h55);
    wire len_c = (is_a && raw_len == 16'd36) || (is_f && raw_len == 16'd40) ||
                 (is_e && raw_len == 16'd31) || (is_c && raw_len == 16'd36) ||
                 (is_x && raw_len == 16'd23) || (is_d && raw_len == 16'd19) ||
                 (is_u && raw_len == 16'd35);

    wire [7:0]  r_side = raw[135:128];
    wire [63:0] r_stk  = raw[95:32];
    wire [31:0] r_shs_a = raw[127:96];     // A/F  bytes 20..23
    wire [31:0] r_shs_r = raw[135:104];    // E/C/X bytes 19..22
    wire [31:0] r_shs_u = raw[71:40];      // U    bytes 27..30
    wire [31:0] r_px_a  = raw[31:0];       // A/F  bytes 32..35
    wire [31:0] r_px_u  = raw[39:8];       // U    bytes 31..34

    // Price -> level without arithmetic on the message.  lvl_tab[k] = cfg_base_px + k*TICK is kept in flops
    // (low DW bits plus the carry out of them), so "which level is this price?" is N_LVL short equality
    // tests plus two shared compares of the upper bits (with and without that carry).  Off-tick prices and
    // prices outside the window match nothing.  A single adder walks the table continuously; after a change of
    // cfg_base_px it is valid again within 2*N_LVL cycles (cfg is static while running).
    logic [DW:0]       lvl_tab [0:N_LVL-1];
    logic [DW:0]       tab_acc;
    logic [LVL_W-1:0]  tab_k;
    logic [31-DW:0]    base_hi, base_hi1;
    logic              base_top;             // base_hi + 1 would pass 2^32: such levels do not exist
    always_ff @(posedge clk) begin
        base_hi  <= cfg_base_px[31:DW];
        base_hi1 <= cfg_base_px[31:DW] + 1'b1;
        base_top <= &cfg_base_px[31:DW];
        if (rst) begin
            tab_k   <= '0;
            tab_acc <= {1'b0, cfg_base_px[DW-1:0]};
        end else begin
            lvl_tab[tab_k] <= tab_acc;
            tab_k          <= tab_k + 1'b1;
            tab_acc        <= (&tab_k) ? {1'b0, cfg_base_px[DW-1:0]} : tab_acc + (DW+1)'(TICK);
        end
    end

    // Only A, F and U carry a price that is used; type bit 4 alone tells U (0x55) from A (0x41) and F (0x46).
    wire [31:0] px_c   = r_type[4] ? r_px_u : r_px_a;
    wire        px_hi0 = (px_c[31:DW] == base_hi);
    wire        px_hi1 = (px_c[31:DW] == base_hi1) && !base_top;
    logic [N_LVL-1:0] px_lo, px_hit;
    logic             px_ok_c;
    logic [LVL_W-1:0] lvl_c;                 // meaningful only when px_ok_c
    for (genvar k = 0; k < N_LVL; k++) begin : g_px
        assign px_lo[k]  = (px_c[DW-1:0] == lvl_tab[k][DW-1:0]);
        assign px_hit[k] = px_lo[k] && (lvl_tab[k][DW] ? px_hi1 : px_hi0);
    end
    always_comb begin
        lvl_c = '0;
        for (int k = 0; k < N_LVL; k++) if (px_lo[k]) lvl_c |= LVL_W'(k);   // low parts all differ: at most one matches
        px_ok_c = |px_hit;
    end

    logic [N_SYM-1:0] hit_c;
    always_comb begin
        for (int i = 0; i < N_SYM; i++) hit_c[i] = (r_stk == cfg_watch[64*i +: 64]);
    end
    logic [SYM_W-1:0] idx_c;
    always_comb begin
        idx_c = '0;
        for (int i = N_SYM-1; i >= 0; i--) if (hit_c[i]) idx_c = SYM_W'(i);   // lowest index wins
    end

    wire [31:0] shs_c = (is_a || is_f) ? r_shs_a : (is_u ? r_shs_u : r_shs_r);

    // Execute / cancel maths on the order-table entry read at accept.  DX only subtracts and assumes the whole
    // order goes; RD replaces that by the partial result if the subtract did not borrow.  Nothing needs
    // w_delta / w_nrem / w_nz before WR, so this costs no cycle, and the select no longer sits behind the block
    // RAM and the carry chain (run 06: that was the worst path at 250 MHz).
    wire [32:0] rem_diff = {1'b0, oq_rem} - {1'b0, r_shs_r}; // bit 32: shares > remaining
    logic [31:0] x_diff, x_shs;
    logic        x_borrow, x_ne;
    wire         part    = t_red && !x_borrow;                // reduce by x_shs, x_diff stays (may be 0)
    always_ff @(posedge clk) begin
        x_diff   <= rem_diff[31:0];
        x_borrow <= rem_diff[32];
        x_shs    <= r_shs_r;
        x_ne     <= (oq_rem != r_shs_r);                      // same as rem_diff != 0, without its carry chain
    end

    // work registers
    logic [SYM_W-1:0] w_sym;
    logic             w_side, w_sub, w_nz, ph;
    logic [LVL_W-1:0] w_lvl, q_lvl;
    logic [31:0]      w_delta, w_nrem, q_shs;

    always_ff @(posedge clk) begin
        if (state == S_DX) begin
            t_add     <= is_a || is_f;
            t_red     <= is_e || is_c || is_x;
            t_del     <= is_d;
            t_rep     <= is_u;
            t_ign     <= !(is_a || is_f || is_e || is_c || is_x || is_d || is_u);
            len_ok    <= len_c;
            side_ok   <= (r_side == 8'h42) || (r_side == 8'h53);
            w_hit     <= |hit_c;
            px_ok_r   <= px_ok_c;
            n_shs_z   <= (shs_c == 32'd0);
            e_occ     <= oq_valid;
            e_tag_eq  <= (oq_tag == r_tag1);
            same_slot <= (r_idx1 == r_idx2);
        end
    end

    // ------------------------------------------------------- final decision (RD)
    logic       dec_drop;
    logic [3:0] dec_reason;
    wire        hit_old  = e_occ && e_tag_eq;
    wire        occ_new  = oq_valid && !same_slot;           // U: ord_q holds the new slot here
    wire        tag_new  = (oq_tag == r_tag2);
    always_comb begin
        dec_drop   = 1'b0;
        dec_reason = 4'd0;
        if (!ph) begin
            if (t_add) begin
                if      (!side_ok)  begin dec_drop = 1'b1; dec_reason = R_BAD_SIDE;    end
                else if (!w_hit)    begin dec_drop = 1'b1; dec_reason = R_NOT_WATCHED; end
                else if (!px_ok_r)  begin dec_drop = 1'b1; dec_reason = R_BAD_PRICE;   end
                else if (n_shs_z)   begin dec_drop = 1'b1; dec_reason = R_BAD_QTY;     end
                else if (e_occ)     begin dec_drop = 1'b1; dec_reason = e_tag_eq ? R_DUP_REF : R_COLLISION; end
            end else if (t_red) begin
                if      (n_shs_z)   begin dec_drop = 1'b1; dec_reason = R_BAD_QTY;     end
                else if (!hit_old)  begin dec_drop = 1'b1; dec_reason = R_UNK_REF;     end
            end else if (t_del) begin
                if (!hit_old)       begin dec_drop = 1'b1; dec_reason = R_UNK_REF;     end
            end else begin                                    // replace
                if      (!px_ok_r)  begin dec_drop = 1'b1; dec_reason = R_BAD_PRICE;   end
                else if (n_shs_z)   begin dec_drop = 1'b1; dec_reason = R_BAD_QTY;     end
                else if (!hit_old)  begin dec_drop = 1'b1; dec_reason = R_UNK_REF;     end
                else if (occ_new)   begin dec_drop = 1'b1; dec_reason = tag_new ? R_DUP_REF : R_COLLISION; end
            end
        end
    end

    // ------------------------------------------------- memory address / data
    // One cycle after accept the port fetches the slot of a replace's new reference for the RD check.  The other
    // types do not look at ord_q after DX, so no type decode is needed in front of the RAM address.
    assign ord_raddr = live ? in_idx : r_idx2;
    assign lvl_raddr = {w_sym, w_side, w_lvl};

    wire [LQ_W-1:0] delta_x = LQ_W'(w_delta);
    wire [LQ_W-1:0] new_q   = w_sub ? (lvl_rd - delta_x) : (lvl_rd + delta_x);

    // "Is the level empty after this update?"  Totals cannot wrap, so an add never empties a level, and a removal
    // does exactly when it takes everything: an equality, not the result of the subtract (run 03: block RAM ->
    // 8 CARRY4 -> mask was the worst path).
    wire        lvl_nz = !w_sub || (lvl_rd != delta_x);

    always_comb begin
        ord_we    = 1'b0;
        ord_waddr = ph ? r_idx2 : r_idx1;
        ord_wdata = {w_nz, (ph ? r_tag2 : r_tag1), w_sym, w_side, w_lvl, w_nrem};
        lvl_we    = 1'b0;
        lvl_waddr = {w_sym, w_side, w_lvl};
        lvl_wdata = new_q;
        if (state == S_WR) begin
            ord_we = 1'b1;
            lvl_we = 1'b1;
        end
    end

    initial begin
        for (int i = 0; i < (1<<ORD_AW); i++) ord_mem[i] = '0;
        for (int i = 0; i < (1<<LAW);    i++) lvl_mem[i] = '0;
    end

    // Exactly ONE write port and ONE read port per memory.  The old form (one write for the power-up
    // clear and another, in the else branch, for normal writes) was read by Vivado as two write ports.
    // Run 02 suggests it then built each table twice, with the write data of one copy derived from a read
    // of the other, and ignored ram_style = "block" (0 block RAMs used).  Selecting address, data and enable
    // first gives a plain simple-dual-port RAM.  init_busy and the normal writes never overlap, so the
    // behaviour is identical.
    wire              ord_wr_en   = init_busy | ord_we;
    wire [ORD_AW-1:0] ord_wr_addr = init_busy ? init_cnt : ord_waddr;
    wire [OW-1:0]     ord_wr_data = init_busy ? '0       : ord_wdata;
    wire              lvl_wr_en   = init_busy | lvl_we;
    wire [LAW-1:0]    lvl_wr_addr = init_busy ? init_cnt[LAW-1:0] : lvl_waddr;
    wire [LQ_W-1:0]   lvl_wr_data = init_busy ? '0                 : lvl_wdata;

    always_ff @(posedge clk) begin
        ord_q  <= ord_mem[ord_raddr];
        lvl_rd <= lvl_mem[lvl_raddr];
        if (ord_wr_en) ord_mem[ord_wr_addr] <= ord_wr_data;
        if (lvl_wr_en) lvl_mem[lvl_wr_addr] <= lvl_wr_data;
    end

    // ------------------------------------------------------------- occupancy
    logic [N_LVL-1:0] mask [0:(1<<(SYM_W+1))-1];

    // --------------------------------------- cached top of book: best (c1) and second best (c2) per {symbol, side}
    // The microprice needs the SIZES at the best levels.  Reading them from lvl_mem once the best levels are known
    // would cost two more cycles, so they are kept in flops.  Whatever a message does to the top is then one of:
    //   better : an add in front of the best level  -> new best = (w_lvl, w_delta)  (that level was empty)
    //   gone   : the best level loses its last order -> new best = c2
    //   hit    : the best level only changes size   -> size +/- delta
    //   else   : unchanged
    // c2 is only needed by "gone", which only the first half of a message can cause, and it is refreshed in the two
    // cycles after WR; the next message reaches RD in the third.
    logic [2*N_SYM-1:0] c1_vld, c2_vld;
    logic [LVL_W-1:0]   c1_lvl [0:2*N_SYM-1], c2_lvl [0:2*N_SYM-1];
    // Flops, not distributed RAM (which Vivado picks for c2_sz and c_tot on its own): the read is in the RD path.
    (* ram_style = "registers" *) logic [LQ_W-1:0] c1_sz [0:2*N_SYM-1];
    (* ram_style = "registers" *) logic [LQ_W-1:0] c2_sz [0:2*N_SYM-1];
    (* ram_style = "registers" *) logic [LQ_W:0]   c_tot [0:N_SYM-1];            // best bid size + best ask size (meaningful when both exist)

    wire [SYM_W:0]    t_ix = {w_sym, w_side};          // touched side
    wire [SYM_W:0]    o_ix = {w_sym, !w_side};         // other side
    wire              t1_vld = c1_vld[t_ix];
    wire [LVL_W-1:0]  t1_lvl = c1_lvl[t_ix];
    wire [LQ_W-1:0]   t1_sz  = c1_sz[t_ix];
    wire              t2_vld = c2_vld[t_ix];
    wire [LVL_W-1:0]  t2_lvl = c2_lvl[t_ix];
    wire [LQ_W-1:0]   t2_sz  = c2_sz[t_ix];
    wire [LVL_W-1:0]  o1_lvl = c1_lvl[o_ix];
    wire [LQ_W-1:0]   o1_sz  = c1_sz[o_ix];
    wire [LQ_W:0]     tot    = c_tot[w_sym];

    wire [31:0]       d_c    = part ? x_shs : w_delta;                       // what this step adds or removes
    wire              whole  = w_sub && !(t_red && !x_borrow && x_ne);       // the entire order goes
    // Meaningful only for an accepted message: then a removal always finds its level occupied, so it is never "better",
    // and "hit" on an empty side cannot matter because an add there is always "better".
    wire              hit    = (t1_lvl == w_lvl);
    wire              better = (!t1_vld || (w_side ? (w_lvl < t1_lvl) : (w_lvl > t1_lvl)));
    wire              gone   = hit && whole && (t1_sz == LQ_W'(w_delta));
    wire              chg    = better || hit;                                // the touched side's best changes

    wire [LQ_W-1:0]   upd_sz  = w_sub ? (t1_sz - LQ_W'(d_c))   : (t1_sz + LQ_W'(d_c));
    wire [LQ_W:0]     upd_tot = w_sub ? (tot - (LQ_W+1)'(d_c)) : (tot + (LQ_W+1)'(d_c));
    wire [LQ_W:0]     new_tot = {1'b0, o1_sz} + {1'b0, w_sub ? t2_sz : LQ_W'(w_delta)};
    wire [LQ_W-1:0]   chg_sz  = better ? LQ_W'(w_delta) : (gone ? t2_sz : upd_sz);
    wire [LVL_W-1:0]  chg_lvl = better ? w_lvl : (gone ? t2_lvl : t1_lvl);
    wire              chg_vld = !gone || t2_vld;

    // spread in ticks (signed) for each of the three possible new best levels
    function automatic logic signed [LVL_W:0] spread(input logic side, input logic [LVL_W-1:0] l, o);
        return side ? ($signed({1'b0, l}) - $signed({1'b0, o})) : ($signed({1'b0, o}) - $signed({1'b0, l}));
    endfunction
    wire signed [LVL_W:0] spr_w = spread(w_side, w_lvl,  o1_lvl);
    wire signed [LVL_W:0] spr_2 = spread(w_side, t2_lvl, o1_lvl);
    wire signed [LVL_W:0] spr_1 = spread(w_side, t1_lvl, o1_lvl);

    // RD -> WR registers: the top of book after this update
    logic              n_bid_vld, n_ask_vld;
    logic [LVL_W-1:0]  n_bid_lvl, n_ask_lvl;
    logic [LQ_W-1:0]   n_bid_sz, n_ask_sz;
    logic [LQ_W:0]     n_tot;
    (* max_fanout = 20 *) logic [LVL_W:0] n_spr;          // selects 35-bit rows in WR
    always_ff @(posedge clk) begin
        n_bid_vld <= (!w_side && chg) ? chg_vld : c1_vld[{w_sym, 1'b0}];
        n_bid_lvl <= (!w_side && chg) ? chg_lvl : c1_lvl[{w_sym, 1'b0}];
        n_bid_sz  <= (!w_side && chg) ? chg_sz  : c1_sz[{w_sym, 1'b0}];
        n_ask_vld <= ( w_side && chg) ? chg_vld : c1_vld[{w_sym, 1'b1}];
        n_ask_lvl <= ( w_side && chg) ? chg_lvl : c1_lvl[{w_sym, 1'b1}];
        n_ask_sz  <= ( w_side && chg) ? chg_sz  : c1_sz[{w_sym, 1'b1}];
        n_tot     <= (better || gone) ? new_tot : (hit ? upd_tot : tot);
        n_spr     <= better ? spr_w : (gone ? spr_2 : spr_1);
        if (rst) begin
            c1_vld <= '0;
        end else if (state == S_WR) begin
            c1_vld[{w_sym, 1'b0}] <= n_bid_vld;
            c1_vld[{w_sym, 1'b1}] <= n_ask_vld;
        end
        if (state == S_WR) begin
            c1_lvl[{w_sym, 1'b0}] <= n_bid_lvl;
            c1_lvl[{w_sym, 1'b1}] <= n_ask_lvl;
            c1_sz[{w_sym, 1'b0}]  <= n_bid_sz;
            c1_sz[{w_sym, 1'b1}]  <= n_ask_sz;
            c_tot[w_sym]          <= n_tot;
        end
    end

    // Second best of the side just updated.  In WR: that side's occupancy without the touched and without the new
    // best level.  Cycle 1 after WR: put the touched level back if it is occupied and not the best, and encode.
    // Cycle 2: read the size of the result (second, asynchronous read port of the distributed RAM).
    // Masking in WR rather than in front of the encoder took this off the critical path (run 08: worst at 222 MHz).
    logic             rf1_go, rf2_go, rf2_vld;
    logic [SYM_W:0]   rf2_ix;
    logic [LVL_W-1:0] rf2_lvl, rf_hi, rf_lo;
    logic [N_LVL-1:0] rf_m, rf_rest, rf_w;
    logic             rf_wen;
    wire  [LVL_W-1:0] n_t_lvl = w_side ? n_ask_lvl : n_bid_lvl;
    always_comb begin
        rf_m = rf_rest | (rf_wen ? rf_w : '0);
        rf_hi = '0;
        rf_lo = '0;
        for (int i = 0; i < N_LVL; i++)      if (rf_m[i]) rf_hi = LVL_W'(i);   // highest set bit: bids
        for (int i = N_LVL-1; i >= 0; i--)   if (rf_m[i]) rf_lo = LVL_W'(i);   // lowest set bit: asks
    end
    always_ff @(posedge clk) begin
        rf_rest <= mask[t_ix] & ~(N_LVL'(1) << w_lvl) & ~(N_LVL'(1) << n_t_lvl);
        rf_w    <= N_LVL'(1) << w_lvl;
        rf_wen  <= lvl_nz && (w_lvl != n_t_lvl);
        rf1_go  <= (state == S_WR) && !rst;
        rf2_go  <= rf1_go && !rst;
        rf2_ix  <= t_ix;                                   // w_sym / w_side are still those of the update
        rf2_vld <= |rf_m;
        rf2_lvl <= w_side ? rf_lo : rf_hi;
        if (rst) c2_vld <= '0;
        else if (rf2_go) c2_vld[rf2_ix] <= rf2_vld;
        if (rf2_go) begin
            c2_lvl[rf2_ix] <= rf2_lvl;
            c2_sz[rf2_ix]  <= lvl_mem[{rf2_ix, rf2_lvl}];
        end
    end

    // ------------------------------------------------ trigger threshold (level domain)
    // thr_lvl = floor((cfg_buy_px - cfg_base_px) / TICK) clamped to the window,
    // found by a LVL_W-step binary search on registers (cfg is static; the search
    // re-runs continuously, so it settles a few cycles after cfg changes).
    logic [31:0]       thr_diff_q;
    logic              thr_ge_q, thr_never;
    logic [LVL_W-1:0]  thr_acc, thr_lvl;
    logic [3:0]        thr_step;
    wire  [LVL_W-1:0]  thr_cand = thr_acc | (LVL_W'(1) << thr_step);
    wire               thr_ok   = (32'(thr_cand) * 32'(TICK) <= thr_diff_q);
    wire  [LVL_W-1:0]  thr_nacc = thr_ok ? thr_cand : thr_acc;
    always_ff @(posedge clk) begin
        thr_diff_q <= cfg_buy_px - cfg_base_px;
        thr_ge_q   <= (cfg_buy_px >= cfg_base_px);
        if (rst) begin
            thr_step <= 4'(LVL_W - 1);
            thr_acc  <= '0;
        end else if (thr_step == 4'd0) begin
            thr_lvl   <= thr_nacc;
            thr_never <= !thr_ge_q;
            thr_acc   <= '0;
            thr_step  <= 4'(LVL_W - 1);
        end else begin
            thr_acc  <= thr_nacc;
            thr_step <= thr_step - 4'd1;
        end
    end
    // One registered bit per level: "is this level at or below the threshold?"
    logic [N_LVL-1:0] thr_mask;
    always_ff @(posedge clk)
        for (int k = 0; k < N_LVL; k++) thr_mask[k] <= !thr_never && (LVL_W'(k) <= thr_lvl);

    // --------------------------------------------------------- price collar, level domain
    // col_mask[k] = cfg_col_lo <= price of level k <= cfg_col_hi, computed one level per cycle by the same kind of
    // walk as lvl_tab (static configuration; valid again within 2*N_LVL cycles of a change).
    logic [32:0]      col_acc;
    logic [LVL_W-1:0] col_k;
    logic             col_ge, col_le;
    logic [N_LVL-1:0] col_mask;
    always_ff @(posedge clk) begin
        if (rst)         col_acc <= {1'b0, cfg_base_px};
        else             col_acc <= (&tab_k) ? {1'b0, cfg_base_px} : col_acc + 33'(TICK);
        col_k           <= tab_k;
        col_ge          <= (col_acc >= {1'b0, cfg_col_lo});
        col_le          <= (col_acc <= {1'b0, cfg_col_hi});
        col_mask[col_k] <= col_ge && col_le;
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
    logic       en_q, sig_en_q;
    logic [3:0] edge_q, edge_m1_q;
    always_ff @(posedge clk) begin
        en_q      <= cfg_en;
        sig_en_q  <= cfg_sig_en;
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
                      (n_tot[LQ_W:SIG_QW] == '0);
    // The sign of Z is the last thing to arrive, so the trigger condition is kept as  c_px | (c_sig & sign).
    wire px_ok      = en_q && n_ask_vld && thr_mask[n_ask_lvl];
    wire c_px       = px_ok && !sig_en_q;                  // price-only mode
    wire c_sig      = px_ok &&  sig_en_q && sig_usable;    // the microprice decides
    wire z_neg      = z_sum[ZW-1];

    // ------------------------------------------------------------------ pre-trade risk gate
    // Every limit is reduced to one registered bit before the decision, so the gate only adds an AND to WR.
    // Exposure: ord_valid is one cycle after WR, exp_sum and exp_ok follow in the next two; the next message of any
    // symbol is in WR four cycles after this one, so exp_ok is never stale there.
    logic             qty_bad_q;
    logic [N_SYM-1:0] exp_ok, exp_clr_q;
    logic [31:0]      exposure [0:N_SYM-1];
    logic [32:0]      exp_sum  [0:N_SYM-1];
    always_ff @(posedge clk) begin
        qty_bad_q <= (cfg_qty == 32'd0) || (cfg_qty > cfg_max_qty);
        exp_clr_q <= exp_clr;
        for (int i = 0; i < N_SYM; i++) begin
            exp_sum[i] <= {1'b0, exposure[i]} + {1'b0, cfg_qty};
            exp_ok[i]  <= (exp_sum[i] <= {1'b0, cfg_max_exp});
            if (rst) exposure[i] <= '0;
            else     exposure[i] <= ((exp_clr[i] && !exp_clr_q[i]) ? 32'd0 : exposure[i]) +
                                    ((ord_valid && ord_sym == 16'(i)) ? cfg_qty : 32'd0);
        end
    end
    wire [3:0] rj_c = {kill, !exp_ok[w_sym], !col_mask[n_ask_lvl], qty_bad_q};

    // ------------------------------------------------------------------ fire decision
    // fired[s] = the condition was true after the last update of s, so an order needs a false -> true change.  It is set
    // also when the risk gate refuses the order: a blocked trigger must not fire later.
    // Everything except z_neg is combined first and kept that way: one LUT between the sign and each register (run 08
    // had four in series, -0.423 ns at 250 MHz).
    logic [N_SYM-1:0] fired;
    wire fin   = (state == S_WR) && !(t_rep && !ph);       // last step of an accepted message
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


    // top-of-book tap: registered levels, price formed on the way out
    logic             tb_bid_vld_q, tb_ask_vld_q;
    logic [LVL_W-1:0] tb_bid_lvl_q, tb_ask_lvl_q;
    assign tob_bid_vld = tb_bid_vld_q;
    assign tob_ask_vld = tb_ask_vld_q;
    assign tob_bid_px  = tb_bid_vld_q ? (cfg_base_px + 32'(tb_bid_lvl_q) * 32'(TICK)) : 32'd0;
    assign tob_ask_px  = tb_ask_vld_q ? (cfg_base_px + 32'(tb_ask_lvl_q) * 32'(TICK)) : 32'd0;

    // ------------------------------------------------------------------- FSM
    always_ff @(posedge clk) begin
        drop_valid <= 1'b0;
        ign_valid  <= 1'b0;
        tob_valid  <= 1'b0;
        if (rst) begin
            state     <= S_IDLE;
            init_busy <= 1'b1;
            init_cnt  <= '0;
            ph        <= 1'b0;
            for (int i = 0; i < (1<<(SYM_W+1)); i++) mask[i] <= '0;
        end else begin
            if (init_busy) begin
                init_cnt <= init_cnt + 1'b1;
                if (&init_cnt) init_busy <= 1'b0;
            end
            if (accept) begin
                raw     <= in_data;
                raw_len <= in_len;
                raw_ts  <= in_ts;
            end

            case (state)
                S_IDLE: if (accept) state <= S_DX;

                S_DX: begin
                    if (is_a || is_f) begin
                        w_sym   <= idx_c;
                        w_side  <= (r_side == 8'h53);
                        w_lvl   <= lvl_c;
                        w_delta <= r_shs_a;
                        w_sub   <= 1'b0;
                        w_nrem  <= r_shs_a;
                        w_nz    <= 1'b1;
                    end else begin                              // remove the whole order (RD corrects a partial one)
                        w_sym   <= oq_sym;
                        w_side  <= oq_side;
                        w_lvl   <= oq_lvl;
                        w_delta <= oq_rem;
                        w_sub   <= 1'b1;
                        w_nrem  <= 32'd0;
                        w_nz    <= 1'b0;
                    end
                    q_lvl <= lvl_c;
                    q_shs <= r_shs_u;
                    state <= S_RD;
                end

                S_RD: begin
                    if (part) begin
                        w_delta <= x_shs;
                        w_nrem  <= x_diff;
                        w_nz    <= x_ne;
                    end
                    if (t_ign) begin
                        ign_valid   <= 1'b1;
                        state       <= S_IDLE;
                    end else if (!len_ok) begin
                        drop_valid  <= 1'b1;
                        drop_reason <= R_BAD_LEN;
                        state       <= S_IDLE;
                    end else if (dec_drop) begin
                        drop_valid  <= 1'b1;
                        drop_reason <= dec_reason;
                        state       <= S_IDLE;
                    end else begin
                        state <= S_WR;
                    end
                end

                S_WR: begin
                    mask[{w_sym, w_side}][w_lvl] <= lvl_nz;
                    tob_sym      <= 16'(w_sym);
                    tb_bid_vld_q <= n_bid_vld;
                    tb_bid_lvl_q <= n_bid_lvl;
                    tb_ask_vld_q <= n_ask_vld;
                    tb_ask_lvl_q <= n_ask_lvl;
                    ord_sym      <= 16'(w_sym);
                    ord_lvl      <= n_ask_lvl;
                    ord_qty      <= cfg_qty;
                    ord_ts       <= raw_ts;
                    rej_sym      <= 16'(w_sym);
                    rej_reason   <= rj_c;
                    if (t_rep && !ph) begin                     // now add the replacement
                        ph      <= 1'b1;
                        w_lvl   <= q_lvl;
                        w_delta <= q_shs;
                        w_sub   <= 1'b0;
                        w_nrem  <= q_shs;
                        w_nz    <= 1'b1;
                        state   <= S_RD;
                    end else begin
                        ph        <= 1'b0;
                        tob_valid <= 1'b1;
                        state <= S_IDLE;
                    end
                end

                default: state <= S_IDLE;
            endcase
        end
    end

`ifndef SYNTHESIS
    // The cached top of book must always equal what the occupancy bits and the level RAM say.
    //   c1: checked the cycle after every WR.   c2: checked in RD, where it is used (not in the add half of a
    //   replace, which does not use it).
    function automatic logic [LVL_W:0] best_of(input logic [N_LVL-1:0] m, input logic side);
        best_of = '0;
        for (int i = 0; i < N_LVL; i++)
            if (m[i] && (!side || !best_of[LVL_W])) best_of = {1'b1, LVL_W'(i)};
    endfunction
    logic [LVL_W:0] ck1 [0:2*N_SYM-1], ck2 [0:2*N_SYM-1];
    for (genvar g = 0; g < 2*N_SYM; g++) begin : g_ck       // (as one always_comb loop, Icarus 12 emits a broken netlist)
        assign ck1[g] = best_of(mask[g], g[0]);
        assign ck2[g] = best_of(mask[g] & ~(N_LVL'(1) << ck1[g][LVL_W-1:0]), g[0]);
    end
    always_ff @(posedge clk) begin
        if (!rst && !init_busy) begin
            for (int i = 0; i < 2*N_SYM; i++) begin
                if (rf1_go && (c1_vld[i] !== ck1[i][LVL_W] || (ck1[i][LVL_W] &&
                    (c1_lvl[i] !== ck1[i][LVL_W-1:0] || c1_sz[i] !== lvl_mem[{i[SYM_W:0], ck1[i][LVL_W-1:0]}] || c1_sz[i] === '0))))
                    $fatal(1, "mdp_itch_book: cached best of side %0d is wrong", i);
                if (state == S_RD && !ph && (c2_vld[i] !== ck2[i][LVL_W] || (ck2[i][LVL_W] &&
                    (c2_lvl[i] !== ck2[i][LVL_W-1:0] || c2_sz[i] !== lvl_mem[{i[SYM_W:0], ck2[i][LVL_W-1:0]}]))))
                    $fatal(1, "mdp_itch_book: cached second best of side %0d is wrong", i);
            end
            for (int i = 0; i < N_SYM; i++)
                if (rf1_go && c1_vld[2*i] && c1_vld[2*i+1] && c_tot[i] !== {1'b0, c1_sz[2*i]} + {1'b0, c1_sz[2*i+1]})
                    $fatal(1, "mdp_itch_book: cached size total of symbol %0d is wrong", i);
        end
    end
`endif
endmodule

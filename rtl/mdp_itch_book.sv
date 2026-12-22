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
//   lvl_mem : aggregate shares per {symbol, side, level}.
//   mask    : occupancy bit per level per {symbol, side} (flops), so best bid /
//             ask is a priority encode.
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
//            read; clamp of an execute/cancel; best bid/ask and trigger
//            WITHOUT the touched level                                 (cycle 2)
//   WR       level RAM + occupancy + order table update; "is the level empty
//            now?" selects between the two prepared answers -> order request,
//            top-of-book                                               (cycle 3)
//            (a replace runs RD/WR twice: remove old, add new)
// An Add therefore leaves the book 4 cycles after accept (order_valid visible in
// cycle 4), and back-to-back Adds are accepted every 4 cycles.
module mdp_itch_book #(
    parameter int SYM_W  = 2,
    parameter int LVL_W  = 6,
    parameter int ORD_AW = 10,
    parameter int TICK   = 100,
    parameter int TS_W   = 40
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
    input  logic [(1<<SYM_W)*64-1:0] cfg_watch,   // 8-byte stock names, symbol i at [64*i +: 64]
    // order request out (one-cycle pulse); price = cfg_base_px + ord_lvl * TICK
    output logic         ord_valid,
    output logic [15:0]  ord_sym,
    output logic [LVL_W-1:0] ord_lvl,
    output logic [31:0]  ord_qty,
    output logic [TS_W-1:0] ord_ts,     // ingress timestamp of the message that triggered the order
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

    localparam logic [1:0] S_IDLE = 2'd0, S_DX = 2'd1, S_RD = 2'd2, S_WR = 2'd3;

    localparam logic [3:0] R_BAD_LEN = 4'd1, R_BAD_SIDE = 4'd2, R_NOT_WATCHED = 4'd3,
                           R_BAD_PRICE = 4'd4, R_BAD_QTY = 4'd5, R_COLLISION = 4'd6,
                           R_DUP_REF = 4'd7, R_UNK_REF = 4'd8;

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
    (* ram_style = "distributed" *) logic [31:0] lvl_mem [0:(1<<LAW)-1];
    logic [31:0]    lvl_rd;
    logic [LAW-1:0] lvl_raddr, lvl_waddr;
    logic           lvl_we;
    logic [31:0]    lvl_wdata;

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

    wire [31:0] new_q = w_sub ? (lvl_rd - w_delta) : (lvl_rd + w_delta);

    // "Is the level empty after this update?"  Only needs equality, not the 32-bit sum, so the occupancy
    // mask no longer waits for the carry chain (run 03: block RAM -> 8 CARRY4 -> mask was the worst path).
    //   subtract:  a - d == 0  <=>  a == d
    //   add:       a + d == 0 (mod 2^32)  <=>  (a ^ d) == ((a | d) << 1)
    // The add form (from mdp_book v3; proved for all inputs by formal/eq_book_arith) has no adder at all:
    // sum bit i is 0 iff a_i ^ d_i equals the carry into bit i, and that carry must then be a_{i-1} | d_{i-1}.
    wire        add_nz = ((lvl_rd ^ w_delta) != {lvl_rd[30:0] | w_delta[30:0], 1'b0});
    wire        sub_nz = (lvl_rd != w_delta);
    wire        lvl_nz = w_sub ? sub_nz : add_nz;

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
    wire [31:0]       lvl_wr_data = init_busy ? 32'd0              : lvl_wdata;

    always_ff @(posedge clk) begin
        ord_q  <= ord_mem[ord_raddr];
        lvl_rd <= lvl_mem[lvl_raddr];
        if (ord_wr_en) ord_mem[ord_wr_addr] <= ord_wr_data;
        if (lvl_wr_en) lvl_mem[lvl_wr_addr] <= lvl_wr_data;
    end

    // ------------------------------------------------------------- occupancy
    logic [N_LVL-1:0] mask [0:(1<<(SYM_W+1))-1];

    // Best bid / ask are prepared in RD as if the touched level were empty (its bit cleared); WR then only has to
    // choose between that answer and "the touched level itself", using lvl_nz, which arrives late in the cycle.
    logic [N_LVL-1:0] w_bit, bid_x, ask_x;
    logic             bid_vld_c, ask_vld_c, bid_above, ask_below;
    logic [LVL_W-1:0] bid_lvl_c, ask_lvl_c;
    always_comb begin
        w_bit = N_LVL'(1) << w_lvl;
        bid_x = mask[{w_sym, 1'b0}] & ~(w_side ? '0 : w_bit);
        ask_x = mask[{w_sym, 1'b1}] & ~(w_side ? w_bit : '0);
        bid_vld_c = |bid_x; bid_lvl_c = '0;
        ask_vld_c = |ask_x; ask_lvl_c = '0;
        bid_above = 1'b0;   ask_below = 1'b0;
        for (int i = 0; i < N_LVL; i++) begin
            if (bid_x[i]) bid_lvl_c = LVL_W'(i);                       // highest set bit wins
            if (bid_x[i] && LVL_W'(i) > w_lvl) bid_above = 1'b1;       // a better bid than the touched level
            if (ask_x[i] && LVL_W'(i) < w_lvl) ask_below = 1'b1;       // a better ask than the touched level
        end
        for (int i = N_LVL-1; i >= 0; i--) if (ask_x[i]) ask_lvl_c = LVL_W'(i);   // lowest set bit wins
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
    // "best ask <= threshold" is the same as "some occupied ask level <= threshold", so the trigger is an AND-OR
    // with a registered mask of the levels at or below the threshold; it does not wait for the priority encode.
    logic [N_LVL-1:0] thr_mask;
    always_ff @(posedge clk)
        for (int k = 0; k < N_LVL; k++) thr_mask[k] <= !thr_never && (LVL_W'(k) <= thr_lvl);

    // RD -> WR registers
    logic             bx_vld, ax_vld;        // best bid / ask without the touched level
    logic [LVL_W-1:0] bx_lvl, ax_lvl;
    logic             b_is_w, a_is_w;        // the touched level is the best one, if it is not empty
    logic             cond_x, cond_w;        // trigger true without the touched level / because of it
    always_ff @(posedge clk) begin
        bx_vld <= bid_vld_c;
        bx_lvl <= bid_lvl_c;
        ax_vld <= ask_vld_c;
        ax_lvl <= ask_lvl_c;
        b_is_w <= !w_side && !bid_above;
        a_is_w <=  w_side && !ask_below;
        cond_x <= cfg_en && (|(ask_x & thr_mask));
        cond_w <= cfg_en && w_side && thr_mask[w_lvl];
    end

    // WR: the book after this update
    wire             bid_vld_n = bx_vld || (lvl_nz && b_is_w);
    wire             ask_vld_n = ax_vld || (lvl_nz && a_is_w);
    wire [LVL_W-1:0] bid_lvl_n = (lvl_nz && b_is_w) ? w_lvl : bx_lvl;
    wire [LVL_W-1:0] ask_lvl_n = (lvl_nz && a_is_w) ? w_lvl : ax_lvl;
    wire             cond_n    = cond_x || (lvl_nz && cond_w);

    logic [N_SYM-1:0] fired;

    // top-of-book tap: registered levels, price formed on the way out
    logic             tb_bid_vld_q, tb_ask_vld_q;
    logic [LVL_W-1:0] tb_bid_lvl_q, tb_ask_lvl_q;
    assign tob_bid_vld = tb_bid_vld_q;
    assign tob_ask_vld = tb_ask_vld_q;
    assign tob_bid_px  = tb_bid_vld_q ? (cfg_base_px + 32'(tb_bid_lvl_q) * 32'(TICK)) : 32'd0;
    assign tob_ask_px  = tb_ask_vld_q ? (cfg_base_px + 32'(tb_ask_lvl_q) * 32'(TICK)) : 32'd0;

    // ------------------------------------------------------------------- FSM
    always_ff @(posedge clk) begin
        ord_valid  <= 1'b0;
        drop_valid <= 1'b0;
        ign_valid  <= 1'b0;
        tob_valid  <= 1'b0;
        if (rst) begin
            state     <= S_IDLE;
            init_busy <= 1'b1;
            init_cnt  <= '0;
            fired     <= '0;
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
                    tb_bid_vld_q <= bid_vld_n;
                    tb_bid_lvl_q <= bid_lvl_n;
                    tb_ask_vld_q <= ask_vld_n;
                    tb_ask_lvl_q <= ask_lvl_n;
                    ord_sym      <= 16'(w_sym);
                    ord_lvl      <= ask_lvl_n;
                    ord_qty      <= cfg_qty;
                    ord_ts       <= raw_ts;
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
                        if (cond_n && !fired[w_sym]) begin
                            ord_valid    <= 1'b1;
                            fired[w_sym] <= 1'b1;
                        end else if (!cond_n) begin
                            fired[w_sym] <= 1'b0;
                        end
                        state <= S_IDLE;
                    end
                end

                default: state <= S_IDLE;
            endcase
        end
    end
endmodule

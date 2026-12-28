// mdp_order_track -- what has become of every order: net position and open shares per stock, and the shares that the risk gate may count as free again.
//
// The last 2^AW orders are in a ring, addressed by the low bits of the order counter in the token.  The counter has no holes, so an order is in the ring if and only if its
// number is one of the last 2^AW that were sent: no valid bits, no tags, nothing to clear after a reset.  An entry holds the stock, the epoch of the exposure
// counter (see mdp_itch_book) and the shares that may still be executed (`live`).
//
//   sent          live = shares                                     open += shares
//   accepted      live > accepted: the difference is released       open -= difference
//   executed      live -= shares                                    open -= shares, position += shares          nothing is released
//   cancelled     live -= shares, which are released                open -= shares
//   rejected, or accepted and dead: all of live is released
//   trade broken  the message names no number of shares.  Nothing changes, and pos_err of the stock is set: the position is too high, the exposure as well
//   never left    the kill switch has taken the frame out of the TX FIFO (cut_v)     open -= live          nothing is released, as for the orders it takes out of the order queue
//
// So the exposure of the risk gate, shares sent minus shares released, is position + open shares + orders that have not left yet or never will.  It only goes down for a message
// that says so, by no more than the order still had: whatever is lost, late or sent twice, the gate can be too strict but never too loose.
//
// pos_err stays set until a reset: the position of the stock is not to be trusted.  Set by a broken trade, by more shares executed or cancelled than were open, and for all stocks by an
// execution, a broken trade or a malformed message for one of our tokens that is not in the ring, or whose token is from before the last reset (i_old, see mdp_ouch_rx).
//
// The strategy only buys, so the position never goes below 0.
//
// One record in three cycles: read, look, write; the next one may come while this one is written.  An order that leaves waits up to two cycles for the RAM, one that never left
// goes before the next record.
module mdp_order_track #(
    parameter int SYM_W = 3,
    parameter int EP_W  = 13,               // with 8 stocks an entry has 36 bits, the width of a block RAM with 1,024 places
    parameter int AW    = 10
) (
    input  logic             clk,
    input  logic             rst,
    // an order leaves: numbers 1, 2, 3 ... without a hole
    input  logic             tx_v,
    input  logic [31:0]      tx_id,
    input  logic [SYM_W-1:0] tx_sym,
    input  logic [EP_W-1:0]  tx_ep,
    input  logic [19:0]      tx_qty,
    // one that has been entered will never leave.  They are at least 12 cycles apart
    input  logic             cut_v,
    input  logic [31:0]      cut_id,
    // records of mdp_ouch_rx
    input  logic             i_valid,
    input  logic [2:0]       i_kind,
    input  logic             i_ours,
    input  logic             i_old,
    input  logic [31:0]      i_id,
    input  logic [31:0]      i_shares,
    output logic             i_rd,
    // shares that are free again: pulse
    output logic             rel_v,
    output logic [SYM_W-1:0] rel_sym,
    output logic [EP_W-1:0]  rel_ep,
    output logic [19:0]      rel_sh,
    // stock i at [32*i +: 32]
    output logic [(1<<SYM_W)*32-1:0] pos,
    output logic [(1<<SYM_W)*32-1:0] open,
    output logic [(1<<SYM_W)-1:0]    pos_err,
    output logic             ev_unk,           // a message about an order that is not ours or not in the ring any more
    output logic             ev_rej,
    output logic             ev_brk
);
    localparam logic [2:0] ACC = 3'd0, DEAD = 3'd1, EXE = 3'd2, CXL = 3'd3, REJ = 3'd4, BRK = 3'd5, ERR = 3'd6, CUT = 3'd7;
    localparam int N_SYM = 1 << SYM_W;
    typedef struct packed {
        logic [SYM_W-1:0] sym;
        logic [EP_W-1:0]  ep;
        logic [19:0]      live;
    } ent_t;
    localparam int EW = $bits(ent_t);

    (* ram_style = "block" *) logic [EW-1:0] ring [0:(1<<AW)-1];
    ent_t        ram_q, e;                                    // output of the RAM; the entry of the record in work
    logic [31:0] sent_q;                                      // number of the last order that is in the ring
    logic [1:0]  st;                                          // 0 a record may come, 1 the RAM reads, 2 look
    logic        fin_q;                                       // the entry is changed: in the cycle behind 2, in which the next record may come already
    logic [2:0]  k_q;                                         // these four are those of the record in work until that cycle is over
    logic        ours_q, old_q;
    logic [31:0] id_q, sh_q;
    logic        known, over;

    // ---- an order that leaves waits here until the RAM is free, two cycles at most.  Not in 2: whether an order is still in the ring must not change between the look and
    // the write.  Orders are 12 cycles apart.
    logic             t_v;
    logic [31:0]      t_id;
    logic [SYM_W-1:0] t_sym;
    logic [EP_W-1:0]  t_ep;
    logic [19:0]      t_qty;
    wire              t_go = t_v && st != 2'd2 && !fin_q;
    always_ff @(posedge clk) begin
        if (rst)       t_v <= 1'b0;
        else if (tx_v) t_v <= 1'b1;
        else if (t_go) t_v <= 1'b0;
        if (tx_v) begin
            t_id <= tx_id; t_sym <= tx_sym; t_ep <= tx_ep; t_qty <= tx_qty;
        end
    end

    // ---- an order that never left waits here for the next free turn
    logic        c_v;
    logic [31:0] c_id;
    always_ff @(posedge clk) begin
        if (rst)             c_v <= 1'b0;
        else if (cut_v)      c_v <= 1'b1;
        else if (st == 2'd0) c_v <= 1'b0;
        if (cut_v) c_id <= cut_id;
    end

    // ---- the entry is there: what does the message do?
    logic [19:0] off, rel;                                    // shares taken off the order; released
    logic [31:0] fill;                                        // executed
    logic        bad;
    always_comb begin
        off = '0; rel = '0; bad = 1'b0;
        case (k_q)
            ACC:       if (!over) begin off = e.live - sh_q[19:0]; rel = off; end
            DEAD, REJ: begin off = e.live; rel = off; end
            CXL:       begin off = over ? e.live : sh_q[19:0]; rel = off; bad = over; end
            EXE:       begin off = over ? e.live : sh_q[19:0]; bad = over; end
            CUT:       off = e.live;
            default:   bad = 1'b1;                            // BRK, ERR
        endcase
        fill = (k_q == EXE) ? sh_q : '0;                      // what the exchange says, even if it is more than was open
    end
    wire         wr = fin_q && known;
    assign i_rd = (st == 2'd0) && !c_v;

    wire             we    = t_go || wr;
    wire  [AW-1:0]   waddr = t_go ? t_id[AW-1:0] : id_q[AW-1:0];
    wire  [EW-1:0]   wdata = t_go ? {t_sym, t_ep, t_qty} : {e.sym, e.ep, e.live - off};
    always_ff @(posedge clk) begin
        if (we) ring[waddr] <= wdata;
        if (st == 2'd1) ram_q <= ring[id_q[AW-1:0]];
    end

    always_ff @(posedge clk) begin
        if (st == 2'd0) begin
            k_q <= c_v ? CUT : i_kind; ours_q <= c_v || i_ours; old_q <= !c_v && i_old; id_q <= c_v ? c_id : i_id; sh_q <= i_shares;
        end
        // The ring is asked with the number of orders that are in it now: if the place has been given away since the read, the order is not in it any more.
        known <= ours_q && id_q != '0 && id_q <= sent_q && ((sent_q - id_q) >> AW) == '0;
        over  <= (sh_q[31:20] != '0) || (sh_q[19:0] > ram_q.live);
        e     <= ram_q;
        if (rst) st <= 2'd0;
        else case (st)
            2'd0:    if (i_valid || c_v) st <= 2'd1;
            2'd1:    st <= 2'd2;
            default: st <= 2'd0;
        endcase
        fin_q <= (st == 2'd2) && !rst;
        if (rst)       sent_q <= '0;
        else if (t_go) sent_q <= t_id;

        rel_v   <= wr && !rst && rel != '0;
        rel_sym <= e.sym;
        rel_ep  <= e.ep;
        rel_sh  <= rel;
        ev_unk  <= fin_q && !known && !rst;
        ev_rej  <= fin_q && known && !rst && k_q == REJ;
        ev_brk  <= fin_q && known && !rst && k_q == BRK;
    end

    // ---- per stock: one adder each for open shares, since an order that leaves and a record never write in the same cycle
    for (genvar i = 0; i < N_SYM; i++) begin : g_sym
        logic [31:0] pos_q, open_q;
        logic        err_q;
        wire         mine = wr && e.sym == SYM_W'(i);
        wire         out  = t_go && t_sym == SYM_W'(i);
        always_ff @(posedge clk)
            if (rst) begin
                pos_q <= '0; open_q <= '0; err_q <= 1'b0;
            end else begin
                if (out)       open_q <= open_q + 32'(t_qty);
                else if (mine) open_q <= open_q - 32'(off);
                if (mine)      pos_q  <= pos_q + fill;
                if ((mine && bad) || (fin_q && !known && (ours_q || old_q) && (k_q == EXE || k_q == BRK || k_q == ERR))) err_q <= 1'b1;
            end
        assign pos[32*i +: 32]  = pos_q;
        assign open[32*i +: 32] = open_q;
        assign pos_err[i]       = err_q;
    end

`ifndef SYNTHESIS
    always_ff @(posedge clk) if (!rst && !$isunknown(tx_v)) begin
        if (t_go && t_id != sent_q + 32'd1)               $fatal(1, "mdp_order_track: a hole in the order numbers");
        if (tx_v && t_v)                                  $fatal(1, "mdp_order_track: two orders within three cycles");
        if (wr && open[32*e.sym +: 32] < 32'(off))        $fatal(1, "mdp_order_track: open shares below 0");
        if (wr && rel != '0 && k_q == EXE)                $fatal(1, "mdp_order_track: an execution releases shares");
        if (cut_v && c_v && st != 2'd0)                   $fatal(1, "mdp_order_track: two orders cut within three cycles");
        if (fin_q && k_q == CUT && !known)                $fatal(1, "mdp_order_track: an order that never left is not known");
    end
`endif
endmodule

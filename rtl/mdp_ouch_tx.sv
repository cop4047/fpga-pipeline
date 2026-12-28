// mdp_ouch_tx -- sends one Nasdaq OUCH 4.2 Enter Order per request as an Ethernet/IPv4/UDP frame (AXI-Stream).
//
// Frame (91 bytes = 12 beats, the last with 3 bytes; the MAC appends the FCS):
//   0  Ethernet 14 | 14 IPv4 20 (checksum supplied in cfg_ip_csum) | 34 UDP 8 (checksum 0, legal for IPv4) |
//   42 OUCH 4.2 Enter Order, 49 bytes (offsets inside the message, "OUCH Version 4.2", section 2.1):
//      0 'O' | 1 token[14] | 15 side | 16 shares[4] | 20 stock[8] | 28 price[4] | 32 time in force[4] | 36 firm[4] |
//      40 display | 41 capacity | 42 intermarket sweep | 43 minimum quantity[4] | 47 cross type | 48 customer type
//   token = cfg_tok_prefix (6 characters) followed by a 32-bit order counter as 8 upper-case hex digits.  The counter
//   restarts at 1 after reset; tokens must be unique per day, so the host has to change the prefix after a reset.
//   There is no session layer (SoupBinTCP or UFO) around the message.
//
// Cut-through: the first 42 bytes do not depend on the order.  While idle, beat 0 already sits in the data register,
// so a frame starts by raising m_tvalid.  The start may therefore be the unregistered decision of the book: it
// only reaches m_tvalid and one counter bit.  The order itself is taken one cycle LATER (`take`), and is first
// needed for beat 7.  A frame is only started for a decided order; nothing is ever aborted.
//
//   cycle        0 (idle)        1            2          3 ...
//   fire_*       1
//   m_axis                       beat 0       beat 1     beat 2 ...
//   take                         1
//   req_data                     valid
module mdp_ouch_tx #(
    parameter int SYM_W = 3
) (
    input  logic        clk,
    input  logic        rst,
    // start a frame now if idle, ignored while busy: fire = fire_px || (fire_sig && fire_neg)
    input  logic        fire_px,
    input  logic        fire_sig,
    input  logic        fire_neg,       // arrives last: one LUT between it and each register
    input  logic        start,          // the same from a registered source: an order is waiting
    output logic        take,           // req_data is consumed in this cycle, the first cycle of beat 0
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [79:0] req_data,       // {sym[15:0], px[31:0], qty[31:0]}; only SYM_W bits of sym are used
    /* verilator lint_on UNUSEDSIGNAL */
    output logic [31:0] take_id,        // and this is the number in its token
    // static configuration
    input  logic [47:0] cfg_dst_mac,
    input  logic [47:0] cfg_src_mac,
    input  logic [31:0] cfg_src_ip,
    input  logic [31:0] cfg_dst_ip,
    input  logic [15:0] cfg_sport,
    input  logic [15:0] cfg_odport,
    input  logic [15:0] cfg_ip_csum,    // for total length 77
    input  logic [(1<<SYM_W)*64-1:0] cfg_watch,
    input  logic [47:0] cfg_tok_prefix, // 6 characters, first one in the top byte
    input  logic [31:0] cfg_tif,        // 0 = immediate or cancel
    input  logic [31:0] cfg_firm,       // 4 characters, blanks = the account's default firm
    input  logic [7:0]  cfg_display,
    input  logic [7:0]  cfg_capacity,
    input  logic [7:0]  cfg_iso,
    input  logic [31:0] cfg_min_qty,
    input  logic [7:0]  cfg_cross,
    input  logic [7:0]  cfg_customer,
    // AXI-Stream out (no back-pressure: once started, a frame leaves in 12 consecutive cycles; mdp_tx_fifo behind it waits for the MAC)
    output logic [63:0] m_tdata,
    output logic [7:0]  m_tkeep,
    output logic        m_tvalid,
    output logic        m_tlast
);
    localparam int FRAME_LEN = 91;
    localparam int PAD       = 96 - FRAME_LEN;             // up to 12 whole beats
    localparam logic [3:0] LAST = 4'd11;

    logic [3:0]  cnt;                                      // beat to load at the next edge; 0 = idle
    logic [31:0] seq;                                      // order counter of the frame in progress or the next one
    logic [63:0] seq_hex;                                  // the same as 8 ASCII digits, one cycle later
    logic [SYM_W-1:0] o_sym;
    logic [31:0] o_px, o_qty;
    logic [63:0] o_stock;

    wire idle = (cnt == 4'd0);
    assign take = (cnt == 4'd1);
    assign take_id = seq;

    // Everything except fire_neg first (as in the book): run 11 had two LUTs in series after the sign.
    (* keep = "true" *) wire vld_a  = !idle || start || fire_px;
    (* keep = "true" *) wire cnt0_a = idle ? (start || fire_px) : (cnt != LAST && !cnt[0]);
    (* keep = "true" *) wire cnt0_b = idle && fire_sig;

    // network-order frame, first byte in the MSBs
    wire [8*96-1:0] f_be = {cfg_dst_mac, cfg_src_mac, 16'h0800,
                            8'h45, 8'h00, 16'd77, 16'h0000, 16'h4000, 8'h40, 8'h11, cfg_ip_csum, cfg_src_ip, cfg_dst_ip,
                            cfg_sport, cfg_odport, 16'd57, 16'h0000,
                            8'h4F, cfg_tok_prefix, seq_hex, 8'h42, o_qty, o_stock, o_px, cfg_tif, cfg_firm,
                            cfg_display, cfg_capacity, cfg_iso, cfg_min_qty, cfg_cross, cfg_customer, {PAD{8'h00}}};

    // byte i of the frame -> tdata lane i mod 8 of beat i / 8
    logic [63:0] beats [0:11];
    for (genvar i = 0; i < 96; i++) begin : g_lane
        assign beats[i / 8][8*(i % 8) +: 8] = f_be[8*(95 - i) +: 8];
    end

    function automatic logic [7:0] hex(input logic [3:0] n);
        return (n < 4'd10) ? (8'h30 + 8'(n)) : (8'h37 + 8'(n));
    endfunction

    always_ff @(posedge clk) begin
        // payload registers: no reset, no path from `fire`
        if (take) begin
            o_sym <= req_data[64 +: SYM_W];
            o_px  <= req_data[63:32];
            o_qty <= req_data[31:0];
        end
        o_stock <= cfg_watch[64*o_sym +: 64];
        for (int i = 0; i < 8; i++) seq_hex[8*i +: 8] <= hex(seq[4*i +: 4]);

        m_tdata <= beats[cnt];                             // idle: beat 0, whether or not a frame starts
        m_tkeep <= (cnt == LAST) ? 8'h07 : 8'hFF;
        m_tlast <= (cnt == LAST);
        if (rst) begin
            cnt      <= 4'd0;
            seq      <= 32'd1;
            m_tvalid <= 1'b0;
            m_tlast  <= 1'b0;
        end else begin
            m_tvalid <= vld_a || (fire_sig && fire_neg);
            cnt[0]   <= cnt0_a || (cnt0_b && fire_neg);
            cnt[3:1] <= (cnt == LAST) ? 3'd0 : cnt[3:1] + 3'(cnt[0]);
            if (cnt == LAST) seq <= seq + 32'd1;           // the digits are next read 6 cycles into a later frame
        end
    end
endmodule

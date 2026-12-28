// mdp_ouch_rx -- the exchange's answers to our orders: OUCH 4.2 outbound messages in UFO 1.0 packets (UDP), from a 64-bit AXI-Stream.
//
// Frame:  Eth 14 | IPv4 20 | UDP 8 | UFO: type 'S' at byte 42, sequence number[4], count[2] | blocks from byte 49 on: length[2] + message
//   Other UFO types: 'E' (end of session) holds the number of messages sent, so it tells about a loss like a heartbeat does.  Login answers are the host's.
//
// The order of the answers matters and none may be missing: a lost fill makes the position wrong for the rest of the day.  UFO numbers the messages and sends lost ones
// again if it is asked to.  So the numbers are taken strictly in order:
//   * a packet that starts at `next` is used, of one that starts before it only the messages from `next` on
//   * one that starts behind `next` is not used at all.  `gap` stays 1 until everything up to there has come.  The host has to ask for it, from `next` on: this design
//     does not send requests
//   * or until that number has turned out to be wrong.  A heartbeat (or the end) that says `next` means that nothing is missing.  One alone may have been late, so it counts only
//     if since the highest number another such heartbeat has come, or FITS packets with messages that were used.  A few used messages prove nothing: they are in front of the gap
//   * a damaged frame (s_tuser with s_tlast), one that ends too early, one with an impossible length, and one with more answers than there are places count as not received
// So a message is used once, in order, or not yet.  Until the checksum has been judged the answers wait in a hold FIFO.
//
// What comes out is one record per message that says something about an order: {kind, ours, old, id, shares}.
//   ours   the token is cfg_tok_prefix and 8 upper-case hex digits, as mdp_ouch_tx writes them; id is their value
//   old    the same with the first four characters of the prefix, but not with the last two: an order of this design from before a reset.  So the host changes only the last two
//          characters of the prefix with a reset, and another sender on the same account must not use the first four
//   kind   ACC accepted, shares as accepted | DEAD accepted and cancelled at once | EXE shares executed ('E' and 'G') | CXL shares taken off ('C' and 'D') |
//          REJ rejected | BRK a trade was broken, the message does not say how many shares | ERR one of these types with a wrong length
// System events, replaced ('U'), modified ('M'), priority ('T') and cancel-pending or -reject messages ('P', 'I') are counted by their number and give no record:
// this design sends no cancel, replace or modify, and the host must not do so for its orders.
//
// Rate: the shortest message with a record is a reject, 24 + 2 bytes = 3.25 cycles.  A UFO packet (1,472 bytes) has room for 56 of them.
module mdp_ouch_rx #(
    parameter int AW   = 6,                 // 2^AW records wait for the verdict or the reader
    parameter int FITS = 16                 // a heartbeat that is late by so many packets is not expected; a power of 2
) (
    input  logic         clk,
    input  logic         rst,
    input  logic [31:0]  cfg_my_ip,         // the way back of our orders: they left from here ...
    input  logic [31:0]  cfg_ex_ip,         // ... to there
    input  logic [15:0]  cfg_my_port,
    input  logic [15:0]  cfg_ex_port,
    input  logic [47:0]  cfg_tok_prefix,
    input  logic [31:0]  cfg_first,         // taken over while rst is high: number of the first message to use, 1 at the start of a session
    input  logic [63:0]  s_tdata,
    input  logic [7:0]   s_tkeep,           // contiguous from lane 0
    input  logic         s_tvalid,
    input  logic         s_tlast,
    input  logic         s_tuser,
    output logic         o_valid,
    output logic [2:0]   o_kind,
    output logic         o_ours,
    output logic         o_old,
    output logic [31:0]  o_id,
    output logic [31:0]  o_shares,
    input  logic         o_rd,
    output logic [31:0]  nxt,              // number of the next message to use
    output logic         gap,               // something in front of what has been seen is missing
    output logic         ev_pkt,            // a packet for us, heartbeats included, that does not start too late
    output logic         ev_ahead,          // one that does: not used
    output logic         ev_bad,            // one that counts as not received
    output logic [15:0]  ev_msg             // messages used, valid for one cycle
);
    localparam logic [2:0] ACC = 3'd0, DEAD = 3'd1, EXE = 3'd2, CXL = 3'd3, REJ = 3'd4, BRK = 3'd5, ERR = 3'd6;
    localparam logic [15:0] MIN_LEN = 16'd10, MAX_LEN = 16'd1465;

    function automatic logic [7:0] lane(input logic [63:0] d, input logic [2:0] i);
        lane = d[8*i +: 8];
    endfunction
    function automatic logic [31:0] be32(input logic [63:0] d, input int i);
        be32 = {d[8*i +: 8], d[8*(i+1) +: 8], d[8*(i+2) +: 8], d[8*(i+3) +: 8]};
    endfunction

    /* verilator lint_off UNUSEDSIGNAL */
    function automatic logic [3:0] hexval(input logic [7:0] c);      // of 0-9 and A-F; hexbad finds the others
        hexval = c[6] ? c[3:0] + 4'd9 : c[3:0];
    endfunction
    /* verilator lint_on UNUSEDSIGNAL */

    // ------------------------------------------------------------ header
    logic [2:0]  bidx;                      // beat in the frame, stops at 7
    logic        ok_q, eos_q;               // addresses fit so far; packet type 'E'
    logic [15:0] ip_hi_q;
    logic [7:0]  cnt_hi_q;
    logic [31:0] num_q, start_q;            // number in the header; number of the first message (of the next one, if there is none)
    logic        s1_q, s2_q, ahead_q;
    logic [31:0] skip_q;                    // so many messages at the front have been used already
    wire  [32:0] away = {1'b0, start_q} - {1'b0, nxt};

    // ------------------------------------------------------------ blocks
    // gap_q: bytes from lane 0 of this beat to the next length field, which is also the end of the message in front of it.  A block has at least 12 bytes, so in one beat
    // at most one starts and one ends.
    logic [11:0] gap_q;
    logic        pend_q, infl_q, bad_q;     // length split over two beats; a message is open; the packet cannot be right
    logic [7:0]  hi_q;
    logic [15:0] left_q, len_q;             // blocks still to come; length of the open message
    logic [2:0]  sl_q;                      // lane of the open message's first byte ...
    logic [3:0]  rel_q;                     // ... which was so many beats ago (stops at 15)
    logic        act_q;

    wire        beat6 = (bidx == 3'd6);
    wire        body  = s_tvalid && bidx >= 3'd6;
    wire [15:0] left  = beat6 ? ((ok_q && !eos_q) ? {cnt_hi_q, lane(s_tdata, 3'd0)} : 16'd0) : left_q;
    wire [11:0] at    = beat6 ? 12'd1 : gap_q;

    logic        learn, pend_n;
    logic [15:0] len_n;
    logic [3:0]  st_n;                      // lane of the new message's first byte, 8 and more: next beat
    always_comb begin
        learn = 1'b0; pend_n = 1'b0; len_n = '0; st_n = 4'd1;
        if (body && left != 16'd0) begin
            if (pend_q) begin
                learn = s_tkeep[0];
                len_n = {hi_q, lane(s_tdata, 3'd0)};
            end else if (at < 12'd7) begin
                learn = s_tkeep[at[2:0] + 3'd1];
                len_n = {lane(s_tdata, at[2:0]), lane(s_tdata, at[2:0] + 3'd1)};
                st_n  = {1'b0, at[2:0]} + 4'd2;
            end else if (at == 12'd7) begin
                pend_n = s_tkeep[7];
            end
        end
    end
    wire         len_bad = learn && (len_n < MIN_LEN || len_n > MAX_LEN);
    wire         start   = learn && !len_bad;
    wire         end_ev  = body && infl_q && gap_q != 12'd0 && gap_q <= 12'd8 && s_tkeep[3'(gap_q - 12'd1)];
    wire  [15:0] left_n  = len_bad ? 16'd0 : left - 16'(learn);
    wire         infl_n  = start || (infl_q && !end_ev);

    // ------------------------------------------------------------ fields of the open message: byte k is in beat (sl_q + k) / 8 behind the one with byte 0
    logic [7:0]       type_q;
    logic [13:0][7:0] tok_q;                // bytes 9..22, byte 22 at [0]
    logic [4:0][7:0]  sh_q;                 // bytes 23..27, byte 27 at [0]
    logic [7:0]       state_q;              // byte 64
    function automatic logic here(input logic [3:0] rel, input logic [2:0] sl, input logic [6:0] k);
        here = (rel == 4'((7'(sl) + k) >> 3));
    endfunction
    always_ff @(posedge clk) if (s_tvalid) begin
        if (start && !st_n[3])          type_q <= lane(s_tdata, st_n[2:0]);
        else if (act_q && rel_q == '0)  type_q <= lane(s_tdata, sl_q);
        for (int i = 0; i < 14; i++) if (act_q && here(rel_q, sl_q, 7'(22 - i))) tok_q[i] <= lane(s_tdata, 3'(sl_q + 3'(22 - i)));
        for (int i = 0; i < 5; i++)  if (act_q && here(rel_q, sl_q, 7'(27 - i))) sh_q[i]  <= lane(s_tdata, 3'(sl_q + 3'(27 - i)));
        if (act_q && here(rel_q, sl_q, 7'd64)) state_q <= lane(s_tdata, sl_q);
    end

    // ------------------------------------------------------------ record, one cycle behind the message's last byte
    logic        r_v, fin_q, fin_ok_q;      // fin_q: the frame is over.  It comes together with the frame's last record
    logic [7:0]  r_type;
    logic [15:0] r_len;
    logic        rec, ours, hexok, old;
    logic [2:0]  kind;
    logic [31:0] id;
    logic [7:0]  hexbad;
    always_comb begin
        rec = 1'b1; kind = ERR;
        case (r_type)
            8'h41:   if (r_len == 16'd66) kind = (state_q == 8'h44) ? DEAD : ACC;        // A
            8'h45:   if (r_len == 16'd40) kind = EXE;                                    // E
            8'h47:   if (r_len == 16'd45) kind = EXE;                                    // G
            8'h43:   if (r_len == 16'd28) kind = CXL;                                    // C
            8'h44:   if (r_len == 16'd38) kind = CXL;                                    // D
            8'h4A:   if (r_len == 16'd24) kind = REJ;                                    // J
            8'h42:   if (r_len == 16'd32) kind = BRK;                                    // B
            default: rec = 1'b0;
        endcase
        for (int i = 0; i < 8; i++) begin
            hexbad[i]    = !((tok_q[i] >= 8'h30 && tok_q[i] <= 8'h39) || (tok_q[i] >= 8'h41 && tok_q[i] <= 8'h46));
            id[4*i +: 4] = hexval(tok_q[i]);
        end
        hexok = r_len >= 16'd23 && hexbad == '0;             // a shorter one has no token, and tok_q is the one of the message before
        ours  = hexok && (tok_q[13:8] == cfg_tok_prefix);
        old   = hexok && (tok_q[13:10] == cfg_tok_prefix[47:16]) && !ours;
    end
    wire [31:0] shares = (r_type == 8'h41) ? sh_q[3:0] : sh_q[4:1];

    // ------------------------------------------------------------ hold FIFO
    localparam int RW = 3 + 1 + 1 + 32 + 32;
    logic [AW:0]  count;
    logic         lost_q;                    // a record of this frame found no place
    wire          fresh  = !ahead_q && skip_q == '0;
    wire          wr     = r_v && rec && fresh && !lost_q;
    wire          lost   = lost_q || (wr && count[AW]);
    wire          good   = fin_q && fin_ok_q && !lost;
    /* verilator lint_off PINCONNECTEMPTY */
    mdp_pkt_fifo #(.W(RW), .AW(AW)) u_hold (
        .clk(clk), .rst(rst),
        .wr_en(wr), .wr_data({kind, ours, old, id, shares}), .wr_commit(good), .wr_abort(fin_q && !good),
        .rd_valid(o_valid), .rd_data({o_kind, o_ours, o_old, o_id, o_shares}), .rd_en(o_rd),
        .count(count), .ovf()
    );
    /* verilator lint_on PINCONNECTEMPTY */

    logic         mine_q;                    // the frame that is over was for us
    logic [15:0]  used_q;
    wire  [15:0]  used = used_q + 16'(r_v && fresh);
    logic [31:0]  seen_q;                    // number behind the last message that is known to exist
    logic [15:0]  count_q;                   // messages in the packet
    logic         seen_v_q;
    logic [31:0]  far_q;
    logic         some_q, right_q;           // it brought a message that was used; it is a heartbeat that says `nxt`
    logic         agree_q;                   // since seen_q went up a heartbeat has said `nxt`, or FITS packets have fitted
    logic [$clog2(FITS)-1:0] fits_q;         // packets that have fitted since then; stops at FITS - 1

    always_ff @(posedge clk) begin
        ev_pkt <= 1'b0; ev_ahead <= 1'b0; ev_bad <= 1'b0; ev_msg <= '0;
        r_v <= 1'b0; fin_q <= 1'b0; s1_q <= 1'b0; s2_q <= s1_q; seen_v_q <= 1'b0;
        if (rst) begin
            bidx <= '0; ok_q <= 1'b1; eos_q <= 1'b0; s2_q <= 1'b0; ahead_q <= 1'b0; skip_q <= '0;
            gap_q <= '0; pend_q <= 1'b0; infl_q <= 1'b0; bad_q <= 1'b0; left_q <= '0; act_q <= 1'b0;
            fin_ok_q <= 1'b0; lost_q <= 1'b0; mine_q <= 1'b0; used_q <= '0;
            nxt <= cfg_first; seen_q <= cfg_first; gap <= 1'b0; agree_q <= 1'b0; fits_q <= '0;
        end else begin
            // ---- verdict on the frame that is over
            if (fin_q) begin
                used_q <= '0; lost_q <= 1'b0;
                ev_bad <= mine_q && !good;
                if (good && mine_q) begin
                    ev_ahead <= ahead_q;
                    ev_pkt   <= !ahead_q;
                    ev_msg   <= used;
                    nxt     <= nxt + 32'(used);
                    seen_v_q <= 1'b1;
                    far_q    <= start_q + 32'(count_q);
                    some_q   <= used != '0;
                    right_q  <= !ahead_q && skip_q == '0 && count_q == '0;
                end
            end else begin
                used_q <= used; lost_q <= lost;
            end
            if (seen_v_q) begin
                if (far_q > seen_q) begin
                    seen_q  <= far_q;
                    agree_q <= 1'b0;
                    fits_q  <= '0;
                end else begin
                    if (right_q && agree_q) seen_q <= far_q;          // back to nxt
                    if (right_q || (some_q && fits_q == '1)) agree_q <= 1'b1;
                    if (some_q && fits_q != '1)              fits_q  <= fits_q + 1'b1;
                end
            end
            gap <= (seen_q > nxt);
            if (r_v && !ahead_q && skip_q != '0) skip_q <= skip_q - 32'd1;

            // ---- number of the packet, on its way: registered in beat 5, + 1 for 'E', distance to `next`.  Done before the first record and before the end of the
            // shortest frame that is looked at (8 beats)
            if (s1_q) start_q <= num_q + 32'(eos_q);
            if (s2_q) begin
                ahead_q <= !away[32] && away != '0;
                skip_q  <= away[32] ? -away[31:0] : '0;
            end

            // ---- beats
            if (s_tvalid) begin
                if (bidx != 3'd7) bidx <= bidx + 3'd1;
                case (bidx)
                    3'd1: ok_q <= ok_q && s_tdata[47:32] == 16'h0008 && s_tdata[55:48] == 8'h45;
                    3'd2: ok_q <= ok_q && (s_tdata[47:32] & 16'hFF3F) == '0 && s_tdata[63:56] == 8'h11;           // no fragment, UDP
                    3'd3: begin
                        ok_q    <= ok_q && be32(s_tdata, 2) == cfg_ex_ip;
                        ip_hi_q <= {lane(s_tdata, 3'd6), lane(s_tdata, 3'd7)};
                    end
                    3'd4: ok_q <= ok_q && {ip_hi_q, lane(s_tdata, 3'd0), lane(s_tdata, 3'd1)} == cfg_my_ip &&
                                  be32(s_tdata, 2) == {cfg_ex_port, cfg_my_port};
                    3'd5: begin
                        ok_q     <= ok_q && (lane(s_tdata, 3'd2) == 8'h53 || lane(s_tdata, 3'd2) == 8'h45);        // S or E
                        eos_q    <= lane(s_tdata, 3'd2) == 8'h45;
                        num_q    <= be32(s_tdata, 3);
                        cnt_hi_q <= lane(s_tdata, 3'd7);
                        s1_q     <= 1'b1;
                    end
                    3'd6: count_q <= left;
                    default: ;
                endcase
                if (body) begin
                    left_q <= left_n;
                    pend_q <= pend_n;
                    hi_q   <= lane(s_tdata, 3'd7);
                    infl_q <= infl_n;
                    if (len_bad) bad_q <= 1'b1;
                    if (start) begin
                        len_q <= len_n;
                        sl_q  <= st_n[2:0];
                        rel_q <= {3'd0, !st_n[3]};
                        act_q <= 1'b1;
                        gap_q <= len_n[11:0] + 12'(st_n) - 12'd8;
                    end else begin
                        if (rel_q != '1) rel_q <= rel_q + 4'd1;
                        gap_q <= (at >= 12'd8) ? at - 12'd8 : 12'd0;
                    end
                    if (end_ev) begin
                        r_v    <= 1'b1;
                        r_type <= type_q;
                        r_len  <= len_q;
                    end
                end
                if (s_tlast) begin
                    fin_q    <= 1'b1;
                    mine_q   <= ok_q && bidx == 3'd7;
                    fin_ok_q <= !s_tuser && !(bad_q || len_bad) && left_n == '0 && !infl_n && !pend_n && ok_q && bidx == 3'd7;
                    bidx <= '0; ok_q <= 1'b1; bad_q <= 1'b0; left_q <= '0; pend_q <= 1'b0; infl_q <= 1'b0; act_q <= 1'b0; gap_q <= '0;
                end
            end
        end
    end

`ifndef SYNTHESIS
    // whatever the packets say
    logic [31:0] ck_next;
    always_ff @(posedge clk) begin
        ck_next <= nxt;
        if (!rst && !$isunknown(ck_next) && !$isunknown(nxt)) begin
            if (nxt < ck_next)           $fatal(1, "mdp_ouch_rx: the next number goes back");
            if (good && ahead_q && used != '0) $fatal(1, "mdp_ouch_rx: messages behind a gap are used");
        end
    end
`endif
endmodule

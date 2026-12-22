// mdp_itch_unit -- realigns ONE message block into fixed word positions.
//
// A block's body starts at an arbitrary byte lane r of a beat, so body byte (8k + i) arrives in
// lane (r + i) mod 8.  Rotating each beat right by r lanes puts every byte in its final lane; what
// depends on r is only WHICH word it belongs to: with word `widx` in progress, rotated byte i
// completes word widx when r + i >= 8 and already belongs to word widx+1 when r + i < 8.  Both are
// written in the same cycle (word k -> msg[319-64k -: 64], so message byte 0 is always
// msg[319:312]).  Every byte is therefore in `msg` one cycle after its beat, for every start lane:
// nothing waits for a following beat.  The bytes of the beat that carried the length prefix arrive
// before the unit knows r; they are taken from the previous-beat register on the first tick.
// Two units alternate between consecutive blocks so one can present a block while the other fills.
//
// The unit never decides that a block is complete by itself: the parent's
// block tracker raises `end_ev` in the beat that holds the block's last byte,
// and only if that byte really arrived.  The message is presented in the next cycle, always.
// A truncated block never finishes; the parent clears it at the end of the frame.
module mdp_itch_unit #(
    parameter int TS_W = 40
) (
    input  logic         clk,
    input  logic         rst,
    input  logic         tick,        // a new {prv, cur} beat pair is valid this cycle
    input  logic [63:0]  prv,
    input  logic [63:0]  cur,
    input  logic         load,        // start a block (tick-aligned, unit must be idle)
    input  logic         ld_en,       // capture ld_* (load, or a length that turns out to be illegal)
    input  logic [2:0]   ld_r,        // lane where the body starts
    input  logic         ld_skip1,    // body starts in the NEXT beat: the first tick is a skip
    input  logic [15:0]  ld_len,      // body length in bytes
    input  logic [15:0]  ld_blk,      // index of this block within the packet
    input  logic         end_ev,      // last byte of this unit's block is in the current beat
    input  logic [TS_W-1:0] ts_in,    // hardware time in the cycle of end_ev (latched with it)
    input  logic         clear,       // frame over: abandon any unfinished block
    input  logic [16:0]  skip,        // blocks with index < skip are retransmitted duplicates
    input  logic         skip_new,    // `skip` is being updated this cycle (only block 0 can end now) ...
    input  logic         skip_any,    // ... and this says whether the new value is non-zero
    output logic         done_msg,    // pulse: block complete, `msg` / `o_len` hold it
    output logic         done_dup,    // pulse: block complete but a duplicate (discard)
    output logic [15:0]  o_len,
    output logic [TS_W-1:0] o_ts,     // arrival time of the block's last byte (valid with done_msg)
    output logic [319:0] msg
);
    logic        active, skip1;
    logic [2:0]  r, widx;
    logic [15:0] blk;

    // rotate right by r lanes: byte i of the result is lane (i + r) mod 8
    logic [63:0] crot, prot;
    logic [7:0]  wrap;                // rotated byte i comes from lane i + r - 8: it completes word widx
    always_comb begin
        for (int i = 0; i < 8; i++) begin
            crot[8*i +: 8] = cur[{3'(i) + r, 3'b000} +: 8];
            prot[8*i +: 8] = prv[{3'(i) + r, 3'b000} +: 8];
            wrap[i]        = (4'(i) + {1'b0, r}) >= 4'd8;
        end
    end

    wire wr  = tick && active && !skip1;
    wire dup = skip_new ? skip_any : ({1'b0, blk} < skip);

    always_ff @(posedge clk) begin
        done_msg <= 1'b0;
        done_dup <= 1'b0;
        if (rst) begin
            active   <= 1'b0;
            skip1    <= 1'b0;
            r        <= 3'd0;
            widx     <= 3'd0;
            blk      <= 16'd0;
            o_len    <= 16'd0;
            msg      <= 320'd0;
            o_ts     <= '0;
        end else begin
            if (wr) begin
                // byte i of word w is message byte 8w+i, stored at msg[319 - 8*(8w+i) -: 8] (network order)
                for (int i = 0; i < 8; i++) begin
                    if (widx == 3'd0 && !wrap[i]) msg[319 - 8*i -: 8] <= prot[8*i +: 8];
                    for (int w = 0; w < 5; w++) begin
                        if (widx == 3'(w)     &&  wrap[i])          msg[319 - 64*w - 8*i -: 8] <= crot[8*i +: 8];
                        if (widx + 3'd1 == 3'(w) && !wrap[i] && w != 0) msg[319 - 64*w - 8*i -: 8] <= crot[8*i +: 8];
                    end
                end
                if (widx != 3'd5) widx <= widx + 3'd1;      // 5: past the 40 bytes that are kept
            end
            if (tick && active) skip1 <= 1'b0;
            if (end_ev) begin
                o_ts     <= ts_in;
                active   <= 1'b0;
                done_msg <= !dup;
                done_dup <= dup;
            end
            if (load) active <= 1'b1;
            // Wide registers load on `ld_en`, which does not wait for the minimum-length check: the unit is
            // idle whenever a length is read, so capturing a rejected one is harmless (active stays 0).
            if (ld_en) begin
                skip1    <= ld_skip1;
                r        <= ld_r;
                widx     <= 3'd0;
                blk      <= ld_blk;
                o_len    <= ld_len;
            end
            if (clear) active <= 1'b0;
        end
    end
endmodule

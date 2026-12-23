// mdp_lat_hist -- 64-bin latency histogram in one block RAM, fed by the registered output of mdp_lat_stats.
//
// Nothing here is on the order path: the input is already a register, and no signal goes back.
//
// Bins are log-linear (the scheme of HDR histograms).  With u = lat >> UNIT_SH (UNIT_SH = 10: units of 4 ns when the
// timestamp has 8 fractional bits):
//   u <   16        bin = u                               exact units:  0 to 64 ns in steps of 4 ns
//   u >=  16        bin = 8*(p-2) + the 3 bits below the leading one, p = position of the leading one
//                                                         8 bins per octave: at most 12.5 % wide, up to 4,096 ns
//   u >= 1024       bin 63 (which starts at 3,840 ns), so nothing is ever left out
// One 6.4 ns clock cycle is wider than a 4 ns bin, so up to 64 ns every cycle count has a bin of its own.
//
// Counting is read-modify-write: S1 reads the RAM, S2 is the RAM's output register, S3 adds one and writes.  An event can
// be taken in every cycle; a count that is not in the RAM yet comes from the last two writes (d = 1 and d = 2).
// `clear` takes one cycle: every bin has a valid bit in a flop, and an invalid bin counts from 0.  It discards the same
// events as in mdp_lat_stats (all presented up to and including the clear cycle), so once the pipeline has drained the
// bins add up to s_cnt.  Counts are modulo 2^CNT_W, like s_cnt.
//
// Host read: pulse rd_en with rd_bin; rd_valid / rd_cnt follow, normally 4 cycles later.  Events have priority on the
// single RAM read port, so a read waits while events arrive in every cycle (orders are at least 12 cycles apart).
// A new rd_en replaces a request that is still waiting.
module mdp_lat_hist #(
    parameter int W       = 40,
    parameter int UNIT_SH = 10,
    parameter int CNT_W   = 32
) (
    input  logic             clk,
    input  logic             rst,
    input  logic             clear,
    input  logic             valid,
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [W-1:0]     lat,        // the low UNIT_SH bits only matter below the resolution of a bin
    /* verilator lint_on UNUSEDSIGNAL */
    input  logic             rd_en,
    input  logic [5:0]       rd_bin,
    output logic             rd_valid,
    output logic [CNT_W-1:0] rd_cnt
);
    localparam int UW = W - UNIT_SH;

    function automatic logic [5:0] bin_of(input logic [UW-1:0] u);
        bin_of = u[5:0];                                       // u < 16
        for (int p = 4; p < 10; p++)
            if (u[p]) bin_of = {3'(p - 2), u[p-1 -: 3]};       // the highest set bit wins
        if (|u[UW-1:10]) bin_of = 6'd63;
    endfunction

    (* ram_style = "block" *) logic [CNT_W-1:0] mem [0:63];
    logic [63:0]      used;                                    // bin written since the last clear
    logic             v1, v2, v3, v4;                          // event in S1, S2, S3; v4: written in the last cycle
    logic [5:0]       b1, b2, b3, b4;
    logic [CNT_W-1:0] q2, q3;                                  // RAM output, its output register
    logic             m1, m2, u3;                              // S3: same bin as one / two slots ahead; bin in use
    logic [CNT_W-1:0] w1, w2;                                  // counts written one / two cycles ago
    logic             h_req, h2, h3, h2_used, h3_used;         // host read: waiting, in S2, in S3
    logic [5:0]       h_bin;

    wire              h_go  = h_req && !v1;
    wire  [5:0]       raddr = v1 ? b1 : h_bin;
    wire  [CNT_W-1:0] base  = m1 ? w1 : (m2 ? w2 : (u3 ? q3 : '0));
    wire  [CNT_W-1:0] next  = base + 1'b1;

    initial for (int i = 0; i < 64; i++) mem[i] = '0;
    always_ff @(posedge clk) begin
        q2 <= mem[raddr];                                      // read-first: a same-cycle write is not seen
        q3 <= q2;
        if (v3) mem[b3] <= next;                               // harmless during a clear: the valid bit decides
    end

    always_ff @(posedge clk) begin
        b1 <= bin_of(lat[W-1:UNIT_SH]);
        b2 <= b1;
        b3 <= b2;
        b4 <= b3;
        m1 <= v3 && (b3 == b2);
        m2 <= v4 && (b4 == b2);
        u3 <= used[b2];
        w1 <= next;
        w2 <= w1;
        h2_used <= used[h_bin];                                // sampled with the RAM read, so both are equally old
        h3_used <= h2_used;
        rd_cnt  <= h3_used ? q3 : '0;
        if (rst || clear) begin
            v1   <= 1'b0;
            v2   <= 1'b0;
            v3   <= 1'b0;
            v4   <= 1'b0;
            used <= '0;
        end else begin
            v1 <= valid;
            v2 <= v1;
            v3 <= v2;
            v4 <= v3;
            if (v3) used[b3] <= 1'b1;
        end
        if (rst) begin
            h_req    <= 1'b0;
            h2       <= 1'b0;
            h3       <= 1'b0;
            rd_valid <= 1'b0;
        end else begin
            h_req    <= rd_en || (h_req && !h_go);
            h2       <= h_go;
            h3       <= h2;
            rd_valid <= h3;
        end
        if (rd_en) h_bin <= rd_bin;
    end
endmodule

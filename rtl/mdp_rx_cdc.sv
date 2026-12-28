// mdp_rx_cdc -- brings the frames of one receive line from the clock of its MAC into the network clock.
//
//   s_axis (rclk, no back-pressure) -> mdp_async_fifo -> m_axis (clk, always taken)
//
// Each 10 Gb/s line has a clock of its own, recovered from the signal: nominally that of the network clock, really up to 200 ppm
// away from it.  A beat is offered on m_* as soon as its write pointer has crossed, so a frame may have idle cycles inside it there.
//
// A 16-place FIFO that is read in every cycle does not fill up as long as rclk is at most a little faster than clk (over a frame of 1,514
// bytes 200 ppm are 0.04 beats).  If it does all the same, a frame with a hole must not pass for a good one: the checksum was judged by the MAC,
// before the hole.  So the rest of such a frame is left out, and as soon as there is a place an end is written for it that says
// "damaged".  A frame that finds no place for its first beat, or comes while that end is still waiting, is left out as a whole.
// `ovf` pulses once for every frame that is lost like this (rclk domain).
module mdp_rx_cdc #(
    parameter int AW = 4
) (
    input  logic        rclk,               // clock of the line
    input  logic        rrst,
    input  logic [63:0] s_tdata,
    input  logic [7:0]  s_tkeep,
    input  logic        s_tvalid,
    input  logic        s_tlast,
    input  logic        s_tuser,            // with s_tlast: damaged
    output logic        ovf,
    input  logic        clk,                // network clock
    input  logic        rst,
    output logic [63:0] m_tdata,
    output logic [7:0]  m_tkeep,
    output logic        m_tvalid,
    output logic        m_tlast,
    output logic        m_tuser
);
    localparam logic [73:0] END_BAD = {1'b1, 1'b1, 8'h01, 64'd0};

    logic        full, empty;
    logic        open_q;                    // the last beat in the FIFO is not the end of its frame
    logic        skip_q;                    // the frame on s_* is lost, up to its last beat
    logic        end_q;                     // END_BAD has to be written
    logic [73:0] head;
    wire         lose  = s_tvalid && !skip_q && (full || end_q);
    wire         store = s_tvalid && !skip_q && !full && !end_q;

    always_ff @(posedge rclk) begin
        if (rrst) begin
            open_q <= 1'b0; skip_q <= 1'b0; end_q <= 1'b0; ovf <= 1'b0;
        end else begin
            ovf <= lose;
            if (lose)                       skip_q <= !s_tlast;
            else if (s_tvalid && s_tlast)   skip_q <= 1'b0;
            if (lose)                       open_q <= 1'b0;
            else if (store)                 open_q <= !s_tlast;
            end_q <= (lose && open_q) || (end_q && full);
        end
    end

    /* verilator lint_off PINCONNECTEMPTY */
    mdp_async_fifo #(.W(74), .AW(AW), .REG_OUT(1)) u_fifo (
        .wclk(rclk), .wrst(rrst), .wr_en(store || (end_q && !full)), .wr_data(end_q ? END_BAD : {s_tuser, s_tlast, s_tkeep, s_tdata}),
        .wfull(full), .wovf(), .wcount(),
        .rclk(clk), .rrst(rst), .rd_en(1'b1), .rd_data(head), .rempty(empty), .rcount()
    );
    /* verilator lint_on PINCONNECTEMPTY */

    assign m_tvalid = !empty;
    assign {m_tuser, m_tlast, m_tkeep, m_tdata} = head;
endmodule

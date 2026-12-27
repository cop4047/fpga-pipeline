// mdp_tx_fifo -- between the order transmitter, which cannot wait, and a MAC, which may not be ready (AXI-Stream with tready).
//
//   mdp_ouch_tx --s_*--> [ 2^AW beats, bypassed while empty ] --m_*--> MAC
//
// Bypass: while nothing is stored, m_* is s_* in the same cycle, so a MAC that is ready sees every beat exactly when it would without this module.
// A beat that the MAC does not take is stored, and so is every one behind it until the FIFO is empty again.  Once m_tvalid is up it stays, with the
// same data, until the MAC takes the beat.  m_tvalid does not depend on m_tready.
//
// No loss: the transmitter may start a frame only while `room` is 1.  Then all FRAME beats fit even if the MAC takes none of them.  An order that may
// not start waits in the order FIFO in front of the transmitter.  `room` comes from registers only: it looks at the count of the cycle before, which
// can be too low by two beats, so two places are kept free for them.
//
// Kill switch: a frame whose first beat has been on m_* is finished, never cut.  Those behind it are taken out of the FIFO, one beat per cycle, and
// each one pulses `dropped`.  So the kill reaches every order that has not begun on m_axis, as it did without the FIFO.  The caller holds `kill`
// until nothing is stored (`count` is 0), and starts no frame while it is up.
//
// `s_stamp` belongs to the first beat of a frame (s_first) and comes out with it: m_first in the cycle in which the MAC takes that beat.
module mdp_tx_fifo #(
    parameter int AW    = 6,            // 64 beats: five order frames of 12
    parameter int FRAME = 12,           // beats in a frame
    parameter int SW    = 40
) (
    input  logic          clk,
    input  logic          rst,
    input  logic          kill,
    // from the transmitter: a frame is FRAME consecutive beats
    input  logic [63:0]   s_tdata,
    input  logic [7:0]    s_tkeep,
    input  logic          s_tvalid,
    input  logic          s_tlast,
    input  logic          s_first,
    input  logic [SW-1:0] s_stamp,
    output logic          room,         // a frame that starts at the end of this cycle fits
    // to the MAC
    output logic [63:0]   m_tdata,
    output logic [7:0]    m_tkeep,
    output logic          m_tvalid,
    output logic          m_tlast,
    input  logic          m_tready,
    output logic          m_first,      // the MAC takes the first beat of a frame in this cycle
    output logic [SW-1:0] m_stamp,      // valid with m_first
    output logic          dropped,      // the kill switch has taken out a whole frame
    output logic [AW:0]   count
);
    localparam int W = 74 + SW;

    logic         empty, ovf;
    logic [W-1:0] head;
    logic         first, last;
    logic         dump_q;               // beats are taken out and not shown

    wire [W-1:0]  s_word = {s_stamp, s_first, s_tlast, s_tkeep, s_tdata};
    assign {m_stamp, first, last, m_tkeep, m_tdata} = empty ? s_word : head;
    assign m_tlast  = last;

    wire any  = s_tvalid || !empty;     // there is a beat
    assign m_tvalid = any && !dump_q;
    wire go   = any && (m_tready || dump_q);          // it leaves at the end of this cycle, to the MAC or to nowhere
    assign m_first  = m_tvalid && m_tready && first;
    assign dropped  = any && dump_q && last;

    mdp_fifo #(.W(W), .AW(AW)) u_fifo (
        .clk(clk), .rst(rst),
        .wr_en(s_tvalid && !(empty && go)), .wr_data(s_word),
        .rd_en(go && !empty), .rd_data(head),
        .empty(empty), .count(count), .ovf(ovf)
    );

    // Between two frames is the only place where taking out may begin or end.  A first beat that has been shown counts as begun, taken or not.
    // The beats of a frame come one per cycle, so without a beat nothing is open.
    wire between = !any || (go && last);
    always_ff @(posedge clk) begin
        if (rst) begin
            dump_q <= 1'b0;
            room   <= 1'b0;
        end else begin
            if (between) dump_q <= kill;
            room <= (count <= (AW+1)'((1 << AW) - FRAME - 2));
        end
    end

`ifndef SYNTHESIS
    logic          ck_v, ck_wait, ck_open;          // ck_open: a frame has begun to leave and is not over
    logic [72:0]   ck_beat;
    always_ff @(posedge clk) begin
        ck_v    <= !rst;
        ck_open <= !rst && (any ? !(go && last) : ck_open);
        ck_wait <= !rst && m_tvalid && !m_tready;
        ck_beat <= {m_tlast, m_tkeep, m_tdata};
        if (!rst && ck_v) begin
            if (ovf) $fatal(1, "mdp_tx_fifo: a beat of an order is lost");
            if (ck_wait && (!m_tvalid || ck_beat !== {m_tlast, m_tkeep, m_tdata})) $fatal(1, "mdp_tx_fifo: a beat that the MAC has not taken has changed");
            if (any ? first == ck_open && !(ck_wait && first) : ck_open) $fatal(1, "mdp_tx_fifo: a frame without a beginning, with a hole, or two in one");
        end
    end
`else
    wire unused_ovf = ovf;
`endif
endmodule

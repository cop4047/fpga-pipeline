// mdp_fifo -- small synchronous first-word-fall-through FIFO.
// LUTRAM storage (maps to distributed RAM on Xilinx).  A write while full is
// dropped and reported on `ovf` -- the pipeline never back-pressures.
//
// Timing (v3): rd_data comes from a head register, not straight out of the
// LUTRAM.  The head register is loaded with mem[next read pointer] every cycle,
// with a forward from the write port when the word being written is the next
// one to be read, so rd_data == mem[rp] at all times exactly as before (same
// FWFT behaviour, cycle for cycle).  Consumers now see a flop instead of
// read-pointer -> LUTRAM -> mux, which used to sit in front of the book's own
// RAM reads.  Cost: W extra flops.
module mdp_fifo #(
    parameter int W  = 128,
    parameter int AW = 5
) (
    input  logic          clk,
    input  logic          rst,
    input  logic          wr_en,
    input  logic [W-1:0]  wr_data,
    input  logic          rd_en,
    output logic [W-1:0]  rd_data,
    output logic          empty,
    output logic [AW:0]   count,
    output logic          ovf
);
    logic [W-1:0] mem [0:(1<<AW)-1];
    logic [AW:0]  wp, rp, rp_p1;
    logic [W-1:0] head;

    assign count   = wp - rp;
    assign empty   = (wp == rp);
    assign rd_data = head;

    wire full = (count == (AW+1)'(1 << AW));
    wire push = wr_en && !full;
    wire pop  = rd_en && !empty;

    // next read pointer: a mux between two flops, no adder in the RAM address
    wire [AW-1:0] rp_n = pop ? rp_p1[AW-1:0] : rp[AW-1:0];

    always_ff @(posedge clk) begin
        if (push && (wp[AW-1:0] == rp_n)) head <= wr_data;
        else                            head <= mem[rp_n];
        if (push) mem[wp[AW-1:0]] <= wr_data;
    end

    always_ff @(posedge clk) begin
        ovf <= 1'b0;
        if (rst) begin
            wp    <= '0;
            rp    <= '0;
            rp_p1 <= (AW+1)'(1);
        end else begin
            if (wr_en) begin
                if (full) ovf <= 1'b1;
                else      wp  <= wp + 1'b1;
            end
            if (pop) begin
                rp    <= rp_p1;
                rp_p1 <= rp_p1 + 1'b1;
            end
        end
    end
endmodule

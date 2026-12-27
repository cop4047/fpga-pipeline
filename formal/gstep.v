// Two cells that slang cannot express; read with read_verilog.  async_fifo.sv declares them as black boxes.
module gstep #(parameter W = 1, parameter INIT = 0) (input [W-1:0] d, output reg [W-1:0] q);     // the value one global step ago
    initial q = INIT;
    always @($global_clock) q <= d;
endmodule
module anyval #(parameter W = 1) (output [W-1:0] y);                                             // another arbitrary value in every step
    assign y = $anyseq;
endmodule

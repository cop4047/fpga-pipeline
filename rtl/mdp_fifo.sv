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

`ifndef SYNTHESIS
    // Overflow and underflow: a write while full and a read while empty must leave the pointers and the stored words alone,
    // and a dropped write must be reported, exactly once.  (A drop itself is legal here; whoever must not drop asserts that.)
    int           ck_occ;                    // counted independently of the pointers
    logic         ck_v, ck_drop, ck_pop, ck_push;
    logic [AW:0]  ck_cnt;
    always_ff @(posedge clk) begin
        ck_v    <= !rst;
        ck_drop <= wr_en && (ck_occ == (1 << AW));
        ck_push <= wr_en && (ck_occ != (1 << AW));
        ck_pop  <= rd_en && (ck_occ != 0);
        ck_cnt  <= count;
        if (!rst && ck_v) begin
            if (push && ck_occ == (1 << AW)) $fatal(1, "mdp_fifo: overflow, write accepted while full");
            if (pop  && ck_occ == 0)         $fatal(1, "mdp_fifo: underflow, read accepted while empty");
            if (count > (AW+1)'(1 << AW)) $fatal(1, "mdp_fifo: overflow, %0d words in %0d places", count, 1 << AW);
            if (count !== ck_cnt + (AW+1)'(ck_push) - (AW+1)'(ck_pop)) $fatal(1, "mdp_fifo: occupancy went from %0d to %0d", ck_cnt, count);
            if (ovf !== ck_drop) $fatal(1, "mdp_fifo: dropped write not reported, or reported without a drop");
            if (!empty && rd_data !== mem[rp[AW-1:0]]) $fatal(1, "mdp_fifo: head register is not the oldest word");
        end
    end
    always_ff @(posedge clk)
        if (rst) ck_occ <= 0;
        else     ck_occ <= ck_occ + 32'(wr_en && (ck_occ != (1 << AW))) - 32'(rd_en && (ck_occ != 0));
`endif
endmodule

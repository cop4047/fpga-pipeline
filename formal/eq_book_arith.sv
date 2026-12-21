// Equivalence check for the carry-free tests used in mdp_book (v3).
// Proved for all 2^64 input pairs with:  yosys -s formal/eq_book_arith.ys
module eq_book_arith (input logic [31:0] a, input logic [31:0] b, input logic del,
                      output logic ok);
    // a = lvl_rd, b = m_shs (Add);  a = oq_rem, b = m_shs (Execute)
    wire add_nz_ref = ((a + b) != 32'd0);
    wire add_nz_new = ((a ^ b) != {a[30:0] | b[30:0], 1'b0});

    wire [31:0] delta_ref = (del || (b >= a)) ? a : b;
    wire [31:0] rem_ref   = a - delta_ref;
    wire        vld_ref   = (rem_ref != 32'd0);

    wire [32:0] diff      = {1'b0, a} - {1'b0, b};
    wire        exe_all   = del || diff[32];
    wire [31:0] delta_new = exe_all ? a : b;
    wire [31:0] rem_new   = exe_all ? 32'd0 : diff[31:0];
    wire        vld_new   = !exe_all && (a != b);

    assign ok = (add_nz_ref == add_nz_new) && (delta_ref == delta_new) &&
                (rem_ref == rem_new) && (vld_ref == vld_new);
endmodule

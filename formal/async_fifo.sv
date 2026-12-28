// mdp_async_fifo with two clocks that have nothing to do with each other: in every global step each of them may rise, fall or stay as it is, so every
// ratio, phase and drift is included, and so are clocks that stop.
//
// Metastability: `mdp_sync2` is replaced by the model below.  Each bit that changed in the last global step, or changes in this one, resolves to its
// old or its new value as it likes, on its own.  This covers what mdp_sync2 promises for (Gray code, one bit per edge), not a first flop that is
// still undecided a whole period later.
(* blackbox *) module gstep #(parameter int W = 1, parameter int INIT = 0) (input logic [W-1:0] d, output logic [W-1:0] q);
endmodule
(* blackbox *) module anyval #(parameter int W = 1) (output logic [W-1:0] y);
endmodule

module mdp_sync2 #(parameter int W = 1) (
    input  logic         clk,
    input  logic [W-1:0] d,
    output logic [W-1:0] q
);
    logic [W-1:0] s1, s2, d_last, late;
    gstep #(.W(W)) u_last (.d(d), .q(d_last));
    anyval #(.W(W)) u_any (.y(late));
    always_ff @(posedge clk) begin
        s1 <= (d & ~late) | (d_last & late);
        s2 <= s1;
    end
    assign q = s2;
endmodule

module async_fifo_props #(
    parameter int W  = 344,
    parameter int AW = 5,
    parameter int REG_OUT = 0,
    parameter int HOLD = 3                                     // edges of each clock, both resets on, after the first such edge of the other one
) (
    input logic wclk, wrst, wr_en, rclk, rrst, rd_en, pick,
    input logic [W-1:0] wr_data
);
    localparam int N = 1 << AW;
    typedef logic [AW:0] ptr;
    logic         wfull, wovf, rempty;
    logic [AW:0]  wcount, rcount;
    logic [W-1:0] rd_data;
    mdp_async_fifo #(.W(W), .AW(AW), .REG_OUT(REG_OUT)) dut (.*);

    function automatic ptr g2b(input ptr g);
        for (int i = 0; i <= AW; i++) g2b[i] = ^(g >> i);
    endfunction

    // ---- resets.  They come at any time, together or one after the other, and stay until each clock has had one edge with both on and
    //      HOLD more after the first one of the other clock.  Then they go in any order.  `ok`: that has been the case since the last reset came.
    logic       ok, ok_l, wclk_l, rclk_l, wrst_l, rrst_l;
    logic [2:0] nw, nr, nw_l, nr_l;
    gstep #(.W(1)) u0 (.d(ok),   .q(ok_l));
    gstep #(.W(1), .INIT(1)) u1 (.d(wclk), .q(wclk_l));
    gstep #(.W(1), .INIT(1)) u2 (.d(rclk), .q(rclk_l));
    gstep #(.W(1), .INIT(1)) u3 (.d(wrst), .q(wrst_l));
    gstep #(.W(1), .INIT(1)) u4 (.d(rrst), .q(rrst_l));
    gstep #(.W(3)) u5 (.d(nw), .q(nw_l));
    gstep #(.W(3)) u6 (.d(nr), .q(nr_l));
    wire w_edge = wclk && !wclk_l, r_edge = rclk && !rclk_l;
    wire come   = (wrst && !wrst_l) || (rrst && !rrst_l);      // a reset begins
    wire both   = wrst_l && rrst_l;                            // an edge samples what was there before it
    always_comb begin
        nw = come ? 3'd0 : nw_l + 3'(w_edge && both && (nw_l == 0 || nr_l != 0) && nw_l != 3'(HOLD + 1));
        nr = come ? 3'd0 : nr_l + 3'(r_edge && both && (nr_l == 0 || nw_l != 0) && nr_l != 3'(HOLD + 1));
        ok = nw == 3'(HOLD + 1) && nr == 3'(HOLD + 1);
        if (!ok_l) assume (wrst >= wrst_l && rrst >= rrst_l);  // a reset that is on stays on until it has been long enough
    end

    // ---- what has gone in and out, one counter per clock
    ptr           wn, rn;
    logic         trk, lost_q;
    ptr           at;                                          // number of the marked word
    logic [W-1:0] val;
    always_ff @(posedge wclk) begin
        lost_q <= !wrst && wr_en && wfull;
        if (wrst) begin
            wn  <= '0;
            trk <= 1'b0;
        end else if (wr_en && !wfull) begin
            wn <= wn + 1'b1;
            if (pick || (trk && at == ptr'(wn - ptr'(N)))) trk <= pick;      // a new mark; or the old number is so old that it comes again
            if (pick) begin at <= wn; val <= wr_data; end
        end
    end
    always_ff @(posedge rclk) begin
        if (rrst)                  rn <= '0;
        else if (rd_en && !rempty) rn <= rn + 1'b1;
    end
    wire ptr occ  = wn - rn;
    wire     live = trk && ptr'(at - rn) < occ;                // written and not read yet

    // the pointers as they are under way, in binary.  s1, s2: first and second flop.  l: one global step ago
    wire ptr p1 = g2b(dut.u_w2r.s1), p2 = g2b(dut.u_w2r.s2), pl = g2b(dut.u_w2r.d_last);
    wire ptr q1 = g2b(dut.u_r2w.s1), q2 = g2b(dut.u_r2w.s2), ql = g2b(dut.u_r2w.d_last);

    always_comb if (ok) begin
        // the ports
        a_over:   assert (occ <= ptr'(N));                                             // no unread word is overwritten
        a_under:  assert (rempty || occ != '0);                                        // nothing is read that is not there
        a_full:   assert (wfull || occ != ptr'(N));
        a_word:   assert (!(live && at == rn && !rempty) || rd_data == val);           // the oldest word, as it was written
        a_ovf:    assert (wovf == lost_q);
        a_wcount: assert (wcount >= occ && wcount <= ptr'(N));
        a_rcount: assert (rcount <= occ);
        // the registers
        i_bin:    assert (dut.wbin == wn && dut.rbin == rn);
        i_gray:   assert (dut.wgray == (wn ^ (wn >> 1)) && dut.rgray_r == (rn ^ (rn >> 1)));
        i_w2r:    assert (ptr'(p2 - rn) <= ptr'(p1 - rn) && ptr'(p1 - rn) <= ptr'(pl - rn) && ptr'(pl - rn) <= occ && ptr'(wn - pl) <= ptr'(1));
        i_r2w:    assert (occ <= ptr'(wn - ql) && ptr'(wn - ql) <= ptr'(wn - q1) && ptr'(wn - q1) <= ptr'(wn - q2) && ptr'(wn - q2) <= ptr'(N) && ptr'(rn - ql) <= ptr'(1));
        i_empty:  assert (rempty || p2 != rn);
        i_full:   assert (wfull || ptr'(wn - q2) != ptr'(N));
        i_mark:   assert (!trk || (wn != at && ptr'(wn - at) <= ptr'(N)));                // one of the last N words
        i_mem:    assert (!live || dut.mem[at[AW-1:0]] == val);
        i_out:    assert (rempty || rd_data == dut.mem[rn[AW-1:0]]);
        i_wrst:   assert (!wrst || (wn == '0 && !wfull && !trk));                    // still on: this side has not started
        i_rrst:   assert (!rrst || (rn == '0 && rempty));
    end
    // how a reset gets through: first the own registers, then the synchroniser of the other clock, whose first edge may still see the old value
    always_comb if (!ok) begin
        r_on:     assert (wrst || rrst);
        r_both:   assert ((nw == 0 && nr == 0) || (wrst && rrst));
        r_order:  assert (nw <= 3'(HOLD + 1) && nr <= 3'(HOLD + 1) && (nw <= 3'd1 || nr != 0) && (nr <= 3'd1 || nw != 0));
        r_w:      assert (nw == 0 || (wn == '0 && dut.wbin == '0 && dut.wgray == '0 && !wfull && !trk && wovf == lost_q));
        r_r:      assert (nr == 0 || (rn == '0 && dut.rbin == '0 && dut.rgray_r == '0 && rempty));
        r_r2w:    assert ((nw < 3'd2 || dut.u_r2w.d_last == '0) && (nw < 3'd3 || dut.u_r2w.s1 == '0) && (nw < 3'd4 || dut.u_r2w.s2 == '0));
        r_w2r:    assert ((nr < 3'd2 || dut.u_w2r.d_last == '0) && (nr < 3'd3 || dut.u_w2r.s1 == '0) && (nr < 3'd4 || dut.u_w2r.s2 == '0));
    end
    always_comb if (ok && !wrst && !rrst) begin
        c_full:   cover (occ == ptr'(N) && wfull);
        c_late:   cover (wfull && occ == '0);                                          // as late as a flag can be
        c_drop:   cover (wovf);
        c_word:   cover (live && at == rn && !rempty && at != '0);
        c_both:   cover (w_edge && r_edge && wn != '0 && rn != '0);
        c_mixed:  cover (dut.u_w2r.s1 != dut.u_w2r.d && dut.u_w2r.s1 == dut.u_w2r.d_last && r_edge);
    end
endmodule

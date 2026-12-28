// Is the read port of the order table only enabled when a message is accepted, as docs/PTP_CDC.md, syn/cdc.xdc and the waiver in syn/cdc_check.tcl say?
// The book behind the crossing FIFO, wired as in mdp_itch_top with ASYNC_CORE = 1.  Pairs of messages, the second one 1 to 8 network cycles behind the first; the first is a replace or not.
`timescale 1ps/1ps
module open_tb;
    localparam int MW = 304 + 40, AW = `XMSG_AW;
    logic clk = 0, clk_core = 0, rst = 1;
    always #3200 clk = !clk;
    always #2503 clk_core = !clk_core;                          // about 200 MHz, and every phase comes up
    logic          wr = 0, empty, rdy, rdy_in;
    logic [MW-1:0] word = '0, head;
    mdp_async_fifo #(.W(MW), .AW(AW)) u_msg_fifo (
        .wclk(clk), .wrst(rst), .wr_en(wr), .wr_data(word), .wfull(), .wovf(), .wcount(),
        .rclk(clk_core), .rrst(rst), .rd_en(!empty && rdy_in), .rd_data(head), .rempty(empty), .rcount());
    mdp_itch_book #(.ORD_AW(10)) u_book (
        .clk(clk_core), .rst(rst), .in_valid(!empty), .in_len(head[303:288]), .in_data(head[287:0]), .in_ts(head[MW-1:304]), .in_ready(rdy_in), .ready(rdy), .busy(),
        .cfg_base_px({8{32'd1000000}}), .cfg_buy_px('0), .cfg_qty(32'd100), .cfg_en(1'b1), .cfg_trading('1), .cfg_sig_en(1'b0), .cfg_sig_edge('0), .cfg_x_guard(1'b0),
        .cfg_max_qty(32'd1000), .cfg_max_exp(32'd1000), .cfg_col_lo('0), .cfg_col_hi('1), .kill(1'b0), .exp_clr('0),
        .rel_valid(1'b0), .rel_sym('0), .rel_ep('0), .rel_sh('0), .cfg_watch({8{"TEST    "}}),
        .fire_px(), .fire_sig(), .fire_neg(), .ord_valid(), .ord_sym(), .ord_lvl(), .ord_base(), .ord_qty(), .ord_ep(), .ord_ts(),
        .rej_valid(), .rej_sym(), .rej_reason(), .trading(), .drop_valid(), .drop_reason(), .ign_valid(),
        .tob_valid(), .tob_sym(), .tob_bid_vld(), .tob_bid_px(), .tob_ask_vld(), .tob_ask_px());

    int reads = 0, open = 0, open_other = 0, moves = 0, leaks = 0, seed = 1;
    bit replace;
    always @(posedge clk_core) if (!rst && rdy && u_book.ord_rd_en) begin
        reads++;
        if (empty) begin if (replace) open++; else open_other++; end
    end
    // the word in front of the port moves with the other clock, in a cycle in which the port is open; does the address at the port move as well?
    // Only changes more than 1 ns behind the edge count: at the edge itself the FIFO goes on to its next place, which is this clock's own doing.
    logic [9:0] addr;
    time        edge_t = 0;
    always @(posedge clk_core) begin edge_t = $time; #1000 addr = u_book.ord_raddr; end
    always @(u_book.in_idx) if (!rst && rdy && $time > edge_t + 1000) begin
        #1 if (u_book.ord_rd_en && empty) begin moves++; if (u_book.ord_raddr !== addr) leaks++; end
    end
    task automatic send(input bit u);
        @(negedge clk);
        for (int i = 0; i < MW; i += 32) word[i +: 32] = $random(seed);
        word[287:280] = u ? "U" : "D"; word[303:288] = u ? 16'd35 : 16'd19;
        wr = 1; @(negedge clk); wr = 0;
    endtask
    initial begin
        repeat (8) @(negedge clk);
        rst = 0;
        wait (rdy);
        for (int k = 0; k < 4000; k++) begin
            repeat (20) @(negedge clk);                          // the pair in front is through
            replace = k[0];
            send(replace);
            repeat (int'($unsigned($random(seed)) % 8)) @(negedge clk);
            send(1'b0);
        end
        repeat (20) @(negedge clk);
        $display("RESULT reads=%0d open=%0d open_other=%0d moves=%0d leaks=%0d", reads, open, open_other, moves, leaks);
        $finish;
    end
endmodule

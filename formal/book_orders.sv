// mdp_itch_book, order table: forwarding makes every step see the table as if all older steps had already been written.
//
// The reference is a plain read of the RAM with the writes that are still on their way put on top, in order: first the step in WR, then the step in RD.
// The design never does that read: it looked at the RAM one or two cycles earlier and repairs the answer from three places (RD, WR, last write).
// Everything runs as in the real design, with free inputs: any bytes, any length, a message in every cycle or not, a reset in any cycle.
//
// Assumed: it starts with a reset.  Nothing about the messages, nothing about the contents of the table except what is asserted here as well (i_*).
module book_orders_props
`include "book_dut.svh"
    wire [ORD_AW-1:0] any_set = any[ORD_AW-1:0];               // one set, any set: what is shown for it holds for all

    // ---- the reference: the set that the step in DX asks for, as it will be when that step gets its turn
    wire [ORD_AW-1:0] set = dut.k_ref[ORD_AW-1:0];
    wire [TAG_W-1:0]  tag = dut.k_ref[63:ORD_AW];
    ord_t             w_ent, a_ent;                            // what they write
    assign w_ent = dut.w_ent;
    assign a_ent = dut.a_ent;
    wire              mine = (set == any_set);
    ord_t             ram [N_WAY], mid [N_WAY], now [N_WAY];   // as stored; with the write of WR on top; with both on top
    for (genvar i = 0; i < N_WAY; i++) begin : g_ram
        assign ram[i] = dut.g_way[i].ord_mem[any_set];
        always_comb begin
            mid[i] = (dut.w_v  && dut.w_idx == any_set && int'(dut.w_way) == i) ? w_ent : ram[i];
            now[i] = (dut.a_ok && dut.a_idx == any_set && int'(dut.a_way) == i) ? a_ent : mid[i];
        end
    end
    logic [N_WAY-1:0]   used, key, same;
    logic               found, clash;                          // the order is there; its key is, whoever has it
    logic [WAY_W-1:0]   place;
    ord_t               ent;
    always_comb begin
        ent   = '0;
        place = '0;
        for (int i = 0; i < N_WAY; i++) begin
            used[i] = now[i].vld;
            key[i]  = now[i].vld && now[i].tag[KEY_W-1:0] == tag[KEY_W-1:0];
            same[i] = now[i].vld && now[i].tag == tag;
            if (same[i]) begin ent = now[i]; place = WAY_W'(i); end
        end
        found = |same;
        clash = |key;
    end

    // ---- one cycle later the answers are in the registers of RD: compare them there.  A second step of a replace counts as an add
    logic             v_q, new_q, sub_q, red_q, found_q, clash_q, full_q;
    logic [N_WAY-1:0] used_q;
    logic [WAY_W-1:0] place_q;
    logic [31:0]      shs_q;
    ord_t             ent_q;
    wire              is_add = dut.dx_ph || dut.is_a || dut.is_f;
    wire              sub_ok = !is_add && dut.len_c;
    always_ff @(posedge clk) begin
        v_q     <= !rst && dut.dx_v && mine;
        new_q   <= is_add;
        sub_q   <= !is_add && (dut.is_e || dut.is_c || dut.is_x || dut.is_d || dut.is_u);
        red_q   <= dut.is_e || dut.is_c || dut.is_x;
        found_q <= found;
        clash_q <= clash;
        full_q  <= &used;
        used_q  <= used;
        place_q <= place;
        ent_q   <= ent;
        shs_q   <= dut.r_shs_r;
    end
    always_ff @(posedge clk) if (!first && !rst && v_q) begin
        a_hit:   assert (dut.e_hit == found_q);                                                    // known or unknown reference
        a_occ:   assert (dut.a_ph || dut.e_occ == (clash_q || full_q));                             // no place for a new order
        a_entry: assert (!(sub_q && found_q) || {dut.a_sym, dut.a_side, dut.a_lvl, dut.a_delta} == {ent_q.sym, ent_q.side, ent_q.lvl, ent_q.rem});
        a_place: assert (!(sub_q && found_q) || dut.a_way == place_q);                              // where it will be written back
        a_diff:  assert (!(sub_q && red_q && found_q) || ({dut.x_borrow, dut.x_diff} == {1'b0, ent_q.rem} - {1'b0, shs_q} && dut.x_ne == (ent_q.rem != shs_q)));
        a_free:  assert (!(new_q && dut.a_ok) || (!used_q[dut.a_way] && !clash_q));                 // a new order goes to a free place
    end

    // the second step of a replace: whether its new order fits is decided in RD of the FIRST step, from what DX sees in that cycle
    always_ff @(posedge clk) if (!first && !rst && mine && dut.dx_v && dut.dx_ph && dut.a_v && dut.a_ok) begin
        a_rep:   assert (dut.occ_new == (clash || (&used)));
        a_dup:   assert (!clash || dut.tag_new == found);
    end

    // ---- facts for the induction
    function automatic logic apart(input ord_t x, y);
        return !(x.vld && y.vld) || x.tag[KEY_W-1:0] != y.tag[KEY_W-1:0];
    endfunction
    function automatic logic step(input logic sub, here, input ord_t x, old);      // x is written; old is what one place holds, `here` is the place written to
        if (sub) return !here || (old.vld && old.tag == x.tag);
        return x.vld && !(old.vld && (here || old.tag[KEY_W-1:0] == x.tag[KEY_W-1:0]));
    endfunction
    for (genvar i = 0; i < N_WAY; i++) begin : g_inv
        // what was read, plus the write that went past it, is what is stored now
        ord_t q;
        assign q = (dut.l_v && dut.l_idx == set && int'(dut.l_way) == i) ? dut.l_ent : dut.q_ent[i];
        always_ff @(posedge clk) if (!first && !rst && mine && dut.dx_v) i_read: assert (q == ram[i]);
        // no two orders of a set have the same key, now and after each write
        for (genvar j = 0; j < i; j++)
            always_ff @(posedge clk) if (!first && !rst && !dut.init_busy) i_keys: assert (apart(ram[i], ram[j]) && apart(mid[i], mid[j]) && apart(now[i], now[j]));
        // a step on its way: a new order meets a free place and no order with its key, any other step the order that it changes
        always_ff @(posedge clk) if (!first && !rst) begin
            i_swept: assert (!(dut.init_busy && any_set < dut.init_cnt) || !ram[i].vld);              // the sweep after a reset has been here
            i_a: assert (!(dut.a_ok && dut.a_idx == any_set) || step(dut.a_sub, int'(dut.a_way) == i, a_ent, mid[i]));
            i_w: assert (!(dut.w_v  && dut.w_idx == any_set) || step(dut.w_sub, int'(dut.w_way) == i, w_ent, ram[i]));
            // and it does what the level side is told
            a_step_rd: assert (!(dut.a_ok && dut.a_idx == any_set && int'(dut.a_way) == i) || step_ok(dut.a_sub, dut.ord_c, dut.a_sym, dut.a_side, dut.a_lvl, dut.d_c, a_ent, mid[i]));
            a_whole:   assert (!(dut.a_ok && dut.a_idx == any_set && int'(dut.a_way) == i) || dut.a_delta == (dut.a_sub ? mid[i].rem : dut.d_c));   // a_delta: the whole order
            a_step_wr: assert (!(dut.w_v && dut.w_idx == any_set && int'(dut.w_way) == i) || step_ok(dut.w_sub, dut.w_ord, dut.w_sym, dut.w_side, dut.w_lvl, dut.w_delta, w_ent, ram[i]));
            a_shares:  assert (dut.init_busy || !ram[i].vld || ram[i].rem != 0);                                     // no order without shares rests in the table
        end
    end
    always_ff @(posedge clk) if (!first && !rst) begin
        i_v:    assert (v_q == (dut.a_v && dut.a_idx == any_set));
        i_init: assert (!dut.init_busy || !(dut.dx_v || dut.a_v || dut.w_v));
        i_half: assert (!dut.dx_ph || (dut.dx_v && dut.dx_u && dut.is_u && dut.a_v && dut.t_rep && !dut.a_ph && dut.len_ok));
        i_u:    assert (!dut.dx_v || dut.dx_u == (dut.is_u && dut.raw_len == 16'd35));
        i_ph:   assert (!dut.a_ph || (dut.a_v && !dut.dx_ph));
    end

    always_ff @(posedge clk) if (!first && !rst && dut.dx_v) begin
        c_rd:    cover (found && sub_ok && dut.f_a);                                                // the entry comes from RD, from WR, from the last write, from the RAM
        c_wr:    cover (found && sub_ok && !dut.f_a && dut.f_w);
        c_last:  cover (found && sub_ok && !dut.f_a && !dut.f_w && dut.f_l);
        c_ram:   cover (found && sub_ok && dut.f_q);
        c_three: cover (dut.f_a && dut.f_w && dut.f_l);                                             // all of them at once: the newest has to win
        c_gone:  cover (!found && dut.f_a && dut.f_w && w_ent.vld && !a_ent.vld);                   // taken out by the step right in front
        c_full:  cover (&used && is_add && dut.a_ok && dut.a_idx == set);
        c_rep:   cover (dut.dx_ph && dut.a_ok && clash && found);
    end
endmodule

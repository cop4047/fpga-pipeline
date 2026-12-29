// One receive line without its hold FIFO: the framer with WITNESS = 1 and the module that keeps the verdicts.  No word is ever read, so a tag never becomes free: after 2^TAG_W - 1 packets in doubt the next one finds none.
module wrap #(parameter int FAR_W = 7, parameter int TAG_W = 3) (
    input  logic clk, rst,
    input  logic [63:0] d, input logic [7:0] keep, input logic valid, last, user,
    output logic m_valid, m_doubt, m_commit, w_drop, w_say, w_rep,
    output logic [63:0] m_num, w_num,
    output logic [TAG_W-1:0] tag,
    output logic [(1<<TAG_W)-1:0] known, good
);
    logic full, w_yes, w_no, w_new;
`ifdef PUT_OFF
    logic w_keep, w_all_yes, w_all_no;
`endif
    mdp_itch_frame #(.FAR_W(FAR_W), .WITNESS(1)) u_frame (
        .clk, .rst, .cfg_dport(16'd26477), .cfg_session("VERDICT001"), .s_tdata(d), .s_tkeep(keep), .s_tvalid(valid), .s_tlast(last), .s_tuser(user), .ts_now('0),
        .m_valid, .m_len(), .m_ts(), .m_data(), .m_num, .m_commit, .m_abort(), .w_full(full), .m_doubt, .w_yes, .w_no,
`ifdef PUT_OFF
        .w_keep, .w_all_yes, .w_all_no,
`endif
        .w_new, .w_drop, .w_say, .w_rep, .w_vld(), .w_num,
        .ev_good(), .ev_bad(), .ev_hb(), .ev_eos(), .ev_gap(), .ev_far(), .ev_trunc(), .ev_msg(), .ev_dup());
    mdp_ab_trust #(.TAG_W(TAG_W)) u_trust (
        .clk, .rst, .w_yes, .w_no,
`ifdef PUT_OFF
        .w_keep, .w_all_yes, .w_all_no,
`endif
        .w_new, .tag, .full, .empty(1'b0), .h_doubt(1'b0), .h_tag('0), .h_rd(1'b0), .trust(1'b0), .h_pend(), .h_dead(), .ev_dead());
    assign known = u_trust.known;
    assign good  = u_trust.good;
endmodule

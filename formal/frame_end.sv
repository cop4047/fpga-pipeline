// mdp_itch_frame never calls a frame good and damaged at once: what pkt_fifo.sv assumes about its writer.  And what ab_arb.sv and mdp_ab_trust assume about it: a heartbeat
// is reported exactly two cycles behind the end of its packet, never two verdicts at once, and good packets end at least four cycles apart.  And packets that were put off
// (w_keep) never wait for nothing: there is always a number that the next packet is compared with.
module frame_end_props #(parameter int WITNESS = 0) (
    input logic clk, rst, s_tvalid, s_tlast, s_tuser,
    input logic [15:0] cfg_dport,
    input logic [79:0] cfg_session,
    input logic [63:0] s_tdata,
    input logic [7:0]  s_tkeep,
    input logic [39:0] ts_now,
    input logic w_full
);
    logic m_valid, m_commit, m_abort;
    logic ev_good, w_yes, w_no, w_keep, w_all_yes, w_all_no, w_say, w_new;
    mdp_itch_frame #(.WITNESS(WITNESS)) dut (.*, .m_len(), .m_ts(), .m_data(), .m_num(), .m_doubt(), .w_drop(), .w_rep(), .w_vld(), .w_num(), .ev_bad(), .ev_hb(), .ev_eos(), .ev_gap(), .ev_far(), .ev_trunc(), .ev_msg(), .ev_dup());
    logic first = 1'b1, up = 1'b0;                             // up: there has been a reset
    logic [2:0] good = '0;                                     // a good packet ended 1, 2, 3 cycles ago
    always_ff @(posedge clk) begin
        first <= 1'b0;
        up    <= up || rst;
        good  <= rst ? '0 : {good[1:0], ev_good};
    end
    always_ff @(posedge clk) if (!first) begin
        a_one:  assert (!(m_commit && m_abort));
        a_live: assert (!up || !(ev_good && good != '0));
        a_when: assert (!up || !(w_say || w_yes || w_no || w_keep || w_all_yes || w_all_no || w_new) || good[1] || $past(rst));
        a_both: assert (!up || !(w_yes && w_no) && !(w_say && w_new));
        a_side: assert (!up || !(w_yes && w_all_no) || $past(dut.front_q));         // the newest one is right and those that wait are wrong: only if it stands in front of them
        i_side: assert (!up || !dut.front_q || (dut.prev_vld_q && dut.cand_vld_q && dut.low_cand_q));
        a_all:  assert (!up || !(w_all_yes && w_all_no) && !(w_keep && (w_yes || w_no || w_all_yes || w_all_no)));
        a_wait: assert (!up || !dut.prev_vld_q || dut.cand_vld_q);
        a_off:  assert (!up || WITNESS != 0 || !(w_say || w_yes || w_no || w_keep || w_all_yes || w_all_no || w_new));
        i_fin:  assert (!up || dut.fin_ok_q == good[0] || $past(rst));
        c_good: cover (m_commit && m_valid);
        c_bad:  cover (m_abort && m_valid);
    end
endmodule

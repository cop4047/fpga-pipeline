// mdp_itch_frame never calls a frame good and damaged at once: what pkt_fifo.sv assumes about its writer.
module frame_end_props (
    input logic clk, rst, s_tvalid, s_tlast, s_tuser,
    input logic [15:0] cfg_dport,
    input logic [79:0] cfg_session,
    input logic [63:0] s_tdata,
    input logic [7:0]  s_tkeep,
    input logic [39:0] ts_now
);
    logic m_valid, m_commit, m_abort;
    mdp_itch_frame dut (.*, .m_len(), .m_ts(), .m_data(), .m_num(), .ev_good(), .ev_bad(), .ev_hb(), .ev_eos(), .ev_gap(), .ev_far(), .ev_trunc(), .ev_msg(), .ev_dup());
    logic first = 1'b1;
    always_ff @(posedge clk) first <= 1'b0;
    always_ff @(posedge clk) if (!first) begin
        a_one:  assert (!(m_commit && m_abort));
        c_good: cover (m_commit && m_valid);
        c_bad:  cover (m_abort && m_valid);
    end
endmodule

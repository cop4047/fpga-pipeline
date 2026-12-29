"""The idea of findings 40 and 42, on a copy of mdp_itch_frame.sv: python3 idea.py <from> <to>.

A packet that starts in front of the ones that wait contradicts the newest packet only.  The ones that wait go on waiting, and the packet that proves one of the two sides right decides:
one bit, front_q, says that the packet in doubt now stands in front of them, and then what proves it right proves them wrong."""
import sys

CHANGES = [
    ("    logic        near_q;  ", "    logic        front_q;                                            // the packet in doubt starts in front of prev_q\n    logic        near_q;  "),
    ("since_q <= '0; wild_n_q <= '0;\n        end else begin", "since_q <= '0; wild_n_q <= '0; front_q <= 1'b0;\n        end else begin"),
    ("w_all_yes  <= prev_vld_q && (at_q || pat_q);\n", "w_all_yes  <= prev_vld_q && ((at_q && !front_q) || pat_q);\n"),
    ("w_all_no   <= prev_vld_q && !at_q && !pat_q;\n", "w_all_no   <= prev_vld_q && !(at_q && !front_q) && !pat_q;\n"),
    ("                    w_all_yes  <= prev_vld_q;\n                    prev_vld_q <= 1'b0;\n                    if (prev_vld_q) exp_q <= prev_q;\n",
     "                    w_all_yes  <= prev_vld_q && !front_q;\n                    w_all_no   <= prev_vld_q && front_q;\n                    prev_vld_q <= 1'b0;\n                    if (prev_vld_q && !front_q) exp_q <= prev_q;\n"),
    ("                        w_all_yes  <= prev_vld_q;\n                        prev_vld_q <= 1'b0;\n                        if (hasm_q)          exp_q <= cand_q;\n                        else if (prev_vld_q) exp_q <= prev_q;\n",
     "                        w_all_yes  <= prev_vld_q && !front_q;\n                        w_all_no   <= prev_vld_q && front_q;\n                        prev_vld_q <= 1'b0;\n                        if (hasm_q)          exp_q <= cand_q;\n                        else if (prev_vld_q && !front_q) exp_q <= prev_q;\n"),
    ("                    end else if (agree) begin  ", "                    end else if (agree && !(prev_vld_q && front_q)) begin  "),
    ("                        end else if (!ppast_q) begin\n", "                        end else if (agree) begin                                // nothing fits: neither side is proved\n"),
    ("                    cand_q     <= seq_e;\n                    wild_n_q   <= '0;\n", "                    cand_q     <= seq_e;\n                    front_q    <= !(agree && !front_q) && prev_vld_q && !ppast_q;\n                    wild_n_q   <= '0;\n"),
    ("if (!rst && prev_vld_q && cand_q < prev_q", "if (!rst && prev_vld_q && !front_q && cand_q < prev_q"),
]

text = open(sys.argv[1], encoding="utf-8").read()
for old, new in CHANGES:
    if text.count(old) != 1:
        sys.exit(f"idea.py: {text.count(old)} places instead of 1: {old!r}")
    text = text.replace(old, new)
open(sys.argv[2], "w", encoding="utf-8").write(text)

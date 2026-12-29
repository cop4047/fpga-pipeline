"""The idea of finding 39, applied to a copy of mdp_itch_frame.sv: python3 idea.py <in> <out>.  rtl/ stays as it is.

A packet that starts exactly where the line has got to (exp_q) does not contradict a packet in doubt that starts at its end or behind it: it has been overtaken.  If the number of the one in doubt were the
only wrong one, the next packet would start behind exp_q, because the wrong one itself is what should have stood there.  So the one in doubt is right, and the line goes on behind it, as before b1c2464."""
import sys

EDITS = [
    ("    wire         news   = (n_msg_q != 16'd0);\n",
     "    wire         news   = (n_msg_q != 16'd0);\n"
     "    logic [63:0] start_q;                                            // where the packet in doubt starts\n"
     "    wire         over   = hasm_q && !at_q && !low_cand_q && (seq_e <= start_q);\n"),
    ("                    exp_q      <= seq_e;\n"
     "                    cand_vld_q <= 1'b0; hasm_q <= 1'b0;\n"
     "                    w_yes      <= hasm_q && at_q;\n"
     "                    w_no       <= hasm_q && !at_q;\n",
     "                    exp_q      <= over ? cand_q : seq_e;\n"
     "                    cand_vld_q <= 1'b0; hasm_q <= 1'b0;\n"
     "                    w_yes      <= hasm_q && (at_q || over);\n"
     "                    w_no       <= hasm_q && !at_q && !over;\n"),
    ("                    cand_q     <= seq_e;\n                    cand_vld_q <= 1'b1;",
     "                    cand_q     <= seq_e; start_q <= seq_q;\n                    cand_vld_q <= 1'b1;"),
]
text = open(sys.argv[1], newline="").read().replace("\r\n", "\n")
for old, new in EDITS:
    if text.count(old) != 1:
        sys.exit(f"idea.py: this place is there {text.count(old)} times, not once:\n{old}")
    text = text.replace(old, new)
open(sys.argv[2], "w", newline="").write(text)

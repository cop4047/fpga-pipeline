"""The idea of finding 43, on a copy of mdp_itch_frame.sv: python3 idea.py <from> <to>.
While packets wait that were put off, a packet that starts exactly where the line stood in front of them is in doubt like any other one, not certain."""
import sys

CHANGES = [
    ("wire         sure   = (ahead == '0) ||", "wire         sure   = (ahead == '0 && !prev_vld_q) ||"),
    ("if ((!old_q && !gap_q) || (at_q", "if ((!old_q && !gap_q && !prev_vld_q) || (at_q"),
    ("end else if ((gap_q || news)) begin", "end else if ((gap_q || news || (!old_q && !gap_q))) begin"),
]

text = open(sys.argv[1], encoding="utf-8").read()
for old, new in CHANGES:
    if text.count(old) != 1:
        sys.exit(f"idea.py: {text.count(old)} places instead of 1: {old!r}")
    text = text.replace(old, new)
open(sys.argv[2], "w", encoding="utf-8").write(text)

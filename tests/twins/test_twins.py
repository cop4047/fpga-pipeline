"""Two receive lines after the second witness (b1c2464): does it matter what the messages say?

mdp_ab_arb.sv: a word in doubt is right "if that one [the other line] shows the same message under the same number and is in doubt as well (both have lost the same) ... (*_trust, two cycles)".
Every message of tb_itch/test_arb.py's twins, of tb_itch/test_ab.py's test_two_lines_vouch_for_each_other and of tests/witness is looked at here again with messages of other lengths: tests/witness
sends Adds of 36 bytes only.  The arbiter compares all 36 bytes that a word has room for (CMP = MW - TS_W in mdp_itch_top.sv).

Fixed before the first run.  "Twins" are the two intact copies of a packet in front of which BOTH lines have lost the packet with the messages before it.
  P4  the first message of twins is used less than 20 cycles after the end of the second copy, whatever its type is, whatever either line has lost before that, and whatever the MAC drives on byte lanes
      with tkeep = 0 (the limit of 20 is that of test_the_second_line_is_the_second_witness in tests/witness)
  P5  the losses-only promise P1 of tests/witness for mixed message types: nothing that arrived is missing, repeated, out of order or altered
Suspicion, from reading:
  S38 P4 fails for a message shorter than 36 bytes (all but A and F of those that change a book).  mdp_itch_unit never clears `msg`, so behind the end of a short message stands what an earlier, longer
      message of the same line has left there, or what the lanes behind tlast carried.  If the lines have lost different packets before, these bytes differ, the copies do not count as the same, and the
      message waits for the next packet of the line, in a quiet market the next heartbeat.  Refuted if P4 holds for D, X, E and U.
      It is another bug, not this one, if P4 fails for messages of 36 bytes as well, or for short ones although both lines have received exactly the same and lanes with tkeep = 0 are 0
Also counted, no promise: the same histories with the RTL before the change (93a0798), which had no doubt and so no comparison.
"""

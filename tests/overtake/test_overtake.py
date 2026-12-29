"""Two receive lines after the second witness (b1c2464): what if packets overtake each other on a line?

Every number is right here, nothing is damaged and nothing comes twice: packets are only lost, or arrive behind one that was sent after them.  docs/AUDIT.md has named this as not covered since findings
33 to 37.  The RTL's own promise is the head of rtl/mdp_itch_top.sv: "The first intact copy of every message is used, and what one line loses the other one brings."

Fixed before the first run.  A packet is "late" on a line if one that was sent after it has arrived there in front of it, else "punctual".  cfg_ab_hold is longer than any delay in these histories, and
at the end each line sends two heartbeats.
  P6  line B brings everything in order: nothing is missing, whatever line A does
  P7  a packet that is punctual on at least one line is used.  (For a late one there is no promise: the expected number of a line never goes back, and that was so before the change)
  P8  nothing is used twice, out of order or altered, and messages used + cnt_ab_lost = messages sent
Suspicion, from reading mdp_itch_frame.sv:
  S39 P7 fails.  Q overtakes P: Q is in doubt, then P starts exactly where the line has got to, and Q counts as contradicted (w_no) although both are right.  If the line has lost the packet in front of P
      as well, P is in doubt too, in front of the end of Q, so only an exact fit confirms it; the packet behind Q does not fit, and both are thrown away.  Refuted if P7 holds.
      It is no matter of the change if the RTL before it (93a0798) misses punctual packets as well
Also counted, no promise: histories in which the new RTL misses more than the old one, and the other way round; cnt_ab_wrong_a/b, which should stay 0 because no number is wrong.
"""

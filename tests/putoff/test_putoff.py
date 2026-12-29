"""Two receive lines after the fix of finding 37 (0146eb7): packets that are put off, because the next one of their line starts 128 messages or more behind them.

The fix lets such packets wait, and all that wait get one verdict later.  The author's tests play long outages with losses only (tests/witness, `wide`; tb_itch/test_ab.py) and wrong numbers without long
outages.  Here both come together, and copies, and the time that a message waits.  The author's own target 3 (docs/FIXES.md, 13): "One wrong number does no more harm than before the change."
"Before" is b1c2464.  A message is due if a line brought it intact under its true number.

Fixed before the first run:
  P9  line B brings everything, line A has one wrong number and any outages: no history misses more messages than before
  P10 the same with a dead line B, or one that has the long outages too
  P11 losses only, short and long: nothing that is due is missing, unless more than 7 packets of a line have to wait (documented); nothing is used twice, out of order or altered
  P12 losses only: a message that both lines brought is not used later than before, but for cfg_ab_hold and a few cycles
  P13 a second copy of a packet, behind the next one, costs no message that was used before
Suspicions, from reading mdp_itch_frame.sv and mdp_ab_arb.sv:
  S40 P10 fails.  A wrong number that is too low, between what the line has got to and the end of the newest packet that waits, contradicts all that wait (w_all_no: !ppast_q).  Before, only the newest packet
      was lost, since each one in front had been confirmed by the next.  Refuted if P10 holds
  S41 P12 fails.  A packet that waits stays at the head of its line.  The packet behind it, which the other line has brought too, is not seen by the arbiter, so the two copies cannot vouch for each other
      and wait for the next packet, in a quiet market for a heartbeat.  Before, the packet in front was confirmed at once.  Refuted if P12 holds
  S42 P13 fails: the copy of a packet that waits starts in front of prev_q, and does what S40 says
"""

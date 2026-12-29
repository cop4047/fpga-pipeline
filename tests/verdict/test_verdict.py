"""One receive line of two, RTL of 0146eb7: which packets are believed?  The framer (WITNESS = 1) and mdp_ab_trust alone, no arbiter.  formal/README.md says that this rule is "tested, not proved".

Here every short history is played, with 2^FAR_W = 4 in place of 128 so that all distances of the rule fit into it, and random ones at the size that is built.  "Before" is b1c2464.

Fixed before the first run:
  P14 behind every packet of every history (numbers 1 to 14 and 2^63, 0 to 2 messages, 4 packets; 5 with LONG=1) the RTL has given the verdicts that the text of the rule asks for, and has handed over the messages
      with the numbers that it asks for.  The text: docs/ITCH50.md in the version of the fix, and the head of "sequence tracking" in mdp_itch_frame.sv
  P15 the same for random histories of 12 packets with 2^FAR_W = 128, with and without pauses, and with more packets in doubt than there are places
  P16 packets are only lost, whatever the length of the outages: no packet that arrived is thrown away
  P17 two wrong numbers, and outages: no wrong number is believed in a history in which the RTL before the fix believed none
  P18 two wrong numbers on a line that loses nothing: one is believed only if the second one starts at the end of the first one or fewer than 2^FAR_W behind it
Suspicions, from reading mdp_itch_frame.sv:
  S43 one packet that arrives one place too late, next to an outage of 2^FAR_W messages or more, throws away more than one packet that arrived in time (findings 39 and 40 together; no wrong number and no copy
      is needed).  Refuted if every history with one late packet and any outages loses at most one packet more than with the RTL before the fix
  S44 since_q stops at 2^FAR_W, so with that many messages in between a number that is contradicted by them is put off instead.  The text does not say so.  Refuted if P14 holds without an exception for it
"""

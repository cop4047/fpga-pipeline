"""Two receive lines after the second witness (b1c2464, docs/FIXES.md, section 12): which short histories of the two lines cost a message that arrived?

The RTL's own promise is the head of rtl/mdp_itch_top.sv: "The first intact copy of every message is used, and what one line loses the other one brings."  The author's tests are single cases and
random traffic; tests/lines/lines.cpp leaves out, in its regular run, every wrong number that a loss behind it seems to confirm.  Here every history of a few packets is played.

Fixed before the first run.  "Intact" is what the MAC passes, "lie" is an intact packet of line A with a wrong number, "hole" is a run of packets with messages that a line does not bring.
The lines are always less than cfg_ab_hold apart, and at the end each line that lives sends two heartbeats.
  P1  losses only, no lie: every message that came on at least one line reaches the book once, in order, with its own bytes.  used + cnt_ab_lost = sent, cnt_ab_wrong_a/b = 0,
      cnt_ab_miss_a/b = number of holes of each line, cnt_gap = 0 exactly if nothing was lost.  Also if line B is dead from the start, then without its heartbeats
  P2  the same with intact packets that come twice in a row on a line, apart from cnt_ab_wrong and cnt_ab_miss (no document says what a repeat does to them)
  P3  one lie, line B perfect: nothing that line B brings is missing, repeated or altered.  This is target 1 of section 12 without its condition that line A loses nothing else
Suspicions, from reading, and what refutes them:
  S33 P3 fails if line A loses at least k messages right behind a packet whose number is k too high: the next packet then starts behind the lie and confirms it.  Refuted if no history does harm,
      or if one does that is not of this kind (then the cause is another one)
  S34 P2 fails: a repeat of the packet in doubt contradicts it (w_no), and the copy is only confirmed by a packet exactly behind it.  With a loss there both copies are thrown away.
      Refuted if P2 holds
  S35 P1 fails if more than 7 packets in doubt wait on one line: the next one gets no tag and is not used, although the hold FIFO has room.  Refuted if nothing is missing with cnt_ovf = 0 and
      line B less than cfg_ab_hold behind
  S36 a line that is ahead waits longer than cfg_ab_hold if every packet of the other one has a wrong number of its own: each new word in doubt starts the wait again.  Refuted if a message
      leaves no later than cfg_ab_hold + 200 cycles after it became certain
Also counted, no promise: the same histories with the RTL before the change (93a0798), and lies while line B loses packets too.  A history in which the new RTL loses more than the old one is reported.
"""

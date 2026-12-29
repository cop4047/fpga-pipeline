"""The latency that the hardware reports, against the time that passes on the ports (rtl/ of 34f03d9).

The headline numbers of this project are read from these outputs: lat_value, lat_last, lat_min, lat_max, lat_sum, lat_cnt and the histogram.  tb_itch/test_pipeline.py compares them with the simulator's clock on
one line, but steps the hardware clock only while nothing is in flight and never makes an order wait for long; tb_itch/test_ab.py does not compare the values of random traffic; and docs/AUDIT.md says twice
"not covered: the values of the latencies".

Fixed before the first run.  A bench that knows only the ports: it notes the clock edge that captures the last byte of every message that can cause an order, finds the message of an order by stock and price, and
counts from there to the edge that launches beat 0, or, if the MAC does not take that beat at once, to the last edge in front of the one at which it does (docs/PTP_CDC.md, section 2).
  1. one receive line, one clock or two: lat_value is that time in the units of 1/256 ns, for every order: behind any start lane, holes in a frame, damaged frames with a good copy behind them, repeated packets, an
     Add, a Replace, or the first message behind the end of a halt as the cause, full queues, a MAC that is not ready, the kill switch (an order that was cut has none), a trim of the clock that changes while
     orders are in flight, and a clock that comes round
  2. two receive lines: the same from the copy that was used, less "3 to 4 cycles" (docs/ITCH50.md) for the crossing of the line, with one core clock and two
  3. last, min, max, sum, count and all 64 bins, read through the port, are those of the orders since the last stat_clear, wherever the clear falls: an order is in all of them or in none.  Bins as in the table of
     docs/PTP_CDC.md
  4. suspicion 31: ptp_set_en while an order is in flight.  The documents call set_en / set_time one of "the two controls a PTP servo uses" and name no time at which it may not be used; the latency is "capture edge of
     the last market-data byte -> launch edge of the first order beat".  Confirmed if the reported value moves with the step; refuted if it does not, or if something says that the value is not to be trusted.
     Control: without a step the same traffic gives the right value
  5. suspicion 32: docs/PTP_CDC.md, section 5, and the fault list say that "a latency above 2^32 units (0.5 s) cannot occur", and count a sum without its upper bits as a fault that changes nothing.  2^32 units of
     1/256 ns are 16.8 ms, and since 2026-12-27 an order waits for its MAC.  Confirmed if a MAC that stands still for 17 ms makes the design report more than 2^32 units, and that planted fault then shows in lat_sum
  6. an order that waits for longer than 2^40 units (4.29 s): the documents say "modulo 2^40".  What the host then reads is recorded, not judged
Any difference in 1 to 3 is a finding.  The runs count only if each of the situations named in 1 to 3 has come up at least 100 times in the builds where it can.
"""

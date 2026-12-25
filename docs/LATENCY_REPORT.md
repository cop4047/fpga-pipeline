# Latency under a line-rate burst

**Everything here is RTL simulation** (Icarus + cocotb, one clock, 156.25 MHz, 6.4 ns per cycle). Nothing is a hardware
measurement, and MAC, PCS and PHY are not included. Source: `test_line_rate_burst` in `tb_itch/test_pipeline.py`; the
numbers are saved in `tb_itch/results_pipeline.json` under `line_rate_burst`.

**Since 2026-12-24 every message waits until the MAC has judged its packet** by the checksum at the end ([FIXES.md](FIXES.md)). The first table is the design of today. The two tables behind it are of 2026-12-23, without
that wait: they show what the book alone does.

## Today: full packets back to back

| Burst | Messages in packets | Wire to book: min / p50 / p99 / max (cycles) | p50 / p99 / max (ns) | Longest wait behind the verdict (cycles) | Peak of the hold FIFO, 128 places |
|---|---|---|---|---|---|
| Market mix (60 % Adds, 50 orders) | 1,200 in 29 | 39 / 112 / 177 / 180 | 717 / 1,133 / 1,152 | 50 | 42 |
| Same order: Add, 3 Executes, Delete | 1,000 in 23 | 13 / 112 / 177 / 177 | 717 / 1,133 / 1,133 | 44 | 44 |
| Same order: Cancels only | 1,201 in 22 | 43 / 119 / 179 / 179 | 762 / 1,146 / 1,146 | 56 | 56 |
| Dependent random (few orders, few levels; other random traffic since 2026-12-24) | 1,500 in 36 | 41 / 117 / 179 / 181 | 749 / 1,146 / 1,158 | 58 | 43 |
| Replaces only, same order | 1,001 in 27 | 37 / 126 / 176 / 176 | 806 / 1,126 / 1,126 | 74 | 37 |
| Replace, then shortest block, repeated | 1,201 in 22 | 43 / 132 / 179 / 179 | 845 / 1,146 / 1,146 | 83 | 55 |
| Shortest blocks only (12-byte message) | 2,000 in 20 | no book update |  | 101 | 101 |
| Malformed replaces (12 bytes) | 2,000 in 20 | no book update |  | 101 | 101 |

- This is the worst case, nothing but full packets: a message waits for the rest of its packet and then for the messages in front of it. It does not get worse with the length of a burst, because every packet takes the wire longer than the book.
- The test requires that the book takes each message in exactly the cycle that these two waits leave. Every result is checked bit-exactly, and nothing is lost.
- The 50 orders of the market mix: tick-to-trade 40 / 109 / 179 / 179 cycles (min / p50 / p99 / max), 698 ns in the median. Before the wait it was 4 / 4 / 5 / 5.
- Real traffic is far from this: in the eight windows below 99 % of the packets hold a single message [model, packets rebuilt from timestamps].

## Method

- Bursts of 1,000 to 2,000 messages, packed into frames of up to 1,500 bytes, with `s_tvalid` high in **every** cycle and
  no gap between frames. That is more than 10 Gb/s Ethernet can deliver, since the preamble, checksum and
  inter-frame gap (24 bytes per frame) are left out.
- **Wait**: cycles a message is ready but the book has not accepted it yet. Zero for every message means there is no queue.
- **Wire to book**: from the edge that captures the last byte of a message to the edge at which the updated best bid and ask are
  registered. That is also the edge at which an order starts on `m_axis`. Drops and ignored messages have no such value.
- Percentiles are nearest-rank over all messages of the burst. Every result is also checked bit-exactly against `model/itch50.py`.
- In the next two tables a message went to the book as soon as its last byte had arrived.
- "After" was measured with 1,024 orders and 4 symbols, and again on 2026-12-23 with 4,096 orders and 8 symbols: every number is the same.
- "Before" is the book of commit `bd9f519` (one message in flight) under the same stimulus. Lost messages are counted by the design itself
  (`cnt_ovf`). No percentiles are given for bursts in which messages were lost, because they would only describe the survivors.

## The book alone, 2026-12-23: wait in front of it (cycles)

| Burst | Messages | Beats per message | Before: min / p50 / p99 / max | After: min / p50 / p99 / max | FIFO peak, before -> after |
|---|---|---|---|---|---|
| Market mix (60 % Adds, 50 orders) | 1,200 | 4.45 | 0 / 1 / 10 / 12 | **0 / 0 / 0 / 0** | 3 -> 0 |
| Same order: Add, 3 Executes, Delete | 1,000 | 4.14 | 0 / 1 / 3 / 3 | **0 / 0 / 0 / 0** | 1 -> 0 |
| Same order: Cancels only | 1,201 | 3.27 | **159 messages lost** | **0 / 0 / 0 / 0** | 64 (full) -> 0 |
| Dependent random (few orders, few levels) | 1,500 | 4.43 | 0 / 3 / 14 / 20 | **0 / 0 / 0 / 1** | 5 -> 1 |
| Replaces only, same order | 1,001 | 4.85 | **130 messages lost** | **0 / 0 / 0 / 0** | 64 (full) -> 0 |
| Replace, then shortest block, repeated | 1,201 | 3.34 | **292 messages lost** | **0 / 0 / 1 / 1** | 64 (full) -> 1 |
| Shortest blocks only (12-byte message) | 2,000 | 1.83 | **716 messages lost** | **0 / 0 / 0 / 0** | 64 (full) -> 0 |
| Malformed replaces (12 bytes) | 2,000 | 1.83 | **716 messages lost** | **0 / 0 / 0 / 0** | 64 (full) -> 0 |

A replace takes two slots, so a message right behind one can wait 1 cycle. The test required that this was the only reason
for any wait, and that no message ever waited longer.

## The book alone, 2026-12-23: wire to book (cycles; ns at 156.25 MHz)

| Burst | Before: min / p50 / p99 / max | After: min / p50 / p99 / max |
|---|---|---|
| Market mix | 4 / 6 / 14 / 16 (25.6 / 38.4 / 89.6 / 102.4 ns) | **4 / 4 / 5 / 5** (25.6 / 25.6 / 32.0 / 32.0 ns) |
| Same order: Add, 3 Executes, Delete | 4 / 5 / 7 / 7 | **4 / 4 / 4 / 4** |
| Same order: Cancels only | messages lost | **4 / 4 / 4 / 4** |
| Dependent random | 4 / 7 / 19 / 24 | **4 / 4 / 5 / 5** |
| Replaces only, same order | messages lost | **4 / 5 / 5 / 5** |
| Replace, then shortest block | messages lost | **4 / 5 / 5 / 5** |

4 cycles is the idle-pipeline latency. 5 is a replace (remove, then add).

## The book alone, 2026-12-23: tick-to-trade inside the market-mix burst (cycles)

50 orders, measured by the design's own timestamps (`mdp_lat_stats`):

| | min | p50 | p99 | max |
|---|---|---|---|---|
| Before | 4 | 6 | 13 | 13 |
| After | **4** | **4** | **5** | **5** |

## Distribution from the on-chip histogram (`mdp_lat_hist`)

`test_histogram`: 359 orders in bursts of 1 to 8 symbols that trigger together, so that orders wait for the 12-cycle transmitter. Not a market
model; it shows that the 64 counts read from the design give the right percentiles. One clock, simulated.

| | p50 | p90 | p99 | max |
|---|---|---|---|---|
| Exact, from the per-order latencies | 416.0 ns | 652.8 ns | 697.6 ns | 697.6 ns |
| Bin found from the 64 counts | 416 to 448 | 640 to 704 | 640 to 704 | 640 to 704 |

None of the 359 orders took the 25.6 ns of a message alone in its packet: in this test Deletes follow every trigger in the same packet.
Their time is the wait for the end of the packet and the queue behind other order frames.

## Why the queue cannot build up

The shortest block that passes the framer is 14 bytes: 1.75 beats for one slot. A well-formed replace is 37 bytes: 4.6 beats for two slots.
So on one clock the wire always delivers slots more slowly than the book uses them, whatever the traffic.
That holds for whole packets too: the book is done with one before the wire has brought as many beats, so the hold FIFO never has to keep more than the largest packet, 103 messages in 1,514 bytes.

## Limits

- **This is the market-data side only.** An order frame takes 12 cycles to send, so orders decided faster than that queue at the
  transmitter; see the next section. In the market mix they are about 24 messages apart.
- With a separate, slower core clock the argument above changes with the clock ratio. At 250 MHz the same bursts pass without
  overflow; at 50 MHz the hold FIFO overflows, and the lost messages are counted (`test_burst_and_overflow`).
- The bursts above are synthetic. The next section uses real messages.

## Bursts of orders

Added 2026-12-23, measured again on 2026-12-24 with the wait for the checksum (`test_order_queue`, `test_order_burst`; simulated, one clock). The order FIFO has 128 places, 8 before.

| Burst | Orders | Cycles per order | Lost, 8 places | Lost, 128 places | Peak queue | Longest tick-to-trade |
|---|---|---|---|---|---|---|
| Add, Delete, one symbol | 120 | 7.4 | 35 | **0** | not recorded | not recorded |
| Two Deletes, all symbols | 64 | 5.19 | not run | **0** | 47 | 3.9 us |
| Two Deletes, all symbols | 213 | 5.43 | not run | **0** | 128 (full) | 10.1 us |
| Two Deletes, all symbols | 214 | 5.43 | not run | 1 | 128 (full) | 10.1 us |
| Two Deletes, all symbols | 300 | 5.43 | not run | 47 | 128 (full) | 10.7 us |

Two Deletes are the shortest traffic that can make an order, so no line-rate burst is denser. **Not losing an order does not make it fast:** in the
213-order burst the last one leaves 10.1 us after its message, 390 times the 25.6 ns of an idle pipeline.

Before the wait for the checksum a burst of 220 fitted. Now the orders of the last packet are decided one behind the other when it ends, and that takes about 10 more places. With two clocks the limit is 212.

## Real Nasdaq messages, RTL against C++

Added 2026-12-23. RTL: simulation (Verilator, one clock, 156.25 MHz). C++: measured on one core of a Ryzen 9 8945HX laptop under WSL2. How both are timed, and what favours the CPU,
is in [OVERNIGHT_SUMMARY.md](OVERNIGHT_SUMMARY.md); the traffic comes from `scripts/replay_itch_pcap.py`. Eight windows of 600,000 messages (28 November 2025, from 09:30, 09:35, 09:40 and 09:45, two watch lists):

| ns after the last byte of the message is on the wire | events | p50 | p99 | p99.9 | max |
|---|---|---|---|---|---|
| Order: **RTL** [sim] | 214 | **25.6** | 1,056 | n < 1,000 | 1,107 |
| Order: C++ [CPU] | 214 x 10 | 140 | 1,295 to 1,386 | n < 1,000 | 14,000 to 70,000 |
| Order: C++, processing alone | 214 x 10 | 140 | 471 to 531 | n < 1,000 | 990 to 8,200 |
| Book update: **RTL** [sim] | 61,260 | **25.6** | 429 | 1,069 | 1,165 |
| Book update: C++ [CPU] | 61,260 x 10 | 50 to 60 | 1,172 to 1,192 | 2,100 to 3,500 | up to 3.0 ms |

60 synthetic multi-symbol sets of 20,000 messages:

| ns after the last byte of the message is on the wire | events | p50 | p99 | p99.9 | max |
|---|---|---|---|---|---|
| Order: **RTL** [sim] | 1,416 | 44.8 | 154 | 218 | 250 |
| Order: C++ [CPU] | 1,416 x 10 | 126 to 128 | 444 to 549 | 41,000 to 65,000 | up to 130,000 |
| Order: C++, processing alone | 1,416 x 10 | 90 | 321 | 431 to 541 | 16,000 to 48,000 |
| Book update: **RTL** [sim] | 393,304 | 44.8 | 147 | 198 | 339 |
| Book update: C++ [CPU] | 393,304 x 10 | 90 | 433 to 8,200 | 69,000 to 171,000 | up to 2.0 ms |

C++ ranges are three runs on a laptop that was otherwise idle but not tuned. Most of either p99 on the real data is the wait for the end of a frame (1.2 us for a full one). The RTL rows are of 2026-12-24; before the RTL waited for
the checksum, every p99, p99.9 and maximum on the real data was 32.0 ns. Of the 214 orders 202 leave as before, 8 leave 1 to 12 cycles later, and 4 leave 1.03 to 1.08 us later.
The synthetic packets hold several messages each, so there the wait shows in the median, too: 44.8 instead of 25.6 ns.

**Fixes 2 to 4 change which orders are sent, and the tables are of the design before them.** Today's RTL on the same traffic [sim, 2026-12-25]: 266 orders on the real windows with p50 / p99 / max of 25.6 / 1,101 / 1,107 ns; 97,054 book updates there with p50 / p99 / p99.9 / max of 25.6 / 352 / 1,043 / 1,165 ns; 1,754 orders of the synthetic sets with 44.8 / 154 / 224 / 250 ns, and 406,772 book updates with 44.8 / 147 / 198 / 339 ns. The C++ program has not been timed again.

The wire is busy between 0.4 % and 5.4 % of the time in the real windows, so there is almost no queueing: this measures the pipeline, not its behaviour under load. The line-rate bursts above do that.

# Latency under a line-rate burst

**Everything here is RTL simulation** (Icarus + cocotb, one clock, 156.25 MHz, 6.4 ns per cycle). Nothing is a hardware
measurement, and MAC, PCS and PHY are not included. Source: `test_line_rate_burst` in `tb_itch/test_pipeline.py`; the
numbers are saved in `tb_itch/results_pipeline.json` under `line_rate_burst`.

## Method

- Bursts of 1,000 to 2,000 messages, packed into frames of up to 1,500 bytes, with `s_tvalid` high in **every** cycle and
  no gap between frames. That is more than 10 Gb/s Ethernet can deliver, since the preamble, checksum and
  inter-frame gap (24 bytes per frame) are left out.
- **Wait**: cycles a message is ready but the book has not accepted it yet. Zero for every message means there is no queue.
- **Wire to book**: from the edge that captures the last byte of a message to the edge at which the updated best bid and ask are
  registered. That is also the edge at which an order starts on `m_axis`. Drops and ignored messages have no such value.
- Percentiles are nearest-rank over all messages of the burst. Every result is also checked bit-exactly against `model/itch50.py`.
- "After" was measured with 1,024 orders and 4 symbols, and again on 2026-12-23 with 4,096 orders and 8 symbols: every number is the same.
- "Before" is the book of commit `bd9f519` (one message in flight) under the same stimulus. Lost messages are counted by the design itself
  (`cnt_ovf`). No percentiles are given for bursts in which messages were lost, because they would only describe the survivors.

## Wait in front of the book (cycles)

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

A replace takes two slots, so a message right behind one can wait 1 cycle. The test requires that this is the only reason
for any wait, and that no message ever waits longer.

## Wire to book (cycles; ns at 156.25 MHz)

| Burst | Before: min / p50 / p99 / max | After: min / p50 / p99 / max |
|---|---|---|
| Market mix | 4 / 6 / 14 / 16 (25.6 / 38.4 / 89.6 / 102.4 ns) | **4 / 4 / 5 / 5** (25.6 / 25.6 / 32.0 / 32.0 ns) |
| Same order: Add, 3 Executes, Delete | 4 / 5 / 7 / 7 | **4 / 4 / 4 / 4** |
| Same order: Cancels only | messages lost | **4 / 4 / 4 / 4** |
| Dependent random | 4 / 7 / 19 / 24 | **4 / 4 / 5 / 5** |
| Replaces only, same order | messages lost | **4 / 5 / 5 / 5** |
| Replace, then shortest block | messages lost | **4 / 5 / 5 / 5** |

4 cycles is the idle-pipeline latency. 5 is a replace (remove, then add).

## Tick-to-trade inside the market-mix burst (cycles)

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
| Exact, from the per-order latencies | 121.6 ns | 307.2 ns | 352.0 ns | 352.0 ns |
| Bin found from the 64 counts | 120 to 128 | 288 to 320 | 352 to 384 | 352 to 384 |

120 of the 359 orders took the idle-pipeline 25.6 ns. The rest is queueing behind other order frames.

## Why the queue cannot build up

The shortest block that passes the framer is 14 bytes: 1.75 beats for one slot. A well-formed replace is 37 bytes: 4.6 beats for two slots.
So on one clock the wire always delivers slots more slowly than the book uses them, whatever the traffic.

## Limits

- **This is the market-data side only.** An order frame takes 12 cycles to send, so orders decided faster than that queue at the
  transmitter; see the next section. In the market mix they are about 24 messages apart.
- With a separate, slower core clock the argument above changes with the clock ratio. At 250 MHz the same bursts pass without
  overflow; at 50 MHz the message FIFO overflows, and the lost messages are counted (`test_burst_and_overflow`).
- The bursts above are synthetic. The next section uses real messages.

## Bursts of orders

Added 2026-12-23, simulated (`test_order_queue`, `test_order_burst`; one clock; with two clocks the losses and the peaks are the same). The order FIFO has 128 places, 8 before.

| Burst | Orders | Cycles per order | Lost, 8 places | Lost, 128 places | Peak queue | Longest tick-to-trade |
|---|---|---|---|---|---|---|
| Add, Delete, one symbol | 120 | 7.4 | 35 | **0** | not recorded | not recorded |
| Two Deletes, all symbols | 64 | 5.19 | not run | **0** | 37 | 2.8 us |
| Two Deletes, all symbols | 220 | 5.42 | not run | **0** | 121 | 9.3 us |
| Two Deletes, all symbols | 300 | 5.43 | not run | 37 | 128 (full) | 9.9 us |

Two Deletes are the shortest traffic that can make an order, so no line-rate burst is denser. **Not losing an order does not make it fast:** in the
220-order burst the last one leaves 9.3 us after its message, 360 times the 25.6 ns of an idle pipeline.

## Real Nasdaq messages, RTL against C++

Added 2026-12-23. RTL: simulation (Verilator, one clock, 156.25 MHz). C++: measured on one core of a Ryzen 9 8945HX laptop under WSL2. How both are timed, and what favours the CPU,
is in [OVERNIGHT_SUMMARY.md](OVERNIGHT_SUMMARY.md); the traffic comes from `scripts/replay_itch_pcap.py`. Eight windows of 600,000 messages (28 November 2025, from 09:30, 09:35, 09:40 and 09:45, two watch lists):

| ns after the last byte of the message is on the wire | events | p50 | p99 | p99.9 | max |
|---|---|---|---|---|---|
| Order: **RTL** [sim] | 214 | **25.6** | **32.0** | n < 1,000 | 32.0 |
| Order: C++ [CPU] | 214 x 10 | 140 | 1,295 to 1,386 | n < 1,000 | 14,000 to 70,000 |
| Order: C++, processing alone | 214 x 10 | 140 | 471 to 531 | n < 1,000 | 990 to 8,200 |
| Book update: **RTL** [sim] | 61,260 | **25.6** | **32.0** | **32.0** | 32.0 |
| Book update: C++ [CPU] | 61,260 x 10 | 50 to 60 | 1,172 to 1,192 | 2,100 to 3,500 | up to 3.0 ms |

60 synthetic multi-symbol sets of 20,000 messages:

| ns after the last byte of the message is on the wire | events | p50 | p99 | p99.9 | max |
|---|---|---|---|---|---|
| Order: **RTL** [sim] | 1,416 | **25.6** | **32.0** | **57.6** | 57.6 |
| Order: C++ [CPU] | 1,416 x 10 | 126 to 128 | 444 to 549 | 41,000 to 65,000 | up to 130,000 |
| Order: C++, processing alone | 1,416 x 10 | 90 | 321 | 431 to 541 | 16,000 to 48,000 |
| Book update: **RTL** [sim] | 393,304 | **25.6** | **32.0** | **32.0** | 32.0 |
| Book update: C++ [CPU] | 393,304 x 10 | 90 | 433 to 8,200 | 69,000 to 171,000 | up to 2.0 ms |

C++ ranges are three runs on a laptop that was otherwise idle but not tuned. Most of the C++ p99 on the real data is the wait for the end of a frame (1.2 us for a full one).
The wire is busy between 0.4 % and 5.4 % of the time in the real windows, so there is almost no queueing: this measures the pipeline, not its behaviour under load. The line-rate bursts above do that.

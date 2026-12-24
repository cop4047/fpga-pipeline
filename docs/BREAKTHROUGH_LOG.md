# Breakthrough log

One entry per backlog item: the target, what threatened it, what was built, and the evidence.
**[sim]** = Icarus + cocotb cycle counts. **[Vivado]** = 2026.1, post-route, out-of-context, `xc7k70tfbg676-2`,
one clock, one run per target (placement noise is about +/-0.5 ns, see `TIMING_LOG.md`). Nothing here is a
hardware measurement.

## Item 1 (2026-12-22): tick-to-trade 7 -> 5 cycles

| | Before (`2b382fc`) | After |
|---|---|---|
| Tick-to-trade, idle pipeline, all 8 start lanes [sim] | 7 cycles, 44.8 ns at 156.25 MHz | **5 cycles, 32.0 ns** |
| Same, order fired by a replace [sim] | 9 cycles (from the old state sequence, not measured) | 7 cycles (book: 6 from accept, measured) |
| Two clocks, core 250 MHz, idle, 8 phases hit by the test [sim] | 64.0 to 70.4 ns | 57.6 to 64.0 ns |
| Back-to-back Adds accepted every [sim] | 5 cycles | 4 cycles (line rate needs 4.75) |
| WNS at 200 / 222 / 250 MHz [Vivado] | +0.188 / +0.084 / **-0.285 ns** | +0.226 / +0.169 / **+0.064 ns** |
| LUT / FF / block RAM, whole design [Vivado, 6.4 ns] | 4,326 / 3,721 / 3.5 | 5,376 / 4,808 / 3 |

### Target
Accept, decode, decide, update and fire in four book cycles, so that the order leaves 5 cycles after the last byte
of the message, without giving up 250 MHz.

### Falsify: why simply merging states fails
1. **D1 + D2.** D1 subtracts (`px - base`, 32-bit carry) and D2 compares the difference with 64 multiples of the tick.
   In one cycle that is a carry chain in front of 64 comparators.
2. **Decoding in the accept cycle instead.** It puts FIFO output -> bypass mux -> 32-bit subtract into one cycle, the
   path that limited the earlier design (`TIMING_LOG.md`). Rejected.
3. **WR + BT.** "Is the level empty now?" (32-bit compare on RAM data) would feed the 64-bit priority encoder,
   the threshold compare and the order request in series. Both halves were already the baseline's worst paths:
   level RAM -> `mask` at 250 MHz, `w_sym` -> encoder -> `fired` at 222 MHz.

### Disprove: what was built
- **Price table instead of a subtract (DX).** `base + k*TICK` for the 64 levels sits in flops (13 low bits plus carry).
  A price is matched by equality only; the upper 19 bits need two shared compares (with and without the carry).
  Exact, including bases near 2^32. Cost: about 900 flops and 64 13-bit comparators.
- **Prepare both answers, select late (RD -> WR).** RD computes best bid/ask with the touched level's bit cleared, and
  whether the touched level would be the best. WR only selects with the empty test. Same idea as a carry-select adder.
- **Trigger without the priority encoder.** "best ask <= threshold" equals "some ask level at or below the threshold is
  occupied": an AND-OR with a registered 64-bit mask.
- **Level RAM in distributed RAM.** The read is still registered, but clock-to-out is a flop's instead of a block RAM's
  1.8 ns, on what is now the trigger path. Cost: 352 LUTRAMs.
- **Clamp moved to RD (second iteration).** The first version closed 222 MHz but not 250 (-0.349 ns): order block RAM ->
  33-bit subtract -> borrow -> `w_delta` mux. DX now assumes the whole order is removed and RD overrides that for a
  partial reduce. `w_delta` is first needed in WR, so it costs no cycle.

### Evidence
- [sim] All suites pass: framer 7, clock 5, async FIFO 5, pipeline 16 in each clock configuration (3 of those 16 apply to
  one configuration only and return at once in the other), ITCH-lite 10. Random traffic is checked bit-exactly against
  `model/itch50.py`. `test_latency` counts edges and `test_latency_hw` reads the design's own timestamps; both require
  5 cycles in every lane.
- New tests: `test_base_price_sweep` (8 bases, all 64 levels, near misses by 1 and by 2^13) and `test_book_cycles`
  (A/E/D 4 cycles, U 6, dropped or ignored 3, both to the result and to the next accept).
- Mutation: book 76 of 76 caught (53 before; the set was ported to the new logic and extended), `ts-pipe` 12 of 13 (1 equivalent). Framer, clock, FIFO and CDC
  mutants were not re-run; that RTL is unchanged.
- Verilator `-Wall`: clean in both clock configurations.
- [Vivado] Runs 05 (before), 06 (first version) and 07 (final) in `syn/runs/`. The limit at 250 MHz is now the price match:
  message type bit -> price mux -> table compare -> level encode (7 levels).

### Limits of the claim
- +0.064 ns is inside the placement noise: read it as "about 250 MHz". The structural evidence is that the baseline's
  worst paths are gone from the report.
- The independent `agy` audit of the state transitions **did not happen**: its quota was exhausted (429). Mutation testing
  and a manual review of the FSM stood in for it.
- The two-clock build was simulated but not run through Vivado. No Yosys here, so `formal/eq_book_arith` was not re-run;
  the expressions it proves are unchanged.
- The level table refills within 128 cycles of a change of `cfg_base_px` (configuration must be static while running).

## Item 2 (2026-12-22): microprice signal and pre-trade risk gate at no extra latency

| | Before (`6ef2d48`) | After |
|---|---|---|
| Trigger | best ask <= threshold | the same, and optionally best ask within E/16 tick of the size-weighted microprice |
| Pre-trade checks | none | order size, price collar, exposure per symbol, kill switch |
| Tick-to-trade, idle, all 8 start lanes [sim] | 5 cycles, 32.0 ns at 156.25 MHz | **5 cycles, 32.0 ns**, with signal and all limits active |
| Two clocks, core 250 MHz, idle, 8 phases hit by the test [sim] | 57.6 to 64.0 ns | 57.6 to 64.0 ns |
| WNS at 200 / 222 / 250 MHz [Vivado] | +0.226 / +0.169 / +0.064 ns | +0.299 / +0.221 / **-0.013 ns** (250 MHz missed) |
| LUT / FF / block RAM / DSP, whole design [Vivado, 6.4 ns] | 5,376 / 4,808 / 3 / 0 | 7,703 / 6,481 / 3 / 0 |

### Target
Decide on the size-weighted microprice and pass a risk gate in the existing RD and WR cycles, with no divider and no DSP.

### Falsify: what stands in the way
1. **The division.** micro = (bid_px*ask_sz + ask_px*bid_sz) / (bid_sz + ask_sz). An iterative divider is tens of cycles; a
   reciprocal LUT adds a table read, a multiply and an approximation error to the decision.
2. **The sizes are not there.** The best levels are only known at the end of the book update. Reading their sizes from the
   level RAM afterwards costs two more cycles (address, then data).
3. **Removing the best level** exposes the next one, whose size nobody has read.
4. **Level totals could wrap.** 32-bit totals let an Add turn a level "empty", so an Add could also need the next level.
5. **A kill switch in the book alone leaks.** Orders already in the order FIFO would still leave.

### Disprove: what was built
- **No division, and no approximation.** ask - micro <= E/16 tick is 16*S*ask_sz <= E*(bid_sz + ask_sz), S = spread in
  ticks. The decision is exact; the microprice value itself is never formed (and is not an output).
- **9 partial products, three LUT levels and one carry chain.** S has 5 bits and E 4. Three 3:2 compressors absorb the
  AND gates (6 inputs per bit), a 6:3 compressor and one ternary add give the sign. Subtraction by complementing the
  total; the correction constant sits in empty low bits of the first row.
- **Best and second-best level cached with their sizes, in flops.** An update is "better", "gone", "hit" or "unchanged";
  all four results come from registers. The second best is recomputed in the two cycles after an update; the next message
  needs it in the third. This also removed the priority encoder from the decision path.
- **42-bit level totals.** They cannot wrap, so only a removal can empty a level. This changes behaviour in a corner that
  real feeds never reach (over 4.29 billion shares on one level); model, C++ and RTL changed together.
- **Risk limits as precomputed bits.** Size, exposure and collar are compared ahead of time; the decision only ANDs them in.
- **Kill switch in the book and at the transmitter.** Queued orders are discarded and counted; a started frame is finished.
- **A refused trigger is used up**, so lifting a limit or the kill switch never releases an old signal.

### Vivado iterations
| Run | Limit found | Change |
|---|---|---|
| 08, 222 MHz: -0.007 ns | background refresh: best-level mux -> mask -> 64-bit encode | mask one cycle earlier, in WR |
| 08, 250 MHz: -0.423 ns | microprice sum done after 3.35 ns, then four LUTs in series to `ord_valid` | everything but the sign combined first; one LUT after the sign |
| 09, 250 MHz: -0.136 ns | spread register -> microprice sum -> `ord_valid` | spread register duplicated; redundant terms removed (found by surviving mutants) |
| 10 (final), 250 MHz: -0.013 ns | `cfg_sig_edge` register (static) -> microprice sum -> `ord_valid`; next, at -0.004 ns, item 1's price match | none |

### Evidence
- [sim] Pipeline 22 tests in each clock configuration (some apply to one of them only), framer 7, clock 5, async FIFO 5, ITCH-lite 10. All pass.
- `test_microprice_boundary`: 2,208 vectors over all 16 edge settings at the exact boundary and one share to either side, sizes to
  2^24, spreads -62 to 62. `test_random_signal`: 3 seeds, 586 orders, all four reject reasons, 7,129 true / 8,339 false /
  3,749 no-signal evaluations, bit-exact against `model/itch50.py`. The existing generator makes mostly crossed books, where the
  signal is undefined, so `gen_quotes` was added.
- `test_kill_switch_live` raises the switch at 13 points of a burst; `test_risk_gate` checks every limit at its boundary.
- Simulation assertions compare both caches with the occupancy bits and the level RAM (best after every update, second best where used).
- C++ port: bit-exact on the 20,000-frame vectors and on three 5,000-frame signal and risk sets.
- Mutation: book and risk 120 of 120 caught, `ts-pipe` 12 of 13 (1 equivalent), `cdc-pipe` 5 of 5. Framer, clock and FIFO mutants were not
  re-run; that RTL is unchanged. **Two faults in the mutation runner were found and fixed on the way:** it counted a timeout as "caught",
  and it never checked that the unmutated design passes under its own settings (a coverage threshold in a new test did not, which
  produced six false "caught" verdicts). Fixing that exposed one real test gap (`cfg_en = 0`, now tested) and two redundant
  terms in the RTL (removed).
- Verilator `-Wall`: clean in both clock configurations.

### Limits of the claim
- The independent `agy` review **did not happen**: quota exhausted (429, about 139 h to reset). Mutation testing, the assertions
  and a self-review stood in for it.
- E has 1/16-tick steps and is below one tick; spreads over 31 ticks and touch sizes of 2^24 shares or more give no signal.
- The signal uses the best level of each side only. Whether it makes money was not studied: there is no backtest here.
- Exposure is gross shares sent, cleared by the host. Fills, cancels and rejects are not seen. The collar is fixed, not a band around
  the market.
- The two-clock build was simulated but not run through Vivado.
- **250 MHz is not met** in the final run (-0.013 ns), where item 1 met it by +0.064 ns. Both are far inside the +/-0.5 ns placement noise, so
  the honest reading is "about 250 MHz" for both. 156.25 MHz, the clock behind the 32 ns figure, has +0.637 ns.
- Area grew by 2,327 LUTs and 1,673 flops, mostly the cached levels and sizes and the second read port of the level RAM.
- Mutation counts recorded for earlier items were made with the old runner and were not re-checked.

## Item 3 (2026-12-23): OUCH 4.2 Enter Order, and the frame starts on the decision itself: 5 -> 4 cycles

| | Before (`5de27dc`) | After |
|---|---|---|
| Order message | own 16-byte format, 60-byte frame, 8 beats | **Nasdaq OUCH 4.2 Enter Order** (49 bytes), 91-byte frame, 12 beats |
| Tick-to-trade to the first beat, idle, all 8 start lanes [sim] | 5 cycles, 32.0 ns at 156.25 MHz | **4 cycles, 25.6 ns**, with signal and all limits active |
| Launch of the last beat, same reference [sim] | 12 cycles | 15 cycles (would be 16 without the early start) |
| Two clocks, core 250 MHz, idle, 8 phases hit by the test [sim] | 57.6 to 64.0 ns | 57.6 to 64.0 ns (no gain: the order crosses a FIFO first) |
| WNS at 200 / 222 / 250 MHz [Vivado] | +0.299 / +0.221 / -0.013 ns | +0.388 / +0.304 / -0.081 ns |
| LUT / FF / block RAM / DSP, whole design [Vivado, 6.4 ns] | 7,703 / 6,481 / 3 / 0 | 7,850 / 6,459 / 3 / 0 |

### Target
A real order message instead of a private one, and the first beat on the wire one cycle earlier.

### Falsify: what stands in the way
1. **The late decision.** The microprice sign was already the worst path at 250 MHz. Starting a frame in the same cycle
   hangs the transmitter on that path: naively a valid bit, a busy flag, a 4-bit counter, a 64-bit data register and the timestamp logic.
2. **The order is not there yet.** Symbol, price and stamp are registered at the same edge that has to launch beat 0.
3. **The kill switch and the order FIFO.** An early start must not overtake a queued order, lose one, or slip past the kill switch.
4. **A longer message.** 12 beats instead of 8, while the book can decide an order every 8 cycles.
5. **The message has its own rules.** From the specification: shares below 1,000,000; a price of $200,000 or more is executed as
   a *market order*; tokens unique per day and alphanumeric.

### Disprove: what was built
- **Beat 0 waits in the output register.** The first 42 bytes never change, so while idle the data register always holds beat 0 and only
  `m_tvalid` and one counter bit depend on the decision. No data, enable or timestamp logic hangs on the late path.
- **The order is taken one cycle after the start**, through the unchanged FIFO bypass, and is first needed in beat 7. Stock lookup and
  binary-to-ASCII conversion get their own registered stages in the meantime.
- **Not speculative.** Starting before the decision and aborting would save more, at the price of deliberately broken frames on an
  exchange line. Here a frame starts only for an order that has passed the trigger and the risk gate.
- **Kill switch:** the book sees the same registered bit in the same cycle and does not fire; the transmitter discards queued orders.
  An order whose frame has started always gets its data.
- **OUCH limits enforced in hardware** by tightening the risk gate's own limits (999,999 shares, $199,999.99), whatever the host sets.
- **New module `mdp_ouch_tx`.** The backlog said to upgrade `mdp_order_tx`, but the older `mdp_top` shares it and has to stay reproducible.

### Vivado iterations
| Run | Limit found | Change |
|---|---|---|
| 11, 250 MHz: -0.103 ns | item 1's price match; third, at -0.066 ns, microprice sum -> `m_tvalid` with **two** LUTs in series after the sign (one in the book, one in the transmitter) | the late sign goes to the transmitter on its own wire, everything else is combined first |
| 12 (final), 250 MHz: -0.081 ns | microprice sum -> `cnt[0]` of the transmitter (one LUT after the sign, 11 levels); next, at -0.049 and -0.040 ns, paths inside the book from items 1 and 2 | none |

### Evidence
- [sim] Pipeline 24 tests in each clock configuration (some apply to one of them only), framer 7, clock 5, async FIFO 5, ITCH-lite 10. All pass.
  `test_latency` counts edges and `test_latency_hw` reads the design's own timestamps; both require 4 cycles in every lane.
- **Offsets checked against the published document** ("O\*U\*C\*H Version 4.2", updated October 2025), not against memory. The testbench decodes every
  field with its own table typed from section 2.1, separate from the model's packer, and recomputes the IPv4 checksum and both lengths.
  `test_ouch_fields` uses a different value in every configuration byte and hits both limits from both sides.
- Every order frame in every test: 12 consecutive beats, `tkeep` full except 3 bytes in the last, `tlast` only there.
- `test_order_queue`: a second burst at 14 phases of the first one's frame; queued frames follow each other without an idle beat.
  `test_kill_switch_live` now raises the switch at 40 points of a burst instead of 13.
- C++ port: bit-exact on the 20,000-frame vectors and on three 5,000-frame signal and risk sets.
- Mutation: OUCH and early start 35 of 35 caught (new suite), book and risk 120 of 120, `ts-pipe` 12 of 13 (1 equivalent), `cdc-pipe` 5 of 5. Framer, clock
  and FIFO mutants were not re-run; that RTL is unchanged.
- Verilator `-Wall`: clean in both clock configurations, and for the older design.

### Limits of the claim
- **25.6 ns is to the first beat.** That beat is header, the same for every order. The exchange can act only on the whole frame, whose last
  beat now leaves 3 cycles later than the old private format's did, because the real message is 31 bytes longer. The early start itself is a real one-cycle gain for the whole frame.
- The independent `agy` check of the byte offsets **did not happen**: quota exhausted (429, about 138 h to reset). The published specification, the separate decoder
  and the mutants stood in for it.
- **The order FIFO can now overflow.** Orders can be decided every 8 cycles and leave every 12: in the test 32 of 120 were lost, all counted in `cnt_ovf`,
  and they stay counted in the exposure. The old frame took 8 cycles and could not overflow. Queueing also raises the worst latency under load.
- A bare UDP payload is not a Nasdaq session: no SoupBinTCP or UFO, no login, no exchange responses. The order counter restarts at reset, so the
  host has to change the token prefix.
- The output has no `tready`; the MAC has to accept 12 beats in a row.
- The two-clock build was simulated but not run through Vivado.
- **250 MHz is not met** (-0.081 ns; -0.013 before). The difference is far inside the +/-0.5 ns placement noise, but the worst path does end in the new
  early start. 156.25 MHz, the clock behind the 25.6 ns figure, has +0.230 ns (the router stops once timing is met).

## Item 4 (2026-12-23): one message per cycle, no queue in front of the book

| | Before (`bd9f519`) | After |
|---|---|---|
| Book accepts an Add / Execute / Cancel / Delete every [sim] | 4 cycles | **1 cycle** |
| ... a replace / a dropped or ignored message [sim] | 6 / 3 cycles | 2 / **1** |
| Longest wait in front of the book, 8 line-rate bursts of 1,000 to 2,000 messages [sim] | 3 to 20 cycles in 3 of them, **messages lost in the other 5** (130 to 716) | **0, or 1 right behind a replace; none lost** |
| Last byte to updated book, market mix, min / p50 / p99 / max [sim] | 4 / 6 / 14 / 16 cycles | **4 / 4 / 5 / 5** |
| Tick-to-trade, idle, all 8 start lanes [sim] | 4 cycles, 25.6 ns | 4 cycles, 25.6 ns |
| Same, order fired by a replace [sim] | 6 cycles | 5 cycles |
| WNS at 200 / 222 / 250 MHz [Vivado] | +0.388 / +0.304 / -0.081 ns | +0.089 / +0.045 / **-0.347** ns |
| LUT / FF / block RAM / DSP, whole design [Vivado, 6.4 ns] | 7,850 / 6,459 / 3 / 0 | 10,162 / 6,973 / 3 / 0 |

Percentiles for all bursts, and how they were measured: [LATENCY_REPORT.md](LATENCY_REPORT.md).

### Target
Accept a message in every cycle, whatever it depends on, without a stall, an extra cycle of latency or a slower clock.

### Falsify: what stands in the way
1. **The queue was real.** The old book kept up with 38-byte Adds only. Shortest blocks arrive every 1.75 cycles and took 3, a Cancel every 3.1 and took 4,
   a replace every 4.6 and took 6. Five of the eight bursts overflowed the 64-entry FIFO.
2. **Order table, read at accept, written three cycles later.** Three messages can be in between, and block RAM returns old data on a collision.
3. **The newest value is late.** The result of the message directly ahead depends on its accept decision, which waits for the block RAM.
4. **Level total and best levels** are read and written one cycle apart. A replace always hits this: its two halves are neighbours.
5. **"Remove the best level" in every cycle.** The old design searched for the next second-best level in the background, over two idle cycles that no longer exist.
6. **Exposure.** A symbol can fire in every second cycle, before the previous order has reached the exposure register.

### Disprove: what was built
- **Forwarding, never stalling.** Order table from RD, WR and a copy of the last write (d = 1, 2, 3); the new slot of a replace from WR and the copy; the level total,
  best levels, sizes and spread from the RD/WR registers.
- **Four cached levels per side, the first three with their sizes.** One removal moves everything up by one place, so only the fifth has to be searched for,
  with one 64-bit encoder per side. The size of the fourth is read from the level RAM as it moves to third, so no adder follows that read.
- **Prepare every candidate, select last.** Best, second best, spread and size total are computed for the cached and the forwarded source, and for each of the four levels
  the second best can turn into. The late signals ("is the level empty now?", "same symbol?") only drive the last multiplexers.
- **The block RAM is kept off the d = 1 select.** Only the first half of a replace needs that read for its accept decision, and the slot behind it never uses the forwarded value.
- **Exposure test includes the order being added**, as one three-operand sum.
- **A malformed `U` takes one slot.** By type alone it took two, and a stream of 14-byte ones (1.75 beats each) would have built a queue again. With that,
  no traffic on a single clock can: 1.75 beats per slot at least, 2.3 for a replace.

### Vivado iterations
| Run | Limit found | Change |
|---|---|---|
| 13, 200 / 222 / 250 MHz: -0.398 / -0.940 / **-1.770** ns | third-level refill (mask minus three levels -> encoder -> 8:1 select); second-best select -> spread and size total | encoder per side; candidates prepared and selected last |
| 14: -0.195 / -0.354 / -0.778 ns | third level -> level-RAM read -> 8:1 select -> 43-bit size total | fourth cached level, so that the first three sizes sit in flops; duplicated selects marked `keep`, because synthesis merged them again |
| 15: **+0.089 / +0.045** / -0.347 ns | 250 MHz: price match -> level encode in DX, logic that is older than this item | none: 250 MHz is backlog item 9 |

### Evidence
- [sim] Regression 71/71 on the committed RTL: pipeline 25 with one clock and 25 with two, book 4, framer 7, RTC 5, async FIFO 5.
- **New unit test of the book** (`test_book.py`): one message offered in every cycle, mostly depending on the ones just in front. Every result is compared with `model/itch50.py` in value
  **and in its exact cycle**, so a single bubble fails. 18 forwarding paths and cache moves are counted; each must occur at least 30 times.
- **`test_line_rate_burst`**: 8 mixes with `s_tvalid` high throughout. The same test run on the old RTL gives the "before" column.
- Simulation assertions compare all four cached levels, the three cached sizes, the total and the spread with the occupancy bits and the level RAM.
- Mutation: book and risk gate 122/122; new suite for forwarding and cached levels 87 of 88, 1 equivalent; OUCH 35/35; timestamps in the pipeline 12 of 13, 1 equivalent; clock wiring 5/5.
  The framer, RTC and FIFO suites were not repeated, because that RTL did not change.
- The mutants found three gaps, now closed: refused messages (bad price, wrong length) never hit a slot in use; the random books were mostly crossed, so a wrong
  spread went unnoticed; one condition in the RTL was redundant (removed).
- Verilator `-Wall`: clean in both clock configurations.

### Limits of the claim
- **Orders can still be lost behind the book.** A frame takes 12 cycles; one symbol firing every 7.4 cycles loses 35 of 120 orders (32 before, because the book now
  decides them sooner). They are counted. That is backlog item 8.
- "One message per cycle" is what the book accepts. A replace needs two. The wire never delivers more than one message per 1.75 cycles, so on one clock the extra
  capacity is margin; it matters with a slower core clock.
- The bursts are synthetic, and no Nasdaq capture has been replayed.
- No independent `agy` review: this item was done without it, as instructed. Mutation testing and the assertions stood in for it.
- The two-clock build was simulated but not run through Vivado.
- **It costs slack and area.** About 0.3 ns less than run 12 at each target, and 29 % more LUTs. One run per target with +/-0.5 ns placement noise, so 200 and 222 MHz
  are met without real margin. 156.25 MHz, the clock behind all latency figures, has +0.500 ns.
- **250 MHz is further away** (-0.347 ns; -0.081 before), so the simulated two-clock figures with a 250 MHz core are not backed by timing.

## Item 5 (2026-12-23): 4,096 orders, 8 symbols and a latency histogram, with more slack than before

| | Before (`deea6a5`) | After |
|---|---|---|
| Orders / symbols | 1,024 / 4 | **4,096 / 8** (`ORD_AW`, `SYM_W`; the old size still passes) |
| Tick-to-trade, idle, all 8 start lanes [sim] | 4 cycles, 25.6 ns | 4 cycles, 25.6 ns |
| Messages per cycle, line-rate burst figures [sim] | 1, see `LATENCY_REPORT.md` | the same, every number |
| Latency statistics on the chip | last, min, max, sum, count | the same and a **64-bin histogram** |
| WNS at 200 / 222 / 250 MHz [Vivado] | +0.089 / +0.045 / -0.347 ns | **+0.227 / +0.134** / -0.320 ns (250 MHz still missed) |
| WNS at 156.25 MHz [Vivado] | +0.500 ns | +0.629 ns |
| LUT / FF / RAMB36 / RAMB18 / DSP, whole design [Vivado, 6.4 ns] | 10,162 / 6,973 / 3 / 0 / 0 | 14,164 / 10,366 / 11 / 1 / 0 |

### Target
Four times the orders and twice the symbols at the same cycle count and without losing slack; the latency distribution measured on the chip at no cost to the order path.

### Falsify: what stands in the way
1. **Not the order table.** 4,096 x 95 bits is 11 block RAMs in their native 4K x 9 shape: no output multiplexer, no extra logic level. Only routing to 11 instead of 3 RAMs.
2. **The book sides.** 8 symbols are 16 sides. Selecting "the cached row of this side" goes from 8:1 to 16:1, 44 bits wide, at the *start* of RD and again at the start of WR, in front of everything else.
   Run 16 (only the parameters changed) confirmed it: 222 MHz lost (-0.123 ns), 250 MHz -0.485 ns, LUTs +46 %.
3. **The search for the fifth-best level** exists once per side: 16 encoders over 64 levels.
4. **"Does this order empty the level?"** compares the order with a level total that is now 44 bits wide, and the answer drives every select of the new best level.
5. **The histogram** is a read-modify-write on a block RAM: two events in a row into the same bin lose a count. And clearing 64 bins takes 64 cycles in which events would be lost.

### Disprove: what was built
- **Symbol first, then side.** RD needs both sides of the symbol anyway (the touched one and the other one). Two 8:1 reads replace two 16:1 reads, and the side select fits into the LUT that already chose between
  cached and forwarded values. So 8 symbols cost the depth that 4 symbols had.
- **The row is handed over, not read again.** RD passes the touched row (levels, sizes, occupancy bits) to WR in registers, with d = 1 forwarding. WR starts without a multiplexer, and one pair of encoders serves all symbols.
- **An order count per level instead of a 44-bit compare.** "This removal empties the level" = "a whole order goes, and it was the only one": one LUT on a registered flag. Exact, because every order holds at
  least one share. The count travels through the same RAM and caches as the size.
- **Price field selected at capture**, so the 64-way price match starts from a register.
- **Histogram (`mdp_lat_hist`)**: log-linear bins, 4 ns wide up to 64 ns (each 6.4 ns cycle count has its own bin), then at most 12.5 % wide up to 4,096 ns. Fed by the registered latency, so nothing hangs on the order
  path. Counts are forwarded over d = 1 and 2; a valid bit per bin makes the clear take one cycle. 1 RAMB18, 178 LUTs, 203 flops.

### Vivado iterations
| Run | 200 / 222 / 250 MHz, WNS in ns | LUTs | Limit found | Change |
|---|---|---|---|---|
| 16, parameters only | +0.036 / -0.123 / -0.485 | 14,866 | 16:1 row selects in RD and WR | symbol first, row handed over |
| 17 | +0.148 / -0.182 / -0.695 | 12,617 | 44-bit "level empty" compare -> all selects of the new best level | order count per level |
| 18 | +0.175 / -0.365 / -0.549 | 13,599 | price field select -> price match -> level encode; third size read in WR | price selected at capture; third size handed over too |
| 19 (final) | **+0.227 / +0.134** / -0.320 | 14,164 | 250 MHz: symbol register -> row select -> new best level (9 levels, 83 % routing) | none: 250 MHz is backlog item 9 |

### Evidence
- [sim] All suites pass on the committed RTL: pipeline 26 tests with one clock and 26 with two, book 6, histogram 2, framer 8, RTC 5, async FIFO 5. Pipeline (one clock) and book also pass with `SYM_W=2 ORD_AW=10`.
- `test_full_table`: all 4,096 slots and all 1,024 {symbol, side, level} totals in use at once; looked up with wrong tags, replaced, removed, and cleared by a reset, one message per slot, each result in its exact cycle.
- `test_level_total_width`: more than 2,048 orders of 2^32 - 1 shares on one level; one bit less in the total or in the order count fails.
- `test_hist.py`: both ends of all 64 bins; 60,000 cycles of random events, clears and host reads against a model without a pipeline. `test_histogram`: the bins read through the port equal the per-order latencies. Every other pipeline test that checks latency compares the bins as well.
- New simulation assertions: the handed-over row equals the cached row, and the order count agrees with the level total on every update.
- C++ port: bit-exact at the new size on the 20,000-frame vectors (regenerated) and on three 5,000-frame signal and risk sets.
- Mutation, every suite re-run: book and risk 122/122, forwarding and cached levels 122 of 123 (1 equivalent), table sizes and widths 13/13 (new), histogram 30 of 31 (1 equivalent, new), OUCH 35/35, timestamps in the
  pipeline 16 of 17 (1 equivalent), framer 22 of 23 (1 equivalent), clock wiring 5/5, RTC 8/8, async FIFO 13/13, timestamps in the framer 5/5.
- The mutants found two test gaps, now closed: the top tag bit of a replace's *new* reference was never used, and a framer fault (frame cut inside the beat in which its last message would have ended) had only ever been caught
  by luck in the random traffic. `test_cut_in_last_beat` now covers it. Neither was a design fault.
- Verilator `-Wall`: clean in both clock configurations.

### Limits of the claim
- **The timing gain is inside the noise.** One run per target with +/-0.5 ns placement noise: read it as "no regression", not as "faster". Runs 16 to 19 scatter by as much as they differ at 250 MHz. The structural evidence
  is that the row selects and the wide compare are no longer the worst paths.
- **39 % more LUTs** than the 4-symbol design. The order counts account for about 1,000 of them (run 17 against run 18, post-route).
- The table is still direct-mapped: an Add into an occupied slot is dropped as `COLLISION`. More slots make that rarer; how much rarer on real order references was not measured.
- 8 symbols still share one base price and one 64-tick window.
- The histogram's block RAM is almost empty (64 of 512 words); distributed RAM would have been cheaper. It is a block RAM because the backlog asked for one. Counts wrap at 2^32, and there is no register bus yet: the read port is a pair of wires.
- After reset the design needs 4,096 cycles (26 us) to clear the order table, four times as long as before.
- No independent `agy` review, as instructed. The two-clock build was simulated but not run through Vivado.
- Orders can still be lost at the transmitter (35 of 120 in `test_order_queue`, counted): backlog item 8.

## Item 6 (2026-12-23): assertions, clock crossings that are really constrained, a second target

| | Before (`6fdf17d`) | After |
|---|---|---|
| Bound on the Gray pointers, two clocks [Vivado] | **none** (overridden, see below) | 4.0 ns delay and 4.0 ns skew on every bit; worst skew slack +3.467 ns |
| Crossing endpoints without a constraint of their own [Vivado] | all | 0 of 535 |
| `report_cdc`, Critical [Vivado] | 132 endpoints, **one real fault** | 0, one waiver that is checked against the netlist |
| Two-clock build, WNS network / core clock (6.4 / 4.0 ns) [Vivado] | not run | +0.980 / **-0.521** ns |
| One clock, WNS at 156 / 200 / 222 / 250 MHz [Vivado] | +0.629 / +0.227 / +0.134 / -0.320 ns | +0.701 / +0.145 / **-0.045** / -0.586 ns |
| LUT / FF, one clock [Vivado, 6.4 ns] | 14,164 / 10,366 | 14,072 / 10,373 |
| Tick-to-trade, one clock / core at 250 MHz [sim] | 4 cycles / 57.6 to 64.0 ns | the same |
| Alveo U50 | - | script only, **no result**: the part is not installed |

### Target
Invariants checked in every cycle of every test, clock crossings signed off by the tool, and a second target for an Alveo grant.

### Falsify: what stands in the way
1. **"Zero FIFO overflow" is false.** The order FIFO overflows by design until item 8, and `test_order_queue` shows it.
2. **`set_clock_groups` beats `set_max_delay`** (UG903, exception priority). `cdc.xdc` had both, so its pointer bounds did nothing. Vivado reported the
   path as "Asynchronous Clock Groups", without requirement or slack.
3. **Names lie after synthesis.** The top Gray bit equals the top binary bit, so Vivado merges the two flops, and `wgray_reg*` misses one bit per pointer.
4. **A block RAM address from another clock.** The word of the message FIFO addresses the order table directly. While that FIFO is empty, its
   output changes with the network clock, and the read port was always enabled (`ENBWREN` tied to 1). AMD warns that an address which violates setup on an enabled port can
   corrupt the stored data, even without a write (DS189, footnote; UG573 for UltraScale). RTL simulation cannot show it.
5. **322.265625 MHz is not "25G" for this design.** 64 bits at that clock are 20.6 Gb/s; 25G needs 390.625 MHz or a wider bus.

### Disprove: what was built
- **Assertions** (simulation only, no hardware). FIFOs: no write accepted when full, no read when empty, every drop reported once, one pointer bit per clock, all against an
  occupancy that the flags do not see. Message FIFO on one clock: never overflows. Book: occupancy bit == (level total != 0) for *stored* data, on the written level and, one level per
  cycle, on all of them. They are immediate assertions, because Icarus has no concurrent SVA.
- **Order table read only when a message is accepted** (`ord_rd_en`). The word is stable by then, so it costs no cycle.
- **`cdc.xdc`**: no clock group, so a forgotten crossing appears as a timed path. Bounds plus `set_bus_skew`; sources traced back from the synchroniser; the build stops if a cell is missing.
- **`cdc_check.tcl`** after routing: every crossing bounded, skews met, RAM enable present, no unwaived Critical.
- **`build_u50.tcl`** sets part, clock and folder and uses the same flow. It stops with a clear message if the part is missing, and a dry run on another part is labelled as such.

### Evidence
- [sim] All suites pass on the committed RTL: pipeline 26 with one clock and 26 with two, book 6, framer 8, histogram 2, RTC 5, async FIFO 5, one-clock FIFO 1 (new), older design 10. Book and pipeline also at `SYM_W=2 ORD_AW=10`.
- **Assertion suite (new): 20 of 20.** A mutant counts only if the intended assertion reports it. The always-enabled RAM is caught by the aperture model (`MDP_CDC_SIM`).
- Every other mutation suite re-run: book and risk 122/122, forwarding 122 of 123 (1 equivalent), sizes 13/13, histogram 30 of 31 (1 equivalent), OUCH 35/35, timestamps in the pipeline 16 of 17 (1 equivalent),
  framer 22 of 23 (1 equivalent), clock wiring 5/5, async FIFO 13/13, RTC 8/8, timestamps in the framer 5/5.
- **The checks were checked.** `cdc_check.tcl` fails on the netlist from before the RAM fix (enable missing, 1 kind of Critical) and passes on run 20. Its first version counted 0 Criticals
  on both, because it parsed the wrong report. The first Gray assertion raised false alarms: `$onehot0` of an expression is wrong in Icarus 12.
- `build_u50.tcl`: the missing-part message was seen, and the whole flow ran on xc7k70t at 3.103 ns (-1.261 ns, as expected not met; it says nothing about the U50).
- Verilator `-Wall`: clean in both clock configurations.

### Limits of the claim
- **No U50 number exists.** The script has never seen the part. Pins, shell and transceivers are not covered.
- **The two-clock core misses 250 MHz** by 0.521 ns, in the book, not in the crossings. Item 10 has to settle the clock.
- **222 MHz is not met any more** (-0.045 ns; +0.134 before). The new enable is not on the worst paths and the difference is inside the +/-0.5 ns noise, but the number is what it is.
- The RAM fault was found by analysis. It was never observed, since there is no hardware; the model only checks the rule.
- The reports of run 20 were written by the first `cdc_check.tcl`; the corrected one was run on the same routed design.
- `cfg_*` and the counters still cross without synchronisers. They are ports here, so nothing times them; whoever connects them to registers has to constrain them.
- The assertions hold for the traffic that was simulated. They are not a formal proof.
- No `agy` review, as instructed.

## Item 7 (2026-12-23): real Nasdaq messages through RTL and C++, and what they say about the book

| | Before (`929e860`) | After |
|---|---|---|
| Traffic | generated only | **4.8 million messages of a Nasdaq file** (8 windows, 28 November 2025), 1.2 million generated in multi-symbol bursts, pcap / pcapng reader |
| Last byte -> order, RTL, real messages: p50 / p99 / max [sim] | - | 25.6 / 32.0 / 32.0 ns (214 orders) |
| Same, C++ on one laptop core: p50 / p99 [CPU] | not on the same time axis | 140 / 1,295 to 1,386 ns; processing alone 140 / 471 to 531 ns |
| Last byte -> book, RTL: p50 / p99 / p99.9 [sim] | - | 25.6 / 32.0 / 32.0 ns (61,260 updates) |
| Best bid and ask equal to the true ones, real messages | **unknown** | **27.6 %** of 150,258 messages for watched stocks |
| RTL, tick-to-trade, timing, area | | unchanged, no RTL edit, no new Vivado run |

### Target
Replay the real feed through RTL and C++ on one time axis, compare p50 / p99 / p99.9, and write the dossier.

### Falsify: what could make the result wrong or worthless
1. **Nasdaq's files have no packets**, only messages with timestamps. Framing has to be invented, and it decides how long software waits.
2. **The design cannot hold these stocks.** All symbols share one base price and 64 ticks, so at most one of them fits.
3. **Cocotb is too slow.** Watched stocks are 0.6 to 5 % of the feed, so hundreds of thousands of messages give a few dozen orders.
4. **Bit-exact is not the same as right.** RTL, C++ and model share their rules. If a rule is wrong for the real feed, all three agree on a wrong book.
5. **"p99.9" of 214 orders is a made-up number.**
6. **Different clocks.** A C++ time from "frame in memory" and an RTL time from "last byte" do not compare.

### Disprove: what was built
- **Packetiser without a tuning knob**: whenever the 10 Gb/s wire is free, everything that is due goes into one frame. Captures (pcap) keep their own frames.
- **Window cut without look-ahead**: each stock is shifted by whole ticks to the middle of the window; shift and opening book use only earlier messages (unit test: changing everything after the start changes neither).
- **Verilator harness** (`tb_itch/replay/replay.cpp`): every update, drop, reject, order byte and counter against the model, assertions compiled in; the design's own latency has to equal the counted one for every order.
  Idle time is skipped when the pipeline is empty.
- **`cpu_itch50 --replay`** on the RTL's time axis: end of the frame, plus queue behind earlier frames, plus measured processing time.
- **A second book without limits** next to the model: is the design's best bid and ask the true one?
- **The report leaves out** p99 below 100 and p99.9 below 1,000 different events. The synthetic sets supply 1,416 orders for it.

### Evidence
- [sim] All 8 real windows and all 60 synthetic sets bit-exact in RTL and C++; no FIFO overflow. pcap round trip gives identical vectors.
- **The book is mostly wrong on real data, and why** (model experiments on the same frames):

| Best bid and ask right after | All | Lower-priced list | Large caps |
|---|---|---|---|
| as built | 27.6 % | 27.3 % | 27.8 % |
| a replace that cannot be stored still removes the old order | 72.2 % | 72.7 % | 72.0 % |
| 65,536 table slots | 59.7 % | 64.9 % | 56.5 % |
| both | 88.5 % | 98.9 % | 82.0 % |

  28.5 % of the watched Adds hit an occupied slot. Item 5 said "how much rarer on real order references was not measured": now it is, and it is not rare. What is left with both changes is mostly the price window.
- **The harness was checked**: four corrupted expectations (book, drop, order byte, counter) and two broken forwarding paths are reported.
- **The same two broken forwarding paths pass a 300,000-message real window.** Watched messages are too far apart to meet in the pipeline. Replay does not replace the random tests.
- Regression: pipeline 27 with one clock and 27 with two (new: `test_replay_burst`), book 6, framer 8, histogram 2, RTC 5, async FIFO 5, one-clock FIFO 1, ITCH-lite 10, replay tools 19 (new). Book and pipeline also at
  `SYM_W=2 ORD_AW=10`. C++ port bit-exact on the 20,000-frame vectors (unchanged by the refactoring) and on three signal sets.
- Every mutation suite re-run: book and risk 122/122, forwarding 122 of 123 (1 equivalent), sizes 13/13, histogram 30 of 31 (1 equivalent), OUCH 35/35, timestamps in the pipeline 16 of 17 (1 equivalent), framer 22 of 23
  (1 equivalent), clock wiring 5/5, async FIFO 13/13, RTC 8/8, timestamps in the framer 5/5, assertions 20/20. To save time the last 40 pipeline mutants ran one test per process instead of the whole suite in
  order; each counts only if the unmutated design passes the deciding test under the same settings.
- Verilator `-Wall`: clean in both clock configurations.
- A fault in the new benchmark was found by its own output (a median of 0.0 ns): the timer cost was measured once, before the core had reached its clock, and too much was subtracted. It is measured before every pass now, and all C++
  numbers were taken again.

### Limits of the claim
- **The orders of the replay are not trades anyone would want**: the trigger is a price threshold, and it looks at a book that is wrong most of the time. The latency is that of the pipeline, not of a strategy.
- Rebuilt packets, shifted prices, one trading day (shortened, the day after Thanksgiving), the first 20 minutes only, 16 watch-list entries chosen by hand. The two watch lists share the same 2.4 million messages.
- The pcap reader was tested with files made by this project, not with a capture from Nasdaq.
- C++ on an untuned laptop: its p99.9 and max describe the operating system. NIC, PCIe and kernel are not counted, which favours the CPU; MAC and PHY are not counted for the FPGA.
- Two clocks were tested with the small synthetic replay only, not with the real windows.
- **The book rules were not changed here.** That touches RTL, model, C++ and timing, and needs its own item.
- No `agy` review, as instructed.

## Item 8 (2026-12-23): bursts of orders without a loss, up to a proven length

| | Before (`a53fa4e`) | After |
|---|---|---|
| Burst of item 3 (Add, Delete, one order per 7.4 cycles, 120 orders) [sim] | 35 lost (32 with the book of item 3) | **0 lost** |
| Densest burst line rate allows (two Deletes, 5.4 cycles per order), 64 / 220 orders [sim] | not tested | **0 / 0 lost**, peak queue 37 / 121 of 128 |
| The same, 300 orders [sim] | not tested | **37 lost**, all counted |
| Idle beats between queued frames [sim] | 0 | 0 |
| Kill switch raised for one cycle, orders waiting | the first is discarded, the rest go out | **all discarded** |
| Tick-to-trade, idle [sim] | 4 cycles | 4 cycles |
| WNS at 156 / 200 / 222 / 250 MHz [Vivado] | +0.701 / +0.145 / -0.045 / -0.586 ns | +0.583 / +0.151 / -0.076 / -0.238 ns |
| LUT / FF / block RAM / DSP, whole design [Vivado, 6.4 ns] | 14,072 / 10,373 / 11.5 / 0 | 14,358 / 10,384 / 11.5 / 0 |

### Target
Bursts of 64 and more triggered orders lose nothing, frames leave back to back, no cycle added.

### Falsify: what stands in the way
1. **"Zero drops" is impossible for an endless burst.** An order needs a false -> true change of its trigger, so in the long run two messages. The shortest two are
   Deletes: with the microprice signal, deleting an ask fires and deleting a bid re-arms. That is 42 bytes in for 91 bytes out, one order per 5.25 cycles
   against 12. Packing several orders into one frame would not fix it either: the Enter Order alone has 49 bytes.
2. **The transmitter was not the problem.** Queued frames already followed each other without an idle beat. The 8 places in front of it were.
3. **A deep queue makes the kill switch weaker.** It discards one order per cycle while it is raised. With 8 places a short pulse left few orders behind; with 128 it could release about a hundred stale ones.
4. **An index instead of the order** would make the queue narrower, but price and size would then be looked up after the risk check, from configuration that may have changed.

### Disprove: what was built
- **128 places, from a bound and not from the failing test.** The queue grows by 1 - 5.25/12 = 0.5625 per order, so 128 places hold 220 orders (plus the orders that all eight symbols can have ready at the start).
  Measured peak at 220: 121. Distributed RAM; the word still holds what the risk gate approved.
- **The kill holds itself until the queue is empty**, in the book and at the transmitter, from the same register, so the early start still needs no extra gate.
- `mdp_ouch_tx` is unchanged. A test now requires exactly 12 cycles from frame to frame through the whole queue.

### Evidence
- [sim] `test_order_burst` (new): the burst has no gap on `s_axis`, every order is bit-exact and its hardware latency equals the simulator's. `test_kill_pulse` (new): one-cycle pulse at 13 phases of a frame.
  `test_order_queue`: 120 orders without a loss, 400 overflow and are counted.
- All suites pass: pipeline 29 with one clock, 29 with two and 29 at `SYM_W=2 ORD_AW=10`; book 6 (both sizes), framer 8, histogram 2, RTC 5, async FIFO 5, one-clock FIFO 1, ITCH-lite 10, replay tools 19.
- Synthetic replay (200,000 messages): RTL and C++ bit-exact, no overflow. The real Nasdaq windows were not replayed again; no order waited in them (maximum 32.0 ns).
- Mutation, every suite re-run: OUCH **40/40** (5 new: half the depth, kill not held, kill never ending, book not held, idle beat between frames), book and risk 122/122, forwarding 122 of 123 (1 equivalent), sizes 13/13,
  histogram 30 of 31 (1 equivalent), timestamps in the pipeline 16 of 17 (1 equivalent), framer 22 of 23 (1 equivalent), clock wiring 5/5, async FIFO 13/13, RTC 8/8, timestamps in the framer 5/5, assertions 20/20.
- Verilator `-Wall`: clean in both clock configurations.

### Limits of the claim
- **Not lost is not fast.** The last of 220 orders leaves 9.3 us after its message. Nothing discards an order because it is old; whether an order that late should still go out is a strategy question this design does not answer.
- **Zero gap on `m_axis` is faster than the wire.** A 91-byte frame needs 115 byte times on 10 Gb/s Ethernet = 14.4 cycles, not 12. The MAC has to buffer about 19 bytes per queued frame (about 4 KB for 220), and there is
  no `tready` to slow the transmitter down. A MAC without that buffer would lose what this design no longer loses.
- A burst longer than 220 orders at the densest rate still loses orders. They are counted in `cnt_ovf` and stay in the exposure.
- The bound assumes frames at line rate. The two-clock build passes the same tests with a 250 MHz core; it was not run through Vivado (item 10).
- With two clocks a pulse on `risk_kill` still has to last about 20 network clocks, because orders inside the crossing are not visible to the hold.
- 222 and 250 MHz are single runs with +/-0.5 ns placement noise. 250 MHz is item 9.
- No `agy` review, as instructed.

## Item 9 (2026-12-23): 250 MHz closed after routing, still 4 cycles

| | Before (`dfad2d1`) | After |
|---|---|---|
| WNS at 250 MHz, synthesis at 4.0 ns and high-effort flow [Vivado] | -0.175 ns | **+0.070 ns**, 0 of 41,532 endpoints failing, WHS +0.072 ns |
| WNS at 156 / 200 / 222 / 250 MHz, default flow [Vivado] | +0.583 / +0.151 / -0.076 / -0.238 ns | +0.694 / +0.298 / +0.011 / **-0.093 ns (missed)** |
| WNS after synthesis at 4.0 ns, before placement [Vivado] | -0.870 ns | +0.024 ns |
| Tick-to-trade, idle [sim] | 4 cycles | 4 cycles |
| LUT / FF / block RAM / DSP, default flow at 6.4 ns [Vivado] | 14,358 / 10,384 / 11.5 / 0 | 14,685 / 10,699 / 11.5 / 0 |
| The same, 250 MHz build [Vivado] | - | 15,229 / 10,686 / 11.5 / 0 |

### Target
WNS of at least +0.050 ns at 250 MHz after routing on the xc7k70t-2, with no cycle added to tick-to-trade.

### Falsify: what stands in the way
1. **The path in the backlog no longer exists.** -0.081 ns through the early start was run 12. Since the book takes one message per cycle (item 4), the limit is the book's RD stage: run 22 had
   -0.238 ns from the symbol register through a size sum into the new best size. Registering the early-start signals would have gained nothing, and the early start cannot be registered without adding a cycle.
2. **Better tool settings alone do not close it.** Exploring directives on the netlist of run 22: -0.132 ns. With synthesis at 4.0 ns too: -0.175 ns.
3. **A register in RD is not available**: the next message needs the result one cycle later. What can move is work that does not depend on the message in front, and the order in which signals enter the logic.
4. **The tools stop at zero.** One intermediate version was routed to exactly 0.000 ns. A margin has to be asked for.

### Disprove: what was built
- **Late signals select last, once more.** The new best level is compared for all sources in parallel, per side, and picked by one-hot selects. The size total has one finished sum per candidate; the select comes after the adders.
- **Compares split across the accept edge.** Stock name and price are compared in 3-bit pieces before the capture register; DX only combines them (496 flops). No cycle, since the accept cycle had time left.
- **The size total is 24 bits instead of 45.** The microprice signal is only used when both sizes are below 2^24. A wrapped total T' = T - 2^24 is smaller than the ask size A, so with an edge E of at most 15
  and a spread S of at least 1, E T' < 16 S A, and the comparison cannot flip by wrapping. A simulation assertion watches the limit.
- **Remaining shares**: three subtractors, one per source, and one LUT after them.
- **The drop reason** no longer waits for the 52-bit tag compare: that compare ends in its own flop.
- **Framer**: the late "runt block" signal is out of the byte counters. What they hold after a dead block is never used (new assertion).
- **`syn/implement.tcl`**: `EFFORT high` places and routes against a clock 0.1 ns shorter, then removes the extra uncertainty and stops with an error if it is still there. Every WNS here is against the real 4.000 ns.

| RTL version, after synthesis at 4.0 ns [Vivado] | WNS |
|---|---|
| before | -0.870 ns |
| 24-bit total, size adders, stock compare | -0.671 ns |
| framer counters, remaining shares | -0.513 ns |
| price compare, best level per side (routed: 0.000 ns) | -0.442 ns |
| one total per candidate, drop reason | -0.377 ns |
| one-hot selects without the parallel compare | -0.497 ns (abandoned) |
| parallel level compare (final) | **+0.024 ns** |

### Evidence
- [Vivado] `syn/runs/25-parallel-compare` (250 MHz) and `syn/runs/23-late-selects` (the same RTL, default flow, four targets).
- [Vivado] Three placements of the same netlist at 250 MHz: **+0.070** (`Explore`), +0.018 (`ExtraTimingOpt`), +0.032 ns (`ExtraPostPlacementOpt`).
- [sim] All suites pass: pipeline 29 with one clock, 29 with two and 29 at `SYM_W=2 ORD_AW=10`; book 7 (both sizes), framer 9, histogram 2, RTC 5, async FIFO 5, one-clock FIFO 1, ITCH-lite 10, replay tools 19.
- Synthetic replay (200,000 messages): RTL and C++ bit-exact with the model. The real Nasdaq windows were not replayed again.
- Mutation, every suite re-run: book and risk **150/150**, forwarding 155 of 156 (1 equivalent), OUCH 40/40, sizes 13/13, framer 24 of 25 (1 equivalent), histogram 30 of 31 (1 equivalent),
  timestamps in the pipeline 16 of 17 (1 equivalent), clock wiring 5/5, async FIFO 13/13, RTC 8/8, timestamps in the framer 5/5, assertions 20/20.
- **Three mutants survived at first and showed real gaps in the tests**: the top bit of the split price compare could be left out (now `test_price_single_bit`), and two faults after a runt block (now `test_runt_block`).
- Verilator `-Wall`: clean in both clock configurations.

### Limits of the claim
- **+0.070 ns is not reserve.** It is one of three placements and far below the +/-0.5 ns noise. The structural evidence is the 0.89 ns gained after synthesis, where there is no placement noise.
- **It needs the RTL and the high-effort flow.** With the default flow the same RTL misses 250 MHz by 0.093 ns.
- The run 22 figures with other settings come from scratch runs, not from a folder in `syn/runs/`.
- Out of context: ports are not constrained, clock skew is not estimated, and there is no MAC and no board.
- **One clock only.** The two-clock build missed its 250 MHz core clock by 0.521 ns in run 20 and was not repeated (item 10).
- Latency is still quoted at 156.25 MHz. A 64-bit 10G interface delivers data at that rate, so a 250 MHz clock does not make the 25.6 ns shorter by itself.
- The book rules are unchanged, with the faults that item 7 found.
- No `agy` review, as instructed.

## Item 10 (2026-12-23): two clocks signed off, crossings clean, the 250 MHz core met by 1 ps

| | Before (run 20, item 6) | After (run 29) |
|---|---|---|
| WNS core clock, 4.0 ns [Vivado] | -0.521 ns | **+0.001 ns** |
| WNS network clock, 6.4 ns [Vivado] | +0.980 ns | +0.027 ns |
| Failing endpoints / WHS [Vivado] | 475 / - | **0 of 44,637** / +0.055 ns |
| Crossing endpoints, without a bound of their own [Vivado] | 0 of 535 | 0 of 1,018; worst slack +0.706 ns |
| Bus skew, 4 pointer buses, worst slack [Vivado] | +3.467 ns | +3.375 ns |
| `report_cdc` without a waiver: Critical / Warning [Vivado] | 0 / 379 (not looked at) | **0 / 0** |
| LUT / FF / block RAM / DSP [Vivado] | 13,757 / 10,095 / 11.5 / 0 | 14,671 / 10,462 / 11.5 / 0 |
| Tick-to-trade, one clock / core at 250 MHz [sim] | 4 cycles / 57.6 to 64.0 ns | the same, no RTL edit |

### Target
Network at 156.25 MHz and book at 250 MHz in one routed design, every crossing accounted for, exact numbers.

### Falsify: what stands in the way
1. **The high-effort flow ignored the core clock.** `implement.tcl` put its margin on `clk` only, which is the clock that has slack in this build.
2. **"No Critical" was not a sign-off.** The check passed with 379 Warnings that nobody had explained. A Warning may be harmless (a Gray bus) or not (a FIFO word into a flop that always loads).
3. **One WNS hides which clock it belongs to.** `build.tcl` printed the worst of all.
4. **The core has no room.** One clock closed with +0.070 ns after the high-effort flow; two clocks add placement constraints between the FIFOs and the book.

### Disprove: what was built
- **`implement.tcl`**: margin on every clock, removed again and checked per clock.
- **`cdc_check.tcl`**: Critical *and* Warning entries fail the build. A waiver is created only from evidence in the routed netlist: each of the 847 flops that take a FIFO word has a driven
  clock enable, the block RAM port has a real enable, the Gray buses have a met skew bound, the reset waiver covers two pins. `cdc.xdc` needed no change: it bounds all 1,018 endpoints.
- **`postroute.tcl`** (new): post-route optimisation in passes, measured without the margin, best pass kept, full reports and crossing check on that one.
- **`build.tcl`, `sweep_one.tcl`**: WNS and WHS per clock; the sweep keeps both clocks of a two-clock checkpoint instead of redefining one.

| Build of the same RTL [Vivado] | network | core |
|---|---|---|
| 26: default flow | +0.027 ns | -0.097 ns |
| 27: high-effort flow | +0.849 ns | -0.012 ns, 4 endpoints |
| 27 and three post-route passes | +0.849 ns | -0.012 ns |
| 26 and one / two post-route passes (run 29) | +0.027 ns | -0.013 / **+0.001 ns** |
| 26 and four passes | +0.027 ns | +0.001 ns |

### Evidence
- [Vivado] Folders `26-two-clock-default`, `27-two-clock-high`, `29-postroute-from-26`. The two passes from run 26 were run twice and gave the same slack both times.
- **The check was checked** on the routed design of run 26: an impossible skew bound and one clock enable cut from its logic are both reported, and the build is then not clean.
- [sim] All suites pass: pipeline 29 with one clock, 29 with two and 29 at `SYM_W=2 ORD_AW=10`; book 7 (both sizes), framer 9, histogram 2, RTC 5, async FIFO 5, one-clock FIFO 1, ITCH-lite 10, replay tools 19.
- Mutation, every suite re-run: book and risk 150/150, forwarding 155 of 156 (1 equivalent), OUCH 40/40, sizes 13/13, framer 24 of 25 (1 equivalent), histogram 30 of 31 (1 equivalent),
  timestamps in the pipeline 16 of 17 (1 equivalent), clock wiring 5/5, async FIFO 13/13, RTC 8/8, timestamps in the framer 5/5, assertions 20/20.
- The first attempt at the pipeline suites was **invalid**: next to two Vivado builds the unmutated design ran into the 1,800 s limit of the harness. It was finished with one process per test; the unmutated design passes
  every test under the same settings, which is also what makes the earlier kills count.
- Verilator `-Wall`: clean in both clock configurations.
- One-clock regression of the edited flow: run 25 placed and routed again from its netlist gives the same +0.070 ns. That run also exposed a fault in the first version of the edit (`implement.tcl` overwrote a variable of
  `sweep_one.tcl`, no result file was written). Fixed, and both scripts re-run on routed designs with one and two clocks, with the place and route commands stubbed.

### Limits of the claim
- **+0.001 ns is met, and it is nothing more.** It is the best of several attempts on one netlist; the others miss by 0.012 to 0.097 ns, and placement noise is far larger. A real board (MAC, pins, clock skew) would need new work in the book.
- A second high-effort placement (`ExtraTimingOpt`) ended at -0.064 ns (the tool's own summary, margin subtracted; no report kept).
- **The next limit is known**: fourth-best level -> search for the fifth -> refill (8 levels, mostly routing). It was not changed here, since every RTL edit needs a new proof of the book.
- **The two-clock build is slower than the one-clock build** (57.6 to 64.0 ns against 25.6 ns [sim]). A faster book clock does not pay for two crossings on a 10G data path.
- A static check says that a flop has an enable, not that the enable is right. That the word is stable when it is taken rests on the FIFO argument in `cdc.xdc` and on the simulation with random synchroniser delays.
- No MTBF figure for the two-flop synchronisers. Out of context: ports are not timed, `cfg_*` and the counters still cross without synchronisers and must be constrained by whoever connects them.
- No `agy` review, as instructed.

## Item 11 (2026-12-24): dossier and README, with tables that cannot drift from the evidence

| | Before (`ea1f8d3`) | After |
|---|---|---|
| Result tables in README and dossier | typed by hand, twice | **generated** from Vivado reports, simulation results and regression log; `make evidence-check` fails if they differ |
| `make ptp-sim` on a fresh clone [sim] | **fails, 27 of 29 pipeline tests** | passes |
| `make replay-run` on a fresh clone | **fails, "Permission denied"** | passes |
| Real Nasdaq windows with the RTL of items 8 and 9 [sim] | not replayed | 8 of 8 bit-exact, every RTL number unchanged |
| RTL, timing, area | | no RTL change, no new Vivado run |

### Target
A README and a dossier in which every benchmark number can be traced to a file, and which somebody else can reproduce from a clone.

### Falsify: what could make the documents wrong
1. **Nobody had tried a fresh clone.** All earlier regressions ran in used working copies.
2. **Numbers in several places age separately.**
3. **The real-data figures were older than the RTL.** Items 8 and 9 changed the book, the framer and the order queue after the replay, and both said "not replayed again".
4. **A reader takes the best number for the whole story**: 25.6 ns without "simulated", 250 MHz without "no reserve", bit-exact without "but the book is wrong".

### Disprove: what was found and built
- **Compiled files were in git**: two Icarus builds, Python caches and the C++ program. A checkout gives them the time stamp of the sources, so `make` took them for up to date. `ptp-sim` then ran a simulation
  of the old 4-symbol design against the 8-symbol tests, and the C++ program had no execute permission. They are out of git and in `.gitignore`.
- **`scripts/evidence.py`** writes one block into both documents. A missing number, a failed suite, a surviving mutant or a mutation log that does not cover today's mutant list stops it.
- **`scripts/regress.sh`** runs all suites in parallel, each on its own clean export of the git index, so an old build cannot hide again.
- **Stale statements corrected**: the README listed order output without drops as future work (done in item 8) and mutant counts of 23, 245 and 35 (25, 306 and 40); `PTP_CDC.md` had 13 pipeline-stamp mutants instead of 17
  and pointed to the ITCH-lite report; `ITCH50.md` still called Vivado timing open. `tb_itch/results_pipeline.json` was written again with today's RTL.
- **The README opens with what the design is not**, before the architecture.

### Evidence
- [sim] All suites pass on a clean export (`docs/regression.txt`): pipeline 29 with one clock, 29 with two and 29 at `SYM_W=2 ORD_AW=10`; book 7 (both sizes), framer 9, histogram 2, RTC 5, async FIFO 5, one-clock FIFO 1,
  ITCH-lite 10, replay tools 19.
- **Replay with today's RTL**: 8 windows of 600,000 Nasdaq messages and 60 synthetic sets, 68 of 68 bit-exact in RTL and C++. Orders 25.6 / 32.0 / 32.0 ns (p50 / p99 / max, 214), book updates 25.6 / 32.0 / 32.0 ns (61,260), as before.
- Mutation, every suite re-run: 479 of 483 caught, 4 equivalent, none survived. Book and risk 150/150, forwarding 155 of 156, OUCH 40/40, sizes 13/13, framer 24 of 25, histogram 30 of 31, timestamps in the pipeline 16 of 17,
  clock wiring 5/5, async FIFO 13/13, RTC 8/8, timestamps in the framer 5/5, assertions 20/20.
- The first clock-wiring run was **invalid**: the unmutated two-clock design needs about 2,000 s on a busy machine and the harness allows 1,800. Repeated with 6,000 s; `regress.sh` sets that now.
- **The check was checked**: eight corruptions (a number in either document, a Vivado slack, a Critical crossing, a failed test, a survivor, a mutant that never ran, a simulation result) are all reported; an unrelated edit is not.
- The two-clock latencies vary by a cycle between runs, because the synchroniser model is random. The idle range of 57.6 to 64.0 ns is the same.
- Verilator `-Wall`: clean in both clock configurations.

### Limits of the claim
- **Only the generated block is checked.** Text, the replay table and the history table in the dossier are still typed by hand.
- The check proves that a table says what a report says. It does not prove that the report is right.
- The Vivado numbers are the runs of items 9 and 10; nothing was routed again. The RTL has not changed since.
- The C++ times are those of 2026-12-23. The repeat ran next to other jobs, so it only counts as a check of the results.
- `make formal` (ITCH-lite arithmetic) was not run: Yosys is not installed on this machine.
- The book rules are unchanged and still wrong for the real feed. That is the next step of the project, not a detail of this one.
- No `agy` review, as instructed.

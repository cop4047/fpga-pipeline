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

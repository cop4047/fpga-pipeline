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

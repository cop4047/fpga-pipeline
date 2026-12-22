# Overnight work: 250 MHz path fixes and fixed framer latency

Branch `overnight/250mhz-and-lane-jitter`, starting from `baa2302`.

Numbers are labelled **[sim]** (Icarus + cocotb, RTL, cycle counts) or **[Vivado]** (post-route,
out-of-context, `xc7k70tfbg676-2`). **The new RTL has not been through Vivado. Every [Vivado] number below
is from run 04, before these changes. Whether 250 MHz now closes is unknown until run 05.**

Update, same day: run 05 was made (250 MHz missed by 0.285 ns); the book was then compressed to 5 cycles tick-to-trade and
meets 250 MHz (+0.064 ns). See `BREAKTHROUGH_LOG.md` and `TIMING_LOG.md`. The text below describes the state before that.

| Commit | Content |
|---|---|
| `d1886a9` | Milestone 1: fixes for the 250 MHz paths, no change to order latency |
| `42cf932` | Milestone 2: every message presented 1 cycle after its last byte |
| the commit that adds this file | This summary, a pending row in `TIMING_LOG.md`, sweep script path fix |

## Cycle counts, before and after

| [sim] | Before (`baa2302`) | After |
|---|---|---|
| Framer: last byte's beat to `m_valid`, start lanes 0 to 7 | 2 2 2 1 1 1 2 2 cycles | 1 1 1 1 1 1 1 1 |
| Tick-to-trade, one clock, start lanes 0 to 7 | 8 8 8 7 7 7 8 8 cycles | 7 7 7 7 7 7 7 7 |
| Tick-to-trade at 156.25 MHz | 44.8 to 51.2 ns | 44.8 ns |
| Tick-to-trade, two clocks (core 250 MHz), idle pipeline | 10 to 12 cycles, 64.0 to 76.8 ns | 10 to 11 cycles, 64.0 to 70.4 ns |

The two-clock row still varies because it depends on the phase between the clocks. It covers only the eight
phases each test run happened to hit, so it is not a bound.

## Milestone 1: what changed

| [Vivado] run 04 bottleneck | Change |
|---|---|
| 4.0 ns, WNS -0.249: order FIFO -> 40-bit `now - stamp` -> compare with `s_min` -> enable (15 levels, 11 CARRY4) | `mdp_lat_stats` updates from the registered difference (`o_lat`). `lat_valid` / `lat_value` keep their timing; last/min/max/sum/count appear 1 cycle later. |
| 3.5 ns: order table -> 32-bit subtract -> borrow -> `w_nz` | `new_nz` uses `oq_rem != n_shs`. **The 33-bit subtract with borrow was already in `mdp_itch_book`**, so nothing was ported there. |
| Level RAM -> empty test | v3 carry-free zero test for adds, replacing the compare with a negated `w_delta`. |
| 4.5 ns, WNS +0.024: `nb_q` -> 18-bit compares -> 52-load select -> `wleft` enable (9 levels) | Kept copy of `nb_q[3:0]` for control, precomputed `nb_q in 0..15` and `left_q != 0` flags, `s_tkeep` indexed instead of counted, wide unit registers no longer wait for the minimum-length check. A simulation assertion checks the flags against the full registers every cycle. |

Not addressed: the borrow still selects `exe_delta` and `new_rem` (64 loads), and the 32-bit level add
still feeds the level RAM write data. Both were failing paths at 3.5 ns, not in the worst five at 4.0 ns.

## Milestone 2: what changed

A word used to be written only after the following beat arrived, so five of the eight start lanes waited one
more cycle (longer if the stream paused). `mdp_itch_unit` now rotates each beat once and writes its bytes into
the word in progress **and** the next word in the same cycle. Completion comes directly from the "last byte
is here" event, so `wleft`, the target of the run 04 framer path, no longer exists.

- **Bug avoided:** a 12 to 16-byte first block now ends in beat 9, while its packet's duplicate count is still
  being stored. Using the stored count would judge it by the previous packet. Block 0 now uses the registered
  `seq < expected` result. Found independently here and by `agy`; covered by a directed test and a mutant.
- **Cost:** a second byte rotator per unit, and more control fan-out from `r` and `widx`. Area not measured.

## Verification [sim]

- After the last RTL and test change: `itch-sim` 7/7, `itch-pipe` 14/14, `ptp-sim` (RTC 5/5, FIFO 5/5, pipeline
  14/14 with one clock and 14/14 with two), `itch-lint` and `ptp-lint` clean. The suites were run through the
  same make targets but split by test and seed into parallel processes.
- Milestone 1 lockstep: old and new top level side by side on 6 random streams, 568,528 cycles, 0 mismatches
  (statistics exactly 1 cycle later, as intended).
- `test_fixed_latency_all_lanes`: one cycle count over 8 start lanes x 8 end lanes x 3 continuations (frame
  ends, another message, stream pauses). It fails on the milestone 1 RTL. The same check now runs on every
  message of every framer test; `test_latency` and `test_latency_hw` require 7 cycles for all lanes.
- Mutation: framer 22/23 and `ts-pipe` 12/13 caught (one equivalent mutant each), `ts-framer` 5/5, book 53/53.
  The first pass exposed two old testbench gaps (messages over 64 bytes; removals leaving a multiple of
  65,536 shares); both now have tests. The `rtc`, `fifo` and `cdc-pipe` mutants were not re-run.
- `agy` (Gemini Helium) confirmed the three bottlenecks in the RTL and found no functional bug in the final framer.
- **Not run:** Yosys. It is not installed in this WSL, so there is no new area estimate, and the existing proof of
  the carry-free test (`formal/eq_book_arith`) was not re-run. Its expressions are the ones ported.

## Run 05 at 250 MHz

Same flow as run 04 (synthesis at 6.4 ns, then place and route at 4.0 ns), so the result compares directly with
its -0.249 ns. Paste into a **fresh** Vivado Tcl console. This snippet has not been executed.

```tcl
cd C:/Users/alros/Documents/Projects/FPGA-Project/fpga-pipeline/syn
set RUN 05-fixed-latency-framer
set ASYNC_CORE 0
set argv {}
source build.tcl
close_project

# 250 MHz point
set out [file normalize runs/05-fixed-latency-framer]
set argv [list xc7k70tfbg676-2 4.0 $out/mdp_itch_top_synth.dcp $out]
source sweep_one.tcl
report_utilization -hierarchical -file $out/utilization_4.0ns.rpt
set argv {}
```

Results: `syn/runs/05-fixed-latency-framer/sweep_4.0.csv` and `worst_paths_4.0ns.rpt`. For all four targets,
run `syn\run_sweep_par.bat 05-fixed-latency-framer` from a command prompt after `build.tcl`, instead of the 250 MHz part.
That script pointed at a folder that no longer exists; it now finds the repository from its own location.

What to look for: `mdp_lat_stats` and `wleft` should be gone from the worst paths. The likely next limits
(a prediction, not a measurement) are `r` / `widx` -> rotators and `msg` enables in `mdp_itch_unit`, then
`nb_q` -> length mux -> `nb_n`. Placement noise is about +/-0.5 ns, so judge by which paths remain as well as by WNS.

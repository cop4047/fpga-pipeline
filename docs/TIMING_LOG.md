# Vivado timing log

One row per RTL change that was run through Vivado (xc7k70tfbg676-2, out-of-context, post-route).
Each run's raw reports are in `syn/runs/<run>/` (`info.txt` records the git commit). Placement noise is
about +/-0.5 ns at failing targets, so only differences larger than that mean anything.

| Run | Change | git | 200 MHz | 222 MHz | 250 MHz | 286 MHz | Limiting path |
|---|---|---|---|---|---|---|---|
| 01-baseline-lutram | order table inferred as distributed RAM | e89e9e2 | +0.111 | -0.279 | -0.545 | -0.808 | index reg -> 144-load read address -> 1024:1 LUT mux; msg FIFO -> framer -> table address in one cycle |
| 02-bram-order-table (INVALID) | `ram_style = "block"` on the order table | 93a3062 | -0.335 | -0.215 | -0.362 | -0.691 | Built with `ASYNC_CORE=1` left over in the Tcl console, so this is a two-clock build with the core clock fixed at 4.0 ns; the four columns are the network-clock targets and mostly show placement noise on the core-clock paths. Not comparable with run 01. The attribute was also ignored: 0 block RAMs, 4,448 LUTRAMs in the book. |
| 03-single-write-port | one write port per memory (init clear merged into the normal write); block RAM now used | 5b323ef + the book change (committed afterwards) | +0.196 | -0.406 | -0.919 | -1.336 | One clock. Resources fell a lot (book 7,308 -> 1,701 LUTs, 4,448 -> 0 LUTRAMs, whole design 3,985 LUTs) but Fmax did not improve: still passes 200 MHz, fails 222 MHz. Limit moved to level RAM (block RAM clock-to-out 1.8 ns) -> 32-bit add/sub carry chain (7-8 CARRY4) -> `new_q != 0` -> occupancy mask (128-load enable). At 156.25 MHz: WNS +0.753 ns. |
| 04-empty-test-by-compare | empty-level test by comparing level with +/-size instead of the sum, so the mask no longer waits for the carry chain | dd34522 | +0.215 | **+0.024** | -0.249 | -0.799 | One clock. 222 MHz is now met, by a margin inside the noise. The book is no longer the worst path at 222 or 250 MHz. At 4.5 ns it is the framer: `nb_q` byte-count compare -> 52-load control signal -> `wleft` clock enable (9 levels, 74 % routing). At 4.0 ns the top five are all `mdp_lat_stats`: order FIFO read -> 40-bit `now - stamp` subtract -> 40-bit compare with `s_min` -> clock enable (15 levels, 11 CARRY4). At 3.5 ns the book is back on top: order-table block RAM -> 32-bit remaining-quantity subtract -> carry-out -> `w_nz` (-0.799), and level block RAM -> 32-bit add -> level write data (-0.729). At 156.25 MHz: WNS +0.241; the worst path there is the message FIFO write pointer (455 loads, 5.9 ns of routing), which the tool has no reason to fix at a relaxed target, so do not compare it with run 03's +0.753. Whole design 4,036 LUTs (3,608 logic + 428 LUTRAM), 3,376 FF, 3 RAMB36 + 1 RAMB18; book 1,755 LUTs (run 03: 1,701). |
| 05-fixed-latency-framer | latency registered before the min/max compare; carry-free empty test; framer range flags precomputed; framer completes on the last byte's beat (`wleft` removed) | 42cf932 | +0.188 | +0.084 | -0.285 | not run | One clock, 7-cycle design. 4.0 ns: level RAM (block RAM) -> empty test -> `mask`. 4.5 ns: `w_sym` -> mask mux -> priority encode -> threshold -> `fired`. 6.4 ns: +1.340. |
| 06-five-cycle-book | book compressed from 6 states to 4 (see `BREAKTHROUGH_LOG.md`) | 2b382fc + first version of the book change (not committed) | +0.360 | +0.106 | -0.349 | not run | One clock, 5-cycle design. Both run 05 paths gone. All targets: order block RAM -> 33-bit subtract -> borrow -> `w_delta` mux (13 levels, 9 CARRY4). 6.4 ns: +0.783. |
| 07-clamp-in-rd | execute/cancel clamp selected one state later, no extra cycle | 2b382fc + the book as committed with this row | +0.226 | +0.169 | **+0.064** | not run | One clock, 5-cycle design. First run to meet 250 MHz, by a margin inside the noise. Limit: price mux -> level table compare -> level encode (7 levels). 6.4 ns: +0.266 (the router stops once timing is met). 5,376 LUTs, 4,808 FF, 3 RAMB36. |
| 08-microprice-risk | microprice signal, risk gate, cached best and second-best levels (see `BREAKTHROUGH_LOG.md`, item 2) | 6ef2d48 + first version (not committed) | +0.302 | -0.007 | -0.423 | not run | One clock, 5 cycles. 4.5 ns: refresh of the second-best level (level mux -> mask -> 64-bit encode). 4.0 ns: microprice sum, then four LUTs in series -> `ord_valid`. |
| 09-flat-fire-decision | refresh masked one cycle earlier; one LUT between the sign and the fire registers | 6ef2d48 + second version (not committed) | +0.356 | +0.221 | -0.136 | not run | One clock, 5 cycles. 4.0 ns: spread register -> microprice sum -> `ord_valid` (11 levels, 6 CARRY4). |
| 10-microprice-final | spread register duplicated, redundant terms removed | 6ef2d48 + the RTL as committed with this row | +0.299 | +0.221 | **-0.013** | not run | One clock, 5 cycles. 250 MHz missed by less than the noise. 4.0 ns: `edge_q` (static configuration) -> microprice sum -> `ord_valid`, then the price match of run 07 at -0.004. 6.4 ns: +0.637. 7,703 LUTs, 6,481 FF, 3 RAMB36, 0 DSP. |
| 11-ouch-cut-through | OUCH 4.2 transmitter, frame starts on the fire decision (see `BREAKTHROUGH_LOG.md`, item 3) | 5de27dc + first version (not committed) | +0.160 | +0.220 | -0.103 | not run | One clock, 4 cycles. 4.0 ns: price match, then microprice sum -> `m_tvalid` with two LUTs in series after the sign (-0.066). 6.4 ns: +0.585. |
| 12-one-lut-after-sign | microprice sign wired to the transmitter on its own, everything else combined first | 5de27dc + the RTL as committed with this row | +0.388 | +0.304 | **-0.081** | not run | One clock, 4 cycles. 4.0 ns: microprice sum -> transmitter `cnt[0]` (11 levels, 6 CARRY4). 6.4 ns: +0.230. 7,850 LUTs, 6,459 FF, 3 RAMB36, 0 DSP. |
| 13-pipelined-book | book accepts one message per cycle, all hazards forwarded (see `BREAKTHROUGH_LOG.md`, item 4) | bd9f519 + first version (not committed) | -0.398 | -0.940 | -1.770 | not run | One clock, 4 cycles. 4.0 ns: refill of the third-best level (mask -> 64-bit encode -> select); second-best select -> spread and size total. 6.4 ns: +0.311. |
| 14-select-last | encoder per side; every candidate for best, spread and size total prepared first, late signals select last | bd9f519 + second version (not committed) | -0.195 | -0.354 | -0.778 | not run | One clock, 4 cycles. 4.0 ns: third-best level -> level-RAM read -> 8:1 select -> 43-bit size total. 6.4 ns: +0.608. |
| 15-four-levels | four cached levels per side, sizes of the first three in flops; duplicated select signals kept from being shared | bd9f519 + the RTL as committed with this row | +0.089 | +0.045 | **-0.347** | not run | One clock, 4 cycles. 4.0 ns: message register -> price match -> level encode (9 levels, 77 % routing), so no longer the forwarding. 4.5 ns: WR side register -> fourth-level refill. 6.4 ns: +0.500. 10,162 LUTs, 6,973 FF, 3 RAMB36, 0 DSP. Against run 12: about 0.3 ns less slack at each target and 29 % more LUTs, for one message per cycle. |
| 16-scaled-as-is | 4,096 orders, 8 symbols, latency histogram; nothing else changed (see `BREAKTHROUGH_LOG.md`, item 5) | deea6a5 + parameters and `mdp_lat_hist` (not committed) | +0.036 | -0.123 | -0.485 | not run | One clock, 4 cycles. 4.5 ns: symbol register -> 16:1 row select -> "level empty" compare -> new best size. 4.0 ns: WR side register -> 16:1 row select -> fourth-level refill. 6.4 ns: +0.464. 14,866 LUTs, 9,392 FF, 11 RAMB36 + 1 RAMB18. |
| 17-symbol-then-side | rows read by symbol first, then side; the touched row handed from RD to WR in registers | deea6a5 + second version (not committed) | +0.148 | -0.182 | -0.695 | not run | One clock, 4 cycles. 4.0 and 4.5 ns: best size -> 44-bit "level empty" compare (4 CARRY4) -> new best size. 6.4 ns: +0.676. 12,617 LUTs, 9,578 FF. |
| 18-order-counts | order count per level replaces the 44-bit compare | deea6a5 + third version (not committed) | +0.175 | -0.365 | -0.549 | not run | One clock, 4 cycles. 4.0 and 4.5 ns: message type bit -> price select -> price match -> level encode (9 levels). 6.4 ns: +0.494. 13,599 LUTs, 10,305 FF. |
| 19-price-select-early | price field selected at capture; third size handed over in registers | deea6a5 + the RTL as committed with this row (comments differ) | +0.227 | **+0.134** | **-0.320** | not run | One clock, 4 cycles. 4.0 ns: symbol register -> row select -> new best level (9 levels, 83 % routing). 4.5 ns: price match. 6.4 ns: +0.629. 14,164 LUTs, 10,366 FF, 11 RAMB36 + 1 RAMB18, 0 DSP. Against run 15 (a quarter of the orders, half the symbols): slack not worse at any target, 39 % more LUTs. |
| 20-two-clock-cdc | first valid two-clock build: rewritten `cdc.xdc`, order-table read enable (see `BREAKTHROUGH_LOG.md`, item 6) | 6fdf17d + the RTL as committed with this row | - | - | - | - | **Two clocks**, one run: network 6.4 ns **+0.980**, core 4.0 ns **-0.521** (475 failing endpoints; `a_side` -> new best size). 535 crossing endpoints, all with a `-datapath_only` bound, worst slack +3.223; 4 bus skews met; `report_cdc` 0 Critical after one justified waiver. 13,757 LUTs, 10,095 FF, 11 RAMB36 + 1 RAMB18. |
| 21-ram-read-enable | read enable on the order table, nothing else | 6fdf17d + the RTL as committed with this row | +0.145 | -0.045 | -0.586 | not run | One clock, 4 cycles. 4.0 and 4.5 ns: symbol register -> size total, then the price match, as before; the new enable is not among the worst paths (+2.454 ns at 6.4 ns). 6.4 ns: +0.701. 14,072 LUTs, 10,373 FF, 11 RAMB36 + 1 RAMB18, 0 DSP. Lower than run 19 at 222 and 250 MHz by 0.18 and 0.27 ns, inside the noise, but **222 MHz can no longer be called met**. |

Runs 05 to 19 were made within three days with the same flow (synthesis at 6.4 ns, then place and route at each target).

Reading the table for run 04: against run 03 the change gains 0.43 to 0.67 ns at the three failing targets, but against the original run 01 the gain at 222 and 250 MHz is only about 0.3 ns, which is inside the +/-0.5 ns noise band. The WNS numbers alone do not prove the change helped. The evidence that it did is structural: the worst-path report at 222 and 250 MHz no longer contains the level-RAM -> carry chain -> occupancy-mask path that limited run 03.

What limited run 04 next, in the order they appear at 250 MHz: (1) `mdp_lat_stats` chains a 40-bit subtract into a 40-bit compare (instrumentation only: register the difference before comparing, no effect on tick-to-trade); (2) the book's 32-bit level add feeding the level RAM write data, and the 32-bit remaining-quantity subtract whose carry-out drives 65 loads; (3) the framer's byte-count control cone.

Noise reference (same two-clock design, core clock 4.0 ns, only the network target changed): worst core-clock slack -0.145, -0.215, -0.335, -0.362, -0.691 ns. Treat differences under about 0.5 ns as noise.

How to add a run: `set RUN NN-short-name` and set `ASYNC_CORE` explicitly (0 for one clock, 1 for two), `source build.tcl`, then `syn\run_sweep_par.bat NN-short-name`.

## ITCH-lite history (earlier design, `mdp_top`)

Same sweep on the earlier fixed-format design (WNS in ns, post-route, out-of-context; slack varies by about
+/-0.3 ns between runs of the same design).

| Iteration | 156.25 MHz | 200 MHz | 250 MHz | 303 MHz |
|---|---|---|---|---|
| Baseline | +0.592 | +0.059 | -0.702 | -1.504 |
| Order payload registers load every `BT` cycle (only `ord_valid` gated) | +0.607 | +0.021 | -0.759 | -1.745 |
| Execute clamp as one subtract + borrow bit (was compare, mux, subtract) | +0.496 | +0.088 | -1.036 | -1.429 |
| v3: FIFO head register, mask-AND trigger, row copies, carry-free zero tests (`TIMING_V3.md`) | not run yet | | | |

Utilisation (156.25 MHz run): 5,820 LUTs (2,756 logic + 3,064 LUTRAM, 14.2 %), 1,798 FF, 0 BRAM, 0 DSP.

Findings:

- Neither change moved Fmax. The first removed a trigger-logic cone from a 40-wide clock enable with no measurable
  gain. The second removed a serial compare-to-subtract and the worst path simply moved elsewhere.
- The initial hypothesis was that the priority encode or the async-read RAMs limited Fmax; the reports did not
  support it. At 4.0 ns the worst path was input decode: message-FIFO read pointer (fan-out 137), LUTRAM read,
  bypass mux, 32-bit price compare, drop-reason logic, `book/state` (13 logic levels).
- Several paths sit at roughly 4.5 to 5 ns, so fixing one exposes the next. The ITCH 5.0 book registers the message
  first and decodes over D1/D2/RD, which removes that particular path by construction.


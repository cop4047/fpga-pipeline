# Hardware timestamps and clock-domain crossing

This is the part of the design that lets latency be **measured by the hardware itself** and
that lets the book run on a clock unrelated to the network clock. Everything below is
verified in simulation; the crossings have also been constrained and checked in Vivado (section 4). Nothing has run on
a board (see *What is not verified*).

## 1. What was added

| Block | File | Clock | Role |
|---|---|---|---|
| Real-time clock | `mdp_ptp_rtc.sv` | network | Free-running 64-bit time (32.32 ns), rate trim and phase step: the two controls a PTP servo uses |
| Timestamp capture | `mdp_itch_unit.sv`, `mdp_itch_frame.sv` | network | Stamps every message when its last byte is on `s_axis` |
| Timestamp carriage | `mdp_itch_book.sv`, `mdp_itch_top.sv` | core | The stamp rides with the message through the book into the order request |
| Gray-coded async FIFO | `mdp_async_fifo.sv`, `mdp_sync2.sv` | both | The two clock crossings (message path and order path) |
| Reset synchronisers | `mdp_rst_sync.sv` | each | Asynchronous assert, synchronous release, one per domain |
| Latency statistics | `mdp_lat_stats.sv` | network | last / min / max / sum / count of (egress time − ingress stamp), plus a per-order stream |
| Latency histogram | `mdp_lat_hist.sv` | network | 64 log-linear bins of the same values in one block RAM, read by the host one bin at a time |

```
        network clock `clk` (156.25 MHz)            core clock `clk_core`          network clock
 s_axis -> itch_frame --stamp--> hold FIFO -> msg FIFO ==CDC==> itch_book + trigger --> order FIFO ==CDC==> ouch_tx -> m_axis
              ^                  {ts,len,36B}        carries ts to the      {ts,sym,px,qty}      |
   mdp_ptp_rtc (one clock, one place)                  order request                         lat = rtc - ts
                                                                                          -> mdp_lat_stats
```

`ASYNC_CORE = 0` (default) keeps everything on `clk`. `ASYNC_CORE = 1` puts the book on
`clk_core`, adds the message FIFO behind the hold FIFO and swaps the order FIFO, both `mdp_async_fifo`.

The hold FIFO keeps the messages of a packet until the MAC has judged it (`docs/ITCH50.md`, "Damaged frames"). It is in the network
domain in both builds, so nothing of an undecided packet crosses a clock. The stamp is taken before it: the measured latency includes the wait.

## 2. Timestamp definition (exact)

* **Ingress stamp** = RTC value in the cycle in which the beat that holds the message's *last
  byte* is presented on `s_axis`. (The edge that ends that cycle captures the byte.)
* **Egress** = RTC value in the cycle in which `mdp_ouch_tx` starts the frame. (The
  edge that ends that cycle launches beat 0 of the order frame on `m_axis`. The order and its stamp are read one
  cycle later, so the RTC value is held for one cycle before the subtraction.)
* If the MAC does not take that beat at once, egress is the cycle before the one in which it does (since 2026-12-27; `mdp_tx_fifo` carries the stamp along).
* **Latency** = egress − ingress (modulo 2^40, so a wrapped clock still subtracts correctly)
  = *capture edge of the last market-data byte → launch edge of the first order beat*.
  It excludes the MAC/PCS/PHY on both sides.

Both numbers come from the same clock in the same domain, so no timestamp crosses a clock:
the stamp travels as ordinary data through both FIFOs. That is the point of the structure:
a latency measurement across a CDC would otherwise need two synchronised clocks.

Carried timestamp width: 40 bits = 32 bits of ns + 8 fractional bits (1/256 ns).

### Histogram (`mdp_lat_hist`)

Minimum, maximum and mean say nothing about the tail, so every latency is also counted in one of 64 bins:

| Latency | Bins | Width |
|---|---|---|
| 0 to 64 ns | 0 to 15 | 4 ns, less than one 6.4 ns clock cycle, so every cycle count has its own bin |
| 64 to 4,096 ns | 16 to 63 | 8 bins per octave, at most 12.5 % of the value |
| above | 63 | nothing is left out |

- Input is the registered `lat_value`, so nothing is added to the order path or to the 40-bit subtract.
- It takes an event in every cycle: the read-modify-write forwards the last two counts (d = 1, 2). Orders are at least 12 cycles apart,
  so in this design the forwarding is never needed; the unit test drives it at full rate.
- `stat_clear` clears it in one cycle (a valid bit per bin instead of a 64-cycle sweep) and drops exactly the events that the other
  statistics drop. When traffic has stopped, the bins add up to `lat_cnt`.
- Host read: pulse `hist_rd_en` with `hist_rd_bin`; `hist_rd_valid` and `hist_rd_cnt` follow 4 cycles later, or later if an event needs the port.
  Bins are read one after the other, so stop the traffic for a consistent snapshot.

## 3. The clock (`mdp_ptp_rtc`)

* Time `time_q`: 32.32 fixed-point ns, advanced every clock by `inc_q = cfg_inc + sext(cfg_trim)`.
* `cfg_inc`: 8.32 fixed-point ns per clock. 156.25 MHz → `round(6.4 · 2^32) = 0x6_6666_6666`,
  rounding error 0.015 ppb.
* `cfg_trim`: signed, one LSB = 2^-32 ns per clock = **0.036 ppb** of the clock rate, range ±7.8 %.
* `set_en` / `set_time`: step the clock.
* Wraps every 4.29 s. That is fine for differences; it is not a time of day.

This is the hardware half of IEEE 1588 timestamping. **Not implemented:** the 48-bit seconds
field and the 1e9 wrap, the PTP message stack (Sync / Delay_Req / BMCA), timestamping of PTP
event messages at the MAC, PPS output. The servo in `tb_itch/test_rtc.py::test_servo` is a Python
PI loop acting on the two hardware controls, to show they are sufficient; it is not RTL.

## 4. The crossing (`mdp_async_fifo`)

Cummings-style dual-clock FIFO: binary and Gray pointers per side, the *other* side's Gray
pointer through a 2-flop synchroniser (`mdp_sync2`, `ASYNC_REG`), and `wfull` / `rempty`
registered from the **next** pointer values. Only Gray-coded pointers cross, so one bit
changes per transfer and a late-resolving bit gives the old pointer or the new one, never a
third value. The memory is written on `wclk` and read asynchronously (FWFT, LUTRAM) on `rclk`.

Choices that matter:

* **A write while full is dropped and counted** (`wovf`), as in the single-clock FIFO. On the message path that does not
  happen: when the FIFO is full, messages wait in the hold FIFO. Only that one can overflow, and `s_axis` cannot stall.
* **Flags are conservative.** `wfull` lags the real read pointer, so the FIFO can look fuller
  than it is; `rempty` lags the write pointer, so it can look empty when data has just arrived.
  Neither flag can lie the other way. `wcount` never under-reports, `rcount` never over-reports.
* **A crossing costs 2 to 3 read-clock cycles** from the write edge to the flag falling
  (measured, section 6). Each crossing also removes the "bypass when empty" shortcut of the
  single-clock FIFO.
* **Reset:** both sides must be held in reset together for a few cycles of the slower clock.
  `mdp_rst_sync` gives each domain its own release.
* **Quasi-static configuration** (`cfg_*`) is read in whichever domain uses it without
  synchronisers, and the statistics counters live in the domain of the event they count. Both are
  meant to be changed/read while traffic is stopped. A real design would write them through a
  handshake.

### Two receive lines (`mdp_rx_cdc`, `AB` = 1)

Each line's MAC has its own recovered clock, so its beats cross to `clk` before the framer sees them, through a FIFO of 16 places. Three things differ from the crossings above:

* **The word has a register at the output** (`REG_OUT` = 1), loaded with the same edge that takes `rempty` away, so it costs no cycle. The framer's logic would otherwise hang on a LUTRAM whose
  output moves with the other clock while the FIFO is empty.
* **It cannot hold the MAC back, and it must not cut a frame unnoticed.** With both clocks at 156.25 MHz within 100 ppm it never fills. If a beat does not fit, the rest of the frame is left out, its end is
  marked as damaged, and `cnt_ab_cut_a/b` counts it.
* **It costs 3 to 4 cycles** from the edge that takes the beat on the line's clock to the framer.

`syn/cdc_ab.xdc` bounds the four pointer buses (`set_max_delay -datapath_only` and `set_bus_skew`, the shorter period) and the two words (one period of `clk`). `syn/cdc_ab_check.tcl` fails the build if a crossing has no bound, if
`clk_a` and `clk_b` have any path between them, or if `report_cdc` has a Critical or a Warning left.

### Shares that come back (`u_rel_fifo`, `ASYNC_CORE` = 1)

The answers of the exchange are read on `clk`, the risk gate is on `clk_core`. Each release (stock, epoch, shares) crosses in an `mdp_async_fifo` of 16 places, like a message. One comes every third cycle of `clk` at most and one is taken in every cycle of the core, so
it never fills with a core clock above a third of the network clock; a simulation stops if it does.

### Constraints (`syn/cdc.xdc`, checked by `syn/cdc_check.tcl`)

| Crossing | Constraint | Why |
|---|---|---|
| Gray pointers (6 buses) | `set_max_delay -datapath_only` and `set_bus_skew`, both the shorter clock period | two bits of a pointer must not arrive in the wrong order |
| FIFO word, LUTRAM to the reading side | `set_max_delay -datapath_only`, two reader periods | the word is used three reader edges after its pointer can first be seen |
| Order word, LUTRAM to the output register of its FIFO | `set_max_delay -datapath_only`, one period of `clk` | the register loads it one edge earlier |
| `risk_kill`, `risk_exp_clr` | `set_max_delay -datapath_only`, one core period | independent single bits |
| `rst` | false path to the `PRE` pins of `mdp_rst_sync` | asynchronous assert |

Four faults were found by running this in Vivado, none of them visible in RTL simulation. The first three with the first build:

1. **The pointers had no bound at all.** The old file also had `set_clock_groups -asynchronous`, which takes precedence over
   `set_max_delay`. Vivado reported the pointer path as "Asynchronous Clock Groups", with no requirement and no slack. The clock group is gone,
   so a crossing that nobody listed now shows up as an ordinary timed path.
2. **A name pattern missed the top bit of every pointer.** The top bit of a Gray code equals the top bit of the binary pointer, so
   Vivado keeps one flop (`wbin_reg[6]`), and `wgray_reg*` does not match it. The sources are now traced back from the synchroniser.
3. **The order table could be corrupted.** The FIFO word addresses that block RAM directly, and the read port was always enabled. While the
   FIFO is empty its output moves with the *other* clock, and a block RAM whose address violates setup on an enabled port may lose
   stored data, even on a read ([DS189](https://docs.amd.com/r/en-US/ds189-spartan-7-data-sheet/Block-RAM-and-FIFO-Switching-Characteristics)).
   The port is now enabled only when a message is accepted (`ord_rd_en`), at no cost in latency. With `MDP_CDC_SIM` the simulation checks it.

4. **The order word went into flops and a block RAM without an enable** (found on 2026-12-28, run 39). The time stamps in the TX FIFO have been there since 2026-12-27, unnoticed because the two-clock build had not been repeated since; the order
   tracker added more. What could go wrong lay in bits that nobody reads at that moment, but a flop that catches a moving word can also become metastable. The order FIFO now has an output register (`REG_OUT` = 1), which takes no cycle.

`cdc_check.tcl` runs after routing. It fails if a crossing has no `-datapath_only` bound or negative slack, a bus skew is violated, the block
RAM enable is missing, or `report_cdc` has any Critical **or Warning** left. Each waiver needs its evidence in the routed netlist:

| Entry | Endpoints | Waived because | Checked |
|---|---|---|---|
| CDC-13, FIFO word to block RAM address | 132 | the port is enabled only when a message is accepted (point 3) | `ENBWREN` is driven by logic |
| CDC-15, FIFO word to a flop | 847 | the flop takes the word only when one is accepted | every single flop has a driven clock enable |
| CDC-6, several bits through one synchroniser | 34 | four Gray pointers; `risk_exp_clr`, independent bits | four `set_bus_skew` met |
| CDC-26, `rst` to the `PRE` pins | 2 | asynchronous assertion, synchronous release | limited to those two pins |

## 5. Verification

| Test | What it proves |
|---|---|
| `test_rtc.py` | Bit-exact against a Python model on every cycle with random increment / trim / step changes; exact free-run; wrap; 1 trim LSB = exactly k·N LSBs after N clocks; a PI servo pulls a clock that is 100 ppm slow to sub-ns error |
| `test_framer.py` | Every message's stamp equals the clock value in the cycle its last byte was presented, over random frames with idle cycles inside frames |
| `test_async_fifo.py` | Seven clock relationships (faster / slower / equal / 6400 vs 6401 ps drifting through every alignment). Every cycle: head word is the oldest unread word, no write accepted past the depth, exactly one `wovf` pulse per dropped write, Gray pointers change at most 1 bit per cycle, count outputs are one-sided bounds. Mid-run reset. Crossing latency recorded |
| `test_pipeline.py` (both builds) | All the existing scoreboards (top of book, drops, order bytes, 13 counters) **plus**: the latency the hardware reports for **every order** equals the simulator's own timeline (capture edge of the triggering message's last byte → launch edge of the order), and last/min/max/sum/count are right. Clock sweep: nine core/network clock pairs, 111 MHz to 300 MHz, with different phases |

**CDC-aware simulation model.** Plain RTL simulation never produces a metastable flop, so it
cannot tell a Gray pointer from a binary one. With `-DMDP_CDC_SIM`, `mdp_sync2` resolves any bit
that changed less than 1 ns before the sampling edge to old-or-new at random (`test_cdc_model_exercised`
checks the model really fired: thousands of times per run). A correct Gray FIFO passes; a binary
pointer does not (mutation `write pointer crosses in BINARY`). Synthesis never sees the define.

**Mutation testing** (`make ptp-mutation`, results in `docs/regression.txt`):

| Suite | Injected | Caught | Equivalent |
|---|---|---|---|
| RTC (`rtc`) | 8 | 8 | 0 |
| Async FIFO (`fifo`) | 13 | 13 | 0 |
| Framer stamps (`ts-framer`) | 5 | 5 | 0 |
| Pipeline stamps and statistics (`ts-pipe`) | 17 | 16 | 1 |
| CDC wiring (`cdc-pipe`) | 6 | 6 | 0 |
| **Total** | **49** | **48** | **1** |

The equivalent mutant is unobservable by construction: a latency above 2^32 units (0.5 s) cannot occur, so the upper 8 bits of the latency sum are always zero. It is marked `(equivalent)` in `tb_itch/mutation_test.py`. One survivor in the first run was a script bug (a mutant pattern with the wrong indentation, so it never ran); fixed and re-run, and it is caught.

## 6. Results (simulated)

| Measurement | Result |
|---|---|
| RTC nominal rate error | 0.015 ppb (increment 8.32 ns at 156.25 MHz); trim LSB 0.036 ppb, range +/-7.8 % |
| RTC servo test | a 58 ns uncorrected drift is held to under 0.001 ns over the last 200 updates |
| Async FIFO crossing delay | empty flag falls 2.06 to 3.19 read cycles after the write edge |
| FIFO random traffic | 7 clock pairs, about 2,500 words each, every dropped word reported, none lost silently |
| Tick-to-trade, one clock | 25.6 ns (4 cycles) for a message alone in its packet, 32.0 behind another one, for every start lane |
| Tick-to-trade, two clocks (core 250 MHz) | 57.6 to 64.0 ns for a message alone in its packet, 64.0 behind another one (idle pipeline, the eight clock phases of `test_latency_hw`) |
| Cost of CDC | about +32 to +38 ns (two crossings, and no early start of the order frame) |
| Yosys estimate, one clock | about 4,630 LUT, 3,600 FF, 4 block RAMs |
| Yosys estimate, two clocks | about 4,250 LUT, 3,660 FF, 4 block RAMs |

The Yosys figures are estimates and the LUT difference between builds is optimisation noise, not a saving from the CDC. They exclude RAM32M/RAM64M distributed-RAM primitives.

## 7. What is not verified

* **A 250 MHz core is not met by today's RTL.** Vivado run 46 (default flow, post-route, out-of-context, xc7k70t-2): network clock +0.096 ns, core clock at 4.0 ns
  **-1.049 ns**, crossings clean. An older RTL met it by 0.001 ns in run 29, after passes behind the routing; two other builds of that one missed by 0.012 and 0.097 ns.
* **Metastability is modelled, not physical.** The aperture model checks the *logic* of the
  crossing. It cannot show that a 2-flop synchroniser has enough MTBF at the real clock rates.
* **Two real CDC bugs are invisible in RTL simulation:** a 1-flop instead of a 2-flop
  synchroniser (the first flop's output is only "uncertain" in the model, never held), and a reset
  released on the wrong clock. They are caught by `ASYNC_REG` / `report_cdc` and review, not by tests.
* No hardware: no MAC, no PHY, no real PTP grandmaster. Latency is core logic between the AXI-Streams.
* Quasi-static configuration and counter read-out cross domains without synchronisers (section 4).
* Timestamp resolution is the clock period (6.4 ns); a design that needs sub-cycle stamps would add
  a TDC / SERDES-phase measurement.

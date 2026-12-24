# mdpipe — ITCH 5.0 market-data-to-order FPGA pipeline

SystemVerilog pipeline that receives Nasdaq **ITCH 5.0 over MoldUDP64** on a 64-bit
AXI-Stream (10 Gb/s at 156.25 MHz), maintains a price-level order book in hardware,
emits a Nasdaq **OUCH 4.2** Enter Order in a UDP frame when a per-symbol price trigger fires, and timestamps every
message with an on-chip IEEE 1588-style clock so that latency is measured by the
design itself. The book can run on a separate core clock behind Gray-coded
asynchronous FIFOs.

Verified in simulation with cocotb against a Python golden model and a C++ software
baseline, with mutation testing and a replay of 4.8 million messages from a real Nasdaq file. Implemented in Vivado (out-of-context) at 200 and
250 MHz on a Kintex-7 (250 MHz by +0.070 ns, with a high-effort build). **There is no board bring-up yet: all latency figures are
from RTL simulation. The book is also not fit for the real feed yet:** in that replay its best bid and ask were the true ones after only 27.6 % of the
messages for watched stocks, because of two table rules explained in [docs/OVERNIGHT_SUMMARY.md](docs/OVERNIGHT_SUMMARY.md).

## Architecture

```
s_axis -> itch_frame -> [FIFO] -> itch_book + trigger -> [FIFO] -> ouch_tx -> m_axis
          eth/ip/udp    bypass    decode, order table,     bypass     91B frame
          MoldUDP64      or       level RAM, occupancy      or            |
          seq tracking,  async    (core clock when          async     lat = rtc - stamp
          message framer FIFO      ASYNC_CORE=1)            FIFO      -> mdp_lat_stats, mdp_lat_hist
             ^ stamp each message with mdp_ptp_rtc (64-bit hardware clock); the stamp
               travels with the message and the order, so latency is measured on-chip
```

- **Framer** (`mdp_itch_frame`, `mdp_itch_unit`): Ethernet/IPv4/UDP screening, MoldUDP64
  sequence tracking (gap, duplicate, heartbeat, end of session), and extraction of
  unaligned, length-prefixed ITCH messages at one 64-bit word per clock.
- **Book** (`mdp_itch_book`): order table in block RAM, per-level quantity in distributed RAM,
  8 symbols and 4,096 orders (parameters), the four best levels per side cached in registers, one message per cycle with
  read-after-write forwarding instead of stalls, per-symbol
  edge-armed trigger on price and (optionally) size-weighted microprice, computed exactly
  without a divider or DSP, behind a pre-trade risk gate (size, collar, exposure, kill switch). Handles `A F E C X D U`; other message types are parsed, skipped and
  counted.
- **Order transmitter** (`mdp_ouch_tx`): OUCH 4.2 Enter Order (49 bytes) in a 91-byte Ethernet/IPv4/UDP frame. The header is the
  same for every order, so an idle transmitter starts on the fire decision itself, before the order request is registered.
  Only decided orders start a frame; nothing is aborted.
- **Timestamping, latency histogram and CDC** (`mdp_ptp_rtc`, `mdp_lat_stats`, `mdp_lat_hist` with 64 bins in one block RAM, `mdp_async_fifo`): described
  in [docs/PTP_CDC.md](docs/PTP_CDC.md).

Protocol rules and design decisions: [docs/ITCH50.md](docs/ITCH50.md).

## Results

| | |
|---|---|
| Tick-to-trade (RTL simulation, idle pipeline) | **4 cycles = 25.6 ns at 156.25 MHz**, the same for all 8 byte lanes a message can start in, with the microprice signal and all risk limits active. Measured from the clock edge where the triggering message's last byte is on `s_axis` to the launch of the **first** beat of the order on `m_axis`; the last of its 12 beats is launched 11 cycles later. Excludes MAC, PCS and PHY. |
| Line-rate bursts (RTL simulation, 1,000 to 2,000 messages, no idle cycle) | No queue: a message waits 0 cycles, or 1 right behind a replace. Last byte to updated book 4 cycles at the median, 5 at the 99th percentile and at most (market mix; the previous book: 6, 14 and 16, and messages lost in five of the eight mixes). [docs/LATENCY_REPORT.md](docs/LATENCY_REPORT.md) |
| Real Nasdaq messages (RTL simulation, 8 windows of 600,000 messages, packets rebuilt from timestamps) | RTL, C++ and model agree in every book update, drop and order byte. Last byte to updated book 25.6 ns at the median, 32.0 ns at p99.9 and at most, over 61,260 updates; the 214 orders took 25.6 or 32.0 ns. The C++ port on one laptop core, on the same time axis: 140 ns at the median for an order, p99 1.3 to 1.4 us, most of that waiting for the end of the frame. |
| Bursts of orders (RTL simulation, both clock configurations) | 220 orders at the densest rate line rate allows (one per 5.4 cycles, a frame takes 12): **0 lost**, frames without a gap, last order 9.3 us after its message. 300 orders: 37 lost, all counted. |
| With a separate core clock (`ASYNC_CORE=1`, 250 MHz) | 9 to 10 cycles = 58 to 64 ns on an idle pipeline, for the clock phases the tests hit. The two crossings and the lost early start cost about 32 to 38 ns. Core clocks slower than the network clock queue messages, so latency there includes waiting (see [docs/PTP_CDC.md](docs/PTP_CDC.md)). |
| Hardware timestamps | 64-bit RTC (32.32 ns format) in the network domain; every message is stamped when its last byte arrives and the stamp travels with the message into the order. In simulation, the latency the design reports for every order equals the simulator's own timeline, in both clock configurations. |
| Regression | RTC 5/5, async FIFO 5/5, one-clock FIFO 1/1, latency histogram 2/2, book on its own 7/7, pipeline 29/29 in both clock configurations, framer 9/9, replay tools 19/19. Book and pipeline also at 4 symbols and 1,024 orders. Constrained-random traffic checked bit-exactly against the Python model (top of book, drop reasons, order bytes, counters). |
| Mutation testing | Framer 24/24 non-equivalent bugs caught (25 injected); book and risk gate 150/150, its forwarding paths and cached levels 155/155 (156 injected); table sizes and widths 13/13; latency histogram 30/30 (31 injected); OUCH transmitter, order queue and early start 40/40; timestamp, clock and CDC additions 47/47 (48 injected); assertions in the RTL 20/20, where the intended assertion itself has to report the fault. Each equivalent mutant is explained in the script. |
| Lint | Verilator `-Wall` clean |
| Vivado timing (post-route, out-of-context, `xc7k70tfbg676-2`, one clock) | **250 MHz met: WNS +0.070 ns**, 0 of 41,532 endpoints failing, with synthesis at 4.0 ns and the high-effort flow (run 25; two other placements of the same netlist: +0.018 ns and +0.032 ns). With the default flow of all earlier runs (run 23): +0.694 / +0.298 / +0.011 ns at 156.25 / 200 / 222 MHz and **-0.093 ns at 250 MHz (missed)**. Placement noise is about ±0.5 ns, so read it as "about 250 MHz", not as reserve. Full history, with the change behind each run and the limiting path: [docs/TIMING_LOG.md](docs/TIMING_LOG.md). |
| Vivado, two clocks (`ASYNC_CORE=1`, network 156.25 MHz, core 250 MHz) | **Both clocks met, the core by only +0.001 ns** (network +0.027 ns, 0 of 44,637 endpoints failing; run 29: default flow plus post-route passes). Without those passes the core misses by 0.097 ns, with the high-effort flow by 0.012 ns, so there is no reserve. Crossings clean: all 1,018 endpoints bounded, 4 bus skews met, no Critical and no Warning left in `report_cdc` after waivers that are tied to the netlist. |
| Alveo U50 | Build script only (`syn/build_u50.tcl`, 322.27 MHz). The part is not installed here, so there are **no U50 results**. |
| Vivado utilisation | 156.25 MHz run: 14,685 LUTs (11,589 logic + 3,096 memory; 35.8 % of the device), 10,699 FF, 11 RAMB36, 1 RAMB18, 0 DSP. 250 MHz run: 15,229 LUTs (37.1 %), 10,686 FF, the same RAM. |
| Software baseline | C++ port of the same rules, bit-exact with the model: 30.6 M messages/s on one core; about 100 ns from frame to order built (±20 ns; laptop under WSL, not isolated). Measured before the microprice signal and the OUCH message were added. In a later session on the same laptop, running slower, the old build gave 21.4 to 23.0 M and the current one 21.1 to 22.1 M. |
| Hardware | None. |

Timing is out-of-context: no MAC, no I/O constraints, and no `HD.CLK_SRC`, so clock
skew is not estimated. The `tns` column in the sweep CSVs is unreliable (always 0.0).

## Scope and limitations

- Fixed 64-tick price window, 8-symbol watchlist, direct-mapped 4,096-entry order table
  (collisions are dropped, not chained).
- Risk checks cover order size, a fixed price collar, gross shares sent per symbol and a kill switch. There is no
  position or fill tracking: exposure only falls when the host clears it. No matching logic.
- No back-pressure: overflow is counted, not prevented. An order frame takes 12 cycles and orders can be decided every 5.25, so
  they queue: the 128-entry order FIFO holds the densest burst of 220 orders without a loss, not an endless one, and the last of them leaves 9.3 us late.
  Queued frames leave without a gap, faster than a 10 Gb/s wire takes them, so the MAC (not part of this design) has to buffer.
- OUCH is sent as a bare UDP payload: no SoupBinTCP or UFO session, no login, and exchange responses are not read.
- Sequence gaps are detected but not recovered. Only the first 36 bytes of a message are used.
- Verification is simulation against a model of the specification written for this project. Real Nasdaq messages were replayed, but in packets
  rebuilt from their timestamps, and with each stock's prices shifted into the shared 64-tick window.
- **On that data the book is mostly wrong** (best bid and ask right after 27.6 % of the messages): a replace whose new order cannot be stored leaves the old order in the book for good, and
  28.5 % of the Adds collide in the direct-mapped table. In the model, a corrected replace rule and 65,536 slots bring it to 88.5 %, and to 98.9 % for stocks that stay inside the window.
- Latency excludes the MAC, PCS and PHY and is not a hardware measurement.

Details: [docs/ITCH50.md](docs/ITCH50.md), [docs/SPEC.md](docs/SPEC.md) sections 5.4 and 10.

## Repository layout

```
rtl/       ITCH 5.0:  mdp_itch_frame  mdp_itch_unit  mdp_itch_book  mdp_itch_top
                      mdp_ouch_tx
           shared:    mdp_fifo
           timestamp + CDC: mdp_ptp_rtc  mdp_lat_stats  mdp_lat_hist  mdp_async_fifo  mdp_sync2  mdp_rst_sync
           ITCH-lite: mdp_hdr_parse  mdp_msg_asm  mdp_book  mdp_order_tx  mdp_top
model/     itch50.py   ITCH 5.0 / MoldUDP64 golden model, frame builders, generator
           itch_replay.py  test_itch_replay.py   file readers, burst generator, wire timing, unlimited reference book
scripts/   replay_itch_pcap.py   replay of Nasdaq files, pcap captures and synthetic bursts
           mdp_model.py   ITCH-lite model
baseline/  cpu_itch50.cpp  gen_itch_vectors.py   C++ software baseline, bit-exact check + benchmark
tb_itch/   test_framer.py  test_book.py  test_pipeline.py  test_hist.py  test_sync_fifo.py  test_rtc.py  test_async_fifo.py  mutation_test.py  Makefile
           replay/replay.cpp   replay harness (Verilator)
tb/        ITCH-lite testbench and mutation test
syn/       build.tcl  build_u50.tcl  cdc_check.tcl  sweep.tcl  sweep_one.tcl  run_sweep_par.bat  cdc.xdc  yosys*.ys  board_template.xdc
           runs/<NN-name>/   raw Vivado reports for each logged run
docs/      ITCH50.md       protocol rules and design decisions (current design)
           PTP_CDC.md      timestamps, clock-domain crossing, what is and is not verified
           LATENCY_REPORT.md  latency percentiles under line-rate bursts (simulated)
           OVERNIGHT_SUMMARY.md  technical dossier: architecture, benchmarks, real-data findings, how to reproduce
           TIMING_LOG.md   Vivado timing history, one row per RTL change
           SPEC.md         specification of the earlier ITCH-lite design
           DESIGN_NOTES.md rationale and trade-offs of the ITCH-lite design
           mutation_report.txt
```

## Build and test

```bash
pip install cocotb pytest            # plus iverilog and verilator from your package manager
make itch-pipe            # full ITCH 5.0 pipeline cocotb regression, ~35 s
make itch-book            # book alone, one message per cycle, ~45 s
make itch-hist            # latency histogram alone
make itch-pipe SYM_W=2 ORD_AW=10    # another size: 4 symbols, 1,024 orders
make itch-sim             # framer-only regression
make itch-lint            # Verilator -Wall on the ITCH design (both clock configurations)
make ptp-sim              # clock + async FIFO unit tests, then the pipeline with one and two clocks, ~6 min
make itch-pipe ASYNC=1 CORE_PERIOD_PS=4000    # pipeline with a 250 MHz core clock
make ptp-mutation         # inject bugs into clock / FIFO / timestamp path / CDC wiring
make itch-mutation        # framer: inject 23 bugs, ~3 min
make itch-book-mutation   # book: inject 245 bugs, 16 at a time
make itch-ouch-mutation   # OUCH transmitter and early start: inject 35 bugs
make itch-inv-mutation    # faults that the assertions in the RTL have to report (20)
make itch-size-mutation   # table sizes and widths (13 bugs), latency histogram (31)
make itch-yosys           # open-source resource estimate
make sim lint mutation    # the same for the earlier ITCH-lite design
make replay-test          # unit tests of the replay tools
make replay-gen replay-run   # synthetic multi-symbol burst through RTL (Verilator) and C++: bit-exact check, p50 / p99 / p99.9 side by side
python3 scripts/replay_itch_pcap.py --help    # the same with a Nasdaq file or a pcap capture
# software baseline (bit-exact check against the model, then benchmark)
cd baseline && make itch-check && make itch-bench
```

Simulation uses Icarus Verilog with cocotb 2.x; Verilator is used for lint. On Windows,
run the simulation under WSL2 and run Vivado natively.

## Vivado flow

From the Vivado Tcl console:

```tcl
cd C:/path/to/fpga-pipeline/syn
set ASYNC_CORE 0                 ;# 0 = one clock, 1 = separate core clock
set RUN 05-short-name            ;# output goes to syn/runs/05-short-name
source build.tcl                 ;# synthesis + place + route + reports (mdp_itch_top)
```

then, from a command prompt, the sweep over clock targets (four runs in parallel):

```
syn\run_sweep_par.bat 05-short-name
```

Second target, the Alveo U50 at 322.265625 MHz (needs the `xcu50` device installed; not run yet):

```tcl
source build_u50.tcl             ;# results in syn/runs/u50-322
```

64 bits at that clock carry 20.6 Gb/s: enough for 10G, not for 25G line rate.
With `ASYNC_CORE 1`, `build.tcl` also checks every clock crossing and prints `RESULT cdc=clean` or what is wrong.

`build.tcl` writes an `info.txt` recording the git commit, top module and settings.
The sweep reopens the synthesised checkpoint, so run `build.tcl` first; a stale
checkpoint gives stale numbers. Record each run as a row in
[docs/TIMING_LOG.md](docs/TIMING_LOG.md). The free Vivado BASIC licence covers
`xc7k70tfbg676-2`; if `get_parts` returns nothing, check that the selected licence
is not the Alveo one.

## Earlier design: ITCH-lite

The repository also keeps the first version: a fixed 16-byte message format
(tags `v1`, `v2`, `v2.1`; `mdp_top`). Simulated tick-to-trade 5 cycles (32 ns at
156.25 MHz), down from 10 in v1. Post-route in Vivado it met 200 MHz (+0.088 ns) and
failed 250 MHz (-1.036 ns), using 5,820 LUTs including 3,064 LUTRAM. Specification:
[docs/SPEC.md](docs/SPEC.md); design rationale: [docs/DESIGN_NOTES.md](docs/DESIGN_NOTES.md);
its closure history is in [docs/TIMING_LOG.md](docs/TIMING_LOG.md).

## Roadmap

1. **Book rules for the real feed.** Turn a replace that cannot be stored into a delete, and a larger or set-associative order table; then a base price per symbol.
2. **Timing.** 250 MHz is met with one clock by +0.070 ns, less than the placement noise. With two clocks the 250 MHz core is met by +0.001 ns; the next limit is the refill of the fourth-best level in the book. Run the U50 build.
3. **Hardware.** Integrate a 10G MAC (for example Forencich `verilog-ethernet`) and
   cross clocks with the existing Gray-coded FIFOs. A board needs SFP+ and 10G-capable
   transceivers (Artix-7 GTP cannot do 10G); check that the device is supported by the
   Vivado edition in use. A 1G version of the same architecture is a smaller first
   hardware milestone.
4. **Latency measured on hardware** with the timestamp core at ingress and egress.
5. **Order output without drops** when many triggers fire in a burst.
6. **Formal checks** (SymbiYosys) on the FIFOs and on the level-quantity to
   occupancy-bit invariant. See [docs/SPEC.md](docs/SPEC.md) section 8.

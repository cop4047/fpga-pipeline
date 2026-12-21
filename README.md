# mdpipe — ITCH 5.0 market-data-to-order FPGA pipeline

SystemVerilog pipeline that receives Nasdaq **ITCH 5.0 over MoldUDP64** on a 64-bit
AXI-Stream (10 Gb/s at 156.25 MHz), maintains a price-level order book in hardware,
emits an order frame when a per-symbol price trigger fires, and timestamps every
message with an on-chip IEEE 1588-style clock so that latency is measured by the
design itself. The book can run on a separate core clock behind Gray-coded
asynchronous FIFOs.

Verified in simulation with cocotb against a Python golden model and a C++ software
baseline, with mutation testing. Implemented in Vivado (out-of-context) at 200 to
222 MHz on a Kintex-7. **There is no board bring-up yet: all latency figures are
from RTL simulation.**

## Architecture

```
s_axis -> itch_frame -> [FIFO] -> itch_book + trigger -> [FIFO] -> order_tx -> m_axis
          eth/ip/udp    bypass    decode, order table,     bypass     60B frame
          MoldUDP64      or       level RAM, occupancy      or            |
          seq tracking,  async    (core clock when          async     lat = rtc - stamp
          message framer FIFO      ASYNC_CORE=1)            FIFO      -> mdp_lat_stats
             ^ stamp each message with mdp_ptp_rtc (64-bit hardware clock); the stamp
               travels with the message and the order, so latency is measured on-chip
```

- **Framer** (`mdp_itch_frame`, `mdp_itch_unit`): Ethernet/IPv4/UDP screening, MoldUDP64
  sequence tracking (gap, duplicate, heartbeat, end of session), and extraction of
  unaligned, length-prefixed ITCH messages at one 64-bit word per clock.
- **Book** (`mdp_itch_book`): order table and per-level quantity RAM in block RAM,
  occupancy bitmask with priority encode for best bid/ask, per-symbol edge-armed
  price trigger. Handles `A F E C X D U`; other message types are parsed, skipped and
  counted.
- **Order transmitter** (`mdp_order_tx`): 60-byte order frame.
- **Timestamping and CDC** (`mdp_ptp_rtc`, `mdp_lat_stats`, `mdp_async_fifo`): described
  in [docs/PTP_CDC.md](docs/PTP_CDC.md).

Protocol rules and design decisions: [docs/ITCH50.md](docs/ITCH50.md).

## Results

| | |
|---|---|
| Tick-to-trade (RTL simulation, idle pipeline) | **7 to 8 cycles = 44.8 to 51.2 ns at 156.25 MHz** (35 to 40 ns at 200 MHz), depending on the byte lane where the message starts. Measured from the clock edge where the triggering message's last byte is on `s_axis` to the launch of the order on `m_axis`. Excludes MAC, PCS and PHY. |
| With a separate core clock (`ASYNC_CORE=1`, 250 MHz) | 10 to 12 cycles = 64 to 77 ns. The two crossings cost about 20 to 25 ns. Core clocks slower than the network clock queue messages, so latency there includes waiting (see [docs/PTP_CDC.md](docs/PTP_CDC.md)). |
| Hardware timestamps | 64-bit RTC (32.32 ns format) in the network domain; every message is stamped when its last byte arrives and the stamp travels with the message into the order. In simulation, the latency the design reports for every order equals the simulator's own timeline, in both clock configurations. |
| Regression | RTC 5/5, async FIFO 5/5, pipeline 14/14 in both clock configurations, framer 4/4. Constrained-random traffic checked bit-exactly against the Python model (top of book, drop reasons, order bytes, counters). |
| Mutation testing | Framer 16/16 non-equivalent bugs caught (17 injected); book 49/49 (50 injected); timestamp, clock and CDC additions 43/43 (45 injected). Each equivalent mutant is explained in the script. |
| Lint | Verilator `-Wall` clean |
| Vivado timing (post-route, out-of-context, `xc7k70tfbg676-2`, one clock) | WNS **+0.215 ns at 200 MHz, +0.024 ns at 222 MHz**, -0.249 ns at 250 MHz, -0.799 ns at 286 MHz (one run each). Placement noise is about ±0.5 ns at the failing targets and +0.024 ns is inside it, so read this as "about 222 MHz". Full history, with the change behind each run and the limiting path: [docs/TIMING_LOG.md](docs/TIMING_LOG.md). |
| Vivado utilisation (156.25 MHz run) | 4,036 LUTs (3,608 logic + 428 LUTRAM; 9.8 % of the device), 3,376 FF, 3 RAMB36 + 1 RAMB18, 0 DSP. Book: 1,755 LUTs. |
| Software baseline | C++ port of the same rules, bit-exact with the model: 30.6 M messages/s on one core; about 100 ns from frame to order built (±20 ns; laptop under WSL, not isolated). |
| Hardware | None. |

Timing is out-of-context: no MAC, no I/O constraints, and no `HD.CLK_SRC`, so clock
skew is not estimated. The two-clock build has not been run through Vivado and
`report_cdc` has not been run. The `tns` column in the sweep CSVs is unreliable (always 0.0).

## Scope and limitations

- Fixed 64-tick price window, 4-symbol watchlist, direct-mapped 1024-entry order table
  (collisions are dropped, not chained).
- One message in flight in the book: about one Add per 5 cycles, close to line rate for
  38-byte messages.
- No matching or risk logic. No back-pressure: overflow is counted, not prevented.
- Sequence gaps are detected but not recovered. Only the first 36 bytes of a message are used.
- Verification is simulation against a model of the specification written for this
  project. Real Nasdaq capture data has not been replayed.
- Latency excludes the MAC, PCS and PHY and is not a hardware measurement.

Details: [docs/ITCH50.md](docs/ITCH50.md), [docs/SPEC.md](docs/SPEC.md) sections 5.4 and 10.

## Repository layout

```
rtl/       ITCH 5.0:  mdp_itch_frame  mdp_itch_unit  mdp_itch_book  mdp_itch_top
           shared:    mdp_fifo  mdp_order_tx
           timestamp + CDC: mdp_ptp_rtc  mdp_lat_stats  mdp_async_fifo  mdp_sync2  mdp_rst_sync
           ITCH-lite: mdp_hdr_parse  mdp_msg_asm  mdp_book  mdp_top
model/     itch50.py   ITCH 5.0 / MoldUDP64 golden model, frame builders, generator
           mdp_model.py   ITCH-lite model (also supplies the order-frame builder)
baseline/  cpu_itch50.cpp  gen_itch_vectors.py   C++ software baseline, bit-exact check + benchmark
tb_itch/   test_framer.py  test_pipeline.py  test_rtc.py  test_async_fifo.py  mutation_test.py  Makefile
tb/        ITCH-lite testbench and mutation test
syn/       build.tcl  sweep.tcl  sweep_one.tcl  run_sweep_par.bat  cdc.xdc  yosys*.ys  board_template.xdc
           runs/<NN-name>/   raw Vivado reports for each logged run
docs/      ITCH50.md       protocol rules and design decisions (current design)
           PTP_CDC.md      timestamps, clock-domain crossing, what is and is not verified
           TIMING_LOG.md   Vivado timing history, one row per RTL change
           SPEC.md         specification of the earlier ITCH-lite design
           DESIGN_NOTES.md rationale and trade-offs of the ITCH-lite design
           mutation_report.txt
```

## Build and test

```bash
pip install cocotb pytest            # plus iverilog and verilator from your package manager
make itch-pipe            # full ITCH 5.0 pipeline cocotb regression, ~35 s
make itch-sim             # framer-only regression
make itch-lint            # Verilator -Wall on the ITCH design (both clock configurations)
make ptp-sim              # clock + async FIFO unit tests, then the pipeline with one and two clocks, ~6 min
make itch-pipe ASYNC=1 CORE_PERIOD_PS=4000    # pipeline with a 250 MHz core clock
make ptp-mutation         # inject bugs into clock / FIFO / timestamp path / CDC wiring
make itch-mutation        # framer: inject 17 bugs, ~3 min
make itch-book-mutation   # book: inject 50 bugs, ~12 min
make itch-yosys           # open-source resource estimate
make sim lint mutation    # the same for the earlier ITCH-lite design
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

1. **Timing.** Next limits at 250 MHz, in order: `mdp_lat_stats` (two chained 40-bit
   carries; register the difference before comparing), the book's level add into the
   level RAM and the 32-bit remaining-quantity subtract, then the framer's byte-count
   control cone. Run `report_cdc` and a two-clock Vivado build.
2. **Hardware.** Integrate a 10G MAC (for example Forencich `verilog-ethernet`) and
   cross clocks with the existing Gray-coded FIFOs. A board needs SFP+ and 10G-capable
   transceivers (Artix-7 GTP cannot do 10G); check that the device is supported by the
   Vivado edition in use. A 1G version of the same architecture is a smaller first
   hardware milestone.
3. **Latency measured on hardware** with the timestamp core at ingress and egress.
4. **Pipelined book** (one message per cycle) with RAM write-to-read forwarding.
5. **Formal checks** (SymbiYosys) on the FIFOs and on the level-quantity to
   occupancy-bit invariant. See [docs/SPEC.md](docs/SPEC.md) section 8.

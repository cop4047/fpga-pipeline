# Technical dossier: ITCH 5.0 to OUCH 4.2 on an FPGA

State after backlog item 7 (2026-12-23), with the order queue of item 8. It replaces the summary of the first night, which is in the git history (`2b382fc`).

Every number carries its source. **[sim]** = RTL simulation, cycle counts. **[Vivado]** = 2026.1, post-route, out-of-context,
`xc7k70tfbg676-2`, one run each, about +/-0.5 ns of placement noise. **[CPU]** = measured on a laptop. **There is no hardware: nothing
here was measured on a board, and MAC, PCS and PHY are not included anywhere.**

## The three statements that matter

1. **Speed.** The first beat of the order leaves 4 cycles (25.6 ns at 156.25 MHz) after the last byte of the message that triggers it, 5 cycles (32.0 ns) after a
   replace [sim]. On 4.8 million messages replayed from a real Nasdaq file no order and no book update took longer.
2. **Correctness of the RTL.** On those messages the RTL, the C++ program and the Python model agree in every book update, drop, order byte and counter [sim].
3. **Fitness for the real feed: not there yet.** On the same data the design's best bid and ask are the *true* ones after only **27.6 %** of the
   messages for watched stocks. All three implementations follow the same rules, so they agree on the same wrong book. Two rules cause most of it (see "What the real
   data showed"). Until they are changed, this is a fast and well-verified pipeline, not a usable trading book.

## Architecture

```
            network clock, 156.25 MHz, 64 bit                                                       one clock: everything on `clk`
            (10 Gb/s Ethernet payload, no back-pressure)                                            ASYNC_CORE=1: book on `clk_core`

 s_axis --> +------------------+   344 bit    +-----------+          +---------------------------+         +----------+    +--------------+
 64 b/clk   | mdp_itch_frame   |------------->| msg FIFO  |--------->| mdp_itch_book             |-------->| ord FIFO |--->| mdp_ouch_tx  |--> m_axis
            | Eth/IPv4/UDP     | stamp, len,  | 64 deep,  | bypassed | order table 4,096 x 95 b  | stamp,  | 128 deep,|    | OUCH 4.2 'O' |    12 beats
            | MoldUDP64 seq.   | 36 bytes     | bypassed  | if empty | level totals, 4 best      | symbol, | bypassed |    | 91-byte      |
            | 2 x itch_unit    |              | if empty  |          | levels per side cached    | px, qty | if empty |    | frame        |
            +---------^--------+              +-----------+          | microprice + risk gate    |         +----------+    +------^-------+
                      |                                              +------------+--------------+                                |
                      |                                                           +---- fire decision, one clock only ------------+
               +------+------+                                                          (header beat 0 starts before the order is registered)
               | mdp_ptp_rtc |--- time now ---------------------------------------> latency = now - stamp --> mdp_lat_stats, mdp_lat_hist (64 bins)
               +-------------+
```

```
 edge 0             cycle 1                  cycle 2              cycle 3                  cycle 4                   edge 4
 captures the   --> framer: message      --> DX: decode,      --> RD: drop or apply,   --> WR: write back,       --> launches the first
 last byte          complete; accepted,      price -> level,      new best levels with     microprice sign,          beat on m_axis
                    order table read         tag match            forwarding               risk gate, fire
```
A replace is two steps (remove, add) and takes one slot and one cycle more. Hazards between messages are forwarded, never stalled.

### Replay and verification

```
 Nasdaq daily file --\                                                      /--> Python golden model ---> expected.txt (books, drops, orders, counters)
 pcap / pcapng -------+--> scripts/replay_itch_pcap.py --> frames + start --+--> RTL in Verilator ------> bit-exact?  latency per event
 gen_burst (random) --/    (model/itch_replay.py)          cycle of each     \-> C++ on one core -------> bit-exact?  latency per event
                                |                                                                              |
                                +--> unlimited reference book: is the design's best bid / ask the true one?    +--> p50 / p99 / p99.9 side by side
```

## Design decisions in one line each

| Problem | Solution | Cost |
|---|---|---|
| Messages start at any byte | two units take turns, each rotates the beat once and writes the word in progress and the next one | second rotator |
| Price to level needs subtract and compare | table of the 64 level prices, equality only | about 1,200 flops |
| Microprice needs a division | cross-multiplied, 9 partial products in compressors, one ternary add; exact | LUTs, 0 DSP |
| Block RAM reads take a cycle | forwarding over 1, 2 and 3 messages instead of stalls | 155 non-equivalent mutants to test it |
| "Is the level empty?" is a 44-bit compare | order count per level, one LUT | about 1,000 LUTs |
| Waiting for the order before sending | constant header starts on the fire decision | one LUT after the microprice sign, the worst path until item 4 |
| Two clocks | Gray-coded FIFOs, bus skew and delay bounds that are checked after routing | 32 to 38 ns [sim] |

## Benchmarks

### Real Nasdaq data, RTL against C++

Source: the first 1.3 GB of Nasdaq's public file `S112825-v50.txt.gz` (28 November 2025, a shortened trading day). Four windows of 600,000 consecutive messages of the
full feed, from 09:30:00, 09:35:00, 09:40:00 and 09:45:00, each with two watch lists: large caps (AAPL MSFT NVDA TSLA AMZN META GOOGL AVGO) and lower-priced
stocks (INTC F SOFI T PFE NVDA PLTR AAPL). So 4.8 million messages were replayed, 2.4 million of them different.

| ns after the last byte of the message is on the wire | events | p50 | p99 | p99.9 | max |
|---|---|---|---|---|---|
| Order: **RTL** [sim] | 214 | **25.6** | **32.0** | n < 1,000 | 32.0 |
| Order: C++ [CPU] | 214 x 10 | 140 | 1,295 to 1,386 | n < 1,000 | 14,000 to 70,000 |
| Order: C++, processing alone | 214 x 10 | 140 | 471 to 531 | n < 1,000 | 990 to 8,200 |
| Book update: **RTL** [sim] | 61,260 | **25.6** | **32.0** | **32.0** | 32.0 |
| Book update: C++ [CPU] | 61,260 x 10 | 50 to 60 | 1,172 to 1,192 | 2,100 to 3,500 | up to 3.0 ms |

### Synthetic multi-symbol bursts

60 sets of 20,000 messages (`gen`, seeds 1 to 60). They supply what the real windows cannot: more than 1,000 orders, so that p99.9 means something.

| ns after the last byte of the message is on the wire | events | p50 | p99 | p99.9 | max |
|---|---|---|---|---|---|
| Order: **RTL** [sim] | 1,416 | **25.6** | **32.0** | **57.6** | 57.6 |
| Order: C++ [CPU] | 1,416 x 10 | 126 to 128 | 444 to 549 | 41,000 to 65,000 | up to 130,000 |
| Order: C++, processing alone | 1,416 x 10 | 90 | 321 | 431 to 541 | 16,000 to 48,000 |
| Book update: **RTL** [sim] | 393,304 | **25.6** | **32.0** | **32.0** | 32.0 |
| Book update: C++ [CPU] | 393,304 x 10 | 90 | 433 to 8,200 | 69,000 to 171,000 | up to 2.0 ms |

How to read the two tables:

- **Time zero is the same**: the clock cycle that carries the last byte of the message on a 10 Gb/s wire. The RTL ends with the first beat of the order, the C++
  program with the finished order in memory.
- The program can only start when the whole frame is there and the previous frame is done. Both waits come from the replay's time axis; the processing time is measured for each frame.
- **The comparison favours the CPU.** It pays nothing for NIC, PCIe, kernel or the way out, every frame starts in its L1 cache, and nothing else competes for the core on purpose.
- **Most of the C++ p99 is not computing.** A full 1,514-byte frame lasts 1.2 us on the wire. A message near its start waits that long before the program sees anything, while the RTL works
  on bytes as they arrive. "Processing alone" leaves this wait and the queue out.
- **It is a laptop under WSL2, not a tuned server** (Ryzen 9 8945HX; no isolated core, no fixed frequency). C++ ranges are three runs. p50 and, on the real data, p99 repeat; p99.9 and max are the
  operating system interrupting the program, and the queue that builds up behind it. An isolated core would do much better there. **Do not quote the C++ tail as a property of software.**
- The timer costs 30 ns (subtracted) and moves in steps of 10 ns, so short C++ times are good to about +/-10 ns.
- "events x 10": the C++ replay is repeated ten times per run. That samples its jitter; it does not add market events.
- The RTL has three outcomes: 4 cycles, 5 for a replace or a message right behind one, and more only for an order that waits for another order's frame (57.6 ns, synthetic sets).
- The packets are **reconstructed**. Nasdaq's files hold messages and nanosecond timestamps, not the MoldUDP64 packets. Rule: whenever the wire is free, everything due is sent in one frame.
  Real packet boundaries differ, which mostly affects how long the program waits for the end of a frame.

### What the real data showed

The replay keeps a second book without limits and compares the best bid and ask after every message for a watched stock (150,258 of them).

| Best bid and ask are the true ones | All 8 windows | Lower-priced list | Large caps |
|---|---|---|---|
| **The design as it is** | **27.6 %** | 27.3 % | 27.8 % |
| Replace rule changed (model only) | 72.2 % | 72.7 % | 72.0 % |
| 65,536 instead of 4,096 table slots (model only) | 59.7 % | 64.9 % | 56.5 % |
| Both (model only) | 88.5 % | 98.9 % | 82.0 % |

1. **Ghost orders.** If the new half of a replace cannot be stored (price outside the window, or its slot taken), the design drops the *whole* message and keeps the old order.
   On the exchange the old order is gone. Its later delete names the new reference and is dropped too, so the ghost stays for good.
   Constrained-random tests could not find this: the model has the same rule.
2. **Collisions.** The table is direct-mapped. 28.5 % of the Adds for watched stocks hit a slot in use (44 % with the lower-priced list), although no window ended with more than about 1,800 of the 4,096 slots taken.
   References of long-lived and new orders share their low bits at random; "mostly increasing, so they spread well" was wrong.
3. **The price window.** 64 ticks from one base price for all symbols. At the open, only 38 % of the large caps' messages leave a best bid and ask inside it. This is the rest of the gap.

**Prices were shifted.** All 8 symbols share one base price, so each stock was moved by a whole number of ticks to put its mid price at the start of the window into the middle of the 64 levels.
The shift and the opening book use only messages from before the window. Without the shift, at most one of these stocks fits.

**What the replay does not test.** With two forwarding paths of the book broken on purpose, the 300,000-message window at the open still passed: messages for watched stocks are too far apart to
collide in the pipeline. The synthetic bursts caught both. Real data checks the rules, random data checks the hazards; neither replaces the other.

### Timing and area [Vivado]

| Clock target | 156.25 MHz | 200 MHz | 222 MHz | 250 MHz |
|---|---|---|---|---|
| One clock, WNS, synthesis at 4.0 ns and high-effort flow (run 25) | | | | **+0.070 ns** |
| One clock, WNS, default flow (run 23, same RTL) | +0.694 ns | +0.298 ns | +0.011 ns | **-0.093 ns** |
| Two clocks, default flow plus post-route passes (run 29) | network +0.027 ns | | | core **+0.001 ns** |
| Two clocks, high-effort flow (run 27) | network +0.849 ns | | | core **-0.012 ns** |

One clock, 156.25 / 250 MHz run: 14,685 / 15,229 LUTs (35.8 / 37.1 %), 10,699 / 10,686 FF, 11 RAMB36, 1 RAMB18, 0 DSP. All latency figures use 156.25 MHz, the clock of a 64-bit 10G data path, which is met.
+0.070 ns is less than the placement noise (+/-0.5 ns): 250 MHz is reached, not reached with reserve. With two clocks the core has no reserve at all. Its crossings are clean in every run. **There is no Alveo U50 result**: the part is not installed.

### Verification

| | |
|---|---|
| cocotb | RTC 5, async FIFO 5, one-clock FIFO 1, histogram 2, book 7, framer 9, pipeline 29 with one clock and 29 with two; ITCH-lite 10 |
| Replay tools | 19 unit tests: file formats, cut-off downloads, wire timing, window cut without look-ahead, reference book |
| Mutation | every suite re-run for item 9; all non-equivalent faults caught, see `BREAKTHROUGH_LOG.md` |
| Lint | Verilator `-Wall` clean, both clock configurations |

## Reproduce

Simulation and replay (Linux or WSL2, with Icarus, Verilator, cocotb):

```bash
make itch-sim itch-book itch-hist ptp-sim itch-lint replay-test      # regression

make replay-gen REPLAY=replay/gen && make replay-run REPLAY=replay/gen          # synthetic burst, RTL against C++

# real data: the first 1.3 GB reach 10:03 exchange time; the reader accepts a file that stops in the middle
mkdir -p ~/itch_data && curl -r 0-1300000000 -o ~/itch_data/S112825-prefix.gz \
     'https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/S112825-v50.txt.gz'
python3 scripts/replay_itch_pcap.py itch ~/itch_data/S112825-prefix.gz --start 09:35:00 --count 600000 \
     --watch INTC,F,SOFI,T,PFE,NVDA,PLTR,AAPL -o replay/low0935
make replay-run REPLAY=replay/low0935
python3 scripts/replay_itch_pcap.py report replay/low09*              # several folders pooled

python3 scripts/replay_itch_pcap.py pcap capture.pcapng --port 26400 --base-px 1780000 -o replay/cap     # a capture of your own
```

Vivado (Tcl console; `build.tcl` forgets the settings at the end, so set them before every build):

```tcl
cd C:/path/to/fpga-pipeline/syn

# 1. Kintex-7, one clock: synthesis, place and route at 156.25 MHz
set ASYNC_CORE 0
set RUN 22-short-name
source build.tcl                      ;# reports in syn/runs/22-short-name
# then, from a command prompt, 200 / 222 / 250 / 286 MHz in parallel:   syn\run_sweep_par.bat 22-short-name

# 1b. The 250 MHz build: synthesis at 4.0 ns too, exploring directives, 0.1 ns extra uncertainty that is removed before reporting
close_project
set PERIOD 4.0
set EFFORT high
set RUN 25-short-name
source build.tcl

# 2. Two clocks: network 156.25 MHz, book 250 MHz; checks every crossing after routing
close_project
set ASYNC_CORE 1
set CORE_PERIOD 4.0
set RUN 26-short-name-async
source build.tcl                      ;# writes cdc.rpt, waivers.rpt, bus_skew.rpt, clock_interaction.rpt and prints RESULT cdc=clean
# then, from a command prompt: passes after routing, the best one is kept and checked
# vivado -mode batch -source postroute.tcl -tclargs runs/26-short-name-async/mdp_itch_top_routed.dcp runs/27-short-name-post 0.05 0.05

# 3. Alveo U50 at 322.265625 MHz: needs the xcu50 part, never run
close_project
set ASYNC_CORE 0
source build_u50.tcl                  ;# reports in syn/runs/u50-322
```

## Open points, most important first

1. **The two book rules above** (ghost orders, collisions). They decide whether an order is *right*, which matters more than another cycle. The model experiment says what to expect; the RTL cost is not known.
   A replace whose add half fails has to become a delete, which the two-slot pipeline already executes as its first half. The table needs more slots, or two ways, or both.
2. One base price per symbol and a window that follows the market.
3. Order bursts: up to 220 orders at the densest rate are held without a loss (item 8), a longer burst still loses some, and queued orders are up to 10 us old. There is no age limit on a queued order.
4. 250 MHz is met by less than the placement noise: +0.070 ns with one clock, +0.001 ns for the core with two (item 10).
5. Sequence gaps are detected but not repaired; no OUCH session; no hardware.

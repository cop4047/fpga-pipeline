# Technical dossier: ITCH 5.0 to OUCH 4.2 on an FPGA

State after backlog item 11 (2026-12-24), the last one, and the eleven fixes since then ([FIXES.md](FIXES.md)), the last on 2026-12-28. How each step was done, and what its limits are: [BREAKTHROUGH_LOG.md](BREAKTHROUGH_LOG.md).

Every number carries its source. **[sim]** = RTL simulation, cycle counts. **[Vivado]** = 2026.1, post-route, out-of-context,
`xc7k70tfbg676-2`, one run each, about +/-0.5 ns of placement noise. **[CPU]** = measured on a laptop. **There is no hardware: nothing
here was measured on a board, and MAC, PCS and PHY are not included anywhere.**

## The three statements that matter

1. **Speed.** The first beat of the order leaves 4 cycles (25.6 ns at 156.25 MHz) after the last byte of the message that triggers it, 5 cycles (32.0 ns) after a
   replace, if the message is alone in its packet [sim]. Any other waits for the end of its packet, where the checksum is. On 4.8 million messages replayed from a real Nasdaq file
   235 of 266 orders left after those 4 cycles and 4 waited more than 1 us, all 4 in the windows from the 09:30 open.
2. **Correctness of the RTL.** On those messages the RTL, the C++ program and the Python model agree in every book update, drop, order byte and counter [sim].
3. **Fitness for the real feed: better, not finished.** On the same data the design's best bid and ask are the *true* ones after **89.1 %** of the messages for watched stocks [sim]. It was **27.6 %** until
   2026-12-24: all three implementations followed the same rules, so they agreed on the same wrong book. The two rules that caused most of it are corrected, and the design no longer buys during trading halts
   ([FIXES.md](FIXES.md), 2 to 4). What is left is the price window, and for the busiest funds the size of the order table (see "What the real data showed").

## How the design got here

| Item | Tick-to-trade, idle [sim] | What changed | 250 MHz, WNS [Vivado] | LUT, 156.25 MHz run [Vivado] |
|---|---|---|---|---|
| start | 7 cycles, 44.8 ns | ITCH 5.0 framer and book, 1,024 orders, 4 symbols | -0.285 ns | 4,326 |
| 1 | 5 cycles, 32.0 ns | book from 6 states to 4 | +0.064 ns | 5,376 |
| 2 | 5 | exact microprice without a divider; risk gate | -0.013 ns | 7,703 |
| 3 | **4 cycles, 25.6 ns** | OUCH 4.2; the frame starts on the decision | -0.081 ns | 7,850 |
| 4 | 4 | one message per cycle, all hazards forwarded | -0.347 ns | 10,162 |
| 5 | 4 | 4,096 orders, 8 symbols, 64-bin histogram | -0.320 ns | 14,164 |
| 6 | 4 | assertions; clock crossings that are really constrained | -0.586 ns | 14,072 |
| 7 | 4 | real Nasdaq messages: the RTL is right, the book rules are not | no new run | no new run |
| 8 | 4 | order queue: 0 lost up to 220 orders | -0.238 ns | 14,358 |
| 9 | 4 | late signals select last | -0.093 ns; **+0.070 ns** with the high-effort flow | 14,685 |
| 10 | 4 | two-clock sign-off: core +0.001 ns, crossings clean | no RTL change | no RTL change |
| 11 | 4 | this dossier; tables generated from the evidence; a fresh clone builds | no RTL change | no RTL change |
| [fix](FIXES.md) | 4 alone in the packet, else up to 1.2 us more | a damaged packet changes nothing: messages wait for the checksum | -0.281 ns; high-effort flow not run | 15,110 |
| [fix 2](FIXES.md) | 4 | a replace always takes the old order out | -0.164 ns | 15,132 |
| [fix 3](FIXES.md) | 4 | 16,384 orders in sets of four instead of 4,096 | -0.687 ns | 15,802 |
| [fix 4](FIXES.md) | 4 | no orders for a stock whose trading is halted | -0.759 ns | 15,974 |
| [fixes 5, 6](FIXES.md) | 4 | one wrong sequence number no longer silences the design; a TX FIFO in front of the MAC | -0.820 ns | 16,439 |
| [fix 7](FIXES.md) | 4 | a price window, threshold and collar per stock; guard against a crossed book | -0.804 ns | 17,981 |
| [fix 8](FIXES.md) | 4 with one line, 7 to 8 with two | two receive lines, the first copy of every message | -0.889 ns (one line) | 17,984; two lines 24,490 |
| [fix 9](FIXES.md) | 4 | the exchange's answers are read: position, and an exposure that goes down again | -0.867 ns | 20,256; two lines 26,561 |
| [fix 10](FIXES.md) | 4 | a late heartbeat does not hide a gap, a reset does not lose fills | -0.763 ns | 20,257; two lines 26,607 |
| [fix 11](FIXES.md) | 4 | two receive lines: a read of the hold FIFO no longer addresses its memory | -0.895 ns | 20,765; two lines 27,459 |
| [fix 12](FIXES.md) | 4 | two receive lines: one wrong number on a line costs nothing of what the other one brings | -0.836 ns | 20,772; two lines 30,182 |
| [fix 13](FIXES.md) | 4 | two receive lines: two wrong numbers in a row that have nothing to do with each other cost nothing either | -0.836 ns | 20,772; two lines 30,823 |

The column at 250 MHz is one run each with the default flow, so differences below about 0.5 ns between rows mean nothing by themselves.
Items 4 and 5 are where the area went: throughput and capacity cost far more than latency did.

## Architecture

```
            network clock, 156.25 MHz, 64 bit                                                       one clock: everything on `clk`
            (10 Gb/s Ethernet payload, no back-pressure)                                            ASYNC_CORE=1: book on `clk_core`

 s_axis --> +------------------+   344 bit    +-----------+          +---------------------------+         +----------+    +--------------+
 64 b/clk   | mdp_itch_frame   |------------->| hold FIFO |--------->| mdp_itch_book             |-------->| ord FIFO |--->| mdp_ouch_tx  |--> m_axis
 + MAC's    | Eth/IPv4/UDP     | stamp, len,  | 128 deep, | after a  | order table 4x4,096x95 b  | stamp,  | 128 deep,|    | OUCH 4.2 'O' |    12 beats
 verdict    | MoldUDP64 seq.   | 36 bytes;    | until the | good     | level totals, 4 best      | symbol, | bypassed |    | 91-byte      |
            | 2 x itch_unit    | verdict      | packet is | verdict  | levels per side cached    | px, qty | if empty |    | frame        |
            |                  |              | judged    |          |                           |         |          |    |              |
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
That is a message alone in its packet. Any other is complete in cycle 1, too, but the book accepts it only after the last beat of the packet and after the messages in front of it.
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
| Block RAM reads take a cycle | forwarding over 1, 2 and 3 messages instead of stalls | 186 planted faults to test it |
| "Is the level empty?" is a 44-bit compare | order count per level, one LUT | about 1,000 LUTs |
| Waiting for the order before sending | constant header starts on the fire decision | one LUT after the microprice sign, the worst path until item 4 |
| Only the end of a packet shows whether it is damaged | its messages wait for the MAC's verdict | up to 1.2 us in a full packet, nothing for a lone message |
| Two clocks | Gray-coded FIFOs, bus skew and delay bounds that are checked after routing | 32 to 38 ns [sim] |

## Benchmarks

### Real Nasdaq data, RTL against C++

Source: the first 1.3 GB of Nasdaq's public file `S112825-v50.txt.gz` (28 November 2025, a shortened trading day). Four windows of 600,000 consecutive messages of the
full feed, from 09:30:00, 09:35:00, 09:40:00 and 09:45:00, each with two watch lists: large caps (AAPL MSFT NVDA TSLA AMZN META GOOGL AVGO) and lower-priced
stocks (INTC F SOFI T PFE NVDA PLTR AAPL). So 4.8 million messages were replayed, 2.4 million of them different.

| ns after the last byte of the message is on the wire | events | p50 | p99 | p99.9 | max |
|---|---|---|---|---|---|
| Order: **RTL** [sim] | 214 | **25.6** | 1,056 | n < 1,000 | 1,107 |
| Order: C++ [CPU] | 214 x 10 | 140 | 1,295 to 1,386 | n < 1,000 | 14,000 to 70,000 |
| Order: C++, processing alone | 214 x 10 | 140 | 471 to 531 | n < 1,000 | 990 to 8,200 |
| Book update: **RTL** [sim] | 61,260 | **25.6** | 429 | 1,069 | 1,165 |
| Book update: C++ [CPU] | 61,260 x 10 | 50 to 60 | 1,172 to 1,192 | 2,100 to 3,500 | up to 3.0 ms |

### Synthetic multi-symbol bursts

60 sets of 20,000 messages (`gen`, seeds 1 to 60). They supply what the real windows cannot: more than 1,000 orders, so that p99.9 means something.

| ns after the last byte of the message is on the wire | events | p50 | p99 | p99.9 | max |
|---|---|---|---|---|---|
| Order: **RTL** [sim] | 1,416 | 44.8 | 154 | 218 | 250 |
| Order: C++ [CPU] | 1,416 x 10 | 126 to 128 | 444 to 549 | 41,000 to 65,000 | up to 130,000 |
| Order: C++, processing alone | 1,416 x 10 | 90 | 321 | 431 to 541 | 16,000 to 48,000 |
| Book update: **RTL** [sim] | 393,304 | 44.8 | 147 | 198 | 339 |
| Book update: C++ [CPU] | 393,304 x 10 | 90 | 433 to 8,200 | 69,000 to 171,000 | up to 2.0 ms |

How to read the two tables:

- **Time zero is the same**: the clock cycle that carries the last byte of the message on a 10 Gb/s wire. The RTL ends with the first beat of the order, the C++
  program with the finished order in memory.
- Both can only use a message when the whole frame is there: the RTL waits for the MAC's verdict since 2026-12-24. Before, its p99, p99.9 and maximum were 32.0 ns on the real data, and a damaged frame could send
  a wrong order. The program also waits until the previous frame is done. Its waits come from the replay's time axis; the processing time is measured for each frame.
- **The comparison favours the CPU.** It pays nothing for NIC, PCIe, kernel or the way out, every frame starts in its L1 cache, and nothing else competes for the core on purpose.
- **Most of either p99 is not computing.** A full 1,514-byte frame lasts 1.2 us on the wire, and a message near its start waits that long. "Processing alone" leaves this wait and the queue out for the program.
  The RTL extracts messages as the bytes arrive, so after the last one it needs 4 cycles and one more for each message in front.
- **It is a laptop under WSL2, not a tuned server** (Ryzen 9 8945HX; no isolated core, no fixed frequency). C++ ranges are three runs. p50 and, on the real data, p99 repeat; p99.9 and max are the
  operating system interrupting the program, and the queue that builds up behind it. An isolated core would do much better there. **Do not quote the C++ tail as a property of software.**
- The timer costs 30 ns (subtracted) and moves in steps of 10 ns, so short C++ times are good to about +/-10 ns.
- "events x 10": the C++ replay is repeated ten times per run. That samples its jitter; it does not add market events.
- The RTL takes 4 cycles, 5 for a replace, plus the wait for the end of the packet, for the messages in front, and for another order's frame. The synthetic packets hold several messages each, so there the
  wait shows in the median, too: 44.8 ns, 25.6 before the fix.
- **The RTL rows are of 2026-12-24**, with the fix of audit finding 3, all 8 windows and 60 sets bit-exact in RTL and C++. The C++ times are those of 2026-12-23; the repeat ran next to other jobs and is no benchmark.
- **Fixes 2 to 4 send other orders, so these are the RTL rows of 2026-12-25** [sim], again bit-exact: 266 orders on the real windows with p50 / p99 / max of 25.6 / 1,101 / 1,107 ns, 97,054 book updates with p50 / p99 / p99.9 / max of 25.6 / 352 / 1,043 / 1,165 ns, and 1,754 orders of the synthetic sets with 44.8 / 154 / 224 / 250 ns. The C++ program has not been timed with the new rules.
- The packets are **reconstructed**. Nasdaq's files hold messages and nanosecond timestamps, not the MoldUDP64 packets. Rule: whenever the wire is free, everything due is sent in one frame.
  Real packet boundaries differ, which mostly affects how long the program waits for the end of a frame.

### What the real data showed

The replay keeps a second book without limits and compares the best bid and ask after every message for a watched stock (150,258 of them).

| Best bid and ask are the true ones | All 8 windows | Lower-priced list | Large caps |
|---|---|---|---|
| The design until 2026-12-24 | 27.6 % | 27.3 % | 27.8 % |
| Replace rule changed (model only) | 72.2 % | 72.7 % | 72.0 % |
| 65,536 instead of 4,096 table slots (model only) | 59.7 % | 64.9 % | 56.5 % |
| Both (model only) | 88.5 % | 98.9 % | 82.0 % |
| **The design now**: replace rule changed, sets of four orders [sim] | **89.1 %** | 99.8 % | 82.5 % |

1. **Ghost orders** (corrected, [FIXES.md](FIXES.md), 2). If the new half of a replace could not be stored (price outside the window, or its slot taken), the design dropped the *whole* message and kept the old order.
   On the exchange the old order was gone. Its later delete named the new reference and was dropped too, so the ghost stayed for good.
   Constrained-random tests could not find this: the model had the same rule.
2. **Collisions** (corrected, [FIXES.md](FIXES.md), 3). The table was direct-mapped. 28.5 % of the Adds for watched stocks hit a slot in use (44 % with the lower-priced list), although no window ended with more than about 1,800 of the 4,096 slots taken.
   References of long-lived and new orders share their low bits at random; "mostly increasing, so they spread well" was wrong.
3. **The price window.** 64 ticks from one base price for all symbols. At the open, only 38 % of the large caps' messages leave a best bid and ask inside it. This is the rest of the gap.
4. **The table is still too small for the busiest funds.** In eight other windows, with SPY, QQQ and the like, the four-way table loses 11.3 % of the new orders; there the best prices are right after 96.1 %
   of the messages, and 207 of the 229 orders due leave on time [sim].

**Prices were shifted.** All 8 symbols shared one base price until 2026-12-27, so each stock was moved by a whole number of ticks to put its mid price at the start of the window into the middle of the 64 levels.
The shift and the opening book use only messages from before the window. Without the shift, at most one of these stocks fitted. With a base price per stock (`--own-base`) the real prices go in as they are, and all 16 windows bring the same books and orders ([FIXES.md](FIXES.md), 7).

**What the replay does not test.** With two forwarding paths of the book broken on purpose, the 300,000-message window at the open still passed: messages for watched stocks are too far apart to
collide in the pipeline. The synthetic bursts caught both. Real data checks the rules, random data checks the hazards; neither replaces the other.

### Simulation, timing, area, verification

Generated from the raw reports by `scripts/evidence.py`, the same block as in the README.

<!-- evidence:begin (generated by scripts/evidence.py, do not edit) -->
| RTL simulation, 156.25 MHz | Result |
| --- | --- |
| Tick-to-trade, idle, Add alone in its packet | **4 cycles = 25.6 ns** |
| The same, last beat of the 91-byte order frame | 15 cycles = 96.0 ns |
| Tick-to-trade, idle, Add behind another message of its packet, all 8 start lanes | 5 cycles = 32.0 ns |
| Tick-to-trade with a separate 250 MHz core clock, idle, alone in its packet | 57.6 to 64.0 ns |
| Book throughput | 1 message per cycle; a replace takes 2 |
| 8 line-rate bursts of 1,000 to 2,000 messages in full packets: longest wait for the packet's checksum and the messages in front | 177 cycles |
| Last byte to updated book in such a burst, market mix, p50 / p99 / max | 716.8 / 1132.8 / 1152.0 ns |
| 64 orders at the densest rate the wire allows | **0 lost**; peak queue 47 of 128, last order after 3.94 us |
| 213 orders at the densest rate the wire allows | **0 lost**; peak queue 128 of 128, last order after 10.11 us |
| 214 orders at the densest rate the wire allows | 1 lost, all counted; peak queue 128 of 128, last order after 10.11 us |
| 300 orders at the densest rate the wire allows | 47 lost, all counted; peak queue 128 of 128, last order after 10.71 us |
| The same into a MAC that keeps to the 10 Gb/s wire, one frame per 14.4 cycles: 197 orders | **0 lost**, last order after 12.45 us; one more is one too many |

| Vivado 2026.1, post-route, out-of-context, xc7k70tfbg676-2 | Run | WNS (ns) | Failing endpoints | LUT | FF | RAMB36 + 18 | DSP |
| --- | --- | --- | --- | --- | --- | --- | --- |
| One clock, 250 MHz, high-effort flow (*older RTL*) | 25 | **+0.070** | 0 of 41,532 | 15,229 (37.1 %) | 10,686 | 11 + 1 | 0 |
| One clock, 156.25 MHz, default flow | 59 | +0.497 | 0 of 53,202 | 20,772 (50.7 %) | 13,566 | 45 + 1 | 0 |
| The same, 200 MHz | 59 | -0.075 (**missed**) |  |  |  |  |  |
| The same, 222 MHz | 59 | -0.606 (**missed**) |  |  |  |  |  |
| The same, 250 MHz | 59 | -0.836 (**missed**) |  |  |  |  |  |
| Two receive lines on clocks of their own, 156.25 MHz, default flow | 58 | +0.070 | 0 of 96,484 | 30,823 (75.2 %) | 17,474 | 45 + 1 | 0 |
| Two clocks, 156.25 / 250 MHz, default flow | 60 | +0.112 / -1.026 (**missed**) | 2089 of 60,652 | 21,725 (53.0 %) | 13,724 | 45 + 1 | 0 |
| Two clocks, 156.25 / 250 MHz, run 26 and post-route passes (*older RTL*) | 29 | +0.027 / **+0.001** | 0 of 44,637 | 14,671 (35.8 %) | 10,462 | 11 + 1 | 0 |

`report_cdc` on run 60: no Critical and no Warning left, 1,268 endpoints waived, each waiver tied to evidence in the netlist.

*Older RTL*: RTL of 2026-12-23, before the fixes in docs/FIXES.md; these builds have not been repeated since.

| Verification | Result |
| --- | --- |
| Tests, all passed | pipeline, one clock 42; pipeline, two clocks 42; pipeline, 4 symbols and 4,096 orders 42; book 17; book, 4 symbols and 4,096 orders 17; framer 13; histogram 2; RTC 5; async FIFO 5; one-clock FIFO 1; hold FIFO 2; TX FIFO 3; line arbiter 7; packets in doubt 1; crossing of a receive line 2; two receive lines, one core clock 20; two receive lines, two clocks 20; answers of the exchange 9; order tracker 6; position and exposure, one clock 14; position and exposure, two clocks 14; ITCH-lite 10; replay tools 23 |
| Injected faults, 903 of 909 caught, 6 equivalent | book and risk gate 178/178; trading halts 28/28; forwarding and cached levels 186/186; OUCH transmitter and order queue 41/41; TX FIFO 30/30; framer 59/60 (1 equivalent); damaged frames and hold FIFO 44/45 (1 equivalent); two receive lines 94/95 (1 equivalent); answers of the exchange, position 101/102 (1 equivalent); table sizes 15/15; histogram 30/31 (1 equivalent); timestamps, clock, CDC 48/49 (1 equivalent); assertions in the RTL 49/49 |
| Replay, bit-exact in RTL and C++ | 92 of 92 sets (real Nasdaq windows and synthetic bursts) |
| Replay on two lines that both lose packets: the results of the feed without losses | 5 of 5 sets with the lines at most 1 us apart; 0 of 2 real windows at 10 us (**missed**: the queues are too short for that) |
| Verilator `-Wall` | clean, one and two clocks, one and two receive lines |
<!-- evidence:end -->

- All latency figures use 156.25 MHz, the clock of a 64-bit 10G data path, which is met with room.
- +0.070 ns at 250 MHz is of an older RTL, before the fixes in [FIXES.md](FIXES.md), and less than the placement noise (+/-0.5 ns): 250 MHz was reached, not with reserve. Today's RTL has not been built with that flow yet; with the default flow it misses 250 MHz by 0.836 ns. Two other placements of the old netlist gave +0.018 and +0.032 ns.
- With two clocks the core has no reserve at all (+0.001 ns, the best of several builds, older RTL). Today's RTL misses 250 MHz there by 1.026 ns with the default flow. Its crossings are clean.
- With two receive lines today's RTL meets 156.25 MHz with little reserve: +0.070 ns with the default flow. Runs 52 and 55 before it had +0.034 and +0.098 ns, and in four other placements of the netlist of run 52 it was +0.011 to +0.130 ns; that has not been repeated. See [FIXES.md](FIXES.md), 11 to 13.
- **There is no Alveo U50 result**: the part is not installed.
- A mutant counts as equivalent only with an explanation in `tb_itch/mutation_test.py` why no test can see it.

## Reproduce

Simulation and replay (Linux or WSL2, with Icarus, Verilator, cocotb):

```bash
make itch-sim itch-book itch-hist ptp-sim itch-lint replay-test      # regression
scripts/regress.sh -m                                                # the same and all mutation suites, in parallel, on a clean export
make evidence-check                                                  # do the tables still say what the reports say?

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
set RUN 34-short-name
source build.tcl                      ;# reports in syn/runs/34-short-name
# then, from a command prompt, 200 / 222 / 250 / 286 MHz in parallel:   syn\run_sweep_par.bat 34-short-name

# 1b. The 250 MHz build: synthesis at 4.0 ns too, exploring directives, 0.1 ns extra uncertainty that is removed before reporting
close_project
set PERIOD 4.0
set EFFORT high
set RUN 35-short-name
source build.tcl

# 2. Two clocks: network 156.25 MHz, book 250 MHz; checks every crossing after routing
close_project
set ASYNC_CORE 1
set CORE_PERIOD 4.0
set RUN 36-short-name-async
source build.tcl                      ;# writes cdc.rpt, waivers.rpt, bus_skew.rpt, clock_interaction.rpt and prints RESULT cdc=clean
# then, from a command prompt: passes after routing, the best one is kept and checked
# vivado -mode batch -source postroute.tcl -tclargs runs/36-short-name-async/mdp_itch_top_routed.dcp runs/37-short-name-post 0.05 0.05

# 3. Alveo U50 at 322.265625 MHz: needs the xcu50 part, never run
close_project
set ASYNC_CORE 0
source build_u50.tcl                  ;# reports in syn/runs/u50-322
```

## Open points, most important first

1. A price window that follows the market: now the main reason why the book is wrong. (Since 2026-12-27 each stock has a window of its own, [FIXES.md](FIXES.md), 7, but it stands still.) And more places in the order table for the busiest funds.
2. Order bursts: up to 213 orders at the densest rate are held without a loss (220 before messages waited for the checksum; 197 if the MAC keeps to the wire and does not buffer), a longer burst still loses some, and queued orders are up to 10 us old. There is no age limit on a queued order.
3. 250 MHz was met by less than the placement noise: +0.070 ns with one clock, +0.001 ns for the core with two (item 10), both with an older RTL. Those two builds have to be repeated. Run 59 (today's RTL) with the default flow meets 156.25 MHz with +0.497 ns; its slacks at 200, 222 and 250 MHz are -0.075, -0.606 and -0.836 ns.
4. Sequence gaps are repaired only with two receive lines, and what the exchange's answers miss is only reported: no request goes out for either. With one line a wrong sequence number less than 128 ahead is still believed; no OUCH session; no hardware.
5. Audit findings that are open: four rare cases with two receive lines (33 to 36, and of 37 only that two wrong numbers in a row that fit each other to within 128 still silence the other line, see [FIXES.md](FIXES.md), 13), **three faults that fix 13 has brought (40 to 42 on branch `audit/wt2`: behind a long outage an order can wait 128 us for the next packet, and one low number or a second copy throws away packets that arrived)**, a reset cuts a frame on its way (20), short clears are missed at slow core clocks (21), one case with two receive lines (19; of 16 only that the last packet behind a loss waits for a heartbeat), a waiver of the two-clock build that gives a wrong reason (28), one late heartbeat behind a wrong number (29), and a new name in the watch list without a reset, which takes over the old book (30), see [AUDIT.md](AUDIT.md).

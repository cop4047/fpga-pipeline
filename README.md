# mdpipe: Nasdaq ITCH 5.0 in, OUCH 4.2 order out, in 4 clock cycles

A SystemVerilog pipeline for 10 Gb/s market data. It reads Nasdaq **ITCH 5.0 over MoldUDP64** from a 64-bit AXI-Stream, keeps a price-level
order book in hardware (8 symbols, 16,384 orders), decides on price and size-weighted microprice, passes the order through a pre-trade risk gate, and sends a
Nasdaq **OUCH 4.2** Enter Order. The first beat of the order leaves **4 cycles (25.6 ns at 156.25 MHz)** after the last byte of the message that caused it, if that message is alone in its packet.
Otherwise it waits for the end of the packet, because the checksum that proves the packet intact comes last: up to about 1.2 us.

**What this is not:**

- **Not measured on hardware.** Latency comes from RTL simulation; timing and area from Vivado, out-of-context. MAC, PCS and PHY are not included.
- **Not a complete trading book.** On 4.8 million replayed messages of a real Nasdaq file its best bid and ask are the *true* ones after **89.1 %** of the messages for watched
  stocks [simulation]. It was 27.6 % until two rules that RTL, C++ and Python shared were corrected on 2026-12-24 ([FIXES.md](docs/FIXES.md)). What is missing: see [Limitations](#limitations).

## Architecture

```
            network clock, 156.25 MHz, 64 bit                                      one clock, or the book on its own core clock (ASYNC_CORE=1)

 s_axis --> mdp_itch_frame --> hold FIFO -----> mdp_itch_book -----------------> order FIFO --> mdp_ouch_tx --> TX FIFO --> m_axis
 + MAC's    Eth/IPv4/UDP       128 places,      order table, level totals,       128 places,    91-byte frame   64 beats,
 verdict    MoldUDP64 seq.     until the MAC    4 best levels per side cached,   bypassed       with OUCH 4.2    bypassed
            messages at any    has judged       microprice, risk gate            when empty          ^           when empty
            byte offset        the packet            |                                               |
                 ^                                   +---- fire decision, one clock only ------------+
                 |                                         (the constant header starts before the order is registered)
            mdp_ptp_rtc: every message is stamped; the stamp travels with it, and egress time minus stamp goes to
                         mdp_lat_stats and mdp_lat_hist (64 bins), so the design measures its own latency

 with two receive lines (AB=1), in front of the book:
 line A, own clock --> mdp_rx_cdc --> mdp_itch_frame --> hold FIFO --+
                                                                     +--> mdp_ab_arb: the first copy of each message, in order --> mdp_itch_book
 line B, own clock --> mdp_rx_cdc --> mdp_itch_frame --> hold FIFO --+

 the way back from the exchange:
 ox_axis --> mdp_ouch_rx: OUCH 4.2 answers in --> mdp_order_track: the last 1,024 orders --> position and open shares per stock
             UFO packets, in order, once                          |
                                                                  +--> cancelled and refused shares --> back to the risk gate of the book
```

| Cycle | 1 | 2 | 3 | 4 | edge after 4 |
|---|---|---|---|---|---|
| | message complete and accepted, order table read | decode, price to level, tag match | drop or apply, new best levels | write back, microprice sign, risk gate, fire | first order beat on `m_axis` |

| Problem | What the design does |
|---|---|
| Messages start at any byte and may follow each other in one beat | two extraction units take turns, each rotates the beat once |
| Only the end of a packet shows whether it is damaged | its messages wait for the MAC's verdict; a damaged packet changes nothing but a counter ([why, and at what price](docs/FIXES.md)) |
| Block RAM reads take a cycle, messages depend on the one in front | results forwarded over 1, 2 and 3 messages; nothing stalls, one message per cycle |
| A microprice needs a division | cross-multiplied and compared exactly, no divider and no DSP |
| Stocks trade at different prices | a window, a threshold and a collar per stock; the level is worked out for all stocks side by side and selected last, so it costs no cycle |
| The own book can be crossed, as after a halt | `cfg_x_guard`: no order until it is possible again |
| A stock can be halted | the feed says so; one bit per stock makes its trigger condition false, so no order leaves until it trades again |
| Removing the best level needs a search | the four best levels per side are cached; the search runs behind the decision |
| The order frame needs the order | its first 42 bytes do not: the frame starts on the decision, and nothing is sent on speculation or aborted |
| Orders can be decided faster than they can be sent | 128-place queue, sized from the densest traffic the wire can carry |
| The MAC may not be ready, a frame must not be cut | 64-beat FIFO that is bypassed while empty; a frame starts only if all of it fits |
| A wrong sequence number must not silence the design | one that is far ahead counts only when a second packet agrees |
| A packet is lost on one line | `AB=1`: a second line fills the hole. Messages are compared by number, the first copy wins, and a line that is ahead waits for the other one, but not for ever ([why](docs/FIXES.md)) |
| Shares sent are not a position | the exchange's answers are read: a cancel or a refusal gives its shares back to the risk gate, a fill does not. What is lost on the way makes the gate too strict, never too loose ([why](docs/FIXES.md)) |
| Two clocks | Gray-coded FIFOs; every crossing has a bound and is checked after routing |

Risk gate: order size, price collar, exposure per symbol (position plus open shares), kill switch. Protocol rules and all design decisions: [docs/ITCH50.md](docs/ITCH50.md).

## Results

This block is generated from the raw Vivado reports, the simulation results and the regression log. `make evidence-check` fails if it disagrees with them.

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

How to read it:

- **Tick-to-trade** runs from the clock edge that takes the last byte of the message on `s_axis` to the edge that launches the *first* beat of the order on `m_axis`, with the
  microprice signal and all risk limits on. An order caused by a replace takes 1 cycle more.
- **Alone in its packet is the best case.** Any other message waits for the end of the packet and for the messages in front of it. The bursts of full packets show the worst case, the real messages below the usual one.
- **250 MHz has no reserve.** Placement noise is about ±0.5 ns. The +0.070 ns needs the RTL *and* the high-effort flow, and the +0.001 ns with two clocks is the best of several builds; the others miss.
  Both numbers are of an older RTL. Today's RTL has only been built with the default flow: it meets 156.25 MHz with +0.497 ns. At 200, 222 and 250 MHz the slack is -0.075, -0.606 and -0.836 ns.
  With two receive lines it is +0.070 ns at 156.25 MHz, with two clocks -1.026 ns for the book's clock at 250 MHz (**missed**).
- **250 MHz does not make the 25.6 ns shorter.** A 64-bit 10G interface runs at 156.25 MHz. A separate, faster book clock makes the design *slower*, because of the two crossings.
- **0 lost orders holds for bursts of up to 213** (212 with two clocks), not without end. And not lost is not fast: the last order of that burst is microseconds old.
- There is a build script for the Alveo U50 at 322 MHz, but the part is not installed here: **no U50 result**.

### Real Nasdaq messages, and a C++ program on the same time axis

Eight windows of 600,000 messages (28 November 2025; four time windows with two watch lists each, so 2.4 million different messages). The file has no packets, so they are rebuilt from the timestamps.

| ns after the last byte of the message is on the wire | events | p50 | p99 | max |
|---|---|---|---|---|
| Order, RTL [simulation] | 214 | **25.6** | 1,056 | 1,107 |
| Order, C++ on one laptop core [measured] | 214 x 10 | 140 | 1,295 to 1,386 | 14,000 to 70,000 |
| Order, C++, processing alone | 214 x 10 | 140 | 471 to 531 | 990 to 8,200 |
| Book update, RTL [simulation] | 61,260 | **25.6** | 429 | 1,165 |

**Both p99 are mostly the wait for the end of the packet.** In the RTL it hits 4 of the 214 orders, all in the windows that start at the 09:30 open, when packets are full. Until 2026-12-24 the RTL did not wait: its p99 and
maximum were 32.0 ns, and a damaged packet could send a wrong order. **These rows are of the design before its book rules were corrected** ([FIXES.md](docs/FIXES.md), 2 to 4). Today's design sends 266 orders in the same windows [simulation]: p50 25.6, p99 1,101, maximum 1,107 ns. The C++ maximum describes an untuned laptop under WSL2, not software as such, and NIC, PCIe and kernel are left out in its favour.
Method, p99.9 and the synthetic bursts: [docs/OVERNIGHT_SUMMARY.md](docs/OVERNIGHT_SUMMARY.md).

## Limitations

1. **The book is not complete on the real feed.** Its best prices are wrong after 10.9 % of the messages above, almost always because of point 2. And the order table is too small for the busiest funds: in eight
   other windows, with SPY, QQQ and the like, 11.3 % of the new orders found no place [model], and 22 of the 229 orders due left late or never [simulation].
2. **A price window of 64 ticks per stock that does not move.** Each stock has its own base price, set before the start; what trades outside is not seen.
3. **No session.** OUCH goes out as a bare UDP payload: no SoupBinTCP or UFO around it, no login. Answers are read from UFO packets, but a lost one has to be asked for by the host. Positions start at 0 with every reset, and a broken trade is only flagged.
4. **The MAC must report damaged frames** on `s_tuser` together with the last beat, and `s_tuser` must be connected.
5. **Overflow is counted, not prevented.** The MAC may hold the design back with `m_tready`, but the feed cannot be stopped: with 133 orders waiting the next one is lost. And queued orders have no age limit.
6. **Sequence gaps** are repaired only with two receive lines (`AB=1`), and only if the other line brings the message in time; otherwise they are counted. A lost message about a trading halt is not noticed. With one line, a wrong sequence number less than 128 ahead is still believed until the feed has caught up ([FIXES.md](docs/FIXES.md), 5); with two it needs a second witness, and the last packet behind a loss waits for the next heartbeat; two wrong numbers in a row that fit each other to within 128 can still silence the other line until a reset ([FIXES.md](docs/FIXES.md), 12 and 13).
7. **Verification is against models written for this project**, plus replay. A shared misreading of the specification would pass. Three did, and they were only found with real messages and by an audit ([FIXES.md](docs/FIXES.md), 2 to 4).
8. **Out-of-context timing**: no pins, no MAC, no clock skew estimate. With two clocks, configuration and counters cross without synchronisers and must be constrained by whoever connects them.

## Build and test

Linux or WSL2 with Icarus Verilog, Verilator, a C++20 compiler and Python (`pip install cocotb pytest`); Vivado natively.

```bash
make itch-pipe                                # whole pipeline, one clock
make ptp-sim                                  # clock and FIFO unit tests, then the pipeline with one and with two clocks
make itch-sim itch-book itch-hist itch-txfifo # framer, book (one message per cycle), histogram, TX FIFO
make itch-pipe SYM_W=2 ORD_AW=10              # another size: 4 symbols, 4,096 orders
make itch-ab                                  # two receive lines: arbiter, packets in doubt and crossing alone, then the pipeline
make itch-exec                                # answers of the exchange: parser and tracker alone, then position and exposure in the pipeline
make itch-lint                                # Verilator -Wall, both clock configurations, one and two lines
make replay-gen replay-run                    # synthetic burst through RTL and C++: bit-exact check and percentiles
make replay-ab                                # the same burst on two lines that both lose packets
python3 scripts/replay_itch_pcap.py --help    # the same with a Nasdaq file or a pcap capture
cd baseline && make itch-check itch-bench     # the C++ program alone

make itch-mutation itch-book-mutation itch-hold-mutation itch-ouch-mutation itch-size-mutation itch-inv-mutation itch-exec-mutation ptp-mutation     # injected faults, slow
scripts/regress.sh -m                         # all of the above in parallel on a clean export of the git index
make evidence                                 # rewrite the result tables from the raw evidence
```

Vivado, from the Tcl console (`build.tcl` forgets the settings at the end; set them before every build):

```tcl
cd C:/path/to/fpga-pipeline/syn
set ASYNC_CORE 0                 ;# 0 = one clock, 1 = separate core clock, with a check of every crossing
set RUN 34-short-name            ;# reports go to syn/runs/34-short-name
                                 ;# two receive lines instead: set AB 1 (with ASYNC_CORE 0)
source build.tcl                 ;# add  set PERIOD 4.0  and  set EFFORT high  before this for the 250 MHz build
```

Then `syn\run_sweep_par.bat 34-short-name` for the other clock targets. All variants, including post-route passes and the U50: [docs/OVERNIGHT_SUMMARY.md](docs/OVERNIGHT_SUMMARY.md#reproduce).

## Repository

```
rtl/        mdp_itch_top, mdp_itch_frame, mdp_itch_unit, mdp_pkt_fifo (hold FIFO), mdp_itch_book, mdp_ouch_tx, mdp_tx_fifo, mdp_fifo
            two receive lines: mdp_rx_cdc, mdp_ab_trust, mdp_ab_arb;  answers of the exchange: mdp_ouch_rx, mdp_order_track
            timestamps and clock crossing: mdp_ptp_rtc, mdp_lat_stats, mdp_lat_hist, mdp_async_fifo, mdp_sync2, mdp_rst_sync
            ITCH-lite (first version): mdp_top, mdp_hdr_parse, mdp_msg_asm, mdp_book, mdp_order_tx
model/      itch50.py (golden model), ouch_rx.py (answers of the exchange, position), itch_replay.py (file readers, packetiser, unlimited reference book), mdp_model.py (ITCH-lite)
tb_itch/    cocotb tests, mutation_test.py, replay/ (Verilator harnesses replay.cpp and replay_ab.cpp, one and two lines);  tb/  the same for ITCH-lite
baseline/   C++ programs, checked bit for bit against the models
scripts/    replay_itch_pcap.py, regress.sh, evidence.py
syn/        Vivado and Yosys scripts, constraints, crossing check;  runs/  raw reports of every logged run
formal/     proofs for the FIFOs and for the forwarding in the order book (README.md there); arithmetic rewrites in the ITCH-lite book
```

| Document | Content |
|---|---|
| [OVERNIGHT_SUMMARY.md](docs/OVERNIGHT_SUMMARY.md) | technical dossier: how the design got here, benchmarks, what the real data showed, how to reproduce |
| [ITCH50.md](docs/ITCH50.md) | protocol rules, pipeline, risk gate, OUCH fields |
| [PTP_CDC.md](docs/PTP_CDC.md) | timestamps, clock crossing, what is and is not verified |
| [TIMING_LOG.md](docs/TIMING_LOG.md) | every Vivado run, with its limiting path |
| [LATENCY_REPORT.md](docs/LATENCY_REPORT.md) | latency percentiles under line-rate bursts |
| [BREAKTHROUGH_LOG.md](docs/BREAKTHROUGH_LOG.md) | lab notebook: target, obstacle, solution, evidence and limits of each step |
| [CLAIMS.md](docs/CLAIMS.md) | every claim of this page with its log, report or test, and the ones that have none |
| [AUDIT.md](docs/AUDIT.md), [FIXES.md](docs/FIXES.md) | bugs found by an audit, which of them are still open, and what fixing the others cost |

## Next steps

1. **The session**: orders in UFO packets as well, and requests for what was lost, of the feed and of the exchange's answers, by the design itself.
   And a price window that follows the market: now the main reason why the book is wrong.
2. **Hardware**: a 10G MAC and a board with 10G transceivers, then latency measured with the on-chip clock.
3. **Timing reserve** in the choice between the four places of the order table, which limits both clock variants, and in the reset net with two receive lines; a U50 run.

The first version of this project, ITCH-lite (fixed 16-byte messages, tags `v1` to `v2.1`), is still in the repository: 5 cycles in simulation, 200 MHz met and 250 MHz missed
(-1.036 ns) in Vivado. See [docs/SPEC.md](docs/SPEC.md) and [docs/DESIGN_NOTES.md](docs/DESIGN_NOTES.md).

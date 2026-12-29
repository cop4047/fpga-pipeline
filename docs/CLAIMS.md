# Where each claim of the README comes from

Audit item A6, 2026-12-27, for the README of commit 80d38c0. Rows 16, 26, 36, 38, 39, 41, 44 and 49 to 52 were brought up to date on 2026-12-28, together with the RTL of [FIXES.md](FIXES.md), 9 to 11, by its author and not by the audit.
One row per claim, in the order of the README; rows 50 to 52 came later. The tables between the `evidence` markers are not repeated here: `make evidence-check` compares them with
their logs, and the regression log with the RTL (since 2026-12-28; finding 13 of the [audit](AUDIT.md) says what it did not see before).

`python3 -m pytest -q -rx tests/claims` keeps this list honest. It fails if a quoted sentence is no longer in the README, if a number there has no row here, if a file or test named as evidence is missing, or if a
number differs from its raw report.

| Verdict | Means | Rows |
|---|---|---|
| log | a raw report or a log in git says it | 15 |
| test | a test in the repository fails if it is not so | 18 |
| code | it can be read in the source or in a script | 8 |
| rerun | the raw output is not in git, because it comes from Nasdaq's file. Repeated for this list, runs R1 to R3 below, and confirmed | 8 |
| **text only** | no log, no test, and not confirmed | 1 |
| **wrong** | the evidence says something else | 2 |

A row can be right and still say more than its evidence. Then the evidence column says so.

| # | Claim | Evidence | Verdict |
|---|---|---|---|
| 1 | «A SystemVerilog pipeline for 10 Gb/s market data. It reads Nasdaq **ITCH 5.0 over MoldUDP64** from a 64-bit AXI-Stream» | `tests/mold/packets.cpp` against Nasdaq's specification; `tests/shared/test_shared.py`. The part of the timing results has no transceiver for 10 Gb/s: finding 1 | test |
| 2 | «keeps a price-level order book in hardware (8 symbols, 16,384 orders)» | parameters in `rtl/mdp_itch_top.sv`; `test_full_table` | code |
| 3 | «decides on price and size-weighted microprice, passes the order through a pre-trade risk gate, and sends a Nasdaq **OUCH 4.2** Enter Order» | `test_microprice_boundary`, `test_risk_gate`, `test_order_frame_field_by_field` | test |
| 4 | «in 4 clock cycles» «The first beat of the order leaves **4 cycles (25.6 ns at 156.25 MHz)** after the last byte of the message that caused it, if that message is alone in its packet.» | `tb_itch/results_pipeline.json`; asserted by `test_latency` and, with the design's own clock, `test_latency_hw` | log |
| 5 | «Otherwise it waits for the end of the packet, because the checksum that proves the packet intact comes last: up to about 1.2 us.» | `tb_itch/results_pipeline.json`: at most 181 cycles = 1,158 ns from last byte to book; real windows at most 1,165 ns | log |
| 6 | «On 4.8 million replayed messages of a real Nasdaq file its best bid and ask are the *true* ones after **89.1 %** of the messages for watched stocks» | R1: 133,881 of 150,258. **Prices only**: with their sizes 86.1 %, and 57.6 % on the eight other windows (finding 15) | rerun |
| 7 | «It was 27.6 % until two rules that RTL, C++ and Python shared were corrected on 2026-12-24» | R3: 41,477 of 150,258 (model, bit-exact with the RTL of 958001a and 374fe76) | rerun |
| 8 | «network clock, 156.25 MHz, 64 bit» «one clock, or the book on its own core clock (ASYNC_CORE=1)» | `rtl/mdp_itch_top.sv`; both builds in `docs/regression.txt` | code |
| 9 | «128 places, order table, level totals, 128 places, 91-byte frame» | `rtl/mdp_itch_top.sv` (`MSGQ_AW`, `ORDQ_AW`); `test_ouch_fields` | code |
| 10 | «4 best levels per side cached» «the four best levels per side are cached; the search runs behind the decision» | `formal/book_rows.sv`; `tests/l2/l2.cpp` | test |
| 11 | «mdp_lat_stats and mdp_lat_hist (64 bins), so the design measures its own latency» | `test_latency_hw`, `test_histogram` | test |
| 12 | «\| Cycle \| 1 \| 2 \| 3 \| 4 \| edge after 4 \|» | `tb_itch/results_pipeline.json`, `stages`; `test_book_cycles` | log |
| 13 | «two extraction units take turns, each rotates the beat once» | `rtl/mdp_itch_frame.sv`; `test_fixed_latency_all_lanes` | code |
| 14 | «its messages wait for the MAC's verdict; a damaged packet changes nothing but a counter» | `test_damaged_frames`, `test_damaged_trigger` | test |
| 15 | «results forwarded over 1, 2 and 3 messages; nothing stalls, one message per cycle» | `formal/book_orders.sv`, `formal/book_rows.sv`; `test_hazards_random`, `test_throughput`. A replace takes 2 cycles, as the table below says | test |
| 16 | «cross-multiplied and compared exactly, no divider and no DSP» | `test_microprice_boundary`; 0 DSP in `syn/runs/59-two-wrong/utilization_flat.rpt` | log |
| 17 | «one bit per stock makes its trigger condition false, so no order leaves until it trades again» | `test_trading_halt`, `test_halt_on_the_wire`. Said too widely: an order that is already in the queue when the halt comes still leaves (`docs/FIXES.md`, 4, limits) | test |
| 18 | «its first 42 bytes do not: the frame starts on the decision, and nothing is sent on speculation or aborted» | `rtl/mdp_ouch_tx.sv`; every order frame is compared whole, `test_ouch_fields` | test |
| 19 | «128-place queue, sized from the densest traffic the wire can carry» | `test_order_burst`. A denser cut into packets exists: row 25 | test |
| 20 | «Gray-coded FIFOs; every crossing has a bound and is checked after routing» | `syn/runs/29-postroute-from-26/clock_interaction.rpt`, `syn/cdc_check.tcl`; an older RTL. Configuration and counters are not crossings of the design but of whoever connects them (row 40) | log |
| 21 | «Risk gate: order size, price collar, exposure per symbol (position plus open shares), kill switch.» | `test_risk_gate`, `test_kill_switch_live`; `tb_itch/test_exec.py` | test |
| 22 | «with the microprice signal and all risk limits on. An order caused by a replace takes 1 cycle more.» | `test_latency_signal`; `tb_itch/results_pipeline.json`: replace 5 | log |
| 23 | «**250 MHz has no reserve.** Placement noise is about ±0.5 ns.» | one netlist at one core clock came out at -0.145 to -0.691 ns: `syn/runs/02-bram-order-table` | log |
| 24 | «The +0.070 ns needs the RTL *and* the high-effort flow, and the +0.001 ns with two clocks is the best of several builds; the others miss.» | `syn/runs/25-parallel-compare`, `syn/runs/23-late-selects` (-0.093), `syn/runs/29-postroute-from-26`, 26 (-0.097), 27 (-0.012). That the *older* RTL misses with the high-effort flow (-0.132, -0.175) is only a sentence in `docs/TIMING_LOG.md` | log |
| 25 | «**0 lost orders holds for bursts of up to 213** (212 with two clocks), not without end.» | 207 (206) when the burst is cut into packets differently: finding 10, `tests/random/test_burst.py` | **wrong** |
| 26 | «Both numbers are of an older RTL. Today's RTL has only been built with the default flow: it meets 156.25 MHz with +0.497 ns. At 200, 222 and 250 MHz the slack is -0.075, -0.606 and -0.836 ns. With two receive lines it is +0.070 ns at 156.25 MHz, with two clocks -1.026 ns for the book's clock at 250 MHz (**missed**).» | `syn/runs/59-two-wrong`, `syn/runs/58-two-wrong-two-lines`, `syn/runs/60-two-wrong-two-clocks`, all of the RTL in this tree; `test_the_vivado_runs_are_of_todays_rtl` | log |
| 27 | «A 64-bit 10G interface runs at 156.25 MHz. A separate, faster book clock makes the design *slower*, because of the two crossings.» «**250 MHz does not make the 25.6 ns shorter.**» | `tb_itch/results_pipeline.json`: 57.6 to 64.0 ns against 25.6. The first sentence is arithmetic: 64 bit x 156.25 MHz | log |
| 28 | «There is a build script for the Alveo U50 at 322 MHz, but the part is not installed here: **no U50 result**.» | `syn/build_u50.tcl`; no U50 report in `syn/runs` | code |
| 29 | «Eight windows of 600,000 messages (28 November 2025; four time windows with two watch lists each, so 2.4 million different messages).» | `tests/moonshot/real_windows.sh`; R1 and R2 count 4,800,000 messages in 8 windows | rerun |
| 30 | «\| Order, RTL [simulation] \| 214 \| **25.6** \| 1,056 \| 1,107 \|» «\| Book update, RTL [simulation] \| 61,260 \| **25.6** \| 429 \| 1,165 \|» | R3, RTL of 374fe76: 214 orders, 25.6 / 1,056.0 / 1,107.2 ns; 61,260 updates, 25.6 / 428.8 / 1,164.8 ns | rerun |
| 31 | «\| Order, C++ on one laptop core [measured] \| 214 x 10 \| 140 \| 1,295 to 1,386 \| 14,000 to 70,000 \|» «\| Order, C++, processing alone \| 214 x 10 \| 140 \| 471 to 531 \| 990 to 8,200 \|» | no log in git, only the same numbers in other documents: finding 14. R4 could not settle it | **text only** |
| 32 | «In the RTL it hits 4 of the 214 orders, all in the windows that start at the 09:30 open, when packets are full.» «Until 2026-12-24 the RTL did not wait: its p99 and maximum were 32.0 ns, and a damaged packet could send a wrong order.» | R3: 4 orders above 1 µs, in `cap0930` and `low0930`; RTL of 958001a: 32.0 and 32.0 ns. The wrong order: `make -C tests/moonshot badfcs` | rerun |
| 33 | «**These rows are of the design before its book rules were corrected** ([FIXES.md](docs/FIXES.md), 2 to 4).» «Today's design sends 266 orders in the same windows [simulation]: p50 25.6, p99 1,101, maximum 1,107 ns.» | R2: 266 orders, 25.6 / 1,100.8 / 1,107.2 ns; 4 above 1 us, all in the two 09:30 windows. On the eight other windows the p99 is 32.0 ns | rerun |
| 34 | «Its best prices are wrong after 10.9 % of the messages above, almost always because of point 2.» | R1; without any limit on the order table 89.16 instead of 89.10 % are right, so nearly all of the rest is the price window | rerun |
| 35 | «in eight other windows, with SPY, QQQ and the like, 11.3 % of the new orders found no place [model], and 22 of the 229 orders due left late or never [simulation].» | R1: 6,863 of 60,796 new orders; 20 late, 2 never. Also 7 orders that nobody asked for, which the sentence leaves out | rerun |
| 36 | «**A price window of 64 ticks per stock that does not move.** Each stock has its own base price, set before the start; what trades outside is not seen.» | `rtl/mdp_itch_top.sv` (`LVL_W`, `cfg_base_px`); `test_own_windows` | test |
| 37 | «OUCH goes out as a bare UDP payload: no SoupBinTCP or UFO around it, no login. Answers are read from UFO packets, but a lost one has to be asked for by the host. Positions start at 0 with every reset, and a broken trade is only flagged.» | `rtl/mdp_ouch_tx.sv`, `rtl/mdp_ouch_rx.sv`; `tb_itch/test_exec.py` | code |
| 38 | «The MAC may hold the design back with `m_tready`, but the feed cannot be stopped: with 133 orders waiting the next one is lost. And queued orders have no age limit.» | `test_mac_stopped`: 5 frames in the TX FIFO, 128 orders in the queue, the 134th is lost and counted. That there is no age limit can be read in `rtl/mdp_itch_top.sv` | test |
| 39 | «**Sequence gaps** are repaired only with two receive lines (`AB=1`), and only if the other line brings the message in time; otherwise they are counted. A lost message about a trading halt is not noticed.» | `test_one_line_loses`, `test_both_lines_lose`, `test_limit_a_lost_halt_is_not_noticed`, `test_heartbeat_reports_a_loss`, `test_long_outage` | test |
| 40 | «With two clocks, configuration and counters cross without synchronisers and must be constrained by whoever connects them.» | `docs/PTP_CDC.md`, sections 4 and 7 | code |
| 41 | «With one line, a wrong sequence number less than 128 ahead is still believed until the feed has caught up ([FIXES.md](docs/FIXES.md), 5); with two it needs a second witness, and the last packet behind a loss waits for the next heartbeat; two wrong numbers in a row that fit each other to within 128 can still silence the other line until a reset ([FIXES.md](docs/FIXES.md), 12 and 13).» «one that is far ahead counts only when a second packet agrees» | `test_limit_a_slightly_wrong_number_is_believed`, `test_one_wrong_number`, `test_last_packet_behind_a_loss_waits`; `test_two_wrong_numbers`, and for the pairs that still do harm `test_flipped_bits` in `tests/witness`; `test_one_wrong_sequence_number`, `test_sequence_jumps` | test |
| 42 | «Three did, and they were only found with real messages and by an audit ([FIXES.md](docs/FIXES.md), 2 to 4).» | `docs/FIXES.md`, 2 to 4; each has its test there | test |
| 43 | «SYM_W=2 ORD_AW=10 # another size: 4 symbols, 4,096 orders» | suites `pipe_s` and `book_s` in `docs/regression.txt` | log |
| 44 | «cd baseline && make itch-check itch-bench # the C++ program alone» «itch-mutation itch-book-mutation» | both failed when this list was written (finding 13). Run again on 2026-12-28: `itch-check` and `itch-bench` pass, and every fault of these suites can be planted (`docs/regression.txt`) | log |
| 45 | «set ASYNC_CORE 0 ;# 0 = one clock, 1 = separate core clock, with a check of every crossing» «set RUN 34-short-name ;# reports go to syn/runs/34-short-name» «set PERIOD 4.0 and set EFFORT high before this for the 250 MHz build» «run_sweep_par.bat 34-short-name» | read in `syn/build.tcl` and `syn/run_sweep_par.bat`, not run (no Vivado in this audit) | code |
| 46 | «runs/ raw reports of every logged run» | `docs/TIMING_LOG.md` against `syn/runs`: every row has its reports, and all slacks in the sweep columns agree. Not so its ITCH-lite table: row 48 | log |
| 47 | «proofs for the FIFOs and for the forwarding in the order book (README.md there); arithmetic rewrites in the ITCH-lite book» | `formal/README.md`, `formal/eq_book_arith.ys` | log |
| 48 | «(fixed 16-byte messages, tags `v1` to `v2.1`), is still in the repository: 5 cycles in simulation, 200 MHz met and 250 MHz missed (-1.036 ns) in Vivado.» | 5 cycles: `tb/test_mdpipe.py`. The timing has no report, and it is neither that of the tag `v2.1` (-0.702 in `docs/TIMING_LOG.md`) nor that of the RTL in the repository, which never went through Vivado: finding 14 | **wrong** |
| 49 | «**Timing reserve** in the choice between the four places of the order table, which limits both clock variants, and in the reset net with two receive lines; a U50 run.» | `worst_paths.rpt` of `syn/runs/26-two-clock-default` (refill), an older RTL; of `syn/runs/54-second-word-two-clocks` (order table) and `syn/runs/52-second-word-two-lines` (reset), today's | log |
| 50 | «The MAC may not be ready, a frame must not be cut \| 64-beat FIFO that is bypassed while empty; a frame starts only if all of it fits» | `test_mac_not_ready`, `test_mac_at_wire_rate`; `rtl/mdp_tx_fifo.sv`. A reset still cuts a frame (finding 20) | test |
| 51 | «Messages are compared by number, the first copy wins, and a line that is ahead waits for the other one, but not for ever» | `test_first_copy_is_used`, `test_one_line_loses`, `test_other_clock_stands_still`; `rtl/mdp_ab_arb.sv` | test |
| 52 | «the exchange's answers are read: a cancel or a refusal gives its shares back to the risk gate, a fill does not. What is lost on the way makes the gate too strict, never too loose» | `test_limit_comes_back`, `test_lost_answers`, `test_many_clears`; `tests/answers/test_answers.py`, whose exchange and ledger were written by the audit | test |

## The runs behind "rerun"

All of them on the RTL of commit 80d38c0 unless a commit is named, in WSL2, with the file `S112825-prefix.gz` (28 November 2025, up to 10:03). `tests/moonshot/real_windows.sh build` and `other` make the windows.

| Run | Command | Result |
|---|---|---|
| R1 | `make -C tests/l2 real` and `python3 real.py --tables`, on the eight windows and the eight others [simulation; tables: model] | best prices right 89.1 % and 96.1 %, prices and sizes 86.1 % and **57.6 %**; new orders lost 0.4 % and 11.3 %; orders on time 266 of 266 and 207 of 229 |
| R2 | the replay harness of `make replay-run` on the 16 windows and on 60 synthetic sets (`gen`, seeds 1 to 60) [simulation] | 76 of 76 bit-exact in RTL and C++. Orders p50 / p99 / max: 25.6 / 1,100.8 / 1,107.2 ns (266), others 25.6 / 32.0 / 32.0 ns (234), synthetic 44.8 / 153.6 / 249.6 ns (1,754) |
| R3 | the eight windows again with model and RTL of 374fe76 (wait for the checksum, old book rules) and of 958001a (no wait) [simulation] | bit-exact; 214 orders each, best prices right 27.6 %; figures in rows 7, 30 and 32 |
| R4 | the C++ program of 374fe76 on the same windows, `--pin 2 --passes 10`, three runs [measured] | **no verdict**: other jobs were running on the machine. Order p50 140 to 160 ns, p99 1,359 to 1,386 ns; processing alone p99 551 to 641 ns, maximum 21 to 36 µs. Minutes later, at full load, p50 was 381 to 451 ns |

The logged regression was repeated on this RTL as well: all 148 jobs of the pipeline, book, framer, FIFO, clock, histogram and ITCH-lite suites pass (one simulation per test, 1,075 s), the 23 tests of the replay tools and both
lint runs too. The numbers that the pipeline tests write agree with `tb_itch/results_pipeline.json` in every field, and the four order bursts with `docs/regression.txt`. [simulation]

## Not checked here

What the audit left out on 2026-12-27, the planted faults and builds of that RTL, was run for the RTL of 2026-12-29: `docs/regression.txt` and `syn/runs`, 58 to 60.

- Documents other than the README.

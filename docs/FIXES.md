# Fixes

Bugs from the [audit](AUDIT.md) that have been fixed, one section each. **[sim]** = RTL simulation, **[post-route]** = Vivado 2026.1, out-of-context, `xc7k70tfbg676-2`, **[model]** = Python,
**[estimate]** = neither simulated nor built. Nothing here was measured on hardware.

## 1. A damaged frame changes nothing (audit finding 3, 2026-12-24)

**The bug.** The Ethernet checksum is the last thing in a frame, so the MAC's verdict comes with the last beat. `s_axis` had no input for it, and by then the messages of the frame had been used.
A sell order that arrived as $150.00 instead of $151.00 fired a buy order 4 cycles later and stayed in the book. It was worse than the audit says: one damaged sequence number makes the
intact frames behind it look like duplicates. With damaged frames in between and the verdict hidden from the design, 49 of 12,906 book updates and 8 of 496 orders were left [sim].

**The fix.** The new input `s_tuser` takes the verdict (1 = damaged, read with `s_tlast`). The messages of a frame wait in a FIFO (`rtl/mdp_pkt_fifo.sv`) until it comes: a good frame releases them all, a
damaged one forgets them. The framer moves its expected sequence number only for a good frame. **A damaged frame counts as never received**: it leaves a trace in `cnt_fcs` and nowhere else. If an
intact copy comes next it is accepted; if a later packet comes next, the loss shows up as a gap, like any lost packet.

### Targets, set before the work

| Target | Result |
|---|---|
| Damaged frames change no order, no book update and no sequence number: one clock, two clocks, behind a real MAC | **met** [sim] |
| Tick-to-trade stays at 4 cycles = 25.6 ns when the message ends its packet | **met only if the message is alone in its packet** [sim]. Behind another message it is 5 cycles; the target forgot that the messages in front are released at the same moment |
| One clock loses no message of an intact frame of normal size (up to 1,514 bytes) | **met** [sim] |

### Why wait, and not act first and undo

| | Wait for the verdict (built) | Act at once, undo after a bad verdict |
|---|---|---|
| Latency | a message waits for the end of its packet | none added |
| Order that was sent already | cannot happen | cannot be called back, only cancelled, if it has not been filled |
| Logic | FIFO of 128 instead of 64 places, in the network clock domain | journal and rollback for order table, level totals, cached levels, trigger state and exposure, 300 lines or more, in the paths that limit 250 MHz [estimate] |

### What it costs

| | Before | After | |
|---|---|---|---|
| Tick-to-trade, idle, message alone in its packet | 4 cycles = 25.6 ns | the same | [sim] |
| Behind one other message of its packet, all 8 start lanes | 25.6 ns | **32.0 ns** | [sim] |
| 214 orders on 8 windows of real messages: p50 / p99 / max | 25.6 / 32.0 / 32.0 ns | 25.6 / **1,056** / **1,107** ns | [sim] |
| 61,260 book updates there: p50 / p99 / p99.9 / max | 25.6 / 32.0 / 32.0 / 32.0 ns | 25.6 / **429** / **1,069** / **1,165** ns | [sim] |
| 1,416 orders in 60 synthetic sets, several messages per packet: p50 / p99 / max | 25.6 / 32.0 / 57.6 ns | **44.8** / **154** / **250** ns | [sim] |
| Full packets back to back, last byte to book: p50 / p99 / max | 25.6 / 32.0 / 32.0 ns | **717** / **1,133** / **1,152** ns | [sim] |
| Longest burst of orders without a loss | 220 | **213**, 212 with two clocks | [sim] |
| Area, one clock at 156.25 MHz: LUT / FF / block RAM (36 + 18 Kb) | 14,685 / 10,699 / 11 + 1 | 15,110 / 10,828 / 11 + 1 | [post-route] |
| Slack at 156 / 200 / 222 / 250 MHz, one clock, default flow, ns | +0.694 / +0.298 / +0.011 / -0.093 | +0.754 / +0.294 / +0.128 / -0.281 | [post-route] |
| Slack at 250 MHz with the high-effort flow; two clocks | +0.070 ns; core +0.001 ns | **not built** | |

**The median hides the price.** Of the 214 orders 202 leave exactly as before, 8 leave 1 to 12 cycles later, and 4 leave 1.03 to 1.08 µs later. Those 4 are all in the windows that start at 09:30:00, when packets are full. That is when
speed matters most, and there the design is now slow for a message at the start of a long packet. The packets of these windows are rebuilt from timestamps [model], so the real share may differ.
A trading firm might choose to act on unverified data and accept the risk. This design does not offer that choice.

### Attempts to break it

| Attack | Outcome |
|---|---|
| The audit's own case: a damaged frame that alone would fire, then its intact copy at the real price | no order, no book update. With the verdict hidden, the wrong order is back |
| 0 to 2 damaged frames in front of every frame, compared with the *unchanged* golden model, which sees only the good frames. Eight kinds: nothing wrong but the checksum, one wrong bit, a burst of errors, cut off, a later or an earlier frame, a sequence number far ahead, the same as a heartbeat or end of session. Framer alone, and the pipeline with one and with two clocks | identical |
| Damage on the line itself, in front of a third-party 10GBASE-R MAC that has to find it: 112 runs, 165,085 damaged frames | identical |
| Eight windows of 600,000 real messages with 4,481,733 damaged frames between 4,481,992 good ones | identical; 4,393,586 flagged and counted, 88,147 were not recognised as a frame at all |
| The FIFO alone, at the 128 places that are built: every state with every input (`make itch-hold-states`) | 25,758,720 steps right: a proof for that size, by enumeration. It notices all 25 faults planted in the FIFO |
| Largest frames back to back in every order, the shortest messages, and frames with up to 1,100 messages | no loss up to 1,514 bytes, peak 102 of 128 places. Beyond 128 messages the rest is lost and counted |
| Faults planted in the FIFO, the framer's verdict and the wiring, the original bug among them | 35 of 35 caught |

What they found in the fix itself: a damaged frame with more than 128 messages moved the overflow counter (closed: losses count only once the frame is known to be good), 220 orders in a burst no longer fit (now 213, stated above), and
the second target was wrong as set.

### Tests that keep it fixed

`test_damaged_trigger`, `test_damaged_frames`, `test_full_frames` (pipeline, both clock builds), `test_damaged_frames`, `test_short_frame_sequences` (framer), `make -C tb_itch TOP=pfifo`,
`make -C tests/moonshot badfcs damage`, `make itch-hold-mutation`, `make itch-hold-states`. All results: [regression.txt](regression.txt).

### Limits

- **The MAC must do its part**: raise `s_tuser` with `s_tlast` for every frame it finds damaged. The input has to be connected; tied to 0 the old bug is back. The MAC used in the tests does not check preamble and frame start,
  so a frame damaged only there arrives as an intact one, which it is.
- What the checksum cannot see, the design cannot see either.
- The C++ program of the comparison has no input for the verdict either. It was only compared on intact traffic.
- The old ITCH-lite design (`mdp_top`) has no such input and was left alone.
- 250 MHz is missed by 0.281 ns with the default flow, on a path in the book (size total to microprice sign), not in the new FIFO. The step from -0.093 is within the placement noise of +/-0.5 ns, but the build that met 250 MHz before
  (high effort) and the two-clock builds have not been repeated with this RTL, so **nothing is claimed for them**.
- **No second opinion**: the review by `agy` that the project rules ask for was not possible, its quota was used up.

## 2. A replace always takes the old order out (audit finding 7, ghost orders, 2026-12-24)

**The bug.** A replace cancels one order and enters another. If the new one could not be stored (price outside the 64 ticks, its slot in use, 0 shares), the design dropped the *whole* message. On the
exchange the old order was gone; here it stayed for good. The eight real windows made 358 of these ghosts, and after 61.0 % of the messages for watched stocks the best bid or ask was a price without a single order.
RTL, C++ and model shared the rule, so no comparison between them could show it.

**The fix.** The first step of a replace (remove the old order) no longer waits for the check of the new one. That check only decides whether the second step (add) follows. The drop is reported with its reason as before.
**The book may lack orders that the exchange has, but it never holds one that is gone.** No extra cycle, and nothing new in front of a slow path: the check of the new slot now ends in one flop.

| Eight windows of real messages, 150,258 book changes of watched stocks | Before | After | |
|---|---|---|---|
| Best bid and ask right, prices | 27.6 % | **72.2 %** | [sim] |
| Best bid and ask right, prices and sizes | 11.6 % | 21.5 % | [sim] |
| A best price at which the exchange has no order | 61.0 % | **0** | [sim] |
| Ghost orders made | 358 | **0** | [sim] |
| Orders asked for by the exchange's book: on time / later / never, of 266 | 138 / 45 / 83 | **178** / 51 / 37 | [sim] |
| Area, one clock at 156.25 MHz: LUT / FF / block RAM (36 + 18 Kb) | 15,110 / 10,828 / 11 + 1 | 15,132 / 10,826 / 11 + 1 | [post-route] |
| Slack at 156 / 200 / 222 / 250 MHz, one clock, default flow, ns | +0.754 / +0.294 / +0.128 / -0.281 | +0.769 / +0.248 / +0.131 / -0.164 (**missed**) | [post-route] |

What is still wrong after it: orders lost to collisions in the order table and to the price window, see [AUDIT.md](AUDIT.md), finding 7.

### Attempts to break it

| Attack | Outcome |
|---|---|
| Every reason, with every kind of message right behind it, against results written by hand | right. The same tests fail on the RTL before the fix |
| The audit's two cases over the wire, one and two clocks | right |
| 16 million messages as an exchange can send them, prices drifting out of the window and back, references that collide: whatever the design holds, the exchange must have | not one order too many (`make -C tests/l2 ghosts`) |
| Every history of 4 consecutive messages about three orders in two slots, with every kind of replace, both sides: no message sees further back | 76.8 million histories, no difference. With four orders, every history of 3: 26.6 million, no difference (`make -C tests/l2 moves`) |
| The eight windows counted again with the Python model alone | all 128 counts agree |
| The windows through a third-party 10GBASE-R MAC and PCS | 270 of 270 orders valid and equal to the model's |
| 550 planted faults, nine new ones for this rule, the original bug among them | 547 caught, 3 change nothing (explained in `tb_itch/mutation_test.py`) |

**No second opinion**: the quota of `agy` was used up. 250 MHz is missed by 0.164 ns with the default flow, in the refill of the fourth-best level; the high-effort flow has not been run.

## 3. Four places for orders with the same low reference bits (audit finding 7, collisions, 2026-12-24)

**The bug.** The low 12 bits of an order's reference picked its one place in the table. A second order with the same 12 bits was refused, even when the rest of the table was empty. On the eight real windows of the
report that lost 35.1 % of the new orders, and 37 of the 266 orders due never left.

**The fix.** The 12 bits now pick a *set* of four places, and a new order takes any free one: 16,384 orders instead of 4,096. The next 12 bits, the key, select one of the four behind the block RAM; then all 64 bits
are compared. So no two orders of a set may share the key. RTL, C++ port and model follow the same rule. No extra cycle: tick-to-trade stays at 4 cycles [sim].

| | One place | Four places | |
|---|---|---|---|
| **Eight windows of the report** (150,258 book changes of watched stocks) | | | |
| New orders lost | 35.1 % | **0.4 %** | [model] |
| Best bid and ask right, prices | 72.2 % | **89.1 %** | [sim] |
| Best bid and ask right, prices and sizes | 21.5 % | **86.1 %** | [sim] |
| Orders asked for by the exchange's book: on time / later / never, of 266 | 178 / 51 / 37 | **266 / 0 / 0** | [sim] |
| **Eight other windows** (158,994), chosen before anyone had looked at them | | | |
| New orders lost | 54.4 % | **11.3 %** | [model] |
| Best bid and ask right, prices | 54.3 % | **96.1 %** | before [model], after [sim] |
| Orders on time, of 229 | 138 | **207**; 20 later, 2 never, 7 not asked for | before [model], after [sim] |
| **Cost** | | | |
| Area, one clock at 156.25 MHz: LUT / FF / block RAM (36 + 18 Kb) | 15,132 / 10,826 / 11 + 1 | 15,802 / 11,000 / **44** + 1 | [post-route] |
| Slack at 156 / 200 / 222 / 250 MHz, one clock, default flow, ns | +0.769 / +0.248 / +0.131 / -0.164 | +0.334 / +0.051 / **-0.159** / **-0.687** (both missed) | [post-route] |

**The table is still too small for the busiest funds.** The shape was chosen on the first eight windows, where it looks perfect. The others contain SPY, QQQ and similar funds with many more open orders. Without a limit
the design would get 98.9 % of their best prices right and send all 229 orders on time [model]. The same 16,384 orders in sets of eight would lose 5.8 % instead of 11.3 % and send 220 on time [model], but that takes
eight compares behind the block RAM, and the four of today are already the worst path. What remains on the first eight windows is the price window: without any limit on the table 89.2 % instead of 89.1 % [model].

**It costs speed.** The new worst path at 200 MHz and above is the block RAM of a place, the compare of the key and the choice between four entries. 222 MHz was met before and is now missed. At 156.25 MHz, the clock of a
64-bit 10G interface, timing is met.

### Attempts to break it

| Attack | Outcome |
|---|---|
| A set filled with four orders, a fifth, a place freed and used again, two orders with the same key, the same with replaces, every message right behind the other | right, against results written by hand (`test_set_of_four`, `make -C tests/l2 fixed`) |
| 16 million messages as an exchange can send them, with references that crowd the sets | whatever the design holds, the exchange has (`make -C tests/l2 ghosts`) |
| Every history of three messages about three orders in one set with one or two places left | no difference to the independent reference (`make -C tests/l2 search`) |
| Every history of four messages about three such orders, and of three messages about four | no difference: 112,640,000 and 70,150,212 histories, repeated on the final RTL (`make -C tests/l2 moves`) |
| Eight windows nobody had looked at | the table is too small there, see above |
| All 128 counts of the first eight windows again with the Python model alone | all agree |
| A second opinion: `agy`, an independent model, read RTL and Python model | it found no sequence of messages for which they differ. That is reading, not a proof |

**Limits.** Block RAM is now 33 % of this part. The build with two clocks and the high-effort flow have not been repeated.

## 4. No orders for a stock that does not trade (audit finding 9, halts, 2026-12-24)

**The bug.** Nasdaq reports a trading halt with a Trading Action message (type `H`). The design skipped it, like every message that is not about an order. With the trigger one cent below the last best ask it bought in 7 of
13 real halts. The exchange rejects such an order, and it had used up the trigger: of the 9 orders that were due when trading resumed only 4 left correctly [sim]. RTL, C++ and model shared the rule, so no comparison
between them could show it.

**The fix.** One bit per stock, set by an `H` message with state `T` (trading) and cleared by every other state. **While a stock does not trade, its trigger condition is false, whatever its book says.** The book goes on.
Nothing leaves on the `T` message itself; the next change of the stock's book decides. The new input `cfg_trading` says which stocks trade after a reset; 0 means none before the feed says so. The whole rule is in
[ITCH50.md](ITCH50.md#trading-halts).

### Targets, set before the work

| Target | Result |
|---|---|
| No order during the 13 real halts, in RTL, C++ port and model | **met** [sim]: 0, before 7 |
| All 9 orders due afterwards leave on the right message at the right price | **met** [sim]: 9, before 4 |
| 16 real windows and 60 synthetic sets, recorded before the change, come out the same | **met** [sim]: every line of all 152 runs |
| Tick-to-trade stays at 4 cycles = 25.6 ns | **met** [sim] for a message alone in its packet; 5 cycles behind another one, as before |
| At most 300 LUTs and 300 flops more, no block RAM, 156.25 MHz met | **met** [post-route]: +172, +143, 0; slack +0.212 ns. My estimate was 220 LUTs |
| Every fault planted in the new logic is found | **met** [sim]: 28 of 28 |

### Why a bit in the trigger condition

| | Bit in the trigger condition (built) | One more reason in the risk gate | The host clears `cfg_en` |
|---|---|---|---|
| Orders during the halt | none | refused | none, once the host has reacted |
| The order due after the halt | leaves | **lost**: a refused order uses up the trigger | leaves, once the host has reacted |
| Other stocks | not affected | not affected | **all eight stop** |

The bit needs neither forwarding nor an extra cycle. The name is compared in the second stage and the bit is written at the end of the third. The message right behind reads it in its own third stage, one cycle later, and
the one in front has read it one cycle earlier. So every message meets the state that is right for its place in the feed.

### What it costs

| | Before | After | |
|---|---|---|---|
| Tick-to-trade, message alone in its packet | 4 cycles = 25.6 ns | the same | [sim] |
| Area, one clock at 156.25 MHz: LUT / FF / block RAM (36 + 18 Kb) | 15,802 / 11,000 / 44 + 1 | 15,974 / 11,143 / 44 + 1 | [post-route] |
| Slack at 156 / 200 / 222 / 250 MHz, one clock, default flow, ns | +0.334 / +0.051 / -0.159 / -0.687 | +0.212 / -0.036 (**missed**) / -0.257 (**missed**) / -0.759 (**missed**) | [post-route] |

The placement noise is about ±0.5 ns, so the differences in slack say nothing about the fix. The worst path at 200 MHz and above is the one of fix 3, block RAM to the choice between four entries; the halt logic is not on it. **200 MHz is missed by 0.036 ns**, where fix 3 met it by 0.051 ns.

### Attempts to break it

| Attack | Outcome |
|---|---|
| A second opinion: `agy`, an independent model, read RTL and Python model | **it found a hole in the first version of this fix**, see below |
| A reset of 1, 2 or 3 cycles that begins 0 to 5 cycles behind each of six kinds of message, with 1,024 sets; the same with 4,096 sets and 1 cycle | wrong before the correction, right since (`test_short_reset`) |
| 288 resets of 1 to 3 cycles at random moments in running traffic of the whole design, each compared with a model that starts afresh | right (run once, not in the repository) |
| The nine halted stocks from the first message of the day: 865,315 messages, `cfg_trading = 0`, the trigger at the price that the best ask crosses most often while the stock does not trade | 0 orders while a stock does not trade. Without the rule 13 [model] |
| Every history of 4 cycles (1,843,968) and of 5 cycles (25,815,552) around the beginning and the end of a halt, from 48 states of the book, next to an independent reference | no difference: 4,959,761 orders sent and 3,602,006 held back in the longer ones, and the bit compared in every cycle |
| A halt directly in front of and behind the message that fires, one message per cycle: 384 cases | right, against results written by hand |
| All 256 state bytes, every single wrong bit in the name, other types and lengths | right |
| The same over the wire, with one and two clocks, and with 4 stocks and 1,024 sets | right |
| Every bit of the message flipped, in every byte lane | the three read the same bits: type, length, stock and state (22,202 runs) |
| The real windows through a third-party 10GBASE-R MAC and PCS | all 500 orders of 16 windows valid and equal to the model's; digital wire to wire 80.10 ns in the median of every window |
| 28 faults planted in the new logic, the original bug and the missing reset term among them | all 28 found |
| All 611 planted faults of the whole design, on the final version | 608 caught, 3 change nothing (explained in `tb_itch/mutation_test.py`) |

What they found:

- **A hole in the fix itself.** The register that says "a Trading Action has just been compared" had no reset term. With a reset of exactly one cycle right behind such a message, its state was written after the reset, over
  `cfg_trading`: the stock stayed halted, or traded, against the setting. Every test used four cycles, and from two on it was right. Corrected on 2026-12-25 with one more term in front of that register. The check inside the
  simulation had the same hole, and it only noticed orders that should not leave; now it compares the state in every cycle. The same mistake was then looked for in the whole one-clock design, in a list of all registers
  without a reset and in another review by `agy`: there is no other.
- **4 of the 9 orders after a halt come too early to be of use.** The best ask they see was already sold in the reopening auction. The feed reports that sale 0.45 to 1.05 ms after the end of the halt, and the order
  leaves up to 0.5 ms before the report. It should find nothing at that price, and it has used up the trigger.
- With the trigger over all prices instead of the 64 of the window, only 3 of the 10 orders due after a halt leave: a stock that has just been halted often moves out of the window (finding 7).
- One planted "fault" was none: the bit may be read one stage later, there is a cycle to spare. It was replaced by two that do harm.
- **The 43 planted faults of the framer had had no valid verdict since fix 3.** In the shortened runs of the fault suites the framer without any fault failed one of its tests: `test_damaged_frames` asks for a damaged
  packet above 700 bytes, and since the random traffic changed there was none by chance. `tb_itch/mutation_test.py` calls such a run invalid, but nobody had started it since. One damaged copy of the longest packet is
  now always sent, and the 43 have run again: 42 caught, 1 changes nothing.
- One of the two faults that the check inside the simulation has to report by itself was planted where it could not: the bench of the book compares the state too, and stops one cycle before the check speaks. In the
  suite of the whole pipeline (`inv-pipe`), where nothing else looks at that signal in every cycle, the check reports it.
- `make -C tests/moonshot microprice` had been failing since fix 2: it compares with a recorded count that depends on what the book holds. It is not part of `scripts/regress.sh`, so nobody noticed. The count is corrected.

### Tests that keep it fixed

`test_trading_halt`, `test_trading_action_fields`, `test_halts_random`, `test_short_reset` (book), `test_halt_on_the_wire`, `test_random_halts` (pipeline), the faults in the suite `halt` of `tb_itch/mutation_test.py`,
`make -C tests/shared small halts`, `make -C tests/l2 fixed search`, `make -C baseline itch-check`. Each of the tests was also run with the rule taken out again (in the RTL, for the last one in the C++ port), and `test_short_reset` without the reset
term: all of them fail.

### Limits

- A halt message that is lost, in a gap or in a full queue, is not noticed. The state stays wrong until the next one for the stock; `cnt_gap` or `cnt_ovf` shows that something is missing.
- An order that is already in the order queue when the halt comes still leaves.
- Halts of a single market (type `h`) and the phases of the day are not handled: before 9:30 and after 16:00 a stock counts as trading.
- `cfg_trading` must be connected. Left open it is 0 after synthesis, and a stock sends nothing before its first Trading Action.
- The build with two clocks and the high-effort flow have not been repeated.

## 5. One wrong sequence number no longer silences the design (audit finding 8, 2026-12-27)

The framer took any number above the expected one for the new truth. One flipped bit, 2 becoming 2 + 2^40, turned every later packet into a duplicate until a reset.

**The rule now.** After a reset message 1 is expected, and the expected number never goes back. A packet that starts 128 or more messages ahead (`FAR_W` = 7) is not used and counts in `cnt_far`. It leaves only the
number behind its last message. If the next packet that is not an old one starts there, or fewer than 128 further on, and has a message, two agree and the design goes along. Below 128 a gap is believed at once, as before.

**Why 128.** A packet of 1,514 bytes has room for 103 messages, so the packet behind a single lost one is never "far". A heartbeat cannot confirm: it ends where it starts, so a copy of the same wrong one would fit.

**What it costs.** No cycle: the tick-to-trade latency is unchanged. A real loss of 128 or more messages costs one more packet, and so does a start in the middle of the day.

| Check [simulation] | Outcome |
|---|---|
| The rule alone with a window of 4: every state with every small packet (`make itch-seq-states`) | 1,824,768 steps, all as the rule says |
| 6 million random packets with all 64 bits of the number, windows of 4 and 128 | no difference |
| Framer against a receiver written from Nasdaq's specification (`make -C tests/mold packets line`): single packets, pairs, triples, resets, 680,000 random ones | no difference in RTL, C++ port and Python model |
| `test_wrong_sequence_number` on the whole pipeline, one and two clocks, and 4 stocks | the order that was silenced leaves |
| 60 planted faults in the framer | 59 caught, 1 changes nothing |

**Limits.** A wrong number less than 128 ahead is still believed until the feed has caught up, and so are two wrong ones that agree. Lost messages are counted, not fetched again (finding 11 stays open).

## 6. Orders no longer vanish when the MAC is not ready (audit finding 4, 2026-12-27)

`m_axis` had no `tready`. A MAC that did not take a beat lost it, and the design counted the order as sent.

**The rule now.** `rtl/mdp_tx_fifo.sv`, 64 beats, sits between the order transmitter and `m_axis`. While it is empty a beat passes by it in the same cycle. A frame starts only if all of its 12 beats fit; otherwise its order waits in the
order queue. So no frame is cut, and what is lost is lost in the order queue, where `cnt_ovf` counts it. The kill switch takes out whole frames that have not begun on `m_axis`; one that has begun is finished.

**What it costs** [post-route, default flow, `syn/runs/34-tx-fifo`]. No cycle while the MAC is ready. 16,439 LUTs and 11,322 flip-flops, against 15,974 and 11,143 in run 33. Slack +0.304 ns at 156.25 MHz and +0.042 ns at 200 MHz;
**222 and 250 MHz are missed** by 0.209 and 0.820 ns. The placement noise is about 0.5 ns, so the small gains against run 33 mean nothing.

| Check [simulation] | Outcome |
|---|---|
| `test_mac_not_ready`, `test_mac_stopped`, `test_kill_behind_a_slow_mac`: a MAC with random pauses, one that stands still, the kill switch behind both | every frame whole and in order, or counted |
| `test_mac_at_wire_rate`: a MAC that takes one frame per 14.4 cycles | 197 orders at the densest rate without a loss, the 198th is lost and counted (213 into a MAC that buffers) |
| `make -C tests/moonshot direct`: the bursts of the finding, into a third-party 10GBASE-R MAC that is not always ready | no beat lost |
| 34 planted faults in the FIFO, its wiring and its assertions, the original bug among them | all 34 caught |

**Limits.** `m_tready` must be connected: left open it is 0 after synthesis and no order leaves. The feed cannot be stopped, so behind a MAC that stands still 5 frames and 128 orders are kept and the next order is lost. Queued orders have no age limit.

*Fixes 5 and 6 together:* the pipeline suite (40 tests) passed with one clock, two clocks and in the small size, the framer suite (13) and the TX FIFO suite (3) as well. Of the planted faults, the forwarding suite was interrupted after 5 of its
186 and was still open when this was committed.

## 7. A price window per stock, and a guard against a crossed book (audit finding 7, the window, and halts; 2026-12-27)

All stocks shared one base price, one threshold and one collar. Of eight real stocks at most one fits into 64 ticks like that; in the replay the others only fitted because their prices were shifted. And after a halt the
design bought on offers that the reopening auction had already sold: 4 of the 9 orders that were due.

**The rule now.** `cfg_base_px`, `cfg_buy_px`, `cfg_col_lo` and `cfg_col_hi` hold one value per stock. A new order is checked against the window of its stock, a replace against that of its old order. So an unknown old order has no
window, and `UNK_REF` is now the first reason to refuse a replace. With `cfg_x_guard` = 1 no order leaves while the stock's own best bid is at its best ask or above it. Off (0), the trigger is as before. Details: [ITCH50.md](ITCH50.md).

### Targets, set before the work

| Target | Result |
|---|---|
| Tick-to-trade stays at 4 cycles, one message per cycle, the guard on or off | **met** [sim]: `test_own_latency` for every stock; the book bench compares every result with its exact cycle |
| Real prices, not shifted: the same books and orders as shifted | **met** [sim]: 16 Nasdaq windows of 600,000 messages, bases from $1.66 to $681 side by side: all 237,204 book updates, every refusal and all 500 orders on the same level |
| The guard costs no order in these windows | **met** [sim]: the same 500 orders |
| After the 13 real halts no order asks for shares that the auction has sold | **met** [sim]: 4 before, 0 with the guard. 7 orders are due then, and all 7 leave on the right message at the right price (`make -C tests/shared halts`, worked out without the three implementations) |
| 156.25 MHz with the default flow | **met** [post-route, `syn/runs/35-stock-windows`]: +0.583 ns, 0 of 48,232 endpoints failing |

### Why all stocks side by side

The stock is known last: in DX from the 8-byte name, for a replace only from the order table. Selecting the base price first would put a multiplexer in front of the subtraction and the compare, in the stage that was already tight.
So the level is worked out for all stocks at once and selected at the end. That costs area for every stock, and it is why a hundred stocks would need another way (the base price in a RAM, and one cycle more).
Threshold and collar became one row of bits per stock, filled by one slow walk: 1,024 cycles after a change instead of 128.

### What it costs

No cycle. Area [post-route, default flow, run 35 against run 34]: 17,981 LUTs against 16,439 (+9 %), 11,308 flip-flops against 11,322, block RAM and DSP unchanged (44 RAMB36 + 1 RAMB18, 0 DSP).
Slack +0.583 ns at 156.25 MHz and +0.001 ns at 200 MHz, which is no margin. **222 and 250 MHz are missed** by 0.371 and 0.804 ns. The placement noise is about 0.5 ns, so the differences to run 34 mean nothing. The worst path at 200 MHz and above is
still the one of fix 3, block RAM of a place to the choice between four entries.

### Attempts to break it

| Doubt | Test | Outcome |
|---|---|---|
| RTL, C++ and model share a mistake | the random traffic of `tests/random` has its own order book and rules. It now draws windows that overlap, lie half a tick apart or end at 2^32, prices that are levels of another stock, and the guard | 3.4 million messages, no difference; all 819 situations that can happen came up |
| Written from the code, not from the rule | `test_own_windows`, `test_guard`, `test_own_limits`: reasons and orders written down by hand | pass |
| The forwarding of the book broke | the proofs in `formal/` again on the new book | all proved again: `check` in 519 s, `built` (the sizes that are built) in 5,059 s; 47 of 47 faults planted in the proofs found |
| The tests would not notice planted faults: book, forwarding, framer, FIFOs, clock, histogram, assertions (13 suites of `tb_itch/mutation_test.py`); traffic generator, model and C++ port (`tests/random`, `tests/shared`) | 559 of 561 caught, 2 change nothing; 50 of 50 and 8 of 8. **Open:** the 9 suites `halt`, `ouch`, `hold`, `size`, `ts-pipe`, `cdc-pipe`, `inv-book`, `inv-pipe`, `inv-cdc` had not finished on this version when this was written |
| Synthetic bursts | 60 sets of 20,000 messages, every second one with the guard | bit-exact in RTL and C++ |

One test had to change: `test_limit_drops_do_not_tell_a_loss_from_a_foreign_message` said that a replace which leaves the window looks like one of a foreign stock. It no longer does (`BAD_PRICE` and `UNK_REF`), and the test now asserts that.
The independent review by a second tool that this project normally asks for did not take place: its quota was used up.

### Limits

- The windows do not move. What a stock does outside its 64 ticks is still not seen, and that is now the main reason why the book is wrong.
- A new base price needs a reset. Thresholds and collars may change while the book is idle.
- The guard sees only the design's own book. A book that crosses and uncrosses brings a second order for the same offer; `cfg_max_exp` limits how often.
- A gap in the feed can leave the book crossed for good. With the guard that stock then stays silent, which is safer, but nothing reports it.

## 8. Two receive lines: the first copy of every message (audit finding 11, 2026-12-28)

Nasdaq sends every packet on two lines, A and B. The design listened to one, and after one lost packet its book kept orders that were gone until a reset.

**The rule now, with `AB` = 1.** Each line has its own clock, crossing, framer and hold FIFO. Behind them `mdp_ab_arb` compares message numbers and hands the first intact copy to the book. A line that is ahead of a hole waits for the other one, at most
`cfg_ab_hold` cycles, and not at all if both are ahead. With `AB` = 0 the design is as before. The rules in full: [ITCH50.md](ITCH50.md#two-receive-lines).

**Why messages and not packets.** Whether a packet is intact is known at its end, and the two lines may cut the same messages differently. Numbers are the only thing that both share. **Why the wait.** Without it "first copy wins" repairs next to nothing: the
line that lost packet N shows N+1 before the other one shows N. The control below proves it.

### Results

| Check | Outcome |
|---|---|
| Replay with 1 % of the packets lost or damaged on each line, 1 us apart, A or B first: 2 runs on a synthetic burst, 3 on Nasdaq windows [simulation] | 5 of 5 give every book update, refusal and order of the feed without losses |
| Control: the same burst with `cfg_ab_hold` = 0 | fails: 1,719 messages lost, 56 orders instead of 155 |
| 0.1 % lost on each line, 10 us apart, 2 Nasdaq windows | **missed**, 0 of 2: 152 and 38 messages lost, all counted. 144 waiting messages are not enough. With queues four times as deep (`MSGQ_AW` = 9) 3 of 3 windows pass; that size has not been built |
| Arbiter, crossing and the whole design on two lines, one and two core clocks | 4, 2, 10 and 10 tests pass |
| Proofs of the arbiter and of the crossing ([formal/README.md](../formal/README.md)) | hold, 13 of 13 planted faults found |
| 36 planted faults (`tb_itch/mutation_test.py --suite ab`) | 35 caught, 1 changes nothing |

### What it costs

One or two receive lines [post-route, default flow, runs 37 and 36, same RTL]: 24,490 LUTs against 17,984 (+36 %), 13,618 flip-flops against 11,308, block RAM and DSP unchanged. The two hold FIFOs take 5,690 of the LUTs: 256 places of 408 bits each, in distributed RAM.
Slack at 156.25 MHz **+0.017 ns**, against +0.304 with one line: met, but without a margin. It limits in line B's hold FIFO. Other clock targets were not tried with two lines. The crossings are clean: 4 bus skews met, no Critical and no Warning without a waiver.
A message takes 3 to 4 cycles more, for the crossing of its line.

### Limits

- **An intact copy can go unused (audit finding 16, fixed since: section 12).** Each framer doubts a packet that is 128 or more messages ahead by itself. After such an outage on one line its first packet is thrown away, even if the other line has lost just that one.
- **Heartbeats report no loss (audit finding 17, fixed since: section 12).** What both lines lose is counted with the next message, not with the next heartbeat.
- What both lines lose is still not asked for again, so finding 11 stays open for that and for `AB` = 0.

## 9. Answers of the exchange: a position, and an exposure that goes down again (limit 3 of the README, audit findings 22 to 25, 2026-12-28)

The risk gate counted shares sent. A refused or cancelled order used up its limit for good, and nothing in the design knew what had been bought.

**The rule now, with `cfg_pos_en` = 1.** `rtl/mdp_ouch_rx.sv` reads the exchange's OUCH 4.2 messages from UFO packets, strictly in order and each one once. `rtl/mdp_order_track.sv` keeps the last 1,024 orders. A cancel or a refusal gives its shares back to the
gate, a fill moves them to the position and gives nothing back. With 0 the gate is as before. The rules in full: [ITCH50.md](ITCH50.md#answers-of-the-exchange).

**The promise: too strict, never too loose.** Whatever is lost, late, damaged or sent twice, the exposure is never below the shares at risk. The first version (03d55cf) broke it in one case, and the audit found three signals that said something wrong:

| Finding | Before | Now | What was turned down |
|---|---|---|---|
| 22 | the number of a stock's clears had 8 bits. After 256 clears the cancel of an old order came off the new count: 400 shares out with a limit of 300 | 13 bits, and the number stops at the last one. Orders of that last epoch give nothing back | more bits alone: the number still comes round. 48 bits: twice the block RAM |
| 23 | orders that the kill switch took out of the TX FIFO stayed in `pos_open` | they leave it. Frames leave the FIFO in the order of their numbers, so a counter says which one it was | the number next to every beat in the FIFO: 32 bits x 64 |
| 24 | a fill of an order from before a reset gave no warning | a token of which only the last two characters of the prefix are wrong sets `pos_err` for all stocks | a warning for every foreign token: false alarms on a shared account |
| 25 | one wrong number, and `ox_gap` stayed 1 | a heartbeat that says `ox_next` takes it back, if something else has fitted since | to believe any heartbeat: a late one would hide a real loss |

### Targets, set before the work on the findings

1. The audit's own cases, untouched, turn from failing as expected to passing. 2. No cycle more on any path of an order. 3. No block RAM more. 4. Every planted fault in the new logic is caught. 5. 156.25 MHz is still met with one clock.

### Results

| Target | Result |
|---|---|
| 1. The audit's cases pass, untouched | **met** [sim]: all 12 cases of findings 22 to 25, which had to fail until then, pass on the new RTL with the audit's files as they were. Afterwards the markers were removed and the bench made stricter: orders open for 8,190 to 16,384 clears, and `pos_open` has to be exactly 0 when every order is closed |
| 2. No cycle more | **met** [sim]: `test_latency_with_answers` and `test_latency`, 4 cycles = 25.6 ns as before |
| 3. No block RAM more | **met** [post-route, run 47 against run 40]: 45 RAMB36 + 1 RAMB18 in both |
| 4. Every planted fault is caught | **met** [sim], but not at once: 3 of 92 survived the first tests. An old heartbeat, a repeat and a heartbeat from behind the gap could count as proof that nothing is missing. The sequences that tell them apart were added; now 100 of 100 |
| 5. 156.25 MHz with one clock | **met** [post-route, `syn/runs/47-epoch-behind-flops`]: +0.454 ns, 0 of 52,382 endpoints failing |

| Doubt | Test | Outcome |
|---|---|---|
| The rules hold only in the cases thought of | random orders, answers, losses, damage, clears and kills against an exchange and a ledger written by the audit, without the project's model (`make -C tests/answers check`) | 48 runs, 4.9 million messages, 878,325 orders, 616,677 clears, one and two clocks: the exposure is never below the shares at risk, `pos_open` ends at 0 |
| Something else broke | the 20 cocotb suites, each test alone; ITCH-lite, replay tools, sequence rule, lint | all pass ([regression.txt](regression.txt)) |
| | 32 replays of Nasdaq windows and 60 synthetic sets; two lossy lines 1 us apart | 92 of 92 bit-exact in RTL and C++; 5 of 5. At 10 us 0 of 2: **still missed**, as in section 8 |
| The tests would not notice a mistake | 828 planted faults, all suites | 824 caught, 4 change nothing, none survived |
| The clock crossing | `report_cdc` on the routed two-clock build | **it found a mistake in the first version of these fixes** (run 44, CDC-1 Critical): the check for the last epoch read the word of the crossing FIFO in front of a flop without an enable. No simulation can show that. The check now stands behind the flops; run 46 is clean |
| The proofs of the book rested on the old release input | `make -C formal check` on the new book | all proved, at the smallest size. The proofs at the size that is built (`make built`, over an hour) were not repeated |
| The random traffic would not notice a mistake in the way back | 28 faults planted against it, and two runs without a fault (`make -C tests/answers faults`) | as expected in all 30 |
| The audit's other suites (`lines`, `send`, `mold`, `random`, `shared`, `reset`, `l2`) | run again on this RTL | no difference and no new failure. Their strict xfails for the findings that are still open (10 to 12 and 16 to 21) fail as before |

The evidence was made honest as well: `make evidence` now stops if `docs/regression.txt` is of another RTL than the one in `rtl/`. That was the open half of audit finding 13.
The second opinion by another tool that this project normally asks for did not take place: its quota was used up.

### What it costs

No cycle and no block RAM. One clock [post-route, default flow, run 47 against run 40, before the four findings]: 20,256 LUTs against 19,907, 13,155 flip-flops against 12,984.
Reading the answers at all, run 47 against run 37: 20,256 LUTs against 17,984 (+13 %), 13,155 flip-flops against 11,308, one RAMB36 more.

| Build, default flow [post-route] | Run | Result |
|---|---|---|
| One clock, 156.25 MHz | 47 | +0.454 ns, met |
| The same netlist at 200 / 222 / 250 MHz | 47 | +0.012 / -0.261 / -0.867 ns: 200 MHz met without a margin, **222 and 250 MHz missed** |
| Two clocks, 156.25 / 250 MHz | 46 | +0.096 / -1.049 ns: **the book's clock misses 250 MHz** |
| Two receive lines, 156.25 MHz | 48 | -0.328 ns: **missed**, 142 of 85,184 endpoints (run 42, before the four findings: -0.055) |

What limits: with one clock from 200 MHz on, and with two clocks, the choice between the four places of the order table, as since fix 3. With two receive lines the message numbers that go from a line's framer or hold FIFO through the arbiter and back. Four builds of nearly the same two-line design gave +0.017, -0.055, +0.098 and -0.328 ns: whether it meets 156.25 MHz is up to the placement, and it has to be counted as missed. Nothing of the answers' logic is among these paths.

### Limits

- **The host has rules to keep:** the first four characters of the prefix stay the same all day and belong to this design alone; `cfg_ox_first` after a reset is the `ox_next` from before it; what `ox_gap` reports has to be asked for by the host.
- From the 8,191st clear of a stock on its cancels give nothing back until a reset. No output says so.
- Orders that the kill switch or a full queue takes out stay in the exposure until the host clears it.
- Positions start at 0 with every reset. `pos_err` says that a position is wrong, not by how much, and it stops no order.
- A stale heartbeat that says exactly `ox_next` can take back a real gap, if something was used since. The audit took this up as finding 26: section 10.
- The exchange in the tests is written from Nasdaq's documents by the same project. No real session was recorded.

## 10. A late heartbeat does not hide a gap, and a reset does not lose fills (audit findings 26 and 27, 2026-12-28)

**The bugs.** The host acts on two signals of section 9, and each could say that all is well when it was not.

- 26: `ox_gap` went back to 0 on one heartbeat that said `ox_next`, if a message had been used since the gap opened. That message lies in front of the gap and proves nothing. A late heartbeat from between it and the missing one was enough, and the host saw no reason to ask.
- 27: `ox_next` went up when a packet's checksum had been judged. Its answers were booked behind that, three cycles each. A reset in between threw them away, and the host, which goes on from `ox_next`, never asked for them: up to 34 fills, 3,400 shares in the audit's test, in no position and without a warning.

Both are in this project's own rules, not only in the RTL. The model had the first one too, and `test_wrong_number` asserted it. That assertion was changed: it now asks for the gap to stay where it used to ask for it to go.

**The fix.**

| Finding | Now | Cost | What was turned down |
|---|---|---|---|
| 26 | the heartbeat needs a second one that says the same, or 16 packets with used messages since the gap opened (`FITS` in `rtl/mdp_ouch_rx.sv`) | 4 flops. A wrong number is taken back later: at the second heartbeat, or at the first one behind 16 packets | only heartbeats count (the audit's idea): while messages flow there may be none for long, so a wrong number would keep `ox_gap` up. A timer: the first rule here that depends on the clock rate |
| 27 | `ox_next` follows the receiver's number when no answer waits and the tracker is free, so all in front of it is booked | 32 flops, no logic on the way of an order. `ox_next` is up to 102 cycles (0.65 us) later for a full packet | to book faster: the tracker's RAM needs its three cycles. To remember a cut packet across the reset: state that a reset does not clear. To ask the host to wait 300 cycles, the audit's way round it: a rule that nobody notices being broken |

If the reset comes while a packet is being booked, the host gets the whole packet again and its fills set `pos_err`, also those that it has already read in `pos_shares`. Too many warnings, no fill lost.

### Targets

1. The audit's cases for both findings turn from failing as expected to passing. 2. In random traffic with resets every share bought is in a noted position or reported, without a remainder. 3. No cycle more on any path of an order, no block RAM more. 4. Every planted fault in the new logic is caught.
5. 156.25 MHz is still met with one clock.

### Results

| Target | Result |
|---|---|
| 1. The audit's cases pass | **met** [sim]: the late heartbeat (`tests/receiver`), and a reset in each of 161 cycles behind a packet with 1, 8 and 34 fills, in all four builds (`tests/restart`). The markers were removed, the cases themselves not touched. New in cocotb: `test_late_heartbeat`, `test_reset_behind_a_packet` |
| 2. No share without a trace | **met** [sim]: 48 random runs in four builds, 1,695 resets: 26,964,787 shares bought = 21,494,737 in a position + 5,470,050 reported behind a reset. Before, 9,048 were in neither. In 80 resets the packet was being booked; its fills came again and were reported |
| 3. No cycle, no block RAM more | **met** [sim; post-route]: 4 cycles = 25.6 ns as before; 45 RAMB36 + 1 RAMB18 as before |
| 4. Every planted fault is caught | **met** [sim], but not at once: 2 of the 12 new ones survived the first tests (repeats that count towards the 16 packets, and `ox_next` during a reset). The tests were extended; now 838 faults in all suites, 833 caught, 5 change nothing, none survived. Of the audit's benches: all 53 cases for the receiver, 26 for the resets and 30 for the answers come out as expected |
| 5. 156.25 MHz with one clock | **met** [post-route, `syn/runs/49-gap-and-reset`]: +0.278 ns, 0 of 52,445 endpoints failing |

The tests became stricter with the fix. The restart bench allowed 66 answers in front of `ox_next` that were not booked, now none; an answer has to count in the exposure 40 cycles behind `ox_next`, before 300. The bench for the receiver runs a second time with `FITS` = 2, because no short sequence reaches 16.
Random resets hit a packet that was being booked only a few times, so a third of the busy ones is now aimed at that time.

Everything else was run again on this RTL: the 20 cocotb suites, ITCH-lite, replay tools and lint pass, 92 of 92 replays are bit-exact in RTL and C++, 5 of 5 on two lossy lines 1 us apart, 0 of 2 at 10 us (**still missed**, section 8). The proofs of the book, the tracker and the exposure gate hold,
and the audit's other suites show no new failure ([regression.txt](regression.txt)). `agy` read the RTL and the model for three questions (can `ox_next` be in front of what is booked, can one heartbeat hide a gap, do RTL and model agree) and found no mistake.

### What it costs

One clock [post-route, run 49 against run 47]: 20,257 LUTs against 20,256, 13,191 flip-flops against 13,155. The 36 flip-flops are the 32 of `ox_next` and the 4 that count to 16.

| Build, default flow [post-route] | Run | Result | Before (section 9) |
|---|---|---|---|
| One clock, 156.25 MHz | 49 | +0.278 ns | +0.454 |
| The same netlist at 200 / 222 / 250 MHz | 49 | +0.077 / -0.325 (**missed**) / -0.763 (**missed**) ns | +0.012 / -0.261 / -0.867 |
| Two clocks, 156.25 / 250 MHz | 50 | +0.243 / -1.056 (**missed**) ns | +0.096 / -1.049 |
| Two receive lines, 156.25 MHz | 51 | -0.863 ns (**missed**, 392 of 85,253 endpoints) | -0.328 (missed) |

**Two receive lines miss 156.25 MHz, and by more than before.** The path is the one of runs 42 and 48, from the number of a message in a line's framer through the arbiter into that line's hold FIFO, and 88 % of it is routing. The fix does not touch it. Five builds of nearly the same two-line design gave +0.017, -0.055, +0.098, -0.328 and -0.863 ns. Another placement may meet it, as run 45 did, but that is no margin. A register in the comparison of the numbers should help and would cost a cycle with `AB=1` [estimate, not tried]. It has to be done before `AB=1` can be counted on.
With one clock from 200 MHz on, and with two clocks, the limit is the choice between the four places of the order table, as since fix 3.

### Limits

- Two late heartbeats that both say `ox_next`, or one that is 16 used packets late, still hide a gap until the exchange's next packet that is not late.
- `ox_next` waits for the queue of answers to run empty. The shortest answer that is booked takes 3.25 cycles on the wire against 3 in the tracker, so the queue does run empty, but in a full stream `ox_next` moves in larger steps than packets.
- Finding 28 of the audit, which came in with the same merge, is open: with two clocks the second read of a replace opens the port of the order table while the word in front of it may move. No wrong result is shown, but the reason given for a waiver is wrong. It needs a check in the routed netlist and is a step of its own.

## 11. Two receive lines: a read of the hold FIFO no longer addresses its memory (limit of section 8, 2026-12-28)

**The problem.** With `AB` = 1 the design missed 156.25 MHz by 0.863 ns (run 51). In one cycle the number of a message went from its line through the 64-bit compare in the arbiter, came back as "taken", chose the address of the hold FIFO's memory, and the word read there went into the head register.
Even without the memory the way behind the arbiter was too long: the compare of the write pointer with the chosen address alone missed by 0.704 ns (`syn/runs/52-second-word-two-lines/arbiter_paths.txt`).

**The change.** `rtl/mdp_pkt_fifo.sv` keeps the two oldest words in registers. The third one is read ahead, from an address that is a register. "Taken" only chooses between words that are there already, and every compare of pointers is done without it.

| | Two words in registers (built) | A register in the compare of the numbers | A block RAM for the queue |
|---|---|---|---|
| Latency with two lines | none added | one cycle | one cycle, or the same two registers |
| Risk | forwarding into two registers instead of one | "taken" is a cycle old: a copy that has just become old could be handed over twice | write and read of one place in one cycle |
| Area | about one word of flops per FIFO | about 130 flops [estimate] | fewer LUTs, 6 RAMB36 per line [estimate] |

### Targets, set before the official builds

| Target | Result |
|---|---|
| 1. Two lines meet 156.25 MHz, in the default flow and in three other placements of the same netlist (a fourth was added) | **met** [post-route, `syn/runs/52-second-word-two-lines`]: +0.034 ns, 0 of 87,137 endpoints failing. Other placements: Explore +0.024, ExtraTimingOpt +0.130, ExtraNetDelay_high +0.128, AltSpreadLogic_high +0.011 ns |
| 2. No cycle more on any path of an order | **met** [sim]: every latency that the pipeline tests record is the same, 4 cycles = 25.6 ns for a message alone in its packet |
| 3. No block RAM more | **met** [post-route]: 45 RAMB36 + 1 RAMB18 |
| 4. Every planted fault is caught | **met** [sim, formal]: 850 faults in all suites, 844 caught, 6 change nothing. The proofs find 63 of 63 |
| 5. One clock still meets 156.25 MHz | **met** [post-route, `syn/runs/53-second-word`]: +0.357 ns |

**What limits now.** In four of the five placements the limit is the reset net: one flop with 5,780 loads, no logic, 97 % wire in the default flow. In the fifth it is the write address of line B's memory, one wire as well. The router stops as soon as a net fits, so slacks just above 0 say little about reserve. Without the paths from the reset flop the default build has +0.274 ns, and the way through the arbiter, which missed by 0.863 ns, now has +0.578 ns at its worst (11 levels, ending in the enable of line A's head register).

### Attempts to break it

| Doubt | Test | Outcome |
|---|---|---|
| A word is lost, doubled or stale when words are written and read in the same cycle, or taken back by a damaged packet | proof for any length of time at both sizes that are built, and at 8 places (`make -C formal check`) | holds; the case "the third word comes while the first one goes" is reached |
| The proof and the RTL share a mistake | every state of the 128 places with every input against a reference written from the rule (`make itch-hold-states`) | 25,758,720 steps right |
| A register whose word is not stored is relied on | `test_every_step` now puts junk into such registers | right |
| Something else broke | the 20 cocotb suites, ITCH-lite, replay tools, lint; replays; two lossy lines | all pass; 92 of 92 bit-exact in RTL and C++; 5 of 5 at 1 us, 0 of 2 at 10 us (**still missed**, section 8) |
| | the audit's 19 benches with this RTL, and that of the receiver again after the merge | no new failure; the strict xfails of the findings that are open fail as before. The proofs of `tests/trigger` were not repeated: `mdp_itch_book.sv` has not changed |
| Old and new FIFO differ in a way that no rule names | the audit put both side by side (`make -C tests/hold check faults paths`), run again for this record | no port differs in any cycle, at every size that is built |

`agy` read the FIFO for three questions (can a register differ from its place in the memory, also after an abort; can a compare match the wrong word when the FIFO is full or has wrapped; does "taken" reach an address) and found no case.

### What it costs

| Build, default flow [post-route] | Run | Slack, ns | Before (section 10) | LUTs | Flip-flops |
|---|---|---|---|---|---|
| Two receive lines, 156.25 MHz | 52 | +0.034 | -0.863 (**missed**) | 27,459, before 26,607 | 16,375, before 15,502 |
| One clock, 156.25 MHz | 53 | +0.357 | +0.278 | 20,765, before 20,257 | 13,566, before 13,191 |
| The same netlist at 200 / 222 / 250 MHz | 53 | +0.002 / -0.506 (**missed**) / -0.895 (**missed**) | +0.077 / -0.325 (**missed**) / -0.763 (**missed**) | | |
| Two clocks, 156.25 / 250 MHz | 54 | +0.112 / -1.026 (**missed**) | +0.243 / -1.056 (**missed**) | 21,725, before 21,292 | 13,724, before 13,348 |

### Limits

- Finding 29 of the audit, which came in with the merge, is open: behind a packet of the exchange with too high a number, one late heartbeat can again take `ox_gap` back although an answer is missing. So two sentences of section 10 promise too much. The change here does not touch it.
- **156.25 MHz with two lines is met, but with little reserve**: +0.011 to +0.130 ns over five placements, out of context, without the rest of a chip around it. The next step would be a second reset flop for the book, or a reset on a clock buffer [not tried].
- "Explore" starts with the placement of the default flow, so it is not much of a second opinion. AltSpreadLogic_high was added for that reason, before its result was known.
- The depth is the same, so two lines 10 us apart still lose messages (section 8). `AB` = 1 together with two clocks passes in simulation and still has no constraints for Vivado.

## 12. Two receive lines: a number that does not continue its line needs a second witness (audit findings 16, 17 and 18; 2026-12-29)

**The problem.** Each line's framer decided alone whether to believe the number of a packet. Up to 127 messages ahead it believed everything, so one wrong number on line A replaced what a perfect line B had brought (finding 18). From 128 on it believed nothing, so an intact
packet was thrown away (finding 16). And what both lines had lost was only counted with the next message, not with a heartbeat (finding 17).

**A fourth case, found before the change** [simulation, RTL of 93a0798, `tests/lines/build/two/lines number <2^64 - j> <pause> 0`]: a number that is too **low**. A packet of 5 messages that says 1 to 4 too little looks like a partial repeat, and its tail was used under
the wrong numbers. In 8 of 8 cases (j = 1 to 4, pauses of 40 and 1,000 cycles) 1 or 2 messages of a perfect line B never reach the book, and `cnt_gap` and `cnt_ab_lost` stay 0. j = 5, 6 and 100 do no harm.

### Targets, set before the work

1. Line B perfect, one packet of line A with a wrong number: nothing of line B is missing, repeated or altered. For 1 to 127 too high, 128 and more, 1 to 6 too low, heartbeats, and pauses of 40 and 1,000 cycles.
2. No intact message is missing behind an outage: 0 in the audit's 40 random runs (`make -C tests/lines check`), where 1,340 were.
3. What both lines have lost is in `cnt_gap` and `cnt_ab_lost` after one heartbeat on each line, without a further message; with one line dead, after two heartbeats of the other one.
4. A packet that continues its line costs no cycle more: 4 cycles = 25.6 ns for a message alone in its packet.
5. With `AB` = 0 every rule and every latency stays as it is.
6. Two lines still meet 156.25 MHz in the default Vivado flow, without a block RAM more.
7. Every planted fault is caught or shown to change nothing.

### The change

A packet that starts exactly where its line has got to is used at once, as before. Any other one that brings something new is **in doubt**. It is stored in the hold FIFO like the rest, each of its words with a tag, and somebody else has to confirm its number:
the next packet of its own line, or the other line. `rtl/mdp_ab_trust.sv` (new) keeps what is known about each tag, `rtl/mdp_ab_arb.sv` neither uses an undecided word nor takes it as a sign that the line is ahead. The rules in full: [ITCH50.md](ITCH50.md#two-receive-lines).

| | Tags beside the queue (built) | A second buffer in front of the queue | The arbiter alone decides, by comparing the lines |
|---|---|---|---|
| Packet that continues its line | no cycle more | no cycle more, or one for the choice between the two buffers | no cycle more |
| Packet behind a loss | waits for the next packet of its line or for the other line | the same | waits for the other line; with one line dead it needs a time limit, and that is a guess |
| Several in doubt in a row | seven per line, 3 bits per word | one buffer each | no limit |
| Area | about 2,700 LUTs, 900 flip-flops [post-route] | a packet of up to 1,500 bytes each: block RAM [estimate] | the least [estimate] |

### Results against the targets

| Target | Result |
|---|---|
| 1. One wrong number on line A, line B perfect | **met** [sim]: 310 wrong numbers in `tests/lines` (1 to 127, 128 and more, too low by 1 to 7, 25 to 32 and 100, and heartbeats; pauses of 40 and 1,000 cycles): none does harm. `test_one_wrong_number` asks for the same with one and two core clocks. The target is about a line that is wrong once and loses nothing; for one that also loses packets see the limits |
| 2. Nothing intact missing behind an outage, in the audit's 40 random runs | **missed: 3 of 597,834 messages, in one of the 40 runs**, where 1,340 were missing before. The packet is the last one that is sent: nothing comes behind it that could confirm it. With the heartbeat that a feed sends after a second of silence 40 of 40 are clean, and so are 120 of 120 runs with new seeds. That heartbeat is an addition to the audit's traffic, so it does not count for the target; the original runs stay in the bench as a strict xfail |
| 3. A loss on both lines is counted after one heartbeat per line, or two with one line dead | **met** [sim]: `test_heartbeat_reports_a_loss`, `tests/lines` |
| 4. A packet that continues its line costs no cycle more | **met** [sim]: 4 cycles = 25.6 ns, and every latency that the pipeline tests record is the same |
| 5. `AB` = 0 as before | **met** [formal]: framer of 34f03d9 and today's with `WITNESS` = 0 are equivalent, 2,310 of 2,310 points; with a planted difference the same check fails |
| 6. Two lines meet 156.25 MHz in the default flow, no block RAM more | **met** [post-route, `syn/runs/55-second-witness-two-lines`]: +0.098 ns, 0 of 95,963 endpoints failing; 45 RAMB36 + 1 RAMB18 |
| 7. Every planted fault caught or shown to change nothing | **met** [sim, formal]: 882 faults in all suites, 877 caught, 5 change nothing; 68 of them are about two lines. The proofs find 70 of 70. At first five of the new faults survived, see below |

### Found on the way

| Hole | How it was found | Now |
|---|---|---|
| A number that is too low, inside the packet in doubt, was confirmed by any later packet | new random traffic in which line A loses packets **and** gives wrong numbers (`tests/lines`, mode `liar`) | such a packet is confirmed only by one that fits exactly |
| A number just below 2^64 wraps around when the messages of the packet are added, and looked like an old one | `agy`, reading the framer | numbers of 2^63 and more are never used and decide nothing |
| The arbiter's verdict could come one cycle after the line's own and turn it round | own review, then a test (`test_trust.py`) | a packet has one verdict |
| A new number in a heartbeat took over the waiting time of an older one | own review, then the arbiter's model | it has to be said twice itself |
| `cnt_ab_miss` counted a hole twice when a packet in doubt was repeated | the pipeline test's receiver model | counted once |

**Holes in the tests, not in the design.** Planted faults showed what no test had asked: a line that dies *after* it was heard, both lines behind the same loss with nothing behind it, a stray packet on the only live line, tags of packets that found no room in the queue, and the same text under two numbers, which is
just what a wrong number looks like. Each has a test now (`test_ab.py`, `test_trust.py`, `test_arb.py`), and the design was right in all of them. Two more faults had only been caught by the luck of one random sequence; they have cases of their own now. One pattern had come to hit a second place in the framer, and two hit none any more.

### Attempts to break it

| Doubt | Test | Outcome |
|---|---|---|
| Line A loses packets and gives wrong numbers, line B is perfect | `lines liar`, wrong numbers that line A itself contradicts: 120 random runs, 10,246 wrong numbers [sim] | 0 of 1,890,080 messages missing or wrong |
| The same without a restriction: the wrong number may also point into what line A has just lost, where line A alone looks consistent | 60 runs [sim] | **50 clean.** 21 of 947,770 messages missing, 10 wrong, although line B was perfect. See the limits |
| The arbiter loses, doubles or reorders a message, or trusts a word without a reason | proof for any length of time (`make -C formal check`) | holds; all 12 situations are reached |
| Something else broke | the 21 cocotb suites, ITCH-lite, replay tools, lint; replays | all pass, every latency as before; 92 of 92 bit-exact in RTL and C++ |
| Lines that lose 1 % each | replays with two lines, 1 us apart | 5 of 5 give every result of the feed without losses; the control without a wait fails. 0 of 2 at 10 us (**still missed**, section 8), with the same 152 and 38 messages lost as before |
| The rest of the audit's benches | `answers`, `cut`, `epoch`, `hold`, `l2`, `mold`, `question`, `random`, `receiver`, `reset`, `restart`, `send`, `settings`, `shared`, `track`, and the planted faults of six of them and of `lines`. Not repeated: `trigger`, because the book has not changed, and the research benches `gaps`, `moonshot` and `stall` | no new failure but one: with two lines, `tests/restart` ended two of its 24 random runs with a last packet that nothing confirmed, the first limit below. Its random traffic now ends with a heartbeat on each line and passes; the traffic as it was stays as a strict xfail |

`agy` was asked about three more things: whether a tag can be given out again while words with it are in the queue (no case found), whether a line can stay ahead for ever (none), and whether a head can stay in doubt for ever (yes, see the first limit).

### What it costs

| Build, default flow [post-route] | Run | Slack, ns | Before (section 11) | LUTs | Flip-flops |
|---|---|---|---|---|---|
| Two receive lines, 156.25 MHz | 55 | +0.098 | +0.034 | 30,182, before 27,459 | 17,286, before 16,375 |
| One clock, 156.25 MHz | 56 | +0.497 | +0.357 | 20,772, before 20,765 | 13,566, as before |
| The same netlist at 200 / 222 / 250 MHz | 56 | -0.075 (**missed**) / -0.606 (**missed**) / -0.836 (**missed**) | +0.002 / -0.506 (**missed**) / -0.895 (**missed**) | | |
| Two clocks, 156.25 / 250 MHz | 57 | +0.112 / -1.026 (**missed**) | +0.112 / -1.026 (**missed**) | 21,725, before 21,725 | 13,724, before 13,724 |

The better slack with two lines is no merit of the change: it lies within the spread of placements, and the limit is the same reset net as before (one flop, no logic, 96.5 % wire). With one line the RTL is equivalent, so the differences there show how much a placement decides: **200 MHz, met by 0.002 ns before, is now missed by 0.075 ns.**

### Limits

- **Two wrong numbers in a row on one line count as two witnesses if the second one is larger, and this is worse than before the change.** A perfect other line is then silenced until a reset, the damage of finding 8. The audit found it while these results were being written (finding 37 on branch `audit/wt2`,
  commit 8134d21) [sim]: 1,829 of 4,096 pairs of one flipped bit each do it, 493 did before. It has not been run again here, but the framer says the same: any next number behind the one in doubt confirms it. The random traffic above (`liar`) never sends two wrong packets in a row, so no test here could see it.
  Target 1 asks for one wrong packet and stays met. **Fixed since, see section 13.** The same commit has four smaller holes (33 to 36).
- The audit also says (finding 32) that one of the 5 faults counted above as changing nothing, the high bits of the latency sum, does change it if the MAC stands still for 17 ms.
- **The last packet behind a loss waits.** Until the next packet or heartbeat of its line, or until the other line brings its messages. A feed that goes quiet sends a heartbeat about once a second, so an order can come that much later. Finding 16 is therefore fixed but for this case.
- **A line that loses packets and also gives a wrong number can still do harm, even if line B is perfect**: if the number points into what line A has just lost, the next packet of line A fits behind it, and nothing on line A says that it was wrong. The 10 of 60 runs above come from this traffic; only a compare of the contents with line B could tell. Not built: line B's copy may come later, and waiting for it would cost every packet behind a loss.
- A line that repeats a part of its earlier messages can contradict itself. Then intact packets are thrown away: 16 messages in the random pipeline tests, 0 with such packets left out.
- At most seven packets per line can be in doubt; the next one is not used, and counts in `cnt_ab_wrong_a/b`.
- With one line (`AB` = 0) a wrong number less than 128 ahead is still believed (section 5). Findings 12 and 19 stay open.

## 13. Two receive lines: two wrong numbers in a row are no longer two witnesses (audit finding 37; 2026-12-29)

**The problem.** A packet in doubt was confirmed by any later number on its line, however far behind. So two packets in a row with wrong numbers that have nothing to do with each other confirmed each other as soon as the second one was larger, and a perfect other line was silenced
until a reset. Measured again before the change [simulation, `tests/witness`, RTL of 8ec423a]: of all 4,096 pairs with one flipped bit in each number 1,829 silence the design; with the RTL before section 12 (93a0798) it was 493.

### Targets, set before the work

1. Line B perfect, two packets of line A in a row that say 1,000 and 5,000, or 10^12 and 2 x 10^12 too much: nothing is missing. Of the 4,096 pairs of flipped bits no more than 70 do harm, which is what the audit's idea reaches (a witness has to start less than 128 behind the packet in doubt).
2. That idea throws away an intact packet between two losses if the second loss is 128 messages or more, which is a part of finding 16 again. Here such a packet must be used, also if the other line is dead: 0 messages missing in every short history with losses only, large losses included.
3. One wrong number does no more harm than before the change: 106 of 35,328 histories with a perfect line B, 4,392 of 141,312 if line B loses a packet too (`witness lie 4 2 0` and `4 2 1`).
4. A packet that continues its line costs no cycle more, and a packet in doubt that the next one confirms from less than 128 behind is decided in the same cycle as before.
5. With `AB` = 0 the framer is equivalent to the one before.
6. Two lines meet 156.25 MHz in the default Vivado flow, without a block RAM more.
7. Every planted fault is caught or shown to change nothing.

### The change

| Where the next packet starts, seen from the end of the packet in doubt | Before | Now |
|---|---|---|
| exactly there, or 1 to 127 messages behind | right | right, in the same cycle as before |
| 128 or more behind | right: **that is finding 37** | nothing is decided. The packet waits, and the next one is in doubt now |
| in front | wrong | wrong. And the new packet is compared with the newest one that waits, by the same rules |

All packets that wait share one verdict, because the numbers of a line go up: what proves a later one right proves those in front of it. A heartbeat that is said twice counts as proof too. In hardware that is one more number per line, the end of the newest packet that waits
(`prev_q`), and one more bit per tag in `mdp_ab_trust`.

| | Packets wait (built) | The audit's idea: a witness less than 128 behind, else thrown away | Compare the text with line B |
|---|---|---|---|
| Two wrong numbers that have nothing to do with each other | no harm | no harm | no harm |
| Intact packet between two outages of 128 messages and more | used | **thrown away**, also if line B is dead | used, if line B lives |
| Latency of a packet that continues its line | none | none | none; for one behind a loss line B's delay |
| Area | one 64-bit number, two counts and two compares per line | one flop per line | a store for the texts |

**A hole in the first draft, found by its own new test.** `test_two_wrong_numbers` failed for the numbers 1 and 2^62 too high. The packet that is only 1 too high waited, the second one was found out by the third, and the third, right one started just behind the end of the first: so the first one was
believed. With line B perfect up to 2 messages were missing or came under the wrong number [simulation]. But line A had brought two messages in between. If the first number were right, the third packet would have to start at least 2 further on. So the framer now counts the messages that came
under other numbers (`since_q`, and `wild_n_q` for numbers of 2^63 and more, which had the same hole), and a packet that starts closer than that contradicts. The counts stop at 128, and a packet that comes twice counts once.

### Results against the targets

| Target | Result |
|---|---|
| 1. Two wrong numbers in a row on line A, line B perfect | **met** [sim]: 1,000 and 5,000, or 10^12 and 2 x 10^12 too much: nothing is missing. Of the 4,096 pairs of flipped bits 70 do harm, 69 of them silence the design |
| 2. An intact packet between two large losses is used, also with line B dead | **met** [sim]: 170,292 histories of 5 packets with outages of 130 messages and 202,752 with small losses only: nothing that came intact is missing |
| 3. One wrong number does no more harm than before | **missed next to long outages** [sim]: a number that is too low throws away up to 7 packets that wait, before none (audit finding 40, see the limits). With short losses only it is the same as before: 106 of 35,328, and 4,392 of 141,312 if line B loses a packet too |
| 4. No cycle more | **met** [sim]: 4 cycles for a packet that continues its line, and every latency that the pipeline tests record is the same. Behind a packet that waits it can be far more, see finding 41 in the limits |
| 5. `AB` = 0 as before | **met** [formal]: the framers of 33f5fef and of today with `WITNESS` = 0 are equivalent, 2,310 of 2,310 points; with a planted difference the same check fails |
| 6. Two lines meet 156.25 MHz in the default flow, no block RAM more | **met** [post-route, `syn/runs/58-two-wrong-two-lines`]: +0.070 ns, 0 of 96,484 endpoints failing; 45 RAMB36 + 1 RAMB18 |
| 7. Every planted fault caught or shown to change nothing | **met** [sim, formal]: 909 faults in all suites, 903 caught, 6 change nothing; 95 of them are about two lines. `tests/witness` notices 27 of 27. At first four of the new faults survived, see below |

### Attempts to break it

| Doubt | Test | Outcome |
|---|---|---|
| Other pairs of wrong numbers still do harm | `witness two`: line B perfect, 28 x 28 distances from -6 to 2^63, packets of 0, 2 and 3 messages, six timings. What may do harm was written down before the first run [sim] | 42,336 histories, 3,813 with harm, and every one is of the two kinds that look right on line A alone, see the limits. The RTL before the second witness (93a0798): 20,034, of them 12,262 of other kinds |
| The verdict comes late, for the wrong packet, or never | `test_messages_in_between`: eleven sequences on one line with the other one dead, results written down by hand; `test_packets_between_long_outages`, up to six packets that wait; `test_trust.py` against a list of packets | pass, with one and two core clocks |
| Packets wait for something that never comes | proof for any length of time (`make -C formal check`, `a_wait`): while packets wait there is a number that the next one is compared with | holds |
| Something else broke | 284 cocotb tests, ITCH-lite, replay tools, lint, all proofs; the audit's benches `witness` and `lines` | all pass; findings 33 to 36 are still there, as strict xfails |
| Replays | 92 windows and bursts with one line; 5 with two lines that lose 1 % each, 1 us apart; 2 at 10 us [sim] | 92 of 92 bit-exact in RTL and C++; 5 of 5 give every result of the feed without losses, the control without a wait fails; 0 of 2 at 10 us (**still missed**, section 8), with the same 38 and 152 messages lost as before |

**What the planted faults showed.** Four of the 95 faults about two lines survived at first. No test had asked what happens if the packet behind the first proof is wrong too, if a packet starts just behind one that waits, or if two stray packets are followed by the line where it was. Each has a sequence in
`test_messages_in_between` now, and the design was right in all of them. A fifth changes nothing: it leaves a bit in `chain` that nobody reads any more, proved by induction on both versions side by side [formal].

`agy` was asked for the independent review and gave none: its quota is used up until 2027-01-04. **So nobody but the author of the change has read it.**

### What it costs

| Build, default flow [post-route] | Run | Slack, ns | Before (section 12) | LUTs | Flip-flops |
|---|---|---|---|---|---|
| Two receive lines, 156.25 MHz | 58 | +0.070 | +0.098 | 30,823, before 30,182 | 17,474, before 17,286 |
| One clock, 156.25 MHz | 59 | +0.497 | +0.497 | 20,772, before 20,772 | 13,566, before 13,566 |
| The same netlist at 200 / 222 / 250 MHz | 59 | -0.075 (**missed**) / -0.606 (**missed**) / -0.836 (**missed**) | the same | | |
| Two clocks, 156.25 / 250 MHz | 60 | +0.112 / -1.026 (**missed**) | +0.112 / -1.026 (**missed**) | 21,725, before 21,725 | 13,724, before 13,724 |

With two lines the reserve is small: +0.070 ns, within the spread of placements (+0.011 to +0.130 ns for run 52). The limit is the reset net, one flop without logic, and not the new comparisons. With one line the three slacks of the sweep and the area have not moved, as the equivalence proof says.

### Limits

- **This fix has brought three new faults.** The audit found them on 0146eb7 the same day (branch `audit/wt2`, 7ee1898, not merged here yet), and `make -C tests/putoff check` of that commit shows all three on the RTL of this tree as well [sim]. They are open, and the next thing to fix:
  - **41, the one that matters most: an order can wait for the next packet although both lines have brought its message.** The arbiter sees only the first word of each line. If that is a packet that waits, the message behind it is hidden: 20,027 cycles (128 us) in the test, before 70. It needs no wrong number, only a long
    outage on both lines and one packet from the middle of it on one of them. Nothing is lost, and no counter shows it.
  - 40: one wrong number that is too low throws away every packet that waits, up to 7. Before none. It takes a line B that does not bring them.
  - 42: a second copy of a packet that waits, behind the next packet, throws both away if line B is dead. Before none.
  - Why they were missed: the tests of this section had long outages with losses only and wrong numbers without long outages, never both, and they looked at what is missing, not at how long it waits.
- **Two wrong numbers in a row still silence a perfect line B if they fit each other**: the second one starts 0 to 127 messages behind the end of the first. Line A alone then looks like a line that has lost something, and the arbiter believes it once line B has been silent for `cfg_ab_hold`. The same, with less harm, if
  the second number says exactly where line A had got to. In both cases only a compare with line B's text could tell, as in finding 33.
- **A packet between two large losses waits longer than before**: until two packets follow each other, or a heartbeat says the same number twice, or the other line brings its messages. Before, the next packet decided, whatever its number was.
- Packets that wait hold a tag each. A line that loses 128 messages and more again and again runs out of its seven tags sooner than before (finding 35, open).
- A packet that is late by 128 messages or more, and comes just behind the end of one that waits, contradicts it. Lines that change the order of packets over such a distance are not covered by a test.
- If one of two wrong numbers comes with the loss of the right packets next to it, finding 33 holds as before. Findings 33 to 36 stay open.

## 14. Two receive lines: packets that wait are neither thrown away by one low number nor in the way of the ones behind them (audit findings 40 to 44; 2026-12-29)

**The problem.** The fix of section 13 lets a packet wait if the next one of its line is 128 messages or more behind it. That has brought faults which the RTL before it (b1c2464) did not have: one number that is too low, a second copy, or a packet that comes late throws away everything that waits (40, 42, 44);
a packet that waits hides the one behind it from the arbiter, so an order can wait for the next packet although both lines have brought its message (41); and a wrong number that says the place where the line stood before its outages is believed at once, so messages are used twice (43).

### Targets, set before the work

"Before" is b1c2464, the RTL without packets that wait. The numbers in brackets are those of 0146eb7, from the audit.

1. Finding 41: with losses only, no message that both lines have brought is used later than before by more than `cfg_ab_hold` + 20 cycles: 0 in the audit's 3,600 random histories (3) and in 18,000 with other seeds (15). The order of its directed test leaves within 80 cycles (20,027; before 70).
2. Finding 40: one wrong number costs no intact packet that waits. With line B dead none of 17,128 histories misses more than before (28), and in the directed test 0 of the k = 1 to 6 packets that wait are thrown away (2 to 7).
3. Finding 42: a second copy costs nothing: none of 388 histories with line B dead misses more than before (36).
4. Finding 43: no message is used twice in its directed history, with line B silent up to 264. Finding 44: a packet that is late by an outage costs no more than before.
5. Section 13 keeps what it has reached: of the 4,096 pairs of flipped bits no more than 70 do harm, of the 42,336 pairs of wrong numbers no more than 3,813, of the single wrong numbers no more than 106 of 35,328, and 4,392 of 141,312 if line B loses a packet too; with losses only nothing is missing.
6. While nothing waits, every packet is decided in the same cycle as today, and one that continues its line costs no cycle. With `AB` = 0 the framer is equivalent to the one before.
7. Two lines meet 156.25 MHz in the default Vivado flow, without a block RAM more.
8. Every planted fault is caught or shown to change nothing.

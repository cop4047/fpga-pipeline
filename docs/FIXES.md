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

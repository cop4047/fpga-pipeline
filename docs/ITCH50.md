# ITCH 5.0 support — scope and design decisions

Status: **steps 1 to 5 done** (RTL complete and verified in simulation, real messages replayed; Vivado timing in
[TIMING_LOG.md](TIMING_LOG.md)). The numbers of today are in the [README](../README.md); this file has the rules and the reasons. Step 1: Python model `model/itch50.py`, vector generator,
C++ port `baseline/cpu_itch50.cpp` (bit-exact, sanitizer-clean). Step 2: RTL framer
`rtl/mdp_itch_frame.sv` + `rtl/mdp_itch_unit.sv`, verified against the model (see
"Framer" below). Step 3: book, top level and full-pipeline regression (see "Book and pipeline" below). Step 4 (timestamps, CDC): see PTP_CDC.md. This replaces "ITCH-lite" (fixed 16-byte
messages) with the real Nasdaq TotalView-ITCH 5.0 message layouts carried in
MoldUDP64, the way the feed is actually delivered. Layouts below were checked
against Nasdaq's specifications (ITCH 5.0 and MoldUDP64).

## Transport

```
Ethernet 14 | IPv4 20 | UDP 8 | MoldUDP64 header 20 | message blocks ...
                                  session[10] seq[8] count[2]   (all big-endian)
message block = length[2] + message[length]     (blocks are packed back-to-back)
```

- MoldUDP64 payload starts at byte 42; the first message block at byte 62.
  62 mod 8 = 6, and every message after it starts at an arbitrary byte offset.
- `count = 0` is a heartbeat, `count = 0xFFFF` is end of session. Neither carries
  messages; both carry the next expected sequence number.
- Gap handling: the design tracks the expected sequence number, which is 1 after a reset. On a gap it
  raises a counter and flag (one line cannot recover; a real system requests a
  retransmission out of band, or listens to the second line, see [Two receive lines](#two-receive-lines)). Duplicates (seq below expected) are skipped.
- With one line, a packet that starts 128 or more messages ahead (`FAR_W` = 7) is not used and counts in `cnt_far`, until the next packet agrees with it: it starts at the
  number behind the first one's last message, or fewer than 128 further, and has a message. So one wrong number costs nothing, and a real loss that long costs one more packet.
  Why, and what it does not catch: [FIXES.md](FIXES.md), 5. With two lines the rule is another one, see below.
- Damaged frames: the MAC reports a wrong checksum or a line error on `s_tuser`, together with
  the last beat. Such a frame counts as never received; see [Damaged frames](#damaged-frames).

### Two receive lines

`AB` = 1. Line A comes in on `s_*` with `clk_a`, line B on `sb_*` with `clk_b`; both carry the same messages under the same numbers. Each has a crossing to `clk`, a framer and a hold FIFO of its own, and what is above holds for each line by itself, apart from the
rule for packets that are ahead. In its place:

- A packet that starts exactly where its line has got to is used at once. Any other one that brings something new is **in doubt**: its number may be wrong, and one wrong number must not cost what the other line brings.
  It waits in the hold FIFO, up to seven packets per line, until somebody decides:
  - the next packet of its line: right if that one starts at the end of the packet in doubt, or fewer than 128 messages behind it (2^`FAR_W`), wrong if it starts in front of that end. If the packet in doubt repeats a part of what the line has shown, only an exact fit counts;
  - if the next packet starts 128 or more behind it, that proves nothing: there may have been a long outage, or that number is wrong too. The packet in doubt goes on waiting, and the packets behind decide about it by the same rules. All packets that wait like this
    get one verdict, and what proves a later packet right proves them too. A heartbeat that is said twice also does;
  - messages that came in between under a wrong number count: a later packet that starts closer behind the one in doubt than there have been messages since contradicts it;
  - the other line, if it is in doubt about the same message with the same content, or if it is ahead for certain and has waited `cfg_ab_hold` cycles.
- A wrong packet is thrown away and counts in `cnt_ab_wrong_a/b`. So does one that finds no place among the seven, or has a number of 2^63 or more. `cnt_far` only counts how many started 128 or more ahead.
- A heartbeat that shows a loss is believed if both lines say the same, or if one line says it twice while the other one is not heard, and `cfg_ab_hold` cycles pass after that.
- So the last packet behind a loss is used when something comes behind it: at the latest the next heartbeat, unless the other line brings its messages first.

Behind that, `mdp_ab_arb` knows the number of the message that is due, 1 after a reset, and looks at the head of both hold FIFOs:

| Line A shows | Line B shows | What happens |
|---|---|---|
| the message that is due | anything | A's copy goes to the book |
| an older one, or nothing | the message that is due | B's copy goes to the book |
| an older one | | it is thrown away, one per cycle and line, also while the book does not take anything |
| one in doubt, not older | anything but the message that is due | A neither gives nor says that it is ahead, see above |
| a later one | nothing | A has lost the message that is due. Wait for B, at most `cfg_ab_hold` cycles since the last message, and less if A's queue fills up |
| a later one | a later one | nobody will bring it: go on with the smaller number, and add the distance to `cnt_ab_lost` |

- The wait counts only cycles in which one line is ahead and the other one is silent. While the other line works through old copies the clock stands still, because the missing message may be right behind them.
- Damaged packets count as lost on their line. A packet with the same messages cut differently is no special case, since messages are compared and not packets.
- `cnt_msg` counts messages that went to the book, `cnt_dup` every copy that did not, `cnt_gap` the holes that stayed. `cnt_ab_use_a/b` say which line was first, `cnt_ab_miss_a/b` how often each line had a hole, repaired or not.
- `cfg_ab_hold` has to be longer than the lines lie apart. 0 gives up at once. And no more than 144 messages can wait (2^(`MSGQ_AW` + 1) - 112): enough for 1 us at the open, not for 10 us.
- The latency counters start behind the crossing: 3 to 4 cycles are not in them.

Why it is built like this and what it does not do: [FIXES.md](FIXES.md), 8, 12 and 13.

## Messages handled by the book

All integers big-endian. Stock is 8 ASCII bytes, space padded. Price(4) is an
unsigned integer with 4 implied decimals ($12.3400 = 123400).

| Type | Len | Layout after the 11-byte common header (type[1] locate[2] tracking[2] timestamp[6]) | Effect |
|---|---|---|---|
| `A` Add | 36 | ref[8] side[1] shares[4] stock[8] price[4] | add order |
| `F` Add + MPID | 40 | as `A`, then attribution[4] | add order (attribution ignored) |
| `E` Executed | 31 | ref[8] shares[4] match[8] | reduce order by shares |
| `C` Executed with price | 36 | as `E`, printable[1] price[4] | reduce order (execution price ignored) |
| `X` Cancel | 23 | ref[8] shares[4] | reduce order by shares (partial cancel) |
| `D` Delete | 19 | ref[8] | remove order |
| `U` Replace | 35 | oldref[8] newref[8] shares[4] price[4] | remove old, add new on same side and symbol |
| `H` Trading Action | 25 | stock[8] state[1] reserved[1] reason[4] | does the stock trade? Changes no book, see [Trading halts](#trading-halts) |

Every other message type (`S`, `R`, `P`, `Q`, `I`, ...) is parsed for its
length, skipped, and counted as `ignored`. It is not an error. `H` is counted there as well, because it does not touch the book.

## Design decisions (and what they cost)

| Decision | Choice | Cost / limit |
|---|---|---|
| Symbols | Watchlist of `N_SYM` (8, parameter `SYM_W`) configured 8-byte stock names; an Add whose stock is not on the list is dropped `NOT_WATCHED` (counted, not an error). | Real use needs more symbols; the watchlist compare is a CAM-like block that grows with `N_SYM`. |
| Order reference | 64 bits, all of them compared. The low `ORD_AW` (12) bits pick one of 4,096 sets with places for four orders (`WAY_W` = 2), 16,384 in all; the next 12 bits, the key, pick the place. A reference that is not stored is `UNK_REF`. A new order is `COLLISION` if its set is full, or if another order of the set has the same key (so the same low 24 bits). | A refused order is missing from the book. In the eight windows of real messages of the report that is 0.4 % of the new orders, in eight others with the busiest funds 11.3 % [model]; until 2026-12-24, with one place per set, it was 35 % and 54 %. |
| Price window | One for each stock: 64 ticks from its own `cfg_base_px[32*i +: 32]`, tick size a parameter (default 100 = $0.01). Price not on a tick, or outside the window of its stock: `BAD_PRICE`. If a name is in the list twice, the window with the lower index counts. | It does not move: what the stock does outside its 64 prices is not seen. A new base price needs a reset, because the stored levels count from the old one. |
| Replace (`U`) | Looked up by old ref; side, symbol and remaining level come from the table; new price must be inside the window of that symbol. An unknown old ref is therefore the first reason (`UNK_REF`), before the price and the size; until 2026-12-27 it was the last of the three. If the new order cannot be stored, it is dropped with its reason, and the old one goes all the same: the exchange has cancelled it. | Two book updates per message: two pipeline slots instead of one. |
| Execute/Cancel above remaining | Clamped to remaining (as today). | Real feeds do not do this; it is a defensive rule and is listed as such. |
| Timestamps, locate, tracking, match numbers | Parsed, not used. | |
| Minimum block length | A block shorter than 12 bytes (the shortest real ITCH message) ends the packet and is counted as `trunc`. | Lets the framer assume at most one block starts per beat. A packet with tiny blocks is treated as malformed. |

## What was expected to change in the numbers (written before the RTL)

The 5-cycle tick-to-trade of ITCH-lite assumes a fixed 16-byte message aligned to two
beats. A real `A` message plus its 2-byte length is 38 bytes: the parser must see
about 5 beats of it before the decision is known, and the framer must cope with
messages starting at any byte offset and several messages per beat. **Expect the
cycle count to rise and the 200 MHz closure to need re-checking.** Whatever the
new numbers are, they replace the old ones in the README, with a new iteration
in the timing log. (Outcome: 7 cycles at first, 4 today.)

## Plan, in order

1. **Model and vectors (software only).** `model/itch50.py`: layouts, MoldUDP64
   framer, reference book with the rules above, constrained-random generator
   (including gaps, duplicates, heartbeats, ignored types, replaces, collisions,
   bad prices). Port to the C++ baseline; bit-exact check as today.
2. **RTL framer.** Byte-stream message extractor for variable-length, unaligned
   blocks at 64 bits per cycle. This is the hard part; tested alone first.
3. **Book changes.** 64-bit tagged order table, watchlist match, cancel and
   replace paths, new drop reasons.
4. **Regression, mutation, lint, sweep.** New mutants for the new logic; rerun
   the timing sweep; update README and the timing log.
5. **Real data (optional).** Convert a real Nasdaq sample file (length-prefixed
   messages) into MoldUDP64 frames and replay it through model, C++ and RTL.
   Only claim "real ITCH data" if this step is done.

## Framer (step 2): what was built and how it was checked

`mdp_itch_frame` takes the 64-bit AXI-Stream (with `tkeep`), checks the headers, tracks
MoldUDP64 sequence numbers and hands over one complete ITCH message per cycle
(`m_valid`, `m_len`, `m_data` = first 40 bytes in network order, byte 0 at the top).
A message may only be used once `m_commit` has said that its frame is intact; `m_abort` says that it is not.

How it works:

- A small tracker follows the 2-byte length prefixes. It keeps one number, the distance
  to the end of the newest block (which is also the start of the next), reads each length
  with an 8:1 byte mux, and so finds every block boundary one beat at a time.
- Two `mdp_itch_unit` blocks take turns. Each rotates the current beat by the block's start
  lane, which puts every byte in its final lane, and writes it straight into the word it belongs
  to: the word in progress or the next one. All bytes are stored one cycle after their beat.
- A block is only reported when the tracker sees its last byte arrive. A truncated block
  therefore never completes and is dropped at the end of the frame.
- Sequence handling: a 64-bit expected-sequence register, a second one for the number that waits for a packet that agrees, a two-stage compare after beat 7,
  a count of leading messages to discard, and a gap/resync pulse. The registers move once per frame,
  two cycles after its last beat, and only if the frame was intact.

Checks (all against `model/itch50.py`):

| Check | Result |
|---|---|
| Messages (length + first 40 bytes) and 9 counters, 13 tests: directed, random, damaged frames, short frames in every order, numbers that are too high | pass |
| Rule for the sequence numbers, on its own (`make itch-seq-states`): with a window of 4 every state with every small packet, 1,824,768 steps; random 64-bit numbers | pass |
| Random traffic: 12,000 frames back to back with no idle cycles; 6,000 frames with heavy idle (30% of cycles) | pass |
| Mutation testing: 60 injected framer bugs | 59 killed; 1 equivalent (documented in `tb_itch/mutation_test.py`) |
| Verilator `-Wall` | clean |

Added latency: the message is presented **exactly 1 cycle after the beat that holds its last
byte**, for every start lane, message length and following traffic (`test_fixed_latency_all_lanes`,
and checked for every message of the random tests). An earlier version took 1 cycle for start lanes
3, 4 and 5 and 2 otherwise, because a word was only written once the beat after it had arrived.

One consequence: a 12 to 16-byte first block now ends in beat 9, the cycle in which the duplicate
count for its packet is still being stored, so block 0 uses the registered `seq < expected`
comparison directly (`test_duplicate_short_first_block`).

### Damaged frames

The Ethernet checksum is the last thing in a frame, so nobody can know earlier whether its messages are right. Until 2026-12-24 there was no input for the
MAC's verdict: a damaged message could fire an order and stayed in the book ([FIXES.md](FIXES.md)). The rule now:

> A frame with `s_tuser = 1` in its last beat changes nothing but `cnt_fcs`. The design behaves as if it had never arrived.

- **The messages wait in the hold FIFO** (`rtl/mdp_pkt_fifo.sv`, 128 places) until the last beat has come. A good frame releases them all at once, a damaged one frees their places.
  Nothing has to be undone, because the book never sees them.
- **It looks like any lost packet.** If an intact copy comes next, it is accepted. If a later packet comes next, `cnt_gap` counts and the design goes on from there; a copy that comes after that is skipped as a duplicate.
- **What it costs is waiting.** A message waits for the end of its packet and for the messages in front of it, one cycle each, two for a replace. Alone in its packet it waits for nothing.
  In a full packet the first message waits up to 1.2 us.
- **What the MAC has to do**: raise `s_tuser` with `s_tlast` if anything was wrong with the frame, as [verilog-ethernet](https://github.com/alexforencich/verilog-ethernet) does. The input must be connected.
  Left open, synthesis would tie it to "always good", which is the old bug.
- 128 places are enough for every frame of up to 1,514 bytes: it holds at most 103 messages of the shortest legal length. A longer frame with more than 128 messages loses the rest of them, counted in `cnt_ovf`.

Timing: only as part of the whole design, see [TIMING_LOG.md](TIMING_LOG.md). There is no Fmax of the framer on its own.

## Book and pipeline (step 3): what was built and how it was checked

`rtl/mdp_itch_book.sv` applies the rules above, one framed message per cycle; `rtl/mdp_itch_top.sv`
wires framer -> hold FIFO -> book -> order FIFO -> `mdp_ouch_tx`. With two clocks a small asynchronous FIFO follows the hold FIFO.
The older `mdp_top` (ITCH-lite) and its transmitter `mdp_order_tx` are untouched so v1/v2 stay reproducible.

Book pipeline (cycle 0 = the cycle the message is accepted):

| Stage | Cycle | Work |
|---|---|---|
| accept | 0 | capture 36 bytes + length; read the order-table set for `ref[11:0]`, all four places |
| DX | 1 | decode type and length; side; 8-way 64-bit watchlist compare and price -> level (equality with the level-price table), both from 3-bit partial matches registered at accept; the order-table entry, picked by its 12-bit key, with the three messages ahead forwarded into it, and the 52-bit tag compare next to it; a free place for a new order; remaining - shares for execute and cancel; read the set of a replace's new reference |
| RD | 2 | the single accept/drop decision, in the model's priority order; level-RAM read; clamp an execute / cancel that exceeds the remaining shares; new best bid / ask, their sizes and the spread, from the cached best and second-best levels |
| WR | 3 | level RAM, occupancy bit, order table and cached levels written; price threshold, microprice test and risk gate -> order request (or risk reject) and top-of-book tap |

Every stage holds a different message, so one message is accepted per cycle. A replace is two steps (remove the old order, add
the new one) and takes two slots. Nothing stalls on a dependency; the newest value is forwarded instead (d = slots between the messages):

| Read | Written | Forwarded from |
|---|---|---|
| order table, issued at accept (second step of a replace: in DX) | end of WR | d = 1: result of RD; d = 2: WR; d = 3: copy of the last write (the block RAM returns old data if both hit one address). Forwarded are the entry, to a message about the same reference, and which places are in use, to every new order of the same set |
| level total and order count, RD | end of WR | d = 1: the values being written |
| best levels, sizes, spread, RD | end of WR | d = 1: the RD/WR registers |
| second-best level and size, RD | end of WR | d = 1: one of four candidates, each prepared in full and selected last |
| the touched side's four levels and its occupancy bits, RD (used in WR) | end of WR | d = 1: the values being written |

The four best levels per side are cached, the first three with their sizes. Removing the best moves the others up; the fifth is found by a
64-bit encoder in WR, on the one row that RD handed over, and a size is read from the level RAM when its level moves from fourth to third. So even "remove the best level"
works in every cycle, and no adder follows a RAM read or an encoder.

Decisions made while building it:

- The order table stores `ref[63:12]` as a tag, so a lookup is exact on all 64 bits. A new order whose reference is stored already is
  `DUP_REF`; one that finds no place, or its key in use, is `COLLISION`; a failed lookup is `UNK_REF`.
- The place is picked by 12 bits of the tag, not by all 52: two LUTs behind the block RAM instead of four. The full compare runs next to it and only
  decides whether the lookup counts. The price is the rule that no two orders of a set may share the key.
- Level totals are 46 bits wide (16,384 orders of 2^32 - 1 shares), so they never wrap. Until 2026-12-22 they were 32 bits
  and an Add could make a level look empty by wrapping its total to 0 (model, C++ and RTL agreed on that).
- Each level also has a count of its orders (`cnt_t`), moved through the caches together with the size. "This removal empties the level" is
  "a whole order goes and it was the only one", one LUT instead of a 46-bit compare. Both are the same because every order holds at
  least one share; a simulation assertion compares them on every update.
- Threshold and collar are one row of 2 x 64 bits per stock in distributed RAM: is this level at or below `cfg_buy_px`, is it inside the collar. WR only looks up the bit of the best ask. One walk
  over all levels of all stocks fills the rows, an addition and three comparisons per cycle, and goes on for ever. So a change is in force after at most two walks, 1,024 cycles plus a few (6.6 us) with 8 stocks;
  until 2026-12-27, with one setting for all, it was 128. Change them only while the book is idle.
- `TICK` is a synthesis parameter (100 here). Price to level: while the message is captured, the low 13 bits of each stock's
  base price are subtracted from the price, one short carry chain per stock. DX compares the difference with the 64 multiples of `TICK`, which are constants, and the upper bits with those of the base, plus one after a borrow.
  All stocks are worked out side by side and one is selected at the end, because the stock is known no earlier: from the name in DX, for a replace from the old order in RD. It is exact and has no divider. Until 2026-12-27 a table held the 64 prices of the one common window.
- On one clock the wire cannot outrun the book: the shortest block is 14 bytes (1.75 beats) for one slot, a replace 37 bytes (4.6 beats)
  for two. A `U` with a wrong length is dropped in one slot, otherwise a stream of short ones could. So the book works off a packet faster
  than the wire brings the next one, and a message waits only for the end of its own packet and for the messages in front of it. Until 2026-12-23 the
  book took 3 to 6 cycles per message and lost some in such bursts; see [LATENCY_REPORT.md](LATENCY_REPORT.md). With a slower core clock the hold FIFO
  can overflow; that is counted, never silent (tested).

Results (simulation, Icarus + cocotb, bit-exact against `model/itch50.py`):

| Check | Result |
|---|---|
| Book on its own (`make itch-book`) | 13 tests, one message offered in every cycle: 18,000 random messages that mostly depend on the ones just in front, every result checked in its exact cycle; emptying 64 levels one per cycle; exposure limit when a symbol fires every second cycle; replaces that cannot be stored; sets of the order table filled up and refilled (by hand); slots per message type; all 16,384 places of the order table and all 1,024 {symbol, side, level} totals in use, looked up, replaced, removed, and cleared by a reset; a level total one bit short of its full width; prices that differ from a level's price in a single bit; trading halts right in front of and behind the message that fires, with all 256 state bytes and every wrong bit of the name; resets of one to three cycles right behind every kind of message |
| Full-pipeline tests | 40 tests (some apply to one clock configuration only): directed trigger / drops / replace / width and boundary cases / base near 2^32 / duplicate watchlist names / threshold sweep / base-price sweep / book cycle counts / latency / burst and overload / line-rate bursts of 1,000 to 2,000 messages / damaged frames, also as the only cause of an order / largest frames back to back / microprice boundary / risk limits / live kill switch / OUCH field decode / order queue and overflow / densest order burst / a MAC that is not always ready, stands still, or keeps to the wire / kill switch behind such a MAC / short kill pulse / sequence numbers far too high / trading halts / latency histogram, plus constrained-random (3 seeds x 1,500 frames, about 24 k messages, 8 drop reasons all exercised) |
| Scoreboards | top-of-book events, drop reasons in order, exact bytes of every order frame, 13 counters; on one clock also the exact cycle in which the book takes each message |
| Mutation testing, book and risk gate | 154 injected bugs: 154 killed |
| Mutation testing, trading halts | 28 injected bugs: 28 killed |
| Mutation testing, forwarding paths and cached levels | 186 injected bugs: 186 killed |
| Mutation testing, OUCH transmitter, order queue and early start | 40 injected bugs: 40 killed |
| Mutation testing, framer | 60 injected bugs: 59 killed, 1 equivalent |
| Mutation testing, TX FIFO and its wiring | 30 injected bugs, the original one included: 30 killed |
| Mutation testing, hold FIFO and the way of the verdict to the book | 45 injected bugs, the original one included: 44 killed, 1 changes nothing |
| Verilator `-Wall` | clean |
| Yosys xc7 estimate (whole ITCH design, before the 5-cycle book and the signal) | about 4,300 LUT, 3,000 FF, 3 x RAMB36 + 1 x RAMB18, 116 distributed-RAM cells (estimate only) |
| **Tick-to-trade, idle pipeline (simulated)** | **4 cycles = 25.6 ns at 156.25 MHz** to the first beat of the order frame, for a message alone in its packet; **5 cycles** behind another message, in every byte lane where it can start. An order fired by a replace takes 1 more (it is two steps) |

Where the cycles go: the framer presents the message in the cycle after the last byte is captured, and the book decides in its fourth cycle (accept, DX, RD, WR). The edge that ends that cycle launches the first beat of the
order frame, because the header does not depend on the order (next section but one). That is one less than ITCH-lite, in spite of variable-length unaligned messages, 64-bit references
with tag compare and an exact price-to-level conversion. The book had two more states until 2026-12-22; how they
were removed, and what it did to timing, is in [BREAKTHROUGH_LOG.md](BREAKTHROUGH_LOG.md).

Step 5 is done (2026-12-23): 4.8 million messages of a Nasdaq file replayed through model, C++ and RTL, bit-exact. The packets are rebuilt, since
the file holds only messages. **The rules themselves did not pass**: with a direct-mapped table and "a replace that cannot be stored is dropped", the best bid and ask were the
true ones after 27.6 % of the messages for watched stocks. Both rules were changed on 2026-12-24, now it is 89.1 % [simulation]. See [FIXES.md](FIXES.md), 2 and 3.

## Microprice signal and pre-trade risk gate

All of this happens in the existing RD and WR cycles, so it adds nothing to tick-to-trade.

**Signal** (`cfg_sig_en`, `cfg_sig_edge` = E, 0 to 15 sixteenths of a tick). In addition to `best ask <= cfg_buy_px`,
the best ask must be within E/16 tick of the size-weighted microprice:

```
micro = (bid_px*ask_sz + ask_px*bid_sz) / (bid_sz + ask_sz)
ask_px - micro <= E/16 tick   <=>   16 * S * ask_sz <= E * (bid_sz + ask_sz)        S = spread in ticks
```

The right-hand form is exact and has no divider. At S = 1 it is an order-book-imbalance threshold: the bid must hold at
least (16 - E)/16 of the shares at the touch. The microprice itself is not computed or output, only the decision.
There is **no signal** (no order) if a side is empty, the book is locked or crossed, the spread is over 31 ticks,
the two best sizes add up to 2^24 shares or more, or E = 0. With `cfg_sig_en = 0` only the price threshold applies.

**Guard against a locked or crossed book** (`cfg_x_guard`, 0 = off). While the stock's own best bid is at its best ask or above it, the condition is false. An exchange that trades has no such book, so what this one offers
is gone or the book is wrong. After a halt that is the normal case: the auction has sold the offers, and the feed says so only afterwards.

- No order leaves and none is reported as refused. The trigger is not used up: the first message that uncrosses the book decides. A book that crosses and uncrosses again therefore brings a second order for the same offer, as after a halt; `cfg_max_exp` limits how often.
- A stock without a bid is not held back.
- It sees only what the design's own book sees. A bid outside the window, or one that is lost, crosses nothing.

**Risk gate.** A trigger is sent only if every check passes; otherwise it is reported on `tap_rej_*` and counted in `cnt_rej`.

| Reason bit | Check | Setting |
|---|---|---|
| 0 | order size is not 0 and not above the limit | `cfg_max_qty` |
| 1 | order price inside the collar of the stock (inclusive) | `cfg_col_lo[32*i +: 32]`, `cfg_col_hi[32*i +: 32]` |
| 2 | exposure of this symbol since the last clear (below), plus this order, not above the limit | `cfg_max_exp`, cleared by a rising edge on `risk_exp_clr[symbol]` |
| 3 | kill switch off | `risk_kill` (may change at any time) |

- **A refused trigger is used up.** It does not fire later when the limit is lifted or the kill switch is released;
  the condition has to go false and true again.
- **The kill switch acts twice**, in the book and at the order transmitter. Orders already waiting in the order FIFO are
  discarded and counted in `cnt_kill`, and so are whole frames that wait in the TX FIFO. A frame whose first beat is on `m_axis` is finished, never cut.
- **The kill holds itself until the order FIFO and the TX FIFO are empty.** Discarding takes one cycle per order, up to 128, and one per beat in the TX FIFO, once the MAC has taken the frame that has begun. A shorter pulse still
  discards all of them, and the book refuses new triggers (reason bit 3) until then (`test_kill_pulse`).
- With `cfg_pos_en` = 1 exposure is **shares sent minus shares that the exchange has cancelled or refused**, so position plus open shares plus orders that never left ([below](#answers-of-the-exchange)). With 0 it is gross shares sent.
  Either way orders discarded by the kill switch or lost in a full queue stay counted until the host clears the exposure.
- The collar is a fixed pair of prices per stock, not a band around the last trade.
- With a separate core clock, `risk_kill` reaches the book through a two-flop synchroniser; the transmitter sees it one
  network clock after it is raised. Hold it until traffic has drained (at least about 20 network clocks): a pulse shorter
  than that could end before an order that is still inside the clock crossing reaches the transmitter.

## Trading halts

Nasdaq reports a halt with a Trading Action message (`H`). Its state is `H` halted, `P` paused, `Q` quotation only or `T` trading. An order sent for a stock that does not trade is
rejected. Until 2026-12-24 the design did not look at these messages ([FIXES.md](FIXES.md), 4). The rule now:

> While a stock does not trade, its trigger condition is false, whatever its book says. No order leaves, and none is reported as refused.

- **The book goes on.** Messages about orders are applied as always.
- **Nothing leaves on the `T` message itself.** The first message after it that changes the stock's book decides, as after a change of `cfg_en`. If the best ask is at or below the threshold then, the order leaves.
- **Only `T` is trading.** Every other state byte is not. A message of another length changes nothing.
- **`cfg_trading[i]` is the state when a reset ends.** 0 means no order before the feed has said `T`. That is right for a start before the first message of the day: on the real file Nasdaq says it for every
  stock at about 3:05. 1 is only for a stock whose state the host knows. Left open, the input is 0 after synthesis, and nothing is ever sent on a stock without a Trading Action.
- **`tap_trading[i]` is the state now**, in the clock domain of the book.
- **It costs no cycle.** The name is compared in DX and the bit written at the end of RD. The message right behind reads it in its own RD, one cycle later; the one right in front has read it one cycle earlier.

Not covered:

- A halt message that is lost, in a gap or in a full queue. The state stays wrong until the next Trading Action for the stock; `cnt_gap` or `cnt_ovf` shows that something is missing.
- An order that is still in the order queue when the halt comes. It leaves.
- An operational halt of one market only (type `h`), and the phases of the day: before 9:30 and after 16:00 a stock counts as trading.

## Order output: OUCH 4.2 Enter Order

`rtl/mdp_ouch_tx.sv` sends one 91-byte frame per order: Ethernet 14, IPv4 20, UDP 8, and the 49-byte Enter Order of Nasdaq's
"O\*U\*C\*H Version 4.2" (section 2.1). On the 64-bit stream that is 12 consecutive beats, the last with 3 bytes.

| Message offset | Length | Field | Value |
|---|---|---|---|
| 0 | 1 | Type | `O` |
| 1 | 14 | Order token | `cfg_tok_prefix` (6 characters) + order counter as 8 hex digits |
| 15 | 1 | Buy/sell | `B` (the strategy only buys) |
| 16 | 4 | Shares | `cfg_qty` |
| 20 | 8 | Stock | watchlist name of the symbol |
| 28 | 4 | Price | best ask, Price(4) |
| 32 | 4 | Time in force | `cfg_tif` (0 = immediate or cancel) |
| 36 | 4 | Firm | `cfg_firm` (blank = the account's default) |
| 40, 41, 42 | 1 each | Display, capacity, intermarket sweep | `cfg_display`, `cfg_capacity`, `cfg_iso` |
| 43 | 4 | Minimum quantity | `cfg_min_qty` |
| 47, 48 | 1 each | Cross type, customer type | `cfg_cross`, `cfg_customer` |

**Early start.** The first 42 bytes are the same for every order. While the transmitter is idle, beat 0 already waits in the
output register, and the book's fire decision raises `m_tvalid` directly instead of being registered as an order request
first. The order is read one cycle later and first needed in beat 7. A frame starts only for an order that has passed the
trigger and the risk gate: nothing is sent on speculation and nothing is ever aborted. The gain is one cycle for the
whole frame, first beat and last. With a separate core clock the order crosses a FIFO first and nothing is gained.

**Limits enforced in hardware.** The specification requires fewer than 1,000,000 shares, and treats a price of $200,000 or more
as a **market order**. Both are cut off by tightening the risk gate's own limits (999,999 shares, $199,999.99), whatever
the host configures; such orders are refused with the size or collar reason.

**What the host has to do.** Change the last two characters of `cfg_tok_prefix` after every reset and keep the first four (tokens must be unique per day, and the counter
restarts at 1; why only two: [below](#answers-of-the-exchange)), supply the IPv4 checksum for total length 77, and set the character fields to values the specification allows.

**What is missing for a real session.** Nasdaq carries OUCH inside SoupBinTCP or UFO; on the way out there is no login, no session header
and no TCP here. Answers are read from UFO packets, see below.

**Order rate.** A frame takes 12 cycles, but at line rate the book can decide an order every 7.4 (add, delete, add, ...) and, with the
microprice signal, every 5.25 (two 21-byte Deletes). Bursts wait in the 128-entry order FIFO and leave as back-to-back frames without an idle
beat. That holds any burst of up to 213 orders without a loss, 212 with two clocks (`test_order_burst`). A longer one at that rate still overflows: the
newest order is lost, counted in `cnt_ovf`, and stays counted in the exposure. The last order of a full queue leaves about 10 us after its message.

**TX FIFO** (`rtl/mdp_tx_fifo.sv`). On a 10 Gb/s wire a 91-byte frame takes 115 byte times (preamble, checksum and inter-frame gap included) = 14.4 cycles, not 12, so a MAC that does not
buffer cannot take every beat of a burst. It says so on `m_tready`, and the beats wait in a FIFO of 64 places. The rules:

- While the FIFO is empty the beats pass by it in the same cycle: no latency as long as the MAC is ready.
- A frame starts only if all of its 12 beats fit. Otherwise its order waits in the order FIFO. Behind a MAC that stands still 5 frames and 128 orders are kept; the next one is lost and counted in `cnt_ovf`.
- `m_tvalid` never waits for `m_tready`, and an offered beat does not change until it is taken, as AXI-Stream asks.
- The measured latency ends one cycle before the MAC takes the first beat, so a wait in the FIFO counts.

Into a MAC that keeps to the wire, the same dense burst may be 197 orders long (`test_mac_at_wire_rate`), against 213 into one that buffers. Like the 213 this holds for the way in which that test cuts the
burst into packets; others lose orders a little earlier ([AUDIT.md](AUDIT.md), finding 10).

## Answers of the exchange

`rtl/mdp_ouch_rx.sv` reads OUCH 4.2 outbound messages in UFO 1.0 packets from `ox_axis`, `rtl/mdp_order_track.sv` keeps the orders. Rules from Nasdaq's "O\*U\*C\*H Version 4.2", section 3, and "UFO (UDP for Orders) Version 1.0", section 2.

| Message | Length | What it does |
|---|---|---|
| `A` Accepted | 66 | shares that were not accepted come back; order state `D` (dead): all of them |
| `E` Executed, `G` Executed with reference price | 40, 45 | open shares go down, the position goes up. **Nothing comes back** |
| `C` Canceled, `D` AIQ Canceled | 28, 38 | the shares named in the message ("decrement") come back |
| `J` Rejected | 24 | all shares come back |
| `B` Broken Trade | 32 | the message has no number of shares, so nothing changes, and `pos_err` of the stock is set |
| `S`, `U`, `P`, `I`, `T`, `M` | | counted by their number and otherwise ignored: the design sends no cancel, replace or modify |

- **In order, each message once.** A packet that starts behind `ox_next` is not used, `ox_gap` stays 1, and the host has to ask for a retransmission from `ox_next` on. Of a packet that overlaps only the new messages count. Heartbeats and the end of the session show a loss too.
- **A wrong number does not keep `ox_gap` up for good.** It goes down again on a heartbeat (or the end) that says exactly `ox_next`, if since the highest number another such heartbeat has come, or 16 packets with messages that were used. One heartbeat alone may just be late,
  and a few used messages do not speak against that: they lie in front of the gap, and the heartbeat may be from between them and what is missing. Two late heartbeats that both say `ox_next`, or one that is 16 used packets late, still hide a gap until the exchange's next packet.
- **`ox_next` is a promise.** Every answer in front of it is in `pos_shares`, `pos_open` and `pos_err`. It goes up when a packet's last answer has been booked, not when its checksum has been judged: three cycles per answer later, 102 cycles (0.65 us) for the 34 fills that fit in one packet. The other way round it does not hold: the
  position may be ahead of `ox_next` while a packet is being booked.
- **All of a packet or nothing.** Damaged (`ox_tuser`), cut and malformed packets count as never received.
- **An answer belongs to an order** if its token is `cfg_tok_prefix` and eight upper-case hex digits, and the number is one of the last 1,024 orders sent. That is why the prefix has to change with every reset. Others are counted in `cnt_ox_unk`.
- **Orders from before a reset.** If only the last two characters of the prefix differ, the token is one of an earlier run. Its order is in no position of this run, so a fill or a broken trade sets `pos_err` for all stocks. For that the host has to keep the first four characters all day, give
  them to nobody else on the account, and set `cfg_ox_first` to the `ox_next` from before the reset. That is right in every cycle. If the reset comes while a packet is being booked, the whole packet is sent again and its fills set `pos_err`, also those that the host has already read in `pos_shares`: too many warnings, no fill lost.
- **`risk_exp_clr` starts a new epoch.** Orders remember theirs, and shares of an order from before the clear do not come off the new count. The number of the epoch has 13 bits and stops at the last one: from the 8,191st clear of a stock on (one every 2.9 s for 6.5 hours), its cancels
  give nothing back until a reset. The gate is then as without `cfg_pos_en`: too strict, not too loose.
- **`pos_shares`, `pos_open`** are per stock and start at 0 with a reset. An order counts as open from the start of its frame; if the kill switch takes the frame out of the TX FIFO, not any more. The exposure keeps it. `pos_err` means that the position is not to be trusted: a broken trade, more shares executed or cancelled than were open, or, for all stocks, a fill of an order that is ours but not known any more, or from before a reset. It
  stops no order; the host has to act on it.
- **`cfg_ox_first`** is the number of the first message to use after a reset: 1 at the start of a session.
- Not connected: tie `ox_tvalid` and `cfg_pos_en` to 0, and the risk gate behaves as before.

## Hardware timestamps and clock crossing (step 4)

Done in simulation: a 64-bit hardware clock, per-message ingress stamps, a Gray-coded asynchronous
FIFO between the network and core clocks, and an order-latency counter. See `docs/PTP_CDC.md`.
Vivado timing for one and two clocks: `docs/TIMING_LOG.md`.

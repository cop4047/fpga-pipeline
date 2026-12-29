# Audit findings

Bugs and limits, **reported, not fixed by the audit**. Each has a test or command that shows it. Tests marked *xfail* keep a run green while the bug is there and turn it red once it is
fixed, so that the marker gets removed.

| # | Finding | Weight | Shown by |
|---|---|---|---|
| 1 | The target part cannot carry 10GBASE-R | rules out every board with it; the timing of the logic stays valid | `pytest tests/test_repo.py -k 10g` (xfail) |
| 2 | *Fixed in 953f436.* In a fresh clone `make ptp-sim` ran a design from October, not the RTL | | `pytest tests/test_repo.py -k compiled` now guards it |
| 3 | *Fixed on 2026-12-24, see [FIXES.md](FIXES.md).* A frame with a wrong checksum still sent an order | | `make -C tests/moonshot badfcs` now guards it |
| 4 | *Fixed on 2026-12-27, see [FIXES.md](FIXES.md), 6.* Orders vanished when the MAC was not ready | | `make -C tests/moonshot direct` now guards it |
| 5 | *Fixed in 958001a.* The README contradicted its own table on 222 MHz | | |
| 6 | The planned Alveo U50 is discontinued | plan | [AMD XCN26004](https://docs.amd.com/v/u/en-US/XCN26004) |
| 7 | The L2 book keeps levels that the exchange has removed and never sees some that it has | on real messages 83 of the 266 orders due never leave and 45 leave late; 31 of the 214 sent are surplus or above the best ask | `make -C tests/l2 limits`, `make -C tests/l2 real` |
| 8 | *Fixed on 2026-12-27, see [FIXES.md](FIXES.md), 5.* One packet with too high a sequence number silenced the design | | `make -C tests/shared small` now guards it |
| 9 | Trading halts are ignored | orders for a stock that does not trade; the one due after the halt is missing | `make -C tests/shared small` (xfail), `make -C tests/shared halts` |
| 10 | Bursts shorter than documented lose orders | 213 orders should fit, 207 do; with two clocks 206 instead of 212. Every loss is counted | `make -C tests/random burst` (xfail) |
| 11 | *Partly fixed on 2026-12-28, see [FIXES.md](FIXES.md), 8: with `AB` = 1 a second line fills the gap. Open with one line, and for what both lines lose.* After one lost packet the book keeps orders that are gone, until a reset | of the losses on real messages that touch the design's book, 49.5 % leave such an order behind and 18.9 % a wrong best price. Outside only a count of gaps shows it | `make -C tests/mold cases` (xfail), `make -C tests/mold loss` |
| 12 | Two clocks: after a very short reset an order from before the reset leaves again | needs a pulse of 2 ns or less on `rst`; one clock cycle is enough to be safe. The one-clock build is not affected | `make -C tests/reset` |
| 13 | *Fixed on 2026-12-28, see [FIXES.md](FIXES.md), 9.* The README's results were those of an older RTL, and `make evidence-check` did not notice | | `pytest tests/claims` now guards it |
| 14 | Two results in the README have no log: the C++ times and the timing of ITCH-lite | nobody can check them; the second one belongs to no version that is named | `pytest tests/claims` (xfail) |
| 15 | "The true best bid and ask" counts prices only | with their sizes, which the microprice uses, 57.6 % instead of 96.1 % on the eight other windows | `make -C tests/l2 real` |
| 16 | *Fixed on 2026-12-29, see [FIXES.md](FIXES.md), 12, but for the last packet before a silence: it waits for the next heartbeat.* Two receive lines (`AB` = 1): after an outage of 128 messages or more on one line, its first intact packet is not used, even if the other line has lost that one | the message is missing although it arrived; the design can then buy an offer that is gone. `cnt_ab_lost` counts it | `make -C tests/lines check` now guards it (one xfail for what is left) |
| 17 | *Fixed on 2026-12-29, see [FIXES.md](FIXES.md), 12.* Two receive lines: a loss on both is not reported before the next message | with one line the next heartbeat raises `cnt_gap`; with two, `cnt_gap` and `cnt_ab_lost` stay 0 | `make -C tests/lines check` now guards it |
| 18 | *Fixed on 2026-12-29, see [FIXES.md](FIXES.md), 12, for a line that is wrong but loses nothing. If it also loses packets, a number that points into its own hole can still do harm: 10 of 60 random runs.* Two receive lines: one intact packet of line A whose number is 1 to 127 too high takes away what line B brought intact | up to 127 messages missing and the wrong packet used in their place; the design can buy an offer that both lines have said is gone. Line B alone would have lost nothing. With short pauses `cnt_gap` and `cnt_ab_lost` stay 0 | `make -C tests/lines check` now guards it |
| 19 | Two receive lines: a packet that the MAC of a line never ends is glued to the next one of that line, and the two pass as one good packet | needs a MAC that stops in the middle of a packet and says nothing, which the documents do not forbid. Up to 2 messages missing, others repeated or altered, and `cnt_gap` and `cnt_ab_lost` stay 0 | `make -C tests/lines check` (xfail) |
| 20 | A reset while an order is on its way cuts its frame, and the first order after the reset is lost or glued to it | the design counts that order as sent. Not if the send side of the MAC is reset as well, which no document asks for | `make -C tests/send check` (xfail) |
| 21 | Two clocks: a core clock slower than the network clock misses short pulses on `risk_exp_clr` | the exposure is not cleared and the stock stays refused, which is the safe side. One network cycle is too short at 8 or 10 ns, two are enough. Not at 5.0 ns or faster, nor with one clock | `make -C tests/send check` (xfail) |
| 22 | *Fixed on 2026-12-28, see [FIXES.md](FIXES.md), 9.* Answers of the exchange: if an order is still open after 256 clears of its stock, its cancel comes off the new count | one order more than the limit allows; with less in the new count it wraps to 4,294,967,196 shares and the stock is refused until the next clear. The clears are counted in 8 bits | `make -C tests/answers check` now guards it |
| 23 | *Fixed on 2026-12-28, see [FIXES.md](FIXES.md), 9.* Orders that the kill switch takes out of the TX FIFO stay in `pos_open` until a reset | 4 orders of one kill in the test, and only behind a MAC that is not ready at once. No warning, and clearing the exposure does not help | `make -C tests/answers check` now guards it |
| 24 | *Fixed on 2026-12-28, see [FIXES.md](FIXES.md), 9.* A fill behind a reset, of an order from before it, is in no position | 100 shares bought, `pos_shares` 0, `pos_err` 0; only `cnt_ox_unk` moves, as for any foreign answer | `make -C tests/answers check` now guards it |
| 25 | *Fixed on 2026-12-28, see [FIXES.md](FIXES.md), 9.* One packet of the exchange with too high a number, and `ox_gap` stays 1 although nothing is missing | no answer is lost, but from then on the signal says nothing | `make -C tests/answers check` now guards it |
| 26 | *Fixed on 2026-12-28, see [FIXES.md](FIXES.md), 10.* One late heartbeat takes `ox_gap` back although an answer is missing | the case that the rule against finding 25 is meant to exclude. Until the exchange's next packet the host sees no reason to ask, and the answer, a fill for instance, is not used. Needs packets that overtake each other | `make -C tests/receiver check` now guards it |
| 27 | *Fixed on 2026-12-28, see [FIXES.md](FIXES.md), 10.* A reset just behind a packet of the exchange: fills in it can be in no position, and no warning says so | up to 3,400 shares in the test, if the reset comes 1 to 102 cycles (0.65 us) behind a packet with 34 fills. The host has done what ITCH50.md asks. A `cfg_ox_first` that is 300 cycles old avoids it | `make -C tests/restart check` now guards it |
| 28 | Two clocks: the order table is also read while the message FIFO can be empty, which the documents and the check behind the waiver rule out | no wrong result is shown. In the second step of a replace only the gates in front of the address and of 64 flops hold off a word that moves with the other clock, and no check looks at them. A mistake there corrupts the table, unseen by `cdc_check.tcl` | `make -C tests/epoch open` (xfail) |
| 29 | Answers of the exchange: after one packet with too high a number, one late heartbeat can again take `ox_gap` back although an answer is missing | the promise of the fix for finding 26 does not hold behind the case of finding 25. Until the exchange's next packet that is not late, the host sees no reason to ask. Without a wrong number the promise holds | `make -C tests/receiver check` (xfail) |
| 30 | A new name in the watch list without a reset takes over everything of the old one: its offers, its trading state, its used-up trigger and its exposure | an order leaves for a stock at a price at which only the old one was offered, or for one that is halted; or the order that is due does not leave. `mdp_itch_top.sv` allows the change while the pipeline is idle, and no document asks for a reset | `make -C tests/settings check` (xfail) |
| 31 | A step of the clock (`ptp_set_en`) while an order is on its way goes into the latency that the hardware reports | a step back makes the design look faster than it is, or, if it is larger than the latency, gives 4.29 s. No signal says so, and mean and maximum keep it until `stat_clear`. The orders themselves are not touched, and no document says when a step is allowed | `make -C tests/latency check` (xfail) |
| 32 | "A latency above 2^32 units (0.5 s) cannot occur": it can, and 2^32 units are 16.8 ms | documents and mutation test only, the RTL is right. A planted fault that the project counts as one that changes nothing makes the sum wrong as soon as the MAC stands still for 17 ms | `make -C tests/latency check` (xfail) |
| 33 | Two receive lines, b1c2464: one packet with a wrong number is still believed if its line loses the right packet next to it: behind it if the number is too high, in front of it if it is too low | messages of a perfect line B are missing and others come twice, and `cnt_gap`, `cnt_ab_lost` and `cnt_ab_wrong_a` stay 0. 518 of 215,040 short histories, before the change 94,983 | `make -C tests/witness check` (xfail) |
| 34 | Two receive lines, b1c2464: a packet that comes twice behind a loss contradicts itself, and behind another loss both copies are thrown away | a message that arrived intact twice is missing, if the other line has lost it. The RTL before the change used it. Needs a line that repeats packets | `make -C tests/witness check` (xfail) |
| 35 | Two receive lines, b1c2464: only 7 packets in doubt can wait on a line, the next one is not used | in the test a line that loses every second packet, with line B 220 cycles (1.4 us) or more behind, although `cfg_ab_hold` is 600. The RTL before the change used them. Counted in `cnt_ab_wrong`, `cnt_ovf` stays 0 | `make -C tests/witness check` (xfail) |
| 36 | *Fixed on 2026-12-29, see [FIXES.md](FIXES.md), 14.* Two receive lines, b1c2464: a line whose every packet has a wrong number of its own makes the other one wait longer than `cfg_ab_hold` | 6,807 cycles (44 us) instead of 193 behind one lost message, with `cfg_ab_hold` = 600. Nothing is lost, but the book stands still | `make -C tests/witness check` now guards it |
| 37 | *Fixed on 2026-12-29, see [FIXES.md](FIXES.md), 13; two that fit each other to within 128 still do it.* Two receive lines, b1c2464: two wrong numbers in a row that have nothing to do with each other counted as two witnesses if the second one was larger | a perfect line B is silenced until a reset, the damage of finding 8. Worse than before the change: of all pairs of one flipped bit each, 1,829 of 4,096 did it, before 493 | `make -C tests/witness check` now guards it |
| 38 | Two receive lines, b1c2464: if both have lost the same packet, two copies of the next one do not vouch for each other when its first message is shorter than 36 bytes: the bytes behind its end are compared too | a Delete, Cancel or Execute, and everything behind it, waits for the next packet or heartbeat instead of 8 cycles, and an order due then leaves as late: 20,026 cycles instead of 26 in the test. Needs lines that have lost different packets before, or a MAC that leaves something behind `tlast`. Nothing is lost, and no counter shows it | `make -C tests/twins check` (xfail) |
| 39 | **Two receive lines, b1c2464: a packet that overtakes another one on its line is taken for one with a wrong number and thrown away, although it arrived intact and before everything behind it** | the message is lost if the other line does not bring it in time, and that can happen without a single lost packet. The RTL before the change used it. In random traffic with one packet in 20 late and no loss, 1,999 messages are missing, before 1,095. A perfect other line covers it | `make -C tests/overtake check` (xfail) |
| 40 | *Fixed on 2026-12-29, see [FIXES.md](FIXES.md), 14.* Two receive lines, 0146eb7 (the fix of finding 37): one wrong number that is too low throws away every packet that was put off, up to 7 of them | messages that arrived intact are missing, if the other line does not bring them. Before the fix the same histories lose nothing. Needs an outage of 128 messages or more behind a packet that is in doubt, and then the wrong number | `make -C tests/putoff check` now guards it |
| 41 | *Fixed on 2026-12-29, see [FIXES.md](FIXES.md), 14 but for a wait of at most `cfg_ab_hold` for each packet that waited.* Two receive lines, 0146eb7: a packet that was put off holds up the one behind it, although both lines have brought that one | an order waits for the next packet, in a quiet market for a heartbeat: 20,027 cycles (128 us) in the test, before the fix 70. Needs no wrong number: a long outage on both lines, and one packet in the middle of it on one of them. Nothing is lost, and no counter shows it | `make -C tests/putoff check` now guards it |
| 42 | *Fixed on 2026-12-29, see [FIXES.md](FIXES.md), 14.* Two receive lines, 0146eb7: a second copy of a packet that was put off, behind the next packet, throws both away | messages that arrived intact are missing, if the other line is dead. Before the fix none. Needs a line that repeats packets, like finding 34 | `make -C tests/putoff check` now guards it |
| 43 | *Fixed on 2026-12-29, see [FIXES.md](FIXES.md), 14; two wrong numbers in a row can still confirm each other.* Two receive lines, 0146eb7: while packets are put off, the line forgets how far it has come: a wrong number that says the place where it stood before its outages is believed at once | the same messages are used twice, once under a wrong number, and the intact packets that waited are thrown away. Before the fix the same histories do no harm. Needs two long outages, one wrong number of exactly that value, and a line B that has not brought those messages either | `make -C tests/verdict check` now guards it |
| 44 | *Fixed on 2026-12-29, see [FIXES.md](FIXES.md), 14, but the late packet itself is lost.* Two receive lines, 0146eb7: a packet that arrives behind a later one, with an outage in between, throws away everything that waits | three intact packets are missing instead of one, or instead of none if line B has the later part. Needs no wrong number, but a packet that is late by 128 messages | `make -C tests/verdict check` now guards it |
| 45 | Two receive lines, b1c2464 and 0146eb7: while seven packets are in doubt, repeats and heartbeats count in `cnt_ab_wrong_a/b` | the counter speaks of wrong numbers on a line that has none. Nothing is lost by it | `make -C tests/verdict check` (xfail) |

**1. Target part.** All post-route results are for `xc7k70tfbg676-2`. In the FBG676 package a -2 Kintex-7 transceiver reaches 6.6 Gb/s; 10GBASE-R needs 10.3125 (AMD DS182 v2.16, table 56, read in a
[mirror copy](https://yibeiic-shop.oss-cn-hangzhou.aliyuncs.com/media/store/1/file/20250403/1743664873861207.pdf)). The same table allows 10.3125 Gb/s in the FBG484 package, in which the data sheet also
lists the XC7K70T, with Vivado 2017.1 or newer.

**3. Wrong checksum**, as the audit found it. `s_axis` had no error input. In the test a sell order at $151.00 arrived as $150.00, the MAC flagged the frame, and the buy order left 4 cycles later [simulation]. The book kept
the wrong order as well. On the eight real windows the MAC's verdict came in the same beat as the message's last byte for 210 of 214 orders [model; packets rebuilt from timestamps]; for the other 4 the order started
before the verdict existed. Since the fix every message waits for the verdict: 202 of these orders leave as before, 8 leave 1 to 12 cycles later, and those 4 about 1 µs later [simulation].

**4. No `tready` on `m_axis`**, as the audit found it. `docs/ITCH50.md` asked for a MAC that takes 12 beats in a row and buffers. With one that does not, 28 of 35 orders in bursts lost their first beats, 63 in all [simulation].
They leave with a *valid* checksum and pieces of the IP header as destination address: nobody receives them, while the design counts them as sent and adds them to the exposure. A 64-beat FIFO that is bypassed while
empty cures it without an extra cycle. It stood in `tests/moonshot/w2w_top.sv` at that time; since the fix one is in the design.

**7. The L2 book on real messages.** The three causes and the 27.6 % are in [OVERNIGHT_SUMMARY.md](OVERNIGHT_SUMMARY.md): ghost orders, collisions, the price window. New is what they do to sizes, depth and orders.
On the same eight windows, after each of the 150,258 messages that change the exchange's book of a watched stock, the RTL's book against one without limits [simulation, every count repeated with the Python model
(`make -C tests/l2 recount`); packets rebuilt, prices shifted]:

| Right in the design | Prices | Prices and sizes |
|---|---|---|
| Best bid and ask | 27.6 % | 11.6 % |
| The four best levels of both sides | 19.6 % | 2.8 % |

- **After 61.0 % of these messages the design's best bid or ask is a price at which the exchange has no order.** The windows made 358 ghost orders, and all 358 were still in the book at the end. Only a reset removes
  one, together with everything else.
- **Orders** (price trigger alone): the exchange's book asks for 266. Of these 138 leave on time, 45 later at the best ask of that moment, and 83 do not. The design sends 214: the other 31 are 26 that were not asked
  for and 5 above the exchange's best ask.
- The microprice needs both best prices *and* sizes, so its inputs would be right after 11.6 % of the messages.
- `limits` shows four small cases: after one replace out of the window an empty level stays the best ask, and two later offers under the threshold bring no order; with the microprice on, the design buys
  where nothing is for sale; a collision hides the best offer even when it is the last one left; an order that a replace moves into the window is not seen.

**8. Sequence number**, as the audit found it. The framer takes any number above the expected one for the new truth. One flipped bit in a packet's number is enough, in data or in a heartbeat: in the test 2 becomes 2 + 2^40, and five
intact packets after it are thrown away as duplicates, together with the order that was due [simulation; RTL, C++ and model agree]. It lasts until the feed reaches the wrong
number, which for the upper bits is never. Then only a reset helps, and it empties the book. From outside, `cnt_dup` counts up while `cnt_msg` stands still. The checksum would give the packet away, but its
verdict has no input (finding 3).

**9. Halts.** Trading Action messages are skipped like every other type without an order. In 7 of 13 real halts and pauses an order left for a stock that was not trading, with the trigger one cent below the last
best ask [simulation of the real messages]. OUCH 4.2 rejects such orders (page 14, reason `H`). The order also uses up the trigger: when trading resumes with an even cheaper offer, none leaves. The microprice
condition does not protect.

Both are errors that RTL, C++ and model share, so no comparison between them can show them. The whole list is in [SHARED.md](research/SHARED.md).

**10. Order bursts.** [ITCH50.md](ITCH50.md) promises that the order queue holds "any burst of up to 213 orders without a loss, 212 with two clocks". `test_order_burst` shows it for one way to cut the burst into
packets: 68 Deletes in each, the rest in the last. Since the fix of finding 3 the messages of a packet are worked off behind its end, so the cut matters. Orders leave from the end of the first packet on, one every
12 cycles, and the sooner the last one is decided, the fuller the queue. The same 213 orders in packets of 69, 58, 66, 69, 69, 61, 21 and 5 Deletes are decided within 976 cycles instead of 1,013. Three frames
fewer have left by then, and 3 orders are lost. The most orders that fit [simulation]:

| Packets | One clock | Two clocks |
|---|---|---|
| cut as in `test_order_burst`, one directly behind the other | 213 | 212 |
| worst cut, one directly behind the other | 207 | 206 |
| worst cut, 24 bytes between two packets as on a real line | 210 | 209 |

With one clock the search covers every cut, so 207 is the limit. With two clocks a worse cut than the one tried may exist. The number is also in the README, FIXES.md, LATENCY_REPORT.md, OVERNIGHT_SUMMARY.md and
the comment above the order queue in `rtl/mdp_itch_top.sv`.

**11. A lost packet.** [FIXES.md](FIXES.md), 2, says that the book "never holds one that is gone". That is true only as long as no packet is missing. The design counts a gap and goes on. If the lost packet held the
Delete, the last execution, the Cancel or the Replace of an order, the order stays until a reset. It can then be the best offer: the design buys where nobody sells, or a trigger that is used up stays used up, and
four later offers below the limit bring no order (small cases; RTL, C++ and model agree).

To see how much that matters, each packet of the eight real windows that moves the design's book was left out, one at a time: 92,423 of 4,415,346 packets, the others do not touch it.
"Wrong" and "due" compare with the same design without the loss [simulation with the C++ port; packets rebuilt, prices shifted].

| After one lost packet | Share of the 92,423 losses |
|---|---|
| A best price is wrong after some later message | 41.4 % |
| One is wrong at the end of the window, 4.8 s later (median), nearly always because nobody has an order there | 18.9 % |
| The book then holds an order that is gone | 49.5 % |
| It lacks an order | 4.1 % |
| An order that is gone has used up a trigger | 1.1 % |

- **Orders.** 2.3 % of the losses cost orders. Summed over all losses, 854,157 orders were due afterwards (an order counts once for each loss before it). 17,438 of them did not leave on their message, and 282 left that
  were not due. The worst loss of each window takes 4 to 26 of its 11 to 57 orders. The RTL sends the same orders as the port in these eight cases, and the Python model comes to the same counts for 32 of the losses and
  8 of the resets below. No order left at a price at which nobody sells: the small case that shows one needs the microprice condition, which is off in these windows.
- **What a host can see** is `cnt_gap`. [ITCH50.md](ITCH50.md) promises "a counter and flag" and leaves it to the host to ask for the missing messages. There is no flag (xfail), `cnt_gap` counts gaps and not messages, no
  output says which ones are missing, and when they come again they are thrown away as duplicates.
- **A reset at the gap is no cure.** It leaves no order that is gone, but the book starts again empty. After 83.1 % of 11,041 resets, one at every 400th packet, a best price is still wrong at the end of the
  window, and 45,524 orders leave that were not due, next to 123,946 that were.
- **A second line** would fill the gap only if its copy were complete before the next packet is: for 74 % of these losses if it is 1 µs later, for 25 % if it is 10 µs later [model; packets rebuilt]. So a cure needs a
  buffer in which the packets behind a gap wait for a moment.
- Not tried: several packets lost in a row. How often one is lost is not known here.

**12. A short reset with two clocks.** Backlog A5 asked what the two-clock FIFO has to assume for its proof. One answer is a reset that is long enough: both sides together, and each clock has three edges after the
first one of the other clock. With two, the statement is false. `mdp_rst_sync` only guarantees two edges, and nothing in the port list of `mdp_itch_top` says that `rst` has a minimum length; it says "asynchronous
when ASYNC_CORE = 1". [PTP_CDC.md](PTP_CDC.md) does ask for "a few cycles of the slower clock", but in the section on the FIFO.

In the test the design has sent three orders and is idle. Then `rst` is high for a moment, at 16 different times, and nothing comes in any more [simulation, clocks of 6.4 and 4.0 ns]:

| Pulse | Starts after which an order left |
|---|---|
| 0.5 ns | 5 of 16 |
| 1 ns | 4 of 16 |
| 2 ns | 1 of 16 |
| 6.4 ns (one cycle of the network clock) and 12.8 ns, also with core clocks of 3, 8 and 10 ns | none |

- It is always one order, and its frame is bit for bit the first one sent since the reset before, token included. The read side of the order queue still sees the old write pointer when its own reset ends, so the queue does
  not look empty, and what lies in its first place is sent. The transmitter's token counter
  starts again as well. If the host has changed `cfg_tok_prefix` by then, as it has to after a reset, the old order leaves under a new token.
- `cnt_ord` stays 0. From outside the design has sent nothing.
- The assertion "frame started without an order" in `mdp_itch_top` sees it. No test had tried a reset shorter than a cycle on the two-clock build.
- A model of both reset synchronisers with the FIFO says the same without fixed clocks: a pulse that covers one edge of each clock can still bring out a word that was never written; with two edges none came out in
  40 steps of the model, at clock ratios of up to 5 to 1. That is a bounded search, not a proof.
- **Two receive lines** (`AB` = 1, RTL of de150da) have a second way to it: a reset of 16 cycles while the clock of line A stands still. After 19 of 32 numbers of packets sent before, one message from before the reset goes to the
  book once more, although nothing comes in [simulation]. It is only believed if its number is below 128, so at the start of the day. The head of `mdp_itch_top.sv` forbids such a reset ("All clocks have to run while `rst` is high"),
  so this is the weight of that sentence and no further bug. A line whose cable is out may well have no clock; whether it has depends on the transceiver.

**13. Results of an older RTL**, as the audit found it. The README's tables come from `docs/regression.txt` (tree 38b264a) and Vivado run 33 (commit 1157ae5), both of 2026-12-25. Commit 22e1cf1 then changed how the framer treats sequence
numbers (76 lines in `rtl/mdp_itch_frame.sv`, 11 in `rtl/mdp_itch_top.sv`). The README still says "today's RTL [...] meets 156.25 MHz with +0.212 ns". Today's RTL has not been built.

`make evidence-check` stays green, because it compares the documents with the logs and never the logs with the RTL. It stays green even if the enable of the trigger is tied to 0 in the book, a design that never sends an
order. Both logs already hold what a check needs: the tree of the regression, and the commit of each Vivado run in its `info.txt`.

What is still true of the tables was found by running everything again on commit 80d38c0 [simulation]:

| | Result |
|---|---|
| 148 jobs: pipeline in three builds, book in two, framer, FIFOs, clock, histogram, ITCH-lite | all pass; the figures they write are the tracked ones, field by field |
| 16 real windows and 60 synthetic sets | 76 of 76 bit-exact in RTL and C++ |
| Planted faults in the framer | of 38, 4 can no longer be planted, because the lines are gone; 33 caught, 1 changes nothing. Its timestamps: 5 of 5. So "608 of 611" cannot be reproduced |
| `make -C baseline itch-check`, a command of the README | **fails**: the vectors in git are from before the change, 80,194 book updates against 80,211 |
| `make -C tests/shared small`, `make -C tests/mold cases`, `make -C tests/random burst` | **fail**: they start with sequence numbers that the new rule does not accept at once, or expect finding 8 to be open |

Finding 8 itself is gone in this tree, its test passes. The README still lists it twice as open, and says nothing about the new rule. The author's local `main`, not yet on GitHub (seen at a53c9ed), already has the vectors, the
tests, the README's sentences on finding 8 and a Vivado run of the new RTL. There `itch-check`, `small` and `burst` pass. The sentence on "today's RTL" and the hole in `evidence-check` are still there.

**14. Results without a log.** [CLAIMS.md](CLAIMS.md) follows 49 claims of the README to their source. Two results have none:

- **The C++ times** (140 ns, p99 1,295 to 1,386 ns, and so on). The same numbers stand in four documents, and the output they were copied from is not in git. They are the only figures in the README that were *measured* and cannot
  be computed again. A repeat for this audit gave 140 to 160 ns and 1,359 to 1,386 ns, but other jobs were running, so it neither confirms nor refutes them. The program prints no name of the machine, no
  date and no load, so a log would need those too.
- **ITCH-lite, "200 MHz met and 250 MHz missed (-1.036 ns)".** There is no report, only a table in [TIMING_LOG.md](TIMING_LOG.md). By that table the number belongs to a version after the tag `v2.1` (which had -0.702), and
  the RTL in the repository has been changed since and "not run yet". So the sentence joins the tags of one version, the timing of a second and the files of a third.

**15. Prices, not sizes.** The README says that the best bid and ask are the true ones after 89.1 % of the messages. That counts prices. [FIXES.md](FIXES.md), 3, gives the figure with sizes for the same windows (86.1 %), but for
the eight other windows only the prices (96.1 %). There prices *and* sizes are right after **57.6 %** [simulation, `python3 real.py` on `out/other`]: 91,559 of 158,994 messages, and 54.9 % for the four windows with SPY, QQQ and the like
alone. The likely reason, not tested: an order that found no place in the table is missing from a level that other orders keep alive, so the price is right and the size is not. The microprice condition weighs the sizes, so on
these funds its inputs are wrong after 45 % of the messages. The windows of the README have that condition switched off, so no latency or order count there is affected.

**16. An intact copy that is not used.** The RTL with two lines is not in this branch: it was read and tested at commit de150da of the author's local `main`, not yet on GitHub. Its top level says "The first intact copy of every
message is used, and what one line loses the other one brings." Each line has a framer of its own, and each framer doubts by itself a packet that starts 128 or more messages ahead (the fix of finding 8). So when line A comes
back after such an outage, its first packet only serves as a proof of the number. If line B loses just that packet, nobody brings it, although A had it intact [simulation]:

| Line A misses, then line B loses the next packet | Intact messages missing | With the doubt put off to 65,536 messages (`FAR_W` = 16) |
|---|---|---|
| 127 messages (packets of 1) or 120 (packets of 10) | 0 | 0 |
| 128 messages, packets of 1 | 1 | 0 |
| 130 messages, packets of 10 | 10 | 0 |
| 200 messages, packets of 100 | 100 | 0 |

- What it can do: line A misses 130 messages, then says that the best offer is deleted, and line B loses that packet. The design buys at level 20; the exchange's best offer is at level 40. This is the small case of finding 11, which the
  second line is there to cure. It needs the microprice condition.
- 40 random runs, 120,000 packets, both lines losing packets in bursts of up to 60: 1,340 of 597,834 messages that came intact on at least one line did not reach the book. Without the doubt: none. The bursts were made up to
  provoke it, so this is no estimate of how often it happens.
- How long 128 messages take in 16 real windows: 3.7 to 4.9 us at the least, 0.1 to 3.4 ms in the median, depending on the window [model; packets rebuilt]. So an outage of a few microseconds can be enough. How often the other line loses the very
  next packet is not known here; bursts that hit both lines at once would make it more likely.
- Why no test had shown it: the reference in `tb_itch/test_ab.py` puts each line through the same rule before it joins them. [FIXES.md](FIXES.md), 5, does say that such a loss costs one more packet, but for one line.
- An idea, not tried: a framer could measure the distance from the number the arbiter is waiting for, if that is higher than its own. A setting of `FAR_W` = 16 is no cure: a wrong number up to 65,535 ahead would be believed again (finding 8).

**17. A loss that nothing reports.** Both lines lose the last packet before a pause, and then only heartbeats come. They carry the next number, and both framers notice (`cnt_ab_miss_a` and `cnt_ab_miss_b` go up). But `cnt_gap` and
`cnt_ab_lost` are fed by the arbiter, which sees messages only. After 10 heartbeats on each line both are still 0; the next message brings them to 1 and 5 [simulation]. With one line the first heartbeat raises `cnt_gap`. By finding 11 that count is
the only sign of a wrong book, so in the pause a host that watches it believes in a book that is not right. `cnt_ab_miss_a` and `cnt_ab_miss_b` are no substitute: each also counts the gaps that the other line has filled.

**18. One wrong number on one line.** Below 128 a framer believes a number that is too high; [FIXES.md](FIXES.md), 5, says so for one line. With two lines the arbiter believes it as well, against line B, which is perfect in
this test: every message intact, once and in order. One packet of 5 messages on line A, with a good verdict of the MAC, says a number that is k too high [simulation, RTL of de150da, `cfg_ab_hold` = 600 cycles, 200 messages]:

| Pause between two packets | Wrong numbers that do harm | Messages of line B that the book never gets | `cnt_gap`, `cnt_ab_lost` |
|---|---|---|---|
| 40 cycles | 127 of 127 | k, at most 5 | 0, 0 for every k |
| 1,000 cycles | 127 of 127 | k, so up to 127 | 0, 0 up to k = 5; then 1, k - 5 |
| either, k = 0, 128 and more, or a wrong heartbeat | none | 0 | 0, 0 |

- In both cases the 5 messages of the wrong packet go to the book a second time, in the place of the right ones. After a pause longer than `cfg_ab_hold` the arbiter also jumps to the wrong number, and all that line B brings up to
  there is "old". Such a pause follows 11.8 to 57.6 % of the packets in the eight windows of the README [model; packets rebuilt; `make -C tests/lines pauses`].
- What it can do: both lines say, intact, that the best offer at level 20 is deleted. The design buys at level 20; the exchange's best offer is at level 40. This happens for k = 1, 60 and 127 after a pause of 1,000 cycles and for k = 1 also
  after 40. It needs the microprice condition.
- `cnt_ab_miss_a` goes up by one. It does the same for k = 128, where nothing is lost, and for every loss that the other line repairs.
- How likely it is: not known. The checksum has to be right, so the error must come from in front of it, for instance from a device on the way that writes a new one. The same holds for what is left of finding 8.
- An idea, not tried: a gap that only one line shows could wait for a second witness, the other line or the next packet of the same line, as the framer asks for beyond 128. That would delay the first packet behind a real loss.

**19. A packet without an end.** Line A's clock stops inside a packet, and when it runs again the MAC begins with a new one. Neither the crossing nor the framer notices that the old packet had no last beat: they go on counting bytes, and the
verdict of the second packet passes for both. Line B is perfect again, 100 cycles behind. The clock stopped at each of the 32 beats of a packet and stayed away for 1, 50, 100, 200, 400 or 1,000 cycles [simulation, RTL of de150da]:

- 46 of 192 cases do harm, 23 of 32 beats each after 1 and after 50 cycles. In the worst ones 2 messages are missing or 1 has other bytes than line B's copy. `cnt_gap` and `cnt_ab_lost` stay 0 in all 46.
- From 100 cycles on nothing happens, because line B's copies have come first by then. So line A has to be back before the other line has caught up. If the clock stays away for good, nothing is lost either.
- It is a requirement on the MAC that is not written down rather than a fault of the logic: [ITCH50.md](ITCH50.md) asks it to flag damaged frames with `s_tlast`, not to end every frame it has begun. Whether a real MAC leaves one open
  has not been looked into. One sentence there would settle it, or a check that ends a packet as damaged when no beat has come for some cycles (not tried).

**20. A reset in the middle of an order.** `rst` takes `m_tvalid` away at once, and no beat with `m_tlast` ever follows. A MAC that is not reset together with the design still waits for that end. In the test an order is on its way, the reset comes
after 1 to 11 of its 12 beats, then two more orders are due under a new token prefix [simulation, RTL of de150da, the same as in the author's local `main` at 07cd7d4; one and two clocks give the same]:

| What stands behind `m_axis` | The order that was cut | First order after the reset | Second one |
|---|---|---|---|
| The open-source 10GBASE-R MAC of `tests/moonshot` | ends as a broken frame on the wire | **never leaves**, 11 of 11 | leaves |
| A sink that takes every beat and ends a frame at `m_tlast`, as a buffer in front of a MAC does | **glued to the next one**: one frame of 99 to 179 bytes | is the second half of that frame, 11 of 11 | leaves |
| Either one, reset together with the design | cut | leaves | leaves |
| Either one, reset before the first beat or behind the last | none, or whole | leaves | leaves |

- `cnt_ord` and `lat_cnt` say 2 orders since the reset, while 1 has left whole.
- The MAC does what it is meant to: it reports the hole (`error_underflow`) and drops everything up to the next end of a frame. The design leaves that signal to whoever wires the MAC; its ports have no input for it.
- With the plain sink and a cut after 10 or 11 beats, a receiver that goes by the length in the IP header reads the *old* order, with its old token, stock, size and price, behind the reset. Only its last fields are wrong: after 11 beats the
  minimum quantity, cross type and customer type. Whether an exchange would take it is not known here; the cross type is 0, which is no letter.
- A reset is no rare event by the documents: it is the only cure for a book that has gone wrong (finding 11), and a new base price needs one. How often it meets an order is not known. An order is on its way for 12 cycles, or longer behind a MAC that
  makes it wait, and in a burst one follows the other.
- The TX FIFO has not brought this: in this branch, which does not have it, `mdp_ouch_tx` drives `m_axis` itself and its reset clears `m_tvalid` in the same way (read, not simulated). Neither [ITCH50.md](ITCH50.md) nor
  [PTP_CDC.md](PTP_CDC.md) says anything about it. ITCH50.md says that nothing is ever aborted.
- Ideas, not tried: one sentence that the send side of the MAC has to be reset together with the design, which is enough in this test; or an output stage that ends an open frame as damaged before the reset takes effect.

**21. A clear that is never seen.** [ITCH50.md](ITCH50.md) says that the exposure of a stock is "cleared by a rising edge on `risk_exp_clr[symbol]`". With two clocks the bit goes through one register of the network clock and two flops of the
core clock, and nothing holds it until it has arrived. In the test stock 0 has used up its limit, the clear is high for one or two network cycles of 6.4 ns, and then an order is due, 300 times each [simulation, RTL of de150da, one receive line]:

| Core clock | Refused although cleared, pulse of 1 cycle | Pulse of 2 cycles | 1 - 6.4 ns / period |
|---|---|---|---|
| 2.999 and 5.000 ns, and one clock | 0 | 0 | |
| 7.997 ns | **63** of 300 | 0 | 20 % |
| 9.973 ns | **106** of 300 | 0 | 36 % |

- Nothing repeats the clear, so the stock stays refused until the next pulse that arrives. `cnt_rej` goes up with every order refused, but no output shows the exposure or that a clear has arrived.
- It errs on the safe side: no order above the limit left in any run. A core clock of 4.0 ns, the one that was built ([PTP_CDC.md](PTP_CDC.md)), lies between two that miss none. ITCH50.md allows a slower core clock and names no shortest pulse; for `risk_kill` it does, about 20 cycles.
- The same must hold for two clears of a stock with only one low cycle between them (from reading, not simulated).
- Why no test had shown it: `tb_itch/test_pipeline.py` drains the design and holds the clear for more than 1,000 cycles.
- Ideas, not tried: one sentence that asks for a pulse, and a pause, longer than a core cycle; or a toggle instead of the level, so that every rising edge arrives however short it is.

**22 to 25. The answers of the exchange.** Commit 03d55cf reads them: a cancel or a refusal gives its shares back to the risk gate, a fill moves them to the position. It is in the author's local `main` and was not on GitHub when this was written, so
`make -C tests/answers` takes its RTL from the local history. All four are the same with one and with two clocks (6.4 and 5.0 ns) [simulation, checks inside the RTL compiled out, as in hardware]. The rules were
checked against Nasdaq's own [OUCH 4.2](https://www.nasdaqtrader.com/content/technicalsupport/specifications/TradingProducts/OUCH4.2.pdf) and [UFO 1.0](https://www.nasdaqtrader.com/content/technicalsupport/specifications/TradingProducts/ufo.pdf).

**22. The number of clears comes round.** An order takes the low 8 bits of its stock's number of clears along, so that a cancel from before a clear does not come off the new count. In the test order 1 rests at the exchange, the host clears the
exposure, three more orders use up the limit of 300 shares, and then order 1 is cancelled:

| Clears while order 1 is open | Exposure before and after the cancel | One more order leaves | Shares sent since the last clear, limit 300 |
|---|---|---|---|
| 1, 255, 257 | 300, 300 | no | 300 |
| **256, 512** | 300, **200** | **yes** | **400** |
| **256**, and nothing sent since | 0, **4,294,967,196** | no order at all until the next clear | 0 |

- The head of `mdp_order_track.sv` says "the gate can be too strict but never too loose". A comment in `mdp_itch_book.sv` knows of the 256 and calls it "an order would have to be open for 256 clears"; no document for the host does.
- How likely? Not with immediate-or-cancel orders (`cfg_tif` = 0). With an order that rests all day (99999) one clear every 90 seconds is enough within 6.5 hours. A host has a reason to clear: fills never leave the exposure, so a stock that has bought up to its limit sends nothing more.
- The check in the RTL (`$fatal`, simulation only) sees only the last line of the table, not the loose one.
- Ideas, not tried: more bits; or a stock whose number comes round takes no more releases from orders that were sent before.

**23. Orders that never left count as open.** `pos_open` is described as "shares of orders on their way or at the exchange". An order is entered when its frame starts, and that frame can still wait in the TX FIFO when the kill switch throws it away. In the test
the MAC stands still while orders are decided, the kill comes, and the exchange cancels everything it gets. `pos_open` should be 0:

| Orders decided | Left | Discarded (`cnt_kill`) | `pos_open` in the end | The same without a kill |
|---|---|---|---|---|
| 1 | 1 | 0 | 0 | 0 |
| 3 | 1 | 2 | **200** | 0 |
| 5 | 1 | 4 | **400** | 0 |
| 8 | 1 | 7 | **400** | 0 |

- The other three of the 8 were still in the order queue, whose orders are not entered. So `cnt_kill` does not tell how much of `pos_open` is wrong, nor for which stock. `pos_err` stays 0, and every further kill can add to it.
- A comment in `mdp_itch_top.sv` says such orders stay "in pos_open if their frame had been started, until the host clears it (or a reset)". `risk_exp_clr` clears the exposure and not `pos_open`; only a reset does.
- The risk gate does not read `pos_open`, so no order leaves because of it. Whoever adds the two, since `mdp_itch_top.sv` says of the exposure "it is position + open shares", gets too much.
- Why no test had shown it: `test_killed_orders_stay_counted` checks the exposure and not `pos_open`; `test_random_exchange` has no kill.

**24. A fill behind a reset.** `pos_shares` is described as "shares bought since the reset". In the test order 1 is accepted, the design is reset with a new prefix, as [ITCH50.md](ITCH50.md) asks, and the right `cfg_ox_first`, and then the exchange fills order 1.
The position stays 0 and `pos_err` stays 0. A fill of one of our orders that is not known any more is meant to set `pos_err` for all stocks, but with the old prefix the token counts as somebody else's.

- `cnt_ox_unk` goes to 1, as it does for an answer to another desk's order on the same account. The gate knows nothing of these shares either: the exposure starts at 0 while the order is still open at the exchange.
- That positions start at 0 with a reset is said. That a warning is missing when one of the old orders is filled afterwards is not.
- Ideas, not tried: the old prefix as a second one that only gives the warning; or a rule for the host to cancel everything and wait for the answers before a reset.

**25. A gap that never closes.** The case of findings 8 and 18, one packet with a right checksum and a wrong number, here a heartbeat 1,000 or 2^30 too high. Unlike in finding 8 nothing is lost: `ox_next` does not move, and all 21 messages
behind it are used. But the highest number ever seen is kept, so `ox_gap` stays 1 until the exchange gets there or a reset. The next right heartbeat, which says that nothing is missing, changes nothing. The port says "While ox_gap is 1 the host has to ask for a
retransmission from here on". A host that does so asks for ever, for messages that do not exist, and a real loss no longer shows in the signal.

**26. One late heartbeat.** Commit 5846ea0 (in the author's local `main`, not on GitHub when this was written) takes `ox_gap` back on a heartbeat that says `ox_next`, "if since the highest number something else has fitted: a message that was used, or another
such heartbeat. One heartbeat alone may just be late" ([ITCH50.md](ITCH50.md) there). But a message that was used lies in front of the gap. It says nothing about what is behind it, so one late heartbeat is enough after all. The exchange sends message 1, a heartbeat
and message 2, and nothing is lost, but message 2 is the first to arrive [simulation, receiver alone]:

| Arrives | `ox_next` | `ox_gap` | |
|---|---|---|---|
| 2 | 1 | 1 | right: 2 is not used, 1 is missing |
| 1 | 2 | 1 | right: 2 has to be asked for |
| the heartbeat from between them, "next is 2" | 2 | **0** | message 2 exists, has been heard of and is not used |
| the next heartbeat, "next is 3", or 2 once more | 2, 3 | 1, 0 | right again |

- Without the heartbeat, without message 1, or with everything in order the signal is right. The same happens if message 1 is not late but was lost and came because the host asked for it.
- The weight is low: one packet has to overtake two, or a heartbeat has to be later than an answer to a request, and the next packet of the exchange that is not a late one puts it right. How often that happens on a real line is not known. While it lasts, position and exposure lack the answer
  and no signal says so.
- Idea, tried only on these six cases: count only heartbeats (`if (right_q) agree_q <= 1'b1;`). Then this case is right, and a wrong number takes two right heartbeats to go away, also with traffic in between. Two late heartbeats still pass.

**27. A reset just behind a packet of the exchange.** The fix for finding 24 sets `pos_err` when an order from before a reset is filled behind it. For that the host has to "set `cfg_ox_first` to the `ox_next` from before the reset" ([ITCH50.md](ITCH50.md) of 5846ea0, only in the author's
local `main` when this was written). But `ox_next` goes up when a packet has been judged good, and its answers are booked behind that, one every three cycles. A reset in between throws them away. They are in front of `ox_next`, so nobody asks for them again, and they are in no `pos_shares`.
One packet says that every order has been filled, 100 shares each; the host notes `ox_next` and `pos_shares` in the last cycle before the reset [simulation, the same in all four builds: one or two clocks, one or two receive lines]:

| Fills in the packet | Resets that lose shares, in cycles behind its last beat | Most shares lost |
|---|---|---|
| 1 | 1 to 3 | 100 |
| 8 | 1 to 24 | 800 |
| 34, the most that fit | 1 to 102 | 3,400 |

- One cycle earlier the packet has not been judged. It is asked for again and `pos_err` is set, as promised. From the cycle behind the last one in the table everything is in `pos_shares`. Every reset in between loses something, and `pos_err` stays 0.
- The weight is low: the reset has to come within 0.65 us of a packet. In random traffic 48 of 1,701 random resets lost something, 9,048 of 26.5 million shares. Behind several packets in a row more than 34 answers can wait, up to 64 (from reading, not simulated as a case).
- Until it is fixed: take the `ox_next` for `cfg_ox_first` at least 300 cycles before the reset, and `pos_shares` right before it. What was booked in between is then sent again and sets `pos_err`, which is the safe side. In the random runs every
  release had arrived 300 cycles behind its packet; that the host may do it like this follows from the rules and has not been simulated as a case of its own.

**28. The read port of the order table.** While the message FIFO is empty its word moves with the other clock, and a block RAM whose address moves at the edge of an enabled port may lose data. So [PTP_CDC.md](PTP_CDC.md) says "The port is now enabled only when a message is accepted",
`syn/cdc.xdc` says the same, and `syn/cdc_check.tcl` waives CDC-13 "because the port is disabled while the word can change". The RTL says `ord_rd_en = accept || dx_first`: a replace reads a second time, one cycle behind its message, whether there is a next one or not. The book behind its FIFO, wired as in the
top level, 156.25 MHz and about 200 MHz [simulation, RTL of 2227c28; the line is the same in the RTL of this branch and on GitHub, since 929e860]:

| 4,000 pairs of messages, every second pair begins with a replace | |
|---|---|
| Reads of the table | 10,000 |
| of these with the FIFO empty | 2,000: the second read of every replace |
| the word in front of the port moved in such a cycle, more than 1 ns behind the edge | 174 times |
| the address at the port moved with it | 0 times |

- What protects the table is the multiplexer in front of the address, which selects the replace's new reference in that cycle. In the RTL that is enough, for the table and for the reference register `k_ref`, whose 64 flops load in the same cycle (that is the waiver for CDC-15, "only when one is accepted").
  In hardware it depends on gates that must not glitch when an input moves that is not selected. One LUT per bit is commonly held to be safe; how Vivado has built these bits is in no report of the repository, and no document was opened for this.
- The check does not see it: `cdc_check.tcl` only asks that the enable is driven by logic. With the multiplexer taken out, the address moves 174 times in the same run (`make -C tests/epoch faults-port`), and the enable is driven by logic as before (from reading; Vivado was not run). The simulation with `MDP_CDC_SIM` looks behind the
  multiplexer, so it would notice that, but no glitch.
- The weight is low: a wrong reason for a waiver, not a wrong order. It matters because the waiver is the evidence for this crossing.
- Idea, not tried: say in the three places what really holds, and let `cdc_check.tcl` check in the routed netlist that between the FIFO's memory and each address bit, and each D pin of `k_ref`, the selection sits in one LUT.

**29. Agreement from before the loss.** Since the fix of finding 26 a heartbeat that says `ox_next` takes `ox_gap` back only "if since the highest number another such heartbeat has come, or 16 packets with messages that were used" ([ITCH50.md](ITCH50.md)). `mdp_ouch_rx.sv` does exactly that
(`agree_q`, `fits_q`), and forgets both when the highest number rises. Usually every loss raises it. But after one packet with a wrong number that is too high, the case of finding 25, a loss below that number does not. Then a heartbeat, or 16 packets, from *before* the loss counts as the second witness, and one
heartbeat that is late by a single packet hides the loss [simulation, receiver alone, RTL of 1b67452]:

| Arrives | `ox_next` | `ox_gap` | |
|---|---|---|---|
| a heartbeat with a wrong number, 1,001 | 1 | 1 | as documented |
| heartbeat, "next is 1", on time | 1 | 1 | as documented: one alone does not count |
| message 2; message 1 is lost | 1 | 1 | right |
| a second heartbeat "next is 1", sent before message 1 and overtaken by message 2 | 1 | **0** | message 1 exists and is not used |
| the next heartbeat, "next is 3" | 1 | 1 | right again |

- The same with traffic instead of the first heartbeat: the wrong number, messages 1 to 16, 17 lost, 18, a late "next is 17": `ox_gap` is 0. With 15 messages, or without the wrong number, it stays 1.
- ITCH50.md names two ways to be deceived: "Two late heartbeats that both say `ox_next`, or one that is 16 used packets late". Here one heartbeat is late, by one packet. So the sentence is wrong as well, and [FIXES.md](FIXES.md), 10, too ("since the gap opened"). `model/ouch_rx.py` has the same rule (from reading), so the
  comparison of RTL and model cannot show it. The bench of the audit could not either: it compared with the rule. The new part, `truth`, compares with what the exchange has really sent.
- Every sequence of 6 packets about messages 1 to 3: without a wrong number no loss is hidden, apart from the two ways that are named (531,441 sequences). With one wrong number at any place 1,889 of 2,125,764 looks at the signal find a loss hidden, in 354,294 sequences. The same with 7 packets: none in 4.8 million
  sequences, and 25,027 of 26.0 million looks. These are shares of all sequences, not of real traffic.
- Would the test notice? With finding 26 planted again it finds 54,562 hidden losses without a wrong number. The criteria were written down before the first run (f2c27b4) and not changed after it.
- The weight is low, lower than that of finding 26: it takes a wrong number, a loss and a late heartbeat, before a second heartbeat has ended the wrong number. `ox_gap` is 1 all the time before, so a host that asks again and again has probably asked for the missing message already. While it lasts, position and exposure
  lack the answer and no signal says so.
- Idea, tried on a copy: forget both whenever a packet comes that starts behind `ox_next` (`if (ev_ahead) begin agree_q <= 1'b0; fits_q <= '0; end`, last in the branch that counts). Then nothing is hidden in all sequences of 6 and 7 packets, and two heartbeats on time still end a wrong number. The price: packets that keep
  overtaking each other keep a wrong number up for longer. The other suites, the timing and the model were not tried with it.
- A second opinion from `agy` came to the same result from reading, and found no cycle in which `ox_next` is in front of what is booked (the fix of finding 27).

**30. Another stock in the same place.** `mdp_itch_top.sv` says that all of `cfg_*` is "written while the pipeline is idle", [PTP_CDC.md](PTP_CDC.md) that it is changed "while traffic is stopped". [ITCH50.md](ITCH50.md) names one setting that needs a reset, the base price. `cfg_watch` needs one as well: the book,
the trading state, the used-up trigger and the exposure belong to the place in the list, and the name is only looked up when a message comes in and when an order goes out. In the test AAPL is in place 0, the design is idle, and MSFT is written there together with a new threshold [simulation, RTL of 1b67452 and of 34f03d9; one
clock, two clocks, and a small size]:

| Before the change | First message about MSFT | Due | What leaves |
|---|---|---|---|
| AAPL offered at $150.30, threshold $150.25 | MSFT offered at $150.50, threshold now $150.40 | nothing | **an order for MSFT at $150.30**, where nobody has offered it |
| the feed has said that MSFT is halted and that AAPL trades | MSFT offered at $150.30, threshold now $150.40 | nothing | **an order for MSFT**, which is halted |
| an order for AAPL has left, its offer at $150.20 is still there | MSFT offered at $150.19 | an order | nothing, the trigger is used up |
| the same, the offer is gone, and the one order has used up `cfg_max_exp` | the same | an order | nothing, refused for the exposure |

- Controls: with a reset at the change (in the second case with `cfg_trading` = 0) all four are right. With the old name left in place, the first case brings the order for AAPL at $150.30, as it should.
- From reading, not simulated: `pos_shares`, `pos_open` and `pos_err` belong to the place too, so shares of both stocks are added up. The old offers go when the feed deletes them, because a Delete is looked up by its reference and not by its name; so the state gets better with time, but nothing says when.
- The weight depends on the host. One that writes the list once a day, before the reset, never sees this. One that swaps a stock during the day and follows the documents buys at a price of another stock.
- Idea, not tried: one sentence in ITCH50.md and in the head of `mdp_itch_top.sv`, "a new name needs a reset, like a new base price". Clearing one place without a reset would need a walk through the order table.
- The criteria were written down before the first run (849383c). The last two cases were added after it. What the other settings do is under "Settings that change without a reset", below.
- A second opinion from `agy` came to the same result for `cfg_watch` from reading.

**31. A step of the clock counts as latency.** [PTP_CDC.md](PTP_CDC.md) calls the step (`ptp_set_en`, `ptp_set_time`) one of "the two controls a PTP servo uses" and defines the latency as the time from the "capture edge of the last market-data byte" to the "launch edge of the first order beat". The design subtracts two values of
the clock. If the clock is stepped in between, the step is in the result. One order, a step 5 cycles behind the one that brings its last byte [simulation, RTL of 34f03d9]:

| Step | One clock: reported (right: 44.8 ns) | Two clocks (right: 83.2 ns) | Stays in |
|---|---|---|---|
| +100 ns | 144.8 ns | 183.2 ns | `lat_max`, `lat_sum`, histogram |
| -12 ns | **32.8 ns**, faster than the design is | 71.2 ns | `lat_min`, `lat_sum`, histogram |
| -100 ns | 4,294,967,240.8 ns, that is 4.29 s | 4,294,967,279.2 ns | `lat_max`, `lat_sum`, last bin |

- Every cycle in which the order is on its way is hit: 7 cycles with one clock, 13 with two (two receive lines: the same number, 3 cycles later). A step outside of them does nothing, and the next order is right. Orders that wait in a queue or for the MAC are on their way for longer.
- The trim, the other control, is harmless: it changed while orders were on their way in the random traffic below, and every value was right.
- What speaks for the design: PTP_CDC.md asks that `cfg_*` is changed while traffic is stopped, and a host may well read that as "steps too". But `ptp_set_en` is no `cfg_*`, and market data does not stop for a servo.
- The weight is low for trading and higher for the numbers that this project shows: one step at the wrong moment ruins minimum, maximum or mean, and nobody can see from the outputs that it happened. No result in the documents is known to be affected; the benches there step the clock only while nothing is on its way.
- Ideas, not tried: one sentence, "after a step pulse `stat_clear` once the orders on their way have left". Or one bit that changes with every step and travels with the stamp, so that such an order is left out of the statistics and counted.

**32. A latency of more than 16.8 ms.** [PTP_CDC.md](PTP_CDC.md), section 5, says that "a latency above 2^32 units (0.5 s) cannot occur, so the upper 8 bits of the latency sum are always zero"; `tb_itch/mutation_test.py` and [mutation_report.txt](mutation_report.txt) say the same about 2^32 units. Two things are wrong with it:
- The unit is 1/256 ns, so 2^32 units are 16.8 ms. The comment in `mutation_test.py` counts with 0.125 ns, which gives the 0.5 s.
- Since 2026-12-27 an order waits for its MAC, without a limit, and the wait counts. With a MAC that takes nothing for 17 ms the design reports 16.9999 ms, 4,351,977,062 units with one clock, which is right, and `lat_sum`, `lat_max` and the last bin are right too [simulation, all four builds].
- The planted fault "sum drops the high bits (equivalent)" then gives a sum of 57,021,235 instead of 4,351,988,531. So it is not equivalent; the suite has no case that shows it, and its count of "48 caught, 1 equivalent" should be 48 of 49. `make -C tests/latency faults` finds it.
- Beyond 2^40 units (4.29 s) the value comes round, as the documents say ("modulo 2^40"): 4.352 s are reported as 0.057 s, and they are in no way marked. To simulate that in minutes each cycle counted as 256 ns.

For both: the criteria were written down before the first run (e718d91), and none was changed. `agy` came to the same result from reading, and corrected that only a step back that is larger than the latency gives 4.29 s.

**33 to 37. The second witness.** Commit b1c2464 (in the author's local `main`, not on GitHub when this was written, so `make -C tests/witness` takes its RTL from the local history) fixes findings 16 to 18: a packet that does not continue its line waits until the next packet of the line, or
the other line, confirms it. The audit played every short history of the two lines on the whole design and compared with the RTL before the change, 93a0798. Where line A only loses packets the fix is right in every case (see "Losses on two lines", below), and of the histories with one wrong number next to a perfect line B it
leaves 518 with harm out of 94,983. All of this is [simulation, one core clock, a small book, all clocks with their edges at the same time; checks inside the RTL on, none has fired]. The author's section 12 in FIXES.md is not finished, so some of this may be known: `tests/lines/lines.cpp` leaves the
histories of finding 33 out of its regular run and says so, and the head of `mdp_itch_frame.sv` names the first half of it.

**33. A loss that confirms.** Line B is perfect. A packet of line A says a number that is k too high, and line A loses the k messages behind it; or it is k too low, and line A has lost k messages in front of it. The next packet then looks as if it came later on the same line, and the wrong one is used:

| Four packets with 2, 2, 0 and 2 messages, line B 20 cycles behind | The book gets | `cnt_gap`, `cnt_ab_lost`, `cnt_ab_wrong_a` |
|---|---|---|
| packet 1 of line A says 2 instead of 1, packet 2 is lost | 1, 2, **2**, 4, 5, 6: message 3 is missing | 0, 0, 0 |

- All histories of 5 packets, each one a heartbeat or 2 messages, with one wrong number (-8 to +12), all losses of line A and six timings: 215,040. In 9,408 of them a loss confirms the number, and 518 of these do harm. No harm of any other kind. Before the change: 94,983.
- A wrong number and a loss next to each other are not independent: whatever damages one packet may damage its neighbour. How often it happens is not known.
- From line A alone nobody can tell, as the author writes. Line B can: it shows the same number with another text. Today the arbiter compares the texts only if both words are in doubt, and otherwise takes line A's. Idea, not tried: count that case, so that at least a signal says that one line is wrong.
- If line B loses one packet of its own as well (4 packets, 141,312 histories), 4,392 do harm, before the change 69,732.

**34. A repeat contradicts itself.** Behind a loss a packet is in doubt. Its copy starts in front of its end, so the framer takes the first one for wrong (`w_no`), and the second one is from then on only right if the next packet starts exactly behind it. If that one is lost too, both are thrown away:
line B loses packet 2, brings packet 3 twice and loses packet 4, and line A has lost packet 3 (the shortest case: `play 40 4 0 0,2,2,2 11.1 1.2.`).

- All histories of 4 packets in which each one is lost, comes once or comes twice, with at most one heartbeat: 4,260 of 199,260 lose messages that arrived, 8,736 in all. The RTL before the change: none.
- Whether a real feed or network ever repeats a packet on one line was not looked up; ITCH50.md has rules for repeats. The weight is low, since it also takes two losses on one line and one on the other. Idea, not tried: remember where the packet in doubt starts, and ignore one that starts there.

**35. Seven tags.** Every packet in doubt has a tag of 3 bits. In the test 24 packets of one message come 4 cycles apart, line A loses every second one, `cfg_ab_hold` is 600, and line B is so much behind and loses one that line A has:

| Line B behind | 200 cycles | 220 | 300 | 400 |
|---|---|---|---|---|
| Messages that go missing if line B has lost them, although line A brought them | none | 17 | 17, 19, 21 | 17, 19, 21, 23 |

- The hold FIFO has room for 256 messages and holds fewer than 24. The RTL before the change loses none. The packets count in `cnt_ab_wrong_a`, whose comment says "or, rare, because too many were in doubt", and the message in `cnt_ab_lost`. [ITCH50.md](ITCH50.md) names one limit, 144 messages.
- The weight is low: it takes a line that loses half of its packets and lines more than 1.3 us apart.

**36. The wait that starts again.** A line that is ahead waits for a word in doubt of the other line, "`cfg_hold` cycles from then on" (`mdp_ab_arb.sv`). When the next packet contradicts that word the next word in doubt takes its place, and the wait starts at 0. In the test line A loses message 3 and
goes on, 400 cycles from packet to packet; every packet of line B has a wrong number, each one smaller than the one before.

- Message 4 is certain when 5 has come. It is used 6,807 cycles later, about 600 behind the last packet of line B, instead of 193 with the RTL before the change. The only bound is a queue that fills up, or the end of the wrong numbers.
- Nothing is lost in the test. But the book stands still on a line that is right, and orders leave late, or do not leave. It takes a line that is broken in this special way: numbers that rise are finding 37, one constant distance is believed anyway.
- Idea, not tried: start the wait again only if the one before has not run out for this word of the line that is ahead.

**37. Any larger number is a witness.** The packet in doubt is confirmed by "a next packet at `cand_q` or behind it", however far behind. Before the change a number 128 or more ahead needed a next one less than 128 behind its end. So two packets of line A that are both wrong confirm each other as soon as the second number is
larger, and the arbiter goes to the first one when line B has been silent for `cfg_ab_hold`. 20 packets of one message, a pause of 700 cycles between two, line B perfect and 30 cycles behind; packets 4 and 5 of line A say a number that is too high by:

| Packet 4, packet 5 | b1c2464 | 93a0798, before |
|---|---|---|
| 1,000, 5,000 | **16 of 20 messages missing**, `cnt_ab_lost` 999 | none missing |
| 10^12, 2 x 10^12 | **16 missing**, `cnt_ab_lost` 999,999,999,999 | none missing |
| 5,000, 1,000 | none | none |
| 1,000, 1,100 | 16 missing | 15 missing |

- From there on everything that either line brings is old. It ends when the feed reaches the wrong number, for a large one never, or with a reset, which empties the book. `cnt_gap` goes up by one, and `cnt_ab_lost` jumps by the distance. With short pauses it waits for the first one longer than `cfg_ab_hold`.
- One flipped bit in each of the two numbers, all 64 x 64 pairs, at pauses longer than `cfg_ab_hold`: messages are missing after 1,830, and 1,829 silence the design. Before the change 731 and 493.
- How likely two wrong numbers in a row with right checksums are is not known. They need one cause, a device on the way that damages numbers and writes new checksums. Against exactly that line B is there.
- Idea, tried on a copy: a later packet only confirms if it starts less than 2^FAR_W behind the end of the one in doubt, as before the change (one flop, `near_q <= (after[63:FAR_W] == '0)`, and `&& near_q` behind `past_q`). Then 70 pairs do harm instead of 1,830, and all 202,752 histories of 5 packets
  with losses only are right. The price: with line B dead, a packet between two losses, the second one of 128 messages or more, is not used, as before the change. The author's tests, the proofs and the timing were not tried with it.
- This one was found by accident, by the first history that was played for finding 36, so it has no criterion from before the run. The promises and suspicions for 33 to 36 were written down before (10fc14b), and none was changed; 33 was too narrow and got its second half. A second opinion from `agy` was not to be had (quota).

**38. The bytes behind the end.** If both lines have lost the same packet, the next one is in doubt on both, and each copy vouches for the other: "the other line, if it is in doubt about the same message with the same content" (`ITCH50.md` of b1c2464). `mdp_ab_arb` compares all 36 bytes that a word has
room for (`CMP = MW - TS_W`). But `mdp_itch_unit` never clears its register, and only the bytes of the message itself mean anything, as the head of `mdp_itch_frame.sv` says. Behind them stands what an earlier, longer message of that line has left, or what the MAC drove on the lanes behind `tlast`. If the lines have
lost different packets before, that differs, and the same message does not count as the same. It then waits for the next packet of its line, in a quiet market for the next heartbeat. `make -C tests/twins check` [simulation, the whole design with a small book, one core clock]:

| Line A loses packets 2 and 3, line B packet 3; packet 4 is a Delete and an offer that the trigger buys, the next packet comes 20,000 cycles later | First beat of the order, cycles behind the start of packet 4 |
|---|---|
| b1c2464 | **20,026** (128 us) |
| b1c2464, an Add of 36 bytes in place of the Delete | 30 |
| 93a0798, before the change | 26 |

- Only the first message of a packet counts, since the verdict is about the whole packet. Every history of 5 packets of one message, each an Add or one short type, each lost or not on each line, at three distances of the lines (98,304 per type). "Late" is 20 cycles or more behind the second copy, or behind the message in front
  if that was used later; the others take at most 8:

| First message | Late of 12,288, zeros behind `tlast` | Late, other random bytes there on each line |
|---|---|---|
| Add, 36 bytes | 0 | 0 |
| Delete (19), Cancel (23), Execute (31) | 3,564 of each | 12,288, 12,255, 12,261 |
| Replace (35) | 0 | 12,246 |

- The right-hand column matters if a MAC leaves something on the lanes that `tkeep` switches off, the checksum for example, which differs between the lines because their addresses do. AXI-Stream allows it, and no document here forbids it. Then lines that have lost exactly the same are hit too. What a real MAC does was not looked up.
- 3,600 random histories with packets of 1 to 6 messages of six types and zeros behind `tlast`: 580 of 1,959 pairs of copies that begin with a Delete, Cancel or Execute are late. 15,000 more with other seeds: 2,443 of 8,407.
- In the eight real windows 57 % of the packets begin with a message of less than 36 bytes [Nasdaq's messages, packets rebuilt by the replay script]. How often both lines lose the same packet is not known; that a burst hits both, but not equally long, is the case to think of.
- Nothing is lost, repeated or altered in any of these histories, and no counter shows the wait. The RTL before the change had no doubt, so it is never late. The author's `test_two_lines_vouch_for_each_other` and `tests/witness` missed it because every packet there begins with an Add.
- Idea, tried on a copy: compare the length and the first 19 bytes, up to the order reference, `[CMP-1 -: 168]` in place of `[CMP-1:0]` in both lines. A narrower compare and no flop more; no Vivado run. Then no message is late, in all the histories above, and `tests/witness` gives the same verdicts as before, as do the 17 tests of the author's `tb_itch/test_ab.py`.
  Two copies with the same number, length, type, time and reference but other shares or prices would pass as the same. The only messages shorter than 19 bytes, S and W (12), can still be late; they change no book. The proofs, the author's `test_arb.py` and the timing were not tried with it.
- The suspicion and the limit of 20 cycles were written down before the first run (dc9b82b). Two things changed afterwards, and `test_twins.py` says so: the 20 cycles now start behind the message in front, which may be waiting its documented `cfg_ab_hold`, and the first bench had Adds that were all alike, which hid most cases.
  For a Replace the suspicion was half wrong. A second opinion from `agy` was not to be had (quota).

**39. Overtaken, not wrong.** If packet 3 arrives before packet 2, it is in doubt. Then packet 2 starts exactly where the line has got to, and the framer takes that for a contradiction: `w_no <= hasm_q && !at_q` in the first branch of `if (fin_ok_q && WITNESS != 0)` in `mdp_itch_frame.sv`. Packet 3 is thrown away, although no number
is wrong. [ITCH50.md](ITCH50.md) has the rule ("the next packet of its line: right if that one starts at the end of the packet in doubt, or behind it, else wrong"), but neither it nor the limits in FIXES.md, 12, say that it costs messages which arrived. `make -C tests/overtake check` [simulation, the whole design with a
small book, one core clock, `cfg_ab_hold` longer than every delay, two heartbeats per line at the end]:

| Arrives on line A | Arrives on line B | The book gets, b1c2464 | 93a0798, before the change |
|---|---|---|---|
| 1, 3, 2, 4 | 1, 2, 4 | 1, 2, 4: **3 is missing** | 1, 2, 3, 4 |
| 1, 2, 4, 3, 5 | 1, 2, 3, 5, 4: **nothing is lost on either line** | 1, 2, 3, 5: **4 is missing** | 1, 2, 3, 4, 5 |
| 1, 4, 3, 5 | 1, 2, 3, 5 | 1, 2, 3, 5: **4 is missing** | 1, 2, 3, 4, 5 |
| 1, 4, 3, 5 | nothing at all | 1, 5: **3 and 4 are missing** | 1, 4, 5 |
| 1, 3, 2, 4 | 1, 3, 4 | 1, 2, 3, 4 | 1, 3, 4: 2 is missing |

- The last row is the other side of it: the late packet, which the line used to throw away, is used now. So the change is a trade, and it was counted both ways. "Punctual" is a packet that arrives on a line before everything that was sent behind it:

| Histories, each on both designs | Messages missing, b1c2464 | Before | Histories in which a punctual packet is missing, b1c2464 | Before |
|---|---|---|---|---|
| Every set of 4 packets in every order, on each line, six timings: 25,350 | 27,804 | 28,764 | 12,540 | 0 |
| The same with 5 packets (`LONG=1`): 637,656 | 1,019,738 | 1,130,688 | 372,108 | 0 |
| 3,600 random ones of 40 packets, one packet in 20 is 1 to 3 places late, nothing lost | **1,999** | 1,095 | 254 | 0 |
| The same with bursts of 1 to 3 losses, one in 20 packets starts one | 6,276 | 4,974 | 585 | 0 |
| One in 100 late, one in 100 starts a burst | 294 | 249 | 29 | 0 |
| No packet late, one in 20 starts a burst (the control) | 0 | 0 | 0 | 0 |

- 9,000 histories per row with other seeds: 4,781 against 2,952, 15,277 against 11,907, 727 against 624, and 0 against 0. The enumeration has mostly orders that no network makes, so the random rows say more.
- Next to a line B that brings everything in order nothing is missing, whatever line A does: all 390 and 1,956 histories of 4 and 5 packets. Nothing is used twice, out of order or altered in any history, and used + `cnt_ab_lost` = sent.
- Every punctual packet that is missing had a late one right behind it on each line that brought it punctually. So it is this rule and nothing else.
- `cnt_ab_wrong_a` counts these packets too. Its comment speaks of packets "not used, because the next one contradicted their number", so the host is told of wrong numbers on a line that has none.
- How often packets overtake each other on a real line was not looked up; UDP does not promise their order. One late packet in 20 is far more than a healthy network has, and the numbers above only compare the two designs.
- Idea, tried on a copy (`tests/overtake/idea.py`): a packet that starts exactly where the line has got to, and ends at or in front of the start of the packet in doubt, confirms that one. One wrong number cannot look like this: the wrong packet would be the one that belongs there, and the next one would start behind it.
  Then the three random rows have 1,107, 5,163 and 249 missing messages, 4, 55 and 0 histories with a punctual one missing, and the first two rows of the first table are right. The last row is as before the change again.
  `tests/witness` gives the same verdicts. Its counts were compared with the log of the run for the idea of finding 38 (the first 290 characters of each line): one differs, in the case of finding 37, two wrong numbers in a row, where 14,397 messages are missing instead of 14,515. It costs a register of 64 bits and a compare in the path to `exp_q`. The author's tests, the proofs and the timing were not tried with it.
- What the idea leaves: a loss right in front of the pair (rows 3 and 4 of the first table). There 1, 4, 3 looks the same as a packet 2 that says 4, followed by a right packet 3, and only the packet behind them, or line B, can tell. Deciding one packet later would need two open packets per line.
- The promises and the suspicion were written down before the first run (cde125e) and were not changed. The case without any loss was not foreseen; it turned up in the random histories. No faults were planted for this bench. A second opinion from `agy` was not to be had (quota).

**40 to 42. Packets that are put off.** Commit 0146eb7 (in the author's local `main`, not on GitHub when this was written; its message says that regression, mutation suites, Vivado and documents are still to come) fixes finding 37: a packet in doubt is only confirmed by one that starts less than 128 messages
behind it. If the next one is further behind, nothing is decided. The packet is put off (`w_keep`), and all that were put off get one verdict later. The fix does what it is for; what holds is under "Checked without a finding". The author's tests have long outages with losses only, and wrong numbers without long
outages (apart from one far too high). `make -C tests/putoff check` plays both together, and copies, and measures the waiting [simulation, the whole design with a small book, one core clock]. "Before" is b1c2464. Promises and suspicions were written down before the first run (2f62d32).

**40. One verdict for all.** Line B is dead. Line A brings k packets, each behind an outage of 130 messages, then one more, and then a packet whose number is wrong and too low: 9, which lies between what the line has got to and the first packet that waits. With k = 1 that is one flipped bit in 265. The framer takes it for a
contradiction of everything that waits (`else if (!ppast_q) w_all_no <= prev_vld_q` in `mdp_itch_frame.sv`):

| Packets put off, k | 1 | 2 | 3 | 4 | 5 | 6 |
|---|---|---|---|---|---|---|
| Intact packets thrown away, 0146eb7 | 2 | 3 | 4 | 5 | 6 | 7 |
| Before | 0 | 0 | 0 | 0 | 0 | 0 |

- Before the fix each outage confirmed the packet in front of it, so number 9 was long behind and the packet passed for a repeat. The author's target 3 (FIXES.md, 13) is "One wrong number does no more harm than before the change"; it was measured without long outages.
- Every history of 5 packets (there, lost, or 130 messages lost) with one wrong number, about 25 for each place, two timings, 17,128 with a dead line B: 28 miss more than before, none fewer. In all 28 the number is too low and hits a packet that waits.
- With a line B that brings everything none of 17,128 misses more than before, and 96 miss fewer. If line B has the long outages too, 9 miss more and 9 fewer: packets that wait give a wrong number that a loss confirms (finding 33) more time, or less. No finding.
- The weight is low: it takes two long outages, a wrong number that is too low by the right amount, and a line B that does not help.

**41. The head of the queue.** `mdp_ab_arb` sees only the first word of each line. A packet that was put off stays there until its line has a proof. Behind it stands the packet that ended the outage. Line B has brought that one too, so the two copies would vouch for each other, but the arbiter never sees both:

| Both lines lose packet 2 and an outage of 128 messages; the packet behind that is an offer that the trigger buys, the next one comes 20,000 cycles later | First beat of the order, cycles behind the start of that packet |
|---|---|
| both lines have lost the same, 0146eb7 or before | 24 |
| line A has also brought one packet in the middle of the outage, before | 70 (`cfg_ab_hold` is 40) |
| the same, 0146eb7 | **20,027** (128 us); 2,027 if the next packet comes after 2,000, 427 after 400 |

- Line A has brought **more** than line B here, and that is what delays the order. The wait ends with the next packet or heartbeat of the line and has no other bound; `cfg_ab_hold` does not end it, because neither line is ahead for certain.
- 3,600 random histories with losses only: of 12,108 packets that both lines brought 46 are used later than before, 3 of them by more than `cfg_ab_hold` + 20 cycles. 18,000 with other seeds: 230 and 15 of 61,087. None is earlier by that much. In all 46 one line had put a packet off.
- How often a real outage looks like this was not looked up. That a burst hits both lines, but not in exactly the same places, is the case to think of, as for finding 38.
- FIXES.md, 13, target 4, promises the old cycle only for a packet that is confirmed "from less than 128 behind". So this breaks no promise of the author, but no document names the price.
- Idea, not tried: if both lines show words in doubt with different numbers for `cfg_ab_hold` cycles, trust the smaller one, as the arbiter does already if the other line is ahead for certain. The price would be a wrong number that is too low on one line while the other one is in doubt.

**42. The copy.** A packet waits, the next one comes 128 messages or more behind it, and then the first one comes once more. The copy starts in front of everything that waits, so the same rule as in finding 40 throws both away; then the packet behind them contradicts the copy (`putoff play 40 70 20 2,2,130,2,2 .1.r1 dead`).
Of 388 histories of 5 packets with one such copy and a dead line B 36 lose messages, 144 in all, before the fix none. With a line B that brings everything, or everything but the long outages, none does. It takes a line that repeats packets, as finding 34 does.

- Idea for 40 and 42, tried on a copy (`tests/putoff/idea.py`): a packet that starts in front of those that wait contradicts only the newest one. The others go on waiting, and one flop says that the packet in doubt now stands in front of them: what proves it right proves them wrong.
  Then one packet is lost in the table of finding 40 for k = 1 to 4, and two for 5 and 6, where the last one finds no tag. The 28 histories become 18, the 144 messages 72, and nowhere is more missing than without it. It is only a part of the answer: the newest packet is still lost.
  The author's bench of 0146eb7 gives the same counts with and without it: all pairs of flipped bits (70 do harm), all 42,336 pairs of wrong numbers, `wide 5 2 130`, repeats, and one wrong number with and without losses on line B. The author's cocotb tests, the proofs and the timing were not tried with it, and it does nothing for finding 41.
- Corrected after the first run, in the bench: the directed test for finding 40 expected one lost packet before the fix, as the suspicion said. It is none. No promise was changed. The runs with 6 packets (`LONG=1`) were not made. A second opinion from `agy` was not to be had (quota).

**43 to 45. Which packets of a line are believed?** `formal/README.md` says that the rule for packets in doubt is "tested, not proved". `make -C tests/verdict check` compares it, for the framer and `mdp_ab_trust` alone, with a reference that is written from the text of `ITCH50.md` (the version of the fix, not committed yet
when this was written) and the comments in the RTL, and replays what it finds on the whole design. The rule is built as it is described; what holds is under "Checked without a finding". These three are what the rule itself does. "Before" is b1c2464. Promises and suspicions were written down before the first run (9e73a74) [simulation].

**43. The place where the line stands.** `exp_q` is the number that the line has got to, and a packet that starts exactly there is believed without a witness (`sure = (ahead == '0) || ...`). Before the fix each packet behind an outage confirmed the one in front of it and `exp_q` went along. A packet that is put off does not move it.
Line A misses 130 messages, brings 131 and 132, misses 130 more, brings 263 and 264, and the next packet, 265 and 266, says that it is number 1. Line B is silent up to 264 and brings everything from there on:

| | Used by the book | Missing although they arrived |
|---|---|---|
| 0146eb7 | **265, 266, 265, 266**, 267 ... | 131, 132, 263, 264 |
| Before | 131, 132, 263, 264, 265, 266, 267 ... | none |

- An execution or a cancel that is used twice would take its shares off twice (from reading; the test has Adds). `cnt_ab_wrong_a` says 2, and those are the two packets that were right.
- With a line B that brings everything, or has the same outages, there is no harm. With a dead line B the messages are used once, under the wrong number.
- All histories of 6 packets (there, 2 messages lost, or 6 lost, which is far with 2^`FAR_W` = 4) with one wrong number: of 41,796 the fix believes a wrong one in 21 where the RTL before it did not, and the other way round in 21. All 21 say exactly the place where the line stood.
  With two wrong numbers it is 1,624 of 925,020, against 45,449 the other way round, so the fix is a clear gain there. 66 of the 1,624 are longer stories: a number between that place and the packets that wait is no longer old, and a later packet confirms it.
- The weight is low: one value of the number does it, a single flipped bit only if the distance is a power of two.
- Idea, tried on a copy (`tests/verdict/idea.py`): while packets wait, a packet at `exp_q` is in doubt like any other. Then none of the 21 is left and 110 of the 1,624, nothing is used twice in the case above, and no more intact packets are lost than without the idea. The four packets of the table are still lost, that is finding 40.
  The price: a line that goes on behind two stray packets is believed one packet later. The author's tests, the proofs and the timing were not tried with it. The idea for 40 and 42 (`tests/putoff/idea.py`) does not help here.

**44. Late, with an outage in between.** Findings 39 and 40 together. Line A brings 131 and 132, then 265 and 266, and only then 133 and 134, which were sent in front of the outage:

| Line B | Messages missing although they arrived, 0146eb7 | Before |
|---|---|---|
| dead | 131 to 134, 265, 266 | 265, 266 |
| brings 265 and everything behind it | 131 to 134 | none |
| brings everything | none | none |

- Packet 133 fits exactly behind the one that waits, but the two messages of packet 265 have been counted in between, so it passes for a contradiction (`p_in`), and all go. `cnt_ab_wrong_a` says 3, and no number is wrong.
- All histories of 7 packets with one that arrives a place late: 4,978 intact packets not used instead of 4,630 (3,044 histories, `LONG=1`). None is better than before.
- The weight is low: the packet has to be late by the whole outage, 128 messages or more. How often that happens on a real line was not looked up.

**45. The counter.** `w_drop <= far_q`, and `far_q` is set for everything that is not certain while no place is free, also for a packet that brings nothing new and needs no place. In the test seven packets wait for `cfg_ab_hold` next to a dead line B, then four repeats come: `cnt_ab_wrong_a` is 4, every message is used, none is missing.
`ITCH50.md` counts there what is wrong, finds no place or has a number of 2^63 or more. So was it before the fix. Heartbeats that show a loss count as well (from the comparison of the two modules, not replayed on the whole design).

- One more difference between text and RTL, without a number: "a later packet that starts closer behind the one in doubt than there have been messages since contradicts it". The RTL counts no further than 128 (its comment says so). With more messages under wrong numbers, which takes two packets of them at least, a packet 128 or more behind
  only puts the one in doubt off (`test_the_count_stops`). The text should name the limit.
- Corrected after the first runs, all in the bench: the reference had the limit of 128 built in, which would have hidden the last point; what a packet without a place does if it starts in front of where the line stands, which no text says; and the explanation of finding 43, which at first left out the 66. Promise P18 was too narrow
  (a wrong number that is just the one that is due makes the line look right, before the fix too: 152 histories, 426 before). No promise was changed. A second opinion from `agy` was not to be had (quota).

*Smaller points*, all in [CLAIMS.md](CLAIMS.md): the limit of 213 orders (finding 10) still stands in the README; "no order leaves until it trades again" leaves out orders that are already in the queue; the sentence on the
229 orders due leaves out 7 that nobody asked for.

## Checked without a finding

- **The rule for packets in doubt, apart from findings 40 to 45**: framer and `mdp_ab_trust` of 0146eb7 do what the text says, behind every packet of every short history. `make -C tests/verdict check` [simulation, the two modules alone, one line]:
  - Every history of 5 packets that start at 1 to 14 or at 2^63 and have 0 to 2 messages, with 2^`FAR_W` = 4 so that every distance of the rule fits in (`LONG=1`, 188,721,945 steps; 4 packets in the normal run): the verdicts on all packets so far, the messages handed over, their numbers, and what the line says about messages it has not brought. No difference.
  - 4 million random histories of 12 packets at the size that is built (128) and 4 million at the small one, with seeds other than the regular ones, with pauses of 0 to 6 cycles and more than seven packets in doubt: no difference but the counter of finding 45. This is a comparison, not a proof.
  - Losses only: in all 9,840 histories of up to 8 packets, with short and long outages, every packet that arrived is believed.
  - Would it notice a wrong design? 34 of 34 planted faults (`make -C tests/verdict faults`), with the checks in the RTL compiled out. At first one passed, messages of a later packet that are not counted; it needs more random histories, and has them now.
  - Not covered: the arbiter and its `trust`, which takes part in the verdict, places that become free again, damaged packets, a reset in the middle, numbers between 15 and 2^63 other than at random, two wrong numbers next to a late packet, timing.

- **Packets that are put off, apart from findings 40 to 42**: the fix of finding 37 (0146eb7) loses nothing if packets are only lost, whatever the length of the outages. `make -C tests/putoff check` [simulation, the whole design with a small book]:
  - 21,600 random histories of 40 packets with short losses and outages of 128 messages and more, on one line or both, line B dead in one of eight: nothing that arrived is missing, repeated, out of order or altered, and used + `cnt_ab_lost` = sent. In 1,628 of them a packet was put off.
  - One wrong number on line A next to a line B that brings everything: none of 17,128 histories with long outages misses more than before the fix.
  - Would it notice a wrong design? Three of five planted faults [by hand, not a target of the Makefile; the checks in the RTL were active]: a packet between two outages is thrown away, packets that were put off are never confirmed (messages missing, and in one run a check in the RTL stopped it), and a packet that repeats a part of the one in doubt counts as a witness.
    Two passed: packets that are never found wrong, and messages under a wrong number that are not counted. Both need two wrong numbers in a row; the author's `tests/witness/faults.py` has them on its list, and was not run here.
  - Not covered: two wrong numbers together with long outages, more than 7 packets that wait, packets that overtake each other (finding 39) next to long outages, drifting clocks, timing.

- **Losses on two lines, apart from findings 33 to 38**: with the second witness of b1c2464 every message that comes intact on at least one line reaches the book, once, in order and unaltered, if packets are only lost or damaged. `make -C tests/witness check` [simulation, the whole design with a small book]:
  - Every history of 5 packets (each one a heartbeat or 2 messages, each one lost or not on each line, six timings, and line B dead): 202,752. Every one of 6 packets of one message: 1,597,440 (`LONG=1`). 29,400 random ones of 40 packets with bursts, damaged packets and lines up to 200 cycles apart, with other
    seeds than the regular run: no difference. Two heartbeats at the end are part of every history; without them a last packet behind a loss waits, as the author's own xfail says.
  - The counters agree with the feed in all of them: messages used + `cnt_ab_lost` = messages sent, `cnt_ab_miss_a/b` = the holes of each line, `cnt_ab_wrong_a/b` = 0, `cnt_gap` = 0 exactly if nothing was lost. The RTL before the change left 50,592 of the 202,752 with a loss that no counter had (finding 17).
  - 163,411 wrong numbers of line A that are not next to a loss, many in one run, next to a perfect line B: no harm. If both lines lose the same packet, the next message is used 8 cycles behind the end of the second copy, before the change 6.
  - Would it notice a wrong design? 20 of 20 planted faults (`make -C tests/witness faults`), with the checks in the RTL compiled out. Six of the first 21 passed at first: one could never have shown and was dropped, two were moved to the line that lies, and for all five the bench got more traffic.
  - Corrected after the first runs, all in the bench: it stopped too early where the waits for several holes add up, and its book was smaller than the design allows; with an allowed size every count was the same.
  - Not covered: histories longer than 6 packets other than at random, messages of other lengths than an Add of 36 bytes (finding 38), lines whose clocks drift (`tests/lines` has them), `cfg_ab_hold` = 0, two clocks for the core, more than 144 waiting messages, packets that overtake each other (finding 39), wrong numbers on both lines, metastability, timing (the author's runs 55 to 57 in `syn/runs`).

- **The latencies that the hardware reports, apart from findings 31 and 32**: every one is the time that passes on the ports. `make -C tests/latency check` [simulation, RTL of 34f03d9; one clock, two clocks, two receive lines, both]. The entries for `tests/send` below left the values out:
  - 48 random runs: 942,452 orders, 904,239 values (an order in the very cycle of a clear has none, as documented). With one line each value is exact to 1/256 ns. With two lines the stamp is 3 to 4 cycles behind the edge of the line, as ITCH50.md says; a line that is faster than `clk` adds up to 1 ps for each beat of its frame.
    4,819,837 more values in 128 longer runs with other seeds: no difference.
  - Minimum, maximum, sum, count, last value and all 64 bins, read through the port after each burst (24,361 times), are those of the orders since the last `stat_clear`. 90,450 clears, 38,213 of them in the cycle in which the MAC takes an order and 5,311 in the one behind it: an order is in all of the statistics or in none.
  - Came up at least 1,857 times in each build: an Add, a Replace and the first message behind a halt as the cause, damaged and repeated packets, a MAC that is not ready, a trim that changes and a clock that comes round while the order is on its way, the kill switch. With one line also orders that waited for more than 100 cycles.
  - Would it notice a wrong design? 31 of 31 planted faults (`make -C tests/latency faults`), two of them in two builds. One shows only when the MAC stands still for 17 ms, and one, a latency for an order that was cut, only in the 3 of 9 runs that use the kill switch.
  - Corrected after the first run, all in the bench: the order of its causes, a read enable that stayed up, a clear in the middle of the comparison, frames without a gap, and lines that drifted further apart than `cfg_ab_hold`, which lost messages as ITCH50.md says it does. The bench now fails if a message is lost or the lines are too far apart.
  - Not covered: with two lines, which of two intact copies a stamp belongs to if both would fit (either passes); two reads of the histogram at once; counters that come round; the board, so MAC, PHY and transceiver are in none of these numbers; metastability.

- **Settings that change without a reset, apart from finding 30**: while the design is idle, a new value acts on every message that comes later and on nothing else. `make -C tests/settings check` [simulation; RTL of 1b67452, and again with the hold FIFO of 34f03d9]. The proofs of `tests/trigger` and `tests/epoch`
  take most settings for fixed while running, and the other random benches of the audit set them once for each reset:
  - 5.5 million random messages in three builds (one clock, two clocks, and 2 stocks with a small order table), stopped and drained again and again to change one or several of (82,930 new values in all): on/off, microprice, its edge, guard, order size, largest size, limit on the exposure, thresholds, collars, kill switch, everything fixed in the order
    frame, port and session of the feed. Every book update, refusal, risk reject and order frame is the one of a reference that is written from ITCH50.md and reads its settings for every message, with one clock in the same cycle too. 9.7 million more with other seeds on the RTL of 34f03d9: no difference either.
  - Book, exposure and numbers stay. Nothing leaves on a change itself, and a used-up trigger does not fire again because a setting went away and came back. `cfg_trading` and `cfg_ox_first` do nothing before the next reset. Packets with the port or the session from before a change (17,333) only count as bad.
  - How long a change takes: threshold and collar needed a pause of up to 537 cycles of the book's clock in front of the next packet, the longest that four seeds showed; other traffic showed 454, so it is no limit. It is below the 579 cycles up to the decision that `tests/trigger` proves, and the 1,024 of ITCH50.md. For the others none was needed, with one clock or two.
  - Each setting mattered: at least 2,031 decisions in each build would have been different with the old value, or, for the frame and the feed, orders and book updates came behind such a change.
  - Would it notice a wrong design? 27 of 27 planted faults (`make -C tests/settings faults`), like a limit that is only read at a reset, a collar that is worked out once, or a trigger that is armed again when the design is switched off (seen in 1 of 8 runs, the others in all 8).
  - The promises were written down before the first run (849383c) and none was changed. Added after it, in the bench: packets from the old port or session, which `agy` had missed in it; sessions that differ in one bit, because a planted fault had passed without them; and that the other settings need no pause.
  - Not covered: a base price without a reset (ITCH50.md asks for one), a session that starts at 1 again ([SHARED.md](research/SHARED.md), 5), changes while messages or orders are in the design (the documents exclude them), `cfg_ab_hold`, `cfg_pos_en`, a new prefix or address while answers are due, metastability.

- **Which order never left**: the order tracker is told the right number for every order that the kill switch takes out of the TX FIFO. `make -C tests/cut check sim faults` [formal and simulation; RTL of 1b67452, whose way of an order to the MAC is byte for byte the same in 34f03d9].
  `tests/track` had to take this for granted (`e_cut` there), because the number comes from a counter in `mdp_itch_top.sv` that was in no proof. If that counter were wrong once, every later kill would take the open shares of the wrong order out of `pos_open`:
  - Proved on the real top level, with its transmitter, TX FIFO and kill switch at the size that is built, for any length of time, with one clock, two clocks and two receive lines. Book, framers, receiver and crossings are cut out and may do anything in any cycle; so may the MAC, the kill switch and the reset.
    The checker reads each order's number from the bytes on `m_axis`, not from the design's counters.
  - Every order that begins goes to the MAC once, whole, or is cut once, never both and never neither. The tracker hears the numbers 1, 2, 3 ..., with the shares and the stock that are in the frame. A cut comes 11 cycles or more behind the start of its order, 12 or more behind the last cut, and never names an order with more than 7 behind it, so all that `e_cut` asks for holds.
  - An order that has begun but is not on `m_axis` when the kill is seen never leaves, also if the kill lasts one cycle, and no order is cut without a kill. Each frame that goes out gives one latency, from its own stamp; an order that was cut gives none.
  - The same checker in simulation, with random modules in place of those that are cut out: nothing fails in 96 million cycles for each of the three builds. All 10 situations that matter come up at least 263 times with one clock. With two clocks 7 do, and the other three cannot, because no frame begins there while the kill is on (`i_two` in the proof).
  - Would it notice a wrong design? 27 of 27 planted faults break a promise, each in all 16 runs. Three more edits that should change nothing pass 96 million cycles each; that they are the same is not proved.
  - The promises were written down before the first run (1363a74). Two were too weak and are stricter now, none was relaxed: a planted fault that throws away the first good order behind a kill had passed, so `a_why` was added; and `a_known` asked for less than `tests/track` needs. Corrected in the checker: a marker that was not
    cleared at the end of a frame, and lemmas about registers. The planted faults were meant for the solver, which was too slow for 52 cycles, so they run in simulation.
  - Not covered: that the order which a frame takes from the order queue, or past it, is the one that was decided (from this proof; `tests/send` compares it in simulation); the end of a kill for orders that still wait in that queue; 2^32 - 16 orders or more without a reset; a MAC that is not reset together with the design (finding 20); Vivado's netlist.
  - A second opinion from `agy`, from reading the RTL and the checker as it was before the two corrections: no input for which the number is wrong, and no hole in the checker. The second part was too kind, as the planted fault showed.

- **A read of the hold FIFO no longer addresses the memory** (34f03d9): the change does what it says and nothing else. `make -C tests/hold check faults paths` [formal, and Yosys' netlist; RTL of 34f03d9, only in the author's local `main` when this was written]. The author's tests and proofs compare the
  FIFO with a rule. Here the reference is the FIFO as it was in 88ab015, side by side with the new one:
  - Proved: `rd_valid`, `rd_data`, `count` and `ovf` are the same in every cycle, for every input and any length of time, with resets in any cycle, and `rd_data` also while nothing is valid. At the three sizes that are built (344 x 128 one line, 408 x 256 two lines, 69 x 64 answers of the exchange) and at
    8 x 8 and 8 x 4, the smallest depth that the module allows. The 69 x 64 one is not among the proofs of [formal/README.md](../formal/README.md). So what is known here about the design with the old FIFO, open findings included, holds with the new one.
  - The only assumptions are a reset at the start and that a packet is not good and damaged at once. `formal/frame_end.sv` proves the second one for the framer, and `mdp_ouch_rx.sv` cannot do it by the way it is written (`good` and `fin_q && !good`). If it happened, old and new would differ (`make both`).
  - In the netlist, alone and in every hold FIFO of `mdp_itch_top` with one line, two lines and two clocks: `rd_en` does not reach the read address, all bits of the address are flops, and no compare is behind `rd_en`. The same rules do find `rd_en` in the old address, none of whose bits is a flop.
  - The price is W + AW flops a FIFO, "about one word": 351, 416 and 75, so 832 for the two of two lines. What the commit does not mention: `rd_en` can now change the next value of 862 flops instead of 446 in each FIFO of two lines (729 instead of 378 with one). The late signal goes from an address to a wide
    choice, and whether that closes 6.4 ns only Vivado can say.
  - Would it notice a wrong design? 19 of 19 planted faults show at the ports, and two more edits are proved to change nothing, among them the one that the author's fault list calls equivalent. All 8 situations that matter come up, like a new word behind one whose packet was damaged, or a reset of a FIFO that has been full.
  - The author's own checks, run again on 34f03d9: every state at 64, 128 and 256 places (232.7 million steps; the Makefile only asks for 128), the proofs, 11 of 11 and 34 of 34 planted faults, lint. The audit's benches for two lines, for the receiver and for resets under load give no new difference; the 15 cases of
    open findings in `tests/lines` still fail as they did [simulation].
  - The promises were written down before the first run (8ed6ebd) and did not change. Corrected after it, all in the bench: the first run failed because the checker also compared places of the memory that had never been written, and because its induction was one step too short; and `paths.py` now only takes flops without
    asynchronous pins for registers, which `agy` had pointed out.
  - Not covered: timing. -0.863 ns is in the report of run 51, on the path that the commit names. The -0.704 ns in the head of `mdp_pkt_fifo.sv` is in no report in the repository, and there is no run of the new RTL yet. Also not covered: Vivado's netlist, values before the first reset.
  - A second opinion from `agy`: no input for which the two differ, and no hole in the proof.

- **From the bytes of a message to the order**: decoding, the price window and limits of each stock, trading halts, the guard and the microprice do what ITCH50.md says. `make -C tests/trigger check` [formal; `mdp_itch_book.sv` of 2227c28, byte for byte the same in 810bfbc,
  the newest commit of the author's local `main` when this was written]. [formal/README.md](../formal/README.md) names decoding, price test, microprice, `fired` and halts as not proved. The rules are written down again in prices, not in levels:
  - Proved at the size that is built (8 stocks, the limits and the decision in a run of its own for each) and at the smallest one, for any feed, a message in every cycle, any prices, names and limits, and a reset at any time:
    a message is refused for the first reason in the order of the model; a name that is in the list twice means its first place; a price is a level if and only if it is base + n x tick in 33 bits, so windows that end at 2^32 do not come round;
    and an order or a refusal comes if and only if the condition holds behind this change of the stock and did not behind the one before, with the right price, shares, time stamp and reasons. A Trading Action counts for exactly the messages behind it.
  - The microprice without a division equals 16 x ticks x ask shares <= E x (bid + ask shares) for every pair of sizes, every spread and every E, also where the stored sum of the sizes wraps. Asked in 512 cases, one for each E and spread; one question for all found no answer in 8 minutes.
  - A changed threshold or collar is in force after 579 cycles at the latest (8 stocks). ITCH50.md says at most 1,024 plus a few, so it is on the safe side.
  - Would it notice a wrong design? 49 of 49 planted faults (`make -C tests/trigger faults`), 47 of them by a broken promise, two only because the induction does not go through any more: they show behind the next sweep or a whole row of levels, too far for a search. The design as it is passes the same
    search in the three parts where that can be asked. All 22 situations that the promises are about can come up (`make -C tests/trigger cover`).
  - The promises were written down before the first run (08df1f4) and none was weakened. Changed after it: the microprice became a part of its own, because the solver did not finish; a marker in the checker that a reset did not clear; and in the cover points and planted faults, not in the proofs, a start state that
    contradicted itself, one that kept the limits at 0, and two situations that cannot exist. Without the control with the unchanged design 17 faults would have counted as found although that design failed as well.
  - What the proof takes for granted is in the head of `trig_props.sv`: names, base prices, sizes and switches that do not change while running; and best prices, sizes, their sum and spread that belong together. `formal/book_rows.sv` proves the latter for stock 0 at the built size and for both stocks at the smallest.
  - For the documents here: [formal/README.md](../formal/README.md) in `main` says that `mdp_itch_book.sv` has not changed since its proofs of 2026-12-27. It has, in 03d55cf, 5846ea0 and 2227c28. Only the exposure changed, and FIXES.md says that the proofs were repeated at the smallest size, but those at the built size were not.
  - Not covered: limits that change in the middle of traffic, before they are in force; the limits that `mdp_itch_top.sv` tightens (999,999 shares, $199,999.99); settings that cross to a separate core clock; Vivado's netlist; whether the rules are good ones.
  - A second opinion from `agy`: no way for a wrong order past the promises. It did find that the decision part took the results of the other parts for granted in cycles with a reset too, where they do not prove them. That is closed now, and the decision, the microprice, the cover points and the planted faults have run again.

- **The exposure gate with its epochs, and what may look at the memory of a crossing, apart from finding 28**: the gate is never too loose, and never too strict without the reason that ITCH50.md gives. `make -C tests/epoch check` and `cross` [formal, and Yosys' netlist; RTL of 2227c28, only in the author's
  local `main` when this was written]:
  - Proved at the size that is built (8 stocks, 13 bits of epoch, each stock in a run of its own) and at a small one (2 stocks, 2 bits), for any length of time, any order size, limit, feed, clears, releases and resets: the shares counted since the last clear, less those of these orders that came back, stay
    within the limit in every cycle. An order carries the number of its epoch. It is refused for the exposure if and only if it did not fit two cycles earlier. A release counts from two cycles behind its arrival on, only for its own stock and epoch, and never in the last epoch.
  - 5846ea0, the RTL in front of that commit, keeps the same promises at the ports (`make -C tests/epoch before`). That the two are equal cycle by cycle was not proved as such.
  - Every path between two clocks of the top level with two receive lines and a core clock (four clocks, 11,798 flops): no flop without an enable, no reset, no enable and no output looks at the memory of a crossing, and a flop of another clock is only seen by a synchroniser. For the output registers inside the FIFOs only the enable is asked for here; `tests/track` proves the rest for the order queue. In 5846ea0 the
    same rules find exactly one place, `rl_v`, which is the one that 2227c28 repairs.
  - Would it notice a wrong design? 20 of 20 faults planted in the gate break a promise at the ports, one more edit is proved to change nothing. 11 of 11 planted in the crossings are found (`make -C tests/epoch faults`).
  - The promises were written down before the first run (6f5ad69). Changed after it, and this matters for one of them: the rule "the enable is 0 while the FIFO is empty" **was broken** by 444 bits, those of finding 28 (`k_ref` 64, the entries read from the table 380). They now pass by a second rule, that no
    bit of the memory gets through the gates in front of D, and are listed in every run. The promises at the ports of the gate did not change. Each stock got a run of its own because a free choice was too slow, and 5846ea0 got its own version of one statement about a register.
  - What the proof takes for granted is in the head of `gate_props.sv`: limits that do not change while running, no more shares back than the orders had (`tests/track` proves that for the tracker), no decision in the cycle behind a reset, fewer than 2^32 - 2 clears.
  - Not covered: Vivado's netlist, metastability, the skew between the bits of a pointer, the build with one clock in the check of the crossings, whether the trigger and the price collar in front of the gate are right (here they are free). A second opinion from `agy` was not to be had (quota).

- **A reset while orders, answers and both receive lines are busy, apart from finding 27**: nothing of the old run shows up in the new one. `make -C tests/restart check` [simulation, RTL of 5846ea0, all four builds: one or two clocks, one or two receive lines]. This is the first
  audit test of two lines together with a separate core clock and with the answers of the exchange:
  - 48 random runs, 59 million cycles, 4.9 million messages, 938,103 orders decided, 1.9 million messages of the exchange, 1,701 resets of 4 to 43 cycles. 903 of them hit orders or offers on their way, 568 cut a frame, 729 ended in the middle of a received packet. Core clocks of
    5.000, 4.003 and 7.997 ns; lines up to 100 cycles apart, with 513,765 messages that only one of them brought intact. 64 longer runs with other seeds, 150 million cycles and 4,704 resets: no difference either.
  - Behind every reset: every offer brings one decision, in order; no order from before leaves; the numbers start at 1; the exposure is never below the shares at risk since the reset or the last clear and never above the limit; position and warnings are, whenever compared (230,573 times), those behind
    some message in front of `ox_next`. Every share that the exchange sold is in the position of its run, reported by `pos_err`, or lost as in finding 27.
  - Would it notice a wrong design? 22 of 22 faults planted in the resets and the wiring of the top level (`make -C tests/restart faults`). Answers that outlive the reset show in only 1 of 6 runs.
  - The criteria were written down before the first run (4d5a6ba; that commit was amended after the run, only to take out copies of RTL files that did not belong in it). Corrected after it, all in the bench: a packet that the reset cut off in the middle, which is finding 19 and no real MAC does; and more packets that are still arriving when the reset ends, because at first
    they came up less than 100 times in three builds, which the criteria do not allow.
  - The author's next change of the RTL, 2227c28 (the epoch of a release is looked at one flop later), came during this work. `make REV=2227c28 check` gives the same result, down to every count.
  - Not covered: metastability, a MAC that is not reset together with the design (finding 20), a feed that goes on with its numbers behind the reset (here it starts at 1 again), broken trades and answers that overtake each other around a reset beyond what the random traffic brings, order sizes other
    than 100 shares. A second opinion from `agy` was not to be had (quota).

- **The receiver of the exchange's answers, apart from finding 26**: every answer of an intact packet comes out once, in order, with the right kind, order number and shares, and nothing else does. `make -C tests/receiver check` [simulation, `mdp_ouch_rx.sv` of 5846ea0 alone, against a
  receiver written for this test]. Records are compared one by one, `ox_next` in every cycle, `ox_gap` and the four counts from 6 cycles behind a packet on:
  - 24 random runs, 124 million cycles, 1.95 million records: packets lost, late, repeated, cut, damaged, with a wrong number, count or header bit; 17,378 resets at any beat; readers of any pace, with 2,966 packets that found the hold FIFO too full. 16 longer runs with other seeds, 275 million cycles: no
    difference either.
  - 304,059 shapes: every type in every lane, with every length from 0 to 90 bytes and around the limits, cut after every byte, a reset in every cycle, every header bit flipped. The packet behind it is always read as if nothing had been.
  - Every sequence of 5 packets out of 17 about messages 1 to 4, without a pause (1.4 million), and once of 6 (24.1 million, `DEPTH=6`): `ox_gap` follows the rule in ITCH50.md exactly. What is wrong in finding 26 is the rule.
  - Would it notice a wrong design? 46 of 46 planted faults are noticed (`make -C tests/receiver faults`). At first one passed, because an impossible length never stood in the last message of a packet; now it does. One more edit changes nothing.
  - The criteria were written down before the first run (81618cf). Corrected after it, all in the bench: two mistakes about a hold FIFO that is nearly full, which looked like faults of the design. The second one showed only in 2 of the 16 longer runs, so the regular ones are longer now.
  - Not covered: the wiring in `mdp_itch_top.sv`, numbers beyond 2^32 - 1, other sizes of the hold FIFO. The length fields of IPv4 and UDP are not compared by the design (from reading, not simulated). Nasdaq's documents were not opened again: lengths and offsets are those of `tests/answers`. A
    second opinion from `agy` was not to be had (quota).

- **The order tracker that looks and writes in separate cycles, and the register behind the order queue**: every answer counts once and exactly as the table in the head of `mdp_order_track.sv` says, for every timing of orders, answers and
  resets. `make -C tests/track check` [formal, RTL of 0d8b971 and of 5846ea0, both only in the author's local `main` when this was written; the files here fit the newer one]:
  - Proved at the size that is built (8 stocks, 1,024 orders) and at two small ones, for any length of time: an order that leaves is entered after two cycles at most. A record is taken every third cycle, and position, open shares, `pos_err`, release and events are those of a
    ledger that does one thing at a time. An order that has lost its place in the ring is unknown from that very cycle on. New in 5846ea0: an order that never left takes its open shares along and nothing else, waits two cycles at most, and keeps no record from coming in. A fill or
    a broken trade with a token from before a reset sets `pos_err` and changes nothing else.
  - Proved as well: the transmitter takes orders at least 12 cycles apart and numbers them 1, 2, 3 ... from the reset on, which the tracker relies on. The order queue with its output register (120 bits x 128, and 4 x 4) loses, repeats and changes no word, for any two clocks.
  - What the tracker's proof takes for granted: no answer names an order in the very cycle in which that order is entered. Without this the tracker gives back the shares of the order that had the place before (`make -C tests/track early`). At that moment the
    order has 12 beats still to go, so no real answer can do it. And, for 5846ea0, that the number of an order that never left is the right one. It comes from a counter in `mdp_itch_top.sv`, which is not in this proof. Proved since: `tests/cut`, above.
  - Would it notice a wrong design? 39 of 39 faults planted in the tracker, the transmitter and the queue break a promise at the ports (`make -C tests/track faults`). Three more edits are proved to change nothing.
  - The promises on 5846ea0 were written down before the first run on it (b053881) and have not changed since. Corrected in the checker: a bound that was missing for one of its own counters, without which the proof for the transmitter did not close; and
    faults in the queue, which at first counted as noticed by a statement about a register.
  - Findings 22 to 25 with 5846ea0, where the author has marked them as fixed: all 12 strict xfails of `tests/answers` in the version of this branch turn red, so in those cases the bugs are gone. The random runs of that version fail there too. Of 24 runs looked at one by one 18 do, all with the same message: `pos_open` is
    0 although orders never left. That is what the fix for finding 23 is for, and the bench still expected the old value. The version of the author's commit passes:
    32 tests, 4.9 million random messages, 6,238 orders that had a number and never left, and `pos_open` 0 at the end of every run in which no order had been forgotten [simulation].
  - With 0d8b971, before those fixes, `tests/answers` passes unchanged: 4.9 million random messages without a difference, 22 to 25 still open. The same seeds gave 5.0 million with 03d55cf, and still do.
  - Not covered: the receiver of the answers, the wiring in `mdp_itch_top.sv`, the epochs in the book, metastability beyond the model in [formal/README.md](../formal/README.md), more than 2^32 - 3 orders without a reset, Vivado's netlist.
    A second opinion from `agy` was not to be had (quota).

- **The answers of the exchange, apart from findings 22 to 25**: the exposure is never below the shares at risk and never above the limit, and position, open shares and warnings are right once every answer has arrived. `make -C tests/answers check`
  [simulation, RTL of 03d55cf, one receive line]:
  - 48 random runs, half of them with two clocks (6.4 and 5.0 ns): 5.0 million messages, 896,144 orders decided, 1,913,469 messages of the exchange, 618,621 clears, 11,417 uses of the kill switch, 73,080 packets lost on the way back and 72,890 damaged. Up to 4,684 clears of one
    stock in a run, but never 256 while one of its orders is open, which is finding 22. In 11 of the 12 runs that go beyond the 1,024 orders the design has forgotten some; there every position that is wrong has its warning.
  - The exchange and its books are written for this test from Nasdaq's two documents. New against `tb_itch/test_exec.py`: a MAC that is not always ready, the kill switch, full order queues, broken trades, orders that live longer than the 1,024 that are remembered
    (every fourth run), holes inside a packet. In every cycle of the book the exposure may be too high only by shares whose cancel has not arrived, or not longer than 300 cycles ago.
  - Offsets, lengths and meaning of the seven message types that are used, of the sequence number, the heartbeat and the end of the session agree with the documents. An [older copy of OUCH 4.2](https://m.nasdaqtrader.com/content/technicalsupport/specifications/Tradingproducts/OUCHSpecs.pdf) has a
    Trade Correction (`F`, with a number of shares) that the current one no longer describes. The design would count it by its number and ignore it, without `pos_err` (from reading, not simulated).
  - Would it notice a wrong design? 25 of 25 faults planted in the receiver, the order ring, the crossing and the clear are noticed (`make -C tests/answers faults`). A fault in the cycle in which an order and a clear meet shows in only 2 of 12 runs.
  - The criteria were written down before the first run (aedd230). Corrected after it, all in the bench: packets that lost their first beat, a host so slow that answers came more than 1,024 orders late in every run, and four planted faults that changed nothing.
    Two real ones passed at first; for them came the comparison with answers on their way, clears aimed at the cycle of a decision, and a count of every intact packet.
  - Once in 1.5 million refusals for the exposure an order was refused although it would have fitted: another order of the stock and a release had met in one cycle, and the gate knows the release one cycle later. A comment in `mdp_itch_book.sv` says so
    ("never too early"). It is the safe side, but a refused trigger is used up.
  - Not covered: metastability, two receive lines, other core clocks than 5.0 ns, `cfg_pos_en` = 0, order sizes other than 100 shares, malformed packets with a right checksum (`tb_itch/test_ouch_rx.py` has them), a reset in the random traffic.
    A second opinion from `agy` was not to be had (quota).

- **The limit on the exposure and the kill switch while orders are on their way, apart from finding 21**: no order above the limit, none refused that fits, and no clear that acts on another stock. `make -C tests/send check`
  [simulation, RTL of de150da, one receive line]:
  - 60 random runs, with one clock and with core clocks of 2.999, 5.000, 7.997 and 9.973 ns: 2.3 million messages, 147,283 orders decided, 277,786 refused with the exposure among the reasons, 226,259 clears. The limit is 1 to 6 orders, a clear comes at any moment, also for several
    stocks at once. The reference counts by ITCH50.md: every order decided, also one that is lost or discarded later. The rules for the queue, the TX FIFO and the kill switch hold at all these clocks as well.
  - With two clocks no document says when a clear takes effect, so for up to 8 core cycles behind it both answers pass. That was so for less than 1 % of the decisions. The clears there last at least 2 cycles.
  - The kill switch: with the 20 cycles that ITCH50.md asks for, no order decided before its end began behind its start, 900 tries at each clock. For a single order that waits for nothing 8 cycles are enough at all four core clocks and 6 are not at
    8 and 10 ns (`build/two/send kill <ps> <cycles> 900`), so the 20 have a reserve.
  - Would it notice a wrong design? 12 of 12 faults planted in the exposure, its clear and its limit are noticed (`make -C tests/send faults`, one clock), and the 19 from before still are.
  - The criteria were written down before the first run (a7f1d20). Corrected after it: a control that expected discarded orders where, with one clock, none ever waits.
  - Not covered: metastability (the flops of this simulation are ideal), two receive lines, the size of the order other than 100 shares, limits that change during the traffic, the values of the latencies. A second opinion from `agy` was not to be had (quota).

- **The way of an order to the MAC, apart from finding 20**: every order that is decided leaves whole, in order and once, or is counted. `make -C tests/send check` [simulation, RTL of de150da, one receive line]:
  - 48 random runs, half of them with two clocks (6.4 and 5.0 ns): 1.8 million messages, 306,259 orders. 227,385 left, 41,463 were discarded by the kill switch and 37,411 lost, one clock: only with a full queue; two clocks: with 120 or more of its 128 places taken as the reading side sees it.
    `cnt_ord`, `cnt_rej`, `cnt_ovf`, `cnt_kill` and `lat_cnt` agree with that. No order from before a kill began later than one cycle behind the edge that registers it, and no offered beat was taken back or changed.
  - Whether an order is due comes from a reference written for this test: a window, a threshold and a collar per stock, halts, and in half of the runs the guard against a crossed book. It knows one sell and one buy order per stock, so this is no test of the book.
  - Would it notice a wrong design? 19 of 19 faults planted in the TX FIFO, its wiring, the transmitter, the limits per stock and the guard (`make -C tests/send faults`, one clock). Two more change nothing, because the situation they need cannot come up;
    a check for it stayed silent in the 8 runs, and a looser one did not.
  - The criteria were written down before the first run (df223b9). Corrected after it: the traffic, which at first never filled the queue, limits that were the same for all stocks, and an order that with two clocks the test itself counted as discarded
    although it had been lost.
  - Not covered: the microprice condition, limits that change during the traffic, a kill of less than 20 cycles with two clocks (ITCH50.md asks for 20), the values of the latencies, a reset in the random traffic. A second opinion from `agy` was not to be had
    (quota).

- **Two receive lines, apart from findings 16 to 19**: nothing lost, repeated or out of order. `make -C tests/lines check` compares what the book is handed with a plain set: every message that came intact on at least one
  line [simulation, RTL of de150da, one core clock, three clocks 6.399 to 6.401 ns].
  - 40 random runs with bursts of losses, damaged packets, heartbeats, up to 200 cycles between the lines and a book that makes the arbiter wait, in the build that does not doubt numbers: 597,834 messages due, none missing.
  - A broken line A next to a perfect line B. The book gets exactly what line B brings if line A's clock dies at any beat of a packet and stays away, if a packet does not end for 40, 200 or 3,000 beats, and if line A's clock is too fast,
    107 periods from 2.13 to 6.37 ns, so that the crossing cuts packets. After a reset with all clocks running nothing old comes back. The criteria were written down before the first run (c40b382); most of the clock periods, the contents of the packet without an end and the trade of finding 18 came later.
  - Would it notice a wrong design? 12 of 12 faults planted in arbiter, crossing, framer, hold FIFO and top level (`make -C tests/lines faults`). At first one of them passed, because the traffic had only Adds and the book never made the
    arbiter wait. Since then every third message is a Replace.
  - Not covered: two lines together with a separate core clock, lines further apart than `cfg_ab_hold`, more than 144 waiting messages, a broken line B next to a perfect line A. A second opinion from `agy` was not to be had (quota).

- **What would a sceptical reviewer reject?** (backlog R4) [GAPS.md](research/GAPS.md): 13 objections, each with the experiment that answers it and the result that would end the claim. Today the work would be rejected.
  - Tried for it: what forwarding costs. Against books that wait, the order table costs 22 to 83 LUTs (below 1 % of the book) and the top of book 952 to 1,059 (6 to 7 %) [estimate: Yosys, four flows, no clock speed; `make -C tests/gaps area`].
    Yosys is 18 to 24 % above Vivado for the forwarding book, and sees a difference of 996 to 1,025 LUTs where Vivado has measured 834.
  - A copy without git history, as a double-blind review needs it, cannot repeat the comparison before and after `deea6a5`: the old books are read from the history. 287 files name the author (`make -C tests/gaps anon`).
  - For the documents here: QUESTION.md and BEFORE_AFTER.md did not say that the one day of data was a shortened trading day. They do now. A second opinion from `agy` was not to be had (quota).

- **What did `deea6a5` gain, and what of it is forwarding?** (backlog R3) [BEFORE_AFTER.md](research/BEFORE_AFTER.md), `make -C tests/stall check real model` [simulation]. No bug: in all runs without a loss every price, drop and order is that of the golden model.
  - On 16 real windows, before and after: p50 4 and 4 cycles, p99 6 and 5, p99.99 7 and 5, maximum 10 and 5, nothing lost in either.
  - Set against the new pipeline with stalls instead of forwarding, **most of this is pipelining**. No message gained anything from the forwarded result of another one there, only replaces from their own first half. Full packets of Cancels
    overrun the old book whatever they are about, the stalling one only if all are for one order.
  - For the documents here: the messages that the old book lost must not be put down to forwarding alone. [LATENCY_REPORT.md](LATENCY_REPORT.md) and [BREAKTHROUGH_LOG.md](BREAKTHROUGH_LOG.md) compare before and after without saying which part did it.
  - The predictions of R2 hold in today's RTL to the cycle. Its model was off by one place for a full queue and by 3 cycles for 2 of 203,587 updates; both are corrected and held by a test or by `make model`. A second opinion from `agy` was not to be had (quota).

- **Is the cost and the tail latency of stall-free forwarding a research question?** (backlog R2) Yes, but not as it stood: [QUESTION.md](research/QUESTION.md). The criteria were committed before the measurement (dbabe7f).
  - On 16 real windows a book that waits on a conflict has a p99 of 29 instead of 25 cycles, the same median, p99.99 and maximum, and loses nothing [model; packets rebuilt]. All of it comes from the top of book. **Forwarding in the order table changes no
    percentile up to p99.99**; it is what keeps a burst on one order from overflowing the hold FIFO.
  - For the documents here: "forwarding shortens the tail" would be wrong for p99.99 and the maximum. No document says so today.
  - What it costs is still unknown, and one Vivado run per design cannot tell a difference in clock speed.
  - The model's distances were tried on the RTL with its forwarding switched off, and its forwarding book against the RTL on all 203,587 book updates of the 16 windows: not one is a cycle off. A second opinion from `agy` was not to be had (quota).

- **Is the stall-free order book new?** (backlog R1) No. [RELATED.md](research/RELATED.md) lists 21 sources, opened and read in the parts cited. Forwarding instead of stalling is published for tables in FPGAs since 2015 and is in the public
  RTL of another order book. No claim to the contrary was found in the documents here, so there is nothing to correct.
  - A warning for R2 and R3: `deea6a5` brought pipelining and forwarding at once, because the book before it had one message in flight. Comparing the two commits does not show what forwarding is worth. That needs a third
    design, today's pipeline with a stall on a conflict.
  - 62 quotations and figures were compared with the text of the sources by a script, and a wrong one planted among them was noticed. A second opinion from `agy` was not to be had (quota).

- **The README's other claims** (backlog A6): of 49, 43 hold. 13 are in a raw report or log, 13 are held by a test, 9 can be read in the source, 8 come from Nasdaq's file and were computed again, among them the figures of the two
  older designs, from their own commits. `pytest tests/claims` checks the list. Would it notice a change? 12 of 12 edits planted in the README, the list, the
  reports and the RTL are noticed. A second opinion from `agy` was not to be had (quota).

- **Proofs for the FIFOs and for the forwarding** (backlog A5): no fault in the logic; the one thing the design does not provide is finding 12. `make -C formal check built`. Unlike the points below this covers every
  input and every length of time. What is proved, what is assumed and what is left out is in [formal/README.md](../formal/README.md).
  - The three FIFOs at the sizes that are built: every word once, unchanged and in order, flags and counts right, and in the hold FIFO no word of a packet that is not known to be good.
  - The order book: with any traffic, a message in every cycle included, each step works on the order table, the level totals and the four best levels as if every step in front of it were finished. So best bid and ask,
    their sizes, the size total and the spread that the trigger reads are those after this very message. Proved at the smallest size, and at the built size for the order table, the level totals and
    the cached levels of stock 0.
  - Would they notice a wrong design? 47 faults, planted one at a time: 21 in the FIFOs, 12 in the order table, 4 in the level totals, 10 in the cached book. All 47 are found (`make -C formal faults`), those in the
    FIFOs by the ports alone.
  - Not covered: trigger, risk limits, decoding, framer, transmitter. A second opinion from `agy` was not to be had (quota).
- **Random traffic through RTL, C++ port and Python model** (backlog A3): no difference. `make -C tests/random random` sends 8.3 million messages through three sizes of the design and compares every book update,
  refusal, risk reject, order frame and counter of the RTL with the C++ port and with a reference written for this test from ITCH50.md. With one clock the cycle of each result counts as well, and which orders a full
  queue loses. The Python model repeats 900,000 of the messages. 152 million more with other seeds: no difference either [simulation].
  - Aimed at: messages 1 to 4 cycles apart on the same order, key or set of the order table, or on the same price level, a better or a worse one; the table filled to its last place; unknown and used references;
    replaces whose new order is refused; every reason to refuse a message, alone and two at once. 816 such situations are possible, and in each size of the design each came up at least 16 times.
  - Would it notice a wrong design? `make -C tests/random faults` plants one fault at a time. It finds 446 of 464 in the RTL, among them all 66 in the order table with four places, 27 of 27 in the C++ port (13 of these
    pass the port's own check) and 14 of 14 in the model. The other 18 need what this traffic does not have: a kill switch or a clearing of the exposure in the middle of it, latency values, or more than
    128 messages in one packet.
  - Not covered: lost, repeated and malformed packets (A4, next point), and with two clocks the cycle of a result. This is simulation, not a proof.
- **Packets that are lost, late, repeated, cut or malformed** (backlog A4): each of them does what ITCH50.md says, in RTL, C++ port and Python model. What a loss does to the book is finding 11. A receiver written for this
  test from Nasdaq's specification (MoldUDP64, V 1.00) says what has to come out [simulation].
  - `make -C tests/mold packets`, the framer alone: single packets of up to three messages, with every length up to 48 bytes and some longer ones, cut after every byte (1.2 million); every pair out of 413 kinds of packets and
    every three out of 52, damaged or not (3.2 million); a reset of one cycle in every cycle of a packet (54,576); numbers around the powers of two (54,756); 680,000 random packets of up to 9,000 bytes. Compared are every
    message with its cycle and time stamp, the verdict and eight counts, in the C++ port the counts. The Python model repeats 80,000 of the packets.
  - `make -C tests/mold line`, the whole pipeline in three sizes: 5.0 million messages in 1.3 million packets. Each of the 17 possible kinds of packet came up at least 1,572 times. The Python model repeats 160,000 of the messages.
  - Would they notice a wrong design? `make -C tests/mold faults` finds 88 of 90 faults in the framer, and the other two change nothing; 11 of 11 in the counters of the top level, 16 of 16 in the C++ port, 10 of 10 in the
    model. 52 of those in the framer are new, and 24 of these pass `tb_itch/test_framer.py` in the short form that its own mutation test uses: numbers compared with 32 or 48 bits, lengths above 2,047, counts above 255,
    headers read in half, a reset in the middle of a packet.
  - Not covered: numbers beyond 2^64 - 1, and in the whole pipeline trading halts on a bad line and more than 128 messages in a packet. This is simulation, not a proof.
- **What the three implementations share** (backlog A2): 22 assumptions in [SHARED.md](research/SHARED.md), each with a test where one is possible. They read exactly the same input bits (20,683 runs with one bit
  flipped, `make -C tests/shared map`; 6 of 6 planted faults found). Message lengths, time order, unique references and share counts hold on all 99.2 million messages of the real file.
- **No orders while the own book is locked or crossed** looks like a cheap safeguard, since that is its state after 54.0 % of the messages for watched stocks. On the eight windows it would do harm: 106 instead of
  138 orders on time, and 26 with nothing for sale (`make -C tests/shared windows`).
- **Hardcoded paths to the original repository**, in all tracked files: no script uses one. `syn/build.tcl:4` names the author's folder in a comment, `syn/run_sweep_par.bat:7` the Vivado installation. The reports in
  `syn/runs` contain old absolute paths.
- **Recovery of the L2 book from more than four levels** (backlog A1): right within the design's limits. `make -C tests/l2 search` compares the stored book after every message (occupied levels with shares and order
  counts, the four cached levels, the size total; empty levels every 4,096 cycles) with a separately written order book, and finds no difference in
  - every history of 4 consecutive cycles on 0 to 7 levels (2.4 million a side), and of 3 cycles with up to 2 orders a level (7.8 million a side);
  - every choice of 5 of the 64 levels, each of the five added and removed (7.6 million a side);
  - every combination of fourth, fifth and sixth best level (35,990 a side);
  - 4,096 orders of the largest size on one level, and 16 million random messages for 8 stocks with up to 64 levels a side.

  In 66 million cases a level had to come up from behind the fourth. The assertions in the RTL are compiled out, so the comparison has to notice a fault by itself: it finds 162 of 165 planted ones (`make mutants`). Of the
  other three one changes nothing and two concern the risk limits, which are open here. This is simulation, not a proof.
- **Trigger switched on over a filled book**: RTL and model agree, but no document says so: nothing is sent at once. The order leaves on the stock's next accepted message, whatever that is, for instance a
  buy order, at the best ask of that moment [simulation, `make -C tests/moonshot enable`].
- **Orders on the wire**: 10,216 orders from damaged and dependent traffic at line rate and 214 from real messages all left as valid 10GBASE-R frames equal to the golden model's [simulation, `tests/moonshot`].

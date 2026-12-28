# Blind spots: what the RTL, the C++ port and the Python model assume together

The three implementations are compared bit for bit. That finds an error in one of them. An error in all three shows nowhere (README, limitation 6). This is the list of what they
share. It was made in three ways: every bit of typical input frames was flipped to see which ones nobody reads, the code of all three was read next to Nasdaq's specifications,
and each assumption was checked on a real Nasdaq file.

**Two bugs that all three share were not known before** ([audit](../AUDIT.md), findings 8 and 9):

1. *Fixed on 2026-12-27 ([FIXES.md](../FIXES.md), 5).* **One packet with too high a sequence number silenced the design.** The packets after it were thrown away as duplicates until the feed reached that number or the design was reset.
2. *Fixed on 2026-12-24 ([FIXES.md](../FIXES.md), 4).* **Trading halts were ignored.** Orders left for a stock that did not trade, and the order that was due after the halt did not.

The other assumptions are limits. Some hold on the real file without a single exception (message lengths, time order, unique order references). Others often fail there: for
203 of 266 orders fewer than the 100 shares ordered were for sale. (The design's own book was locked or crossed after 54.0 % of the messages for watched stocks. Since two rules of its order table were
corrected on 2026-12-24, [FIXES.md](../FIXES.md), 2 and 3, it never is there.)

Kinds of figures: *simulation* (small cases, same result in RTL, C++ and model), *real file* (counted over all 99,201,118 messages of Nasdaq's file of 28 November 2025 up to 10:03:34),
*windows* (the eight windows of [LATENCY_REPORT.md](../LATENCY_REPORT.md), packets rebuilt, prices shifted). ITCH version 5.0, OUCH version 4.2.
The first version of the design (ITCH-lite, [SPEC.md](../SPEC.md)) is not covered.

## 1. Input that nobody reads

`make map` flips every bit of a typical frame of each kind, one at a time, in every byte lane where a message can start: 22,202 runs [simulation]. **RTL, C++ and model read exactly the
same bits.** What they all leave out:

| Not read | What the design therefore cannot notice |
|---|---|
| 36 of the 42 bytes of the Ethernet, IP and UDP headers: addresses, lengths, fragment fields, time to live, both checksums | damage there, and a packet of another multicast group or sender that uses the same port and session name |
| Stock locate, tracking number, timestamp: 10 bytes of every message | how old a message is |
| Everything except type and length of the 15 other message types | start and end of trading, operational halts, levels of the circuit breakers |
| Reason and reserved byte of a Trading Action (H) | why a stock is halted: not needed, the state byte is read |
| Match number (E, C), printable flag and execution price (C), attribution (F) | nothing that the book needs |
| Bytes behind the last block | nothing: padding |

All other bits are read, including all 64 of the sequence number and of the order references. Of the first 42 bytes these are EtherType, IP version with header length, protocol and destination port.

## 2. Rules that all three share

*Known*: whether the README or [ITCH50.md](../ITCH50.md) said so before. *Test*: name in `tests/shared/test_shared.py`, without `test_`.

| | All three assume | What goes wrong otherwise | On real data | Known | Test |
|---|---|---|---|---|---|
| | **Packets** | | the file has none | | |
| 1 | The day starts with message 1 (until 2026-12-27: with the first packet that comes) | After a late start the book lacks everything before. Since the fix `cnt_far` and `cnt_gap` say so, and the first packet is lost as well | | no | `limit_start_in_the_middle_of_the_day` |
| 2 | A higher sequence number is right: wrong, fixed on 2026-12-27, a second packet has to agree if it is 128 or more ahead | A wrong number less than 128 ahead is still believed, and so are two that agree | | no | `one_wrong_sequence_number`, `limit_a_slightly_wrong_number_is_believed`, `limit_two_wrong_numbers_that_agree` |
| 3 | A packet comes in order or not at all | One that comes late counts as a duplicate, its messages are lost. The second feed line (B) can therefore not fill a gap of the first | | partly | `limit_packet_that_arrives_late` |
| 4 | After a gap the book is still good enough | Orders leave on a book with holes. The counter counts gaps, not missing messages | windows: after 49.5 % of the losses that touch the design's book it keeps an order that is gone, AUDIT, finding 11 | partly | `limit_trades_on_with_messages_missing` |
| 5 | One session per reset | A new session is refused; with the new name set, its numbers count as duplicates. The end of a session clears nothing | | no | `limit_new_session_and_end_of_session` |
| 6 | Every block has at least 12 bytes | MoldUDP64 allows 0. Intact messages behind a shorter block are lost | holds, the shortest message has 12 | yes | `limit_short_block_ends_the_packet` |
| 7 | No VLAN tag, no IP options | Such frames count as bad | | partly | `limit_vlan_tag_and_ip_options` |
| | **Messages** | | | | |
| 8 | Lengths exactly as specified, unknown types do not matter | A longer version of a message loses its order | lengths hold for all messages | yes | `limit_longer_message_is_dropped` |
| 9 | Only messages about orders matter: wrong for halts, fixed on 2026-12-24 | Still true: no market phases, no operational halts | 15 halts and pauses in the 34 minutes after 9:30; 24.0 % of the book changes come before 9:30 | partly | `no_order_during_a_halt`, `first_order_after_a_halt`, `what_counts_as_a_halt`, `state_after_a_reset`, `limit_a_lost_halt_is_not_noticed` |
| 10 | Messages are fresh | An order leaves on a message that is an hour old | time never runs backwards | partly | `limit_old_message_triggers` |
| 11 | References are unique, shares are not 0, and no more go than are left | Dropped or clamped | holds without exception, 57,161,845 new orders | yes | `random_traffic_agrees` |
| | **Book** | | | | |
| 12 | Every price is a whole cent | An offer in between does not exist for the design, even if it is the best | 0.49 % of the new orders, all below $1 | yes | `limit_price_between_two_cents` |
| 13 | 64 prices are enough (from one base price for all stocks until 2026-12-27, from one per stock since) | An offer *below* the window is not seen: the cheapest ones bring no order | AUDIT, finding 7 | partly | `limit_offer_below_the_window` |
| 14 | 4,096 sets of four orders, no two of a set with the same low 24 bits of the reference (until 2026-12-24 one order per set) | The fifth order of a set is lost | one stock had up to 166,012 orders at a time, one price level up to 6,987; windows: 0.4 % of the new orders lost, 11.3 % in eight others with the busiest funds | yes | `limit_fifth_order_in_a_set`, `limit_two_orders_with_the_same_24_bits`, `four_orders_in_one_set` |
| 15 | A replace that cannot be stored can be ignored: wrong, fixed on 2026-12-24, the old order goes | None now; before, a ghost order stayed | AUDIT, finding 7 | fixed | `replace_that_does_not_fit_takes_the_old_order` |
| 16 | A drop needs no explanation | The later messages about a lost order look like those about one of a foreign stock: the counters cannot show that the book is wrong. Since 2026-12-27 the replace that takes an order out of the window can be told from one of a foreign stock | | no | `limit_drops_do_not_tell_a_loss_from_a_foreign_message` |
| 17 | The own book is possible | With `cfg_x_guard` = 0 nothing checks it: the design also buys when its best bid is above its best ask. With 1 it does not, since 2026-12-27 | windows: never since the fixes of the order table, before them after 81,066 of 150,258 messages. Still so after a halt, see section 5 | no | `limit_buys_on_a_crossed_book`, `guard_against_a_crossed_book` |
| | **Trigger and order** | | | | |
| 18 | One order per change from dear to cheap | One that is refused or finds nothing is not repeated | | yes | `limit_one_order_per_change` |
| 19 | Enough is for sale | The size of the offer is not compared with the order | windows: below 100 shares at that price or better for 203 of 266 orders, exposure counts 100 each | no | `limit_order_larger_than_the_offer` |
| 20 | The microprice needs a spread of at most 31 cents and sizes below 2^24 | No signal, no order | spread wider in 9.4 % of the two-sided books after 9:30; sizes never, the largest sum was 1,721,987 | yes | `random_traffic_agrees` |
| 21 | Nasdaq's best ask is the market's | Another exchange may be cheaper | not in this file | no | none |
| 22 | The exchange takes OUCH 4.2 | Nasdaq intends to retire it, without a date ([FAQ](https://classic.nasdaqtrader.com/content/productsservices/trading/OUCH_5.0_FAQ.pdf) of 2022, item 9) | | no | `order_frame_field_by_field` checks the layout |

**Rule 12 has a date.** For some stocks at $1 or more the SEC has decided on a step of $0.005. It applies from the first business day of November 2027
([91 FR 36022](https://www.govinfo.gov/content/pkg/FR-2026-06-15/pdf/2026-11997.pdf), 15 June 2026). From then on rule 12 fails for more than penny stocks.

Where the rules sit:

| | Model (`model/itch50.py`) | C++ (`baseline/cpu_itch50.cpp`) | RTL |
|---|---|---|---|
| 1 to 7 | `process_frame` | `Pipeline::frame` | `mdp_itch_frame.sv`: `ok_q`, `gap_q`, `old_q`, `far_q`, `skip_q`, `MIN_BLOCK` |
| 8 to 11 | `_message`, `_reduce` | `message`, `reduce`, `trading_action` | `mdp_itch_book.sv`: `len_c`, `dec_drop`, `dec_reason`, `trading` |
| 12, 13 | `_level` | `level_of` | `mdp_itch_book.sv`: `lvl_tab` |
| 14 to 16 | `tbl` | `tbl_` | `mdp_itch_book.sv`: `ord_mem`, `dec_reason` |
| 17 to 20 | `_post_update`, `signal` | `post_update`, `signal` | `mdp_itch_book.sv`, stages RD and WR |
| 22 | `build_order_frame` | `tmpl_` | `mdp_ouch_tx.sv` |

## 3. The two bugs

**One wrong sequence number**, as it was found; fixed since. MoldUDP64's own example of a receiver (page 6) keeps its expected number, asks for the missing packets and waits. This design takes any higher number for the new
truth. In the test one bit is flipped, so that 2 becomes 2 + 2^40, in a packet with data or in a heartbeat. Five intact packets with the right numbers follow. All five are thrown away, and
the order that was due does not leave [simulation].

- How long it lasts depends on the bit. Each of the upper 37 of the 64 bits puts the number above everything the exchange had sent by 10:03 [real file: 99.2 million, below 2^27]. The highest are out of reach
  for good.
- Only a reset ends it earlier, and that empties the book as well.
- From outside, `cnt_dup` counts up while `cnt_msg` stands still.
- Since the fix of finding 3 ([FIXES.md](../FIXES.md), 1) a packet that was damaged on the way no longer does this: the checksum gives it away. An intact packet with a wrong number still does. How often one arrives is not known.
- The cure, built on 2026-12-27: take a number that is far ahead only when the next packet continues it ([FIXES.md](../FIXES.md), 5).

**Halts**, as they were found; fixed since. ITCH reports a halt or pause with a Trading Action message (page 8). OUCH 4.2 has a reject reason for orders sent then: "There is currently a trading halt so no orders can be accepted in
this stock at this time" (page 14).

- The real messages of the 13 halts and pauses of ordinary stocks went through all three, with the trigger one cent below the last best ask: "buy if somebody sells for less". **In 7 of the 13 an order
  left** [simulation]. Apart from the reopening auctions nothing was executed in any of them, so an immediate-or-cancel order could not have traded.
- That order uses up the trigger. When trading resumes with an even cheaper offer, nothing leaves [simulation, small case].
- With the microprice condition on, no order left in the 13. That is luck, not protection: where one left without it, the design's own book was crossed (5 times), locked or without a bid, and then there is no
  signal. With a normal book the order leaves [simulation, small case].
- The cure is one bit per stock, set and cleared by the state byte of type `H`. Since it is in, the same messages bring no order during the 13, and all 9 orders that are due
  afterwards leave on the right message at the right price [simulation, `make halts`]. Four of those 9 ask for shares that the reopening auction has already sold: the feed only says so
  0.45 to 1.05 ms after the end of the halt, up to 0.5 ms after the order.

## 4. What only one of the three has

The three-way comparison cannot check these either, because there is nothing to compare with. `tb_itch` tests some of them on their own.

- **RTL only**: two queues that can overflow (64 messages, 128 orders; counted), the moment at which the kill switch and the clearing of the exposure take effect, time stamps of 40 bits that wrap after 4.29 s,
  and the sum of the best sizes kept modulo 2^24 (a comment in the code shows why that is safe).
- **Model only**: nothing any more. Its sequence number did not wrap at 2^64 as it does in RTL and C++; since 2026-12-27 it does (`sequence_number_beyond_64_bits`).

## 5. Attempts to prove this wrong

| Doubt | Test | Outcome |
|---|---|---|
| The map overlooks bits, or the harness hides a difference | eight faults planted, two or more in each implementation: a bit less read, or a field more | 8 of 8 found, each in exactly the field it touches (`make selftest`) |
| The harness makes up differences | 96 random streams of 150 frames | no difference |
| An expected failure fails for another reason | every `test_bug` first runs the same packets without the fault | all of those pass |
| The census miscounts | the same table in separate Python code for 9 whole stocks, 865,315 messages | all 21 numbers agree |
| The count on the windows is wrong | the trigger worked out again from the reported tops of book, without the model | the same 266 orders, and the same classes as `make -C tests/l2 real` |
| **Refusing to buy on a locked or crossed book would help** | the same trigger with that condition [windows] | with the order table of the audit **it made things worse**; now it changes nothing there, but it would help after a halt, see below |

The last one looked like a cheap safeguard for rule 17. With the order table of the audit it was none, because the design's book uncrossed at moments that had nothing to do with a new offer:

| Orders [windows] | Sent | On time | Late | Right price, not asked for | Above the best ask | Nothing for sale |
|---|---|---|---|---|---|---|
| Audit | 214 | 138 | 45 | 26 | 5 | 0 |
| Audit, none while the own book is locked or crossed | 200 | 106 | 32 | 28 | 8 | 26 |
| Now, with or without that condition | 266 | 266 | 0 | 0 | 0 | 0 |

A crossed book was a symptom of finding 7. Now the design's own book is locked or crossed in none of the 16 windows, and the condition would cost no order in any of them. **After a halt it would help**: the four orders
that ask for shares which the auction has already sold (section 3) all leave while the own book is crossed. With the condition none of the four does; one other order would leave 0.1 ms later [model]. Not built.

## 6. Reproduce

In WSL with Verilator 5, g++ and Python 3 with pytest:

```
cd tests/shared
make check                              # small cases, map, self-test: 2.5 minutes
make census FILE=<Nasdaq daily file>    # real file: 30 s
make halts                              # after census: the 13 halts, and those stocks from the first message of the day, 50 s
make windows                            # after tests/moonshot/real_windows.sh build: 1 minute
```

Specifications, read on 24 December 2026: [ITCH 5.0](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHspecification.pdf),
[MoldUDP64](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/moldudp64.pdf),
[OUCH 4.2](https://www.nasdaqtrader.com/content/technicalsupport/specifications/TradingProducts/OUCH4.2.pdf).

## 7. Not shown

- One day, and only its first 34 minutes of trading. No closing auction, no market-wide halt, no real packets.
- The map flips one bit at a time in one typical frame per kind. A rule that needs two particular values at once would not show.
- The list is complete for input bits. For rules it is as complete as reading three programs next to three specifications can make it.

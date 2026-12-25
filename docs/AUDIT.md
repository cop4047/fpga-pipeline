# Audit findings

Bugs and limits, **reported, not fixed by the audit**. Each has a test or command that shows it. Tests marked *xfail* keep a run green while the bug is there and turn it red once it is
fixed, so that the marker gets removed.

| # | Finding | Weight | Shown by |
|---|---|---|---|
| 1 | The target part cannot carry 10GBASE-R | rules out every board with it; the timing of the logic stays valid | `pytest tests/test_repo.py -k 10g` (xfail) |
| 2 | *Fixed in 953f436.* In a fresh clone `make ptp-sim` ran a design from October, not the RTL | | `pytest tests/test_repo.py -k compiled` now guards it |
| 3 | *Fixed on 2026-12-24, see [FIXES.md](FIXES.md).* A frame with a wrong checksum still sent an order | | `make -C tests/moonshot badfcs` now guards it |
| 4 | Orders vanish when the MAC is not ready | documented requirement, but the loss is silent | `make -C tests/moonshot direct` |
| 5 | *Fixed in 958001a.* The README contradicted its own table on 222 MHz | | |
| 6 | The planned Alveo U50 is discontinued | plan | [AMD XCN26004](https://docs.amd.com/v/u/en-US/XCN26004) |
| 7 | *Two of its three causes fixed on 2026-12-24, see [FIXES.md](FIXES.md), 2 and 3.* The L2 book never sees some levels that the exchange has: those outside the 64 prices, and the fifth order of a set of the order table | best prices wrong after 10.9 % of the real messages, but all 266 orders due leave on time; in eight other windows with the busiest funds 22 of 229 leave late or never | `make -C tests/l2 limits`, `make -C tests/l2 real` |
| 8 | One packet with too high a sequence number silences the design. Since the fix of 3 only an intact one: the number of a damaged packet is not used | nothing gets through until the feed reaches that number or a reset | `make -C tests/shared small` (xfail) |
| 9 | *Fixed on 2026-12-24, see [FIXES.md](FIXES.md), 4.* Trading halts were ignored | | `make -C tests/shared small halts` now guards it |
| 10 | Bursts shorter than documented lose orders | 213 orders should fit, 207 do; with two clocks 206 instead of 212. Every loss is counted | `make -C tests/random burst` (xfail) |

**1. Target part.** All post-route results are for `xc7k70tfbg676-2`. In the FBG676 package a -2 Kintex-7 transceiver reaches 6.6 Gb/s; 10GBASE-R needs 10.3125 (AMD DS182 v2.16, table 56, read in a
[mirror copy](https://yibeiic-shop.oss-cn-hangzhou.aliyuncs.com/media/store/1/file/20250403/1743664873861207.pdf)). The same table allows 10.3125 Gb/s in the FBG484 package, in which the data sheet also
lists the XC7K70T, with Vivado 2017.1 or newer.

**3. Wrong checksum**, as the audit found it. `s_axis` had no error input. In the test a sell order at $151.00 arrived as $150.00, the MAC flagged the frame, and the buy order left 4 cycles later [simulation]. The book kept
the wrong order as well. On the eight real windows the MAC's verdict came in the same beat as the message's last byte for 210 of 214 orders [model; packets rebuilt from timestamps]; for the other 4 the order started
before the verdict existed. Since the fix every message waits for the verdict: 202 of these orders leave as before, 8 leave 1 to 12 cycles later, and those 4 about 1 µs later [simulation].

**4. No `tready` on `m_axis`.** `docs/ITCH50.md` asks for a MAC that takes 12 beats in a row and buffers. With one that does not, 28 of 35 orders in bursts lost their first beats, 63 in all [simulation].
They leave with a *valid* checksum and pieces of the IP header as destination address: nobody receives them, while the design counts them as sent and adds them to the exposure. A 64-beat FIFO that is bypassed while
empty cures it without an extra cycle (`tb_txfifo` in `tests/moonshot/w2w_top.sv`).

**7. The L2 book on real messages**, as the audit found it. The three causes and the 27.6 % are in [OVERNIGHT_SUMMARY.md](OVERNIGHT_SUMMARY.md): ghost orders, collisions, the price window. New is what they do to sizes, depth and orders.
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
- **Since fixes 2 and 3** there is no ghost order left, the best bid and ask are right after 89.1 % of these messages (with sizes 86.1 %), and all 266 orders leave on time [simulation]. **Open:** the price window, which causes nearly
  all of the other 10.9 %, and the size of the table. In eight other windows, with SPY, QQQ and similar funds, 11.3 % of the new orders find no place [model]; the best prices are right after 96.1 %, and of 229 orders 207 leave
  on time, 20 later and 2 never [simulation].

**8. Sequence number.** The framer takes any number above the expected one for the new truth. One flipped bit in a packet's number is enough, in data or in a heartbeat: in the test 2 becomes 2 + 2^40, and five
intact packets after it are thrown away as duplicates, together with the order that was due [simulation; RTL, C++ and model agree]. It lasts until the feed reaches the wrong
number, which for the upper bits is never. Then only a reset helps, and it empties the book. From outside, `cnt_dup` counts up while `cnt_msg` stands still.
Since the fix of finding 3 a packet that was damaged on the way no longer does this, because the checksum gives it away. What is left is an intact packet that was sent with a wrong number.

**9. Halts**, as the audit found it. Trading Action messages were skipped like every other type without an order. In 7 of 13 real halts and pauses an order left for a stock that was not trading, with the trigger one cent below the last
best ask [simulation of the real messages]. OUCH 4.2 rejects such orders (page 14, reason `H`). The order also uses up the trigger: when trading resumes with an even cheaper offer, none leaves. The microprice
condition does not protect.

Findings 8 and 9 were errors that RTL, C++ and model shared, so no comparison between them could show them. The whole list is in [SHARED.md](research/SHARED.md).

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

## Checked without a finding

- **Random traffic through RTL, C++ port and Python model** (backlog A3): no difference. `make -C tests/random random` sends 8.3 million messages through three sizes of the design and compares every book update,
  refusal, risk reject, order frame and counter of the RTL with the C++ port and with a reference written for this test from ITCH50.md. With one clock the cycle of each result counts as well, and which orders a full
  queue loses. The Python model repeats 900,000 of the messages. 152 million more with other seeds: no difference either [simulation].
  - Aimed at: messages 1 to 4 cycles apart on the same order, key or set of the order table, or on the same price level, a better or a worse one; the table filled to its last place; unknown and used references;
    replaces whose new order is refused; every reason to refuse a message, alone and two at once. 816 such situations are possible, and in each size of the design each came up at least 16 times.
  - Would it notice a wrong design? `make -C tests/random faults` plants one fault at a time. It finds 446 of 464 in the RTL, among them all 66 in the order table with four places, 27 of 27 in the C++ port (13 of these
    pass the port's own check) and 14 of 14 in the model. The other 18 need what this traffic does not have: a kill switch or a clearing of the exposure in the middle of it, latency values, or more than
    128 messages in one packet.
  - Not covered: lost, repeated and malformed packets (A4), and with two clocks the cycle of a result. This is simulation, not a proof.
- **What the three implementations share** (backlog A2): 22 assumptions in [SHARED.md](research/SHARED.md), each with a test where one is possible. They read exactly the same input bits (22,202 runs with one bit
  flipped, `make -C tests/shared map`; 8 of 8 planted faults found). Message lengths, time order, unique references and share counts hold on all 99.2 million messages of the real file.
- **No orders while the own book is locked or crossed** looks like a cheap safeguard, since that is its state after 54.0 % of the messages for watched stocks. On the eight windows it would do harm: 106 instead of
  138 orders on time, and 26 with nothing for sale (`make -C tests/shared windows`). That was with the order table of the audit. Since fixes 2 and 3 the own book is never locked or crossed in 16 windows, so the condition
  would cost nothing there, and it would stop four useless orders after trading halts ([FIXES.md](FIXES.md), 4).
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
  Repeated on 2026-12-25 with today's order table and halt rule: again no difference, now with 16,384 orders on one level and with every history of 4 cycles around a halt (1.8 million). It finds 216 of 221
  planted faults; of the other five two concern the risk limits, and three need a second reset or two equal stock names, which do not occur here (`tb_itch/test_book.py` finds those).
- **Trigger switched on over a filled book**: RTL and model agree, but no document says so: nothing is sent at once. The order leaves on the stock's next accepted message, whatever that is, for instance a
  buy order, at the best ask of that moment [simulation, `make -C tests/moonshot enable`].
- **Orders on the wire**: 10,216 orders from damaged and dependent traffic at line rate and 214 from real messages all left as valid 10GBASE-R frames equal to the golden model's [simulation, `tests/moonshot`].

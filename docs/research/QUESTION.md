# Is "what does stall-free forwarding cost, and what does it do for the tail?" a research question?

**Yes, but not as it stood.** Asked for forwarding as a whole, the answer mixes two paths that do different things [model, 16 real windows, 10 Gb/s]:

| Path | On real messages | In the worst legal traffic |
|---|---|---|
| Top of book: 1 cycle more without it | **all of the gain**: p99 25 instead of 29 cycles, p99.9 147 instead of 156. Nothing at p50, p99.99 and the maximum | not needed: a book that waits here still keeps up with the wire |
| Order table: up to 3 cycles more without it | **no gain** at any percentile up to p99.99 | **needed**: Cancels on one order at line rate overflow the hold FIFO of a book that waits, when 485 messages have come |

And the gain is home-made. It exists because messages wait for the checksum at the end of their packet and are then let go back to back. If each message went to the book as soon as it is complete, conflicts between messages would change no
percentile up to p99.99.

So the question that can be defended is: ***Which forwarding path of an order book earns its area: what does each one gain on recorded traffic, what does it guarantee in the worst case, and what does it cost in LUTs and clock?***
Two of its three parts have an answer in simulation: the predictions of section 4 hold in RTL ([BEFORE_AFTER.md](BEFORE_AFTER.md)). The third, the cost, is open. No packet capture was used, and nothing here is a hardware measurement.

Kinds of figures: *model* (`tests/question/conflicts.py`, timing only), *simulation* (RTL), *post-route* (Vivado), *estimate*. One cycle is 6.4 ns. Times run from the last byte of a message to the new best price.

## 1. The test

The question of backlog item R2 was: *In an ITCH order book on an FPGA, what does forwarding instead of stalling on a conflict cost in area and clock, and what does it gain in tail latency?* The books and the criteria below were committed
before anything was measured (dbabe7f) and are unchanged.

The books that are compared differ only in what they do when a message needs the result of one that is still in the pipeline:

| | Minimum distance between two messages, in cycles |
|---|---|
| **Forward** (today's RTL) | 1; a replace takes 2 |
| **Stall, exact** | 4 if the message in front really changed the same set of the order table, 2 if it changed the same stock, otherwise 1. The least that any stalling book can lose |
| **Stall, cautious** | the same distances, but on every order message with the same 12 low bits of the reference or the same stock code, whether or not it changes anything. All that is needed is known when the message arrives |
| **Stall per stock** | 4 between any two order messages with the same stock code or the same set. The simplest detector |
| **One at a time** (`bd9f519`, before `deea6a5`) | 4, a replace 6, a message that changes nothing 3 |

### What would kill it

| | The question fails if | Judged by |
|---|---|---|
| K1 | somebody has answered it | [RELATED.md](RELATED.md) and one more search |
| K2 | on real messages at 10 Gb/s, forward and *stall, cautious* have the same p50, p99, p99.9 and p99.99 from the last byte to the new best price, in whole cycles, and neither loses a message | 16 real windows, pooled |
| K3 | the answer to K2 hangs on how the packets were rebuilt, or on only eight stocks being watched | the same with a sender that collects messages for 10 and for 100 µs, and with every stock watched |
| K4 | no legal traffic makes a stalling book lose messages that a forwarding one keeps | a burst on one order at line rate; then how far real traffic is from it |
| K5 | the cost cannot be told from the noise of the tools | the Vivado runs in the repository |

K2 alone kills the word "benefit" for ordinary traffic, not the question about the worst case. K4 alone kills the worst case.

## 2. The result

| | Killed? | What was found |
|---|---|---|
| K1 | no | No comparison was found. Three more searches on 2026-12-27 brought one new source on the subject, a [design document of Columbia University's CSEE 4840](https://www.cs.columbia.edu/~sedwards/classes/2026/4840-spring/designs/HFT.pdf): forwarding registers for some hazards and stalling per stock for others, planned, not compared. The limits of the search are those of [RELATED.md](RELATED.md), section 6 |
| K2 | no | p99 and p99.9 differ, by 4 and 9 cycles. p50 and p99.99 do not. No book loses a message, not even the one that takes one at a time |
| K3 | **in part** | Waiting is never better, but where it shows depends on the packets: with a sender that collects for 100 µs it is the median (53 against 60) and no longer p99. **Without a capture of real packets no size of the gain can be claimed** |
| K4 | no | The burst exists. Real traffic is far from it: the longest run of messages about one order was 10, and 485 are needed |
| K5 | **in part** | Area can be told from noise, clock speed not with single runs (section 3) |

**At 10 Gb/s, packets as rebuilt from the timestamps** [model; cycles]. 203,587 book updates; NVDA and AAPL are in two watch lists, so some count twice.

| Book | p50 | p99 | p99.9 | p99.99 | max |
|---|---|---|---|---|---|
| Forward | 4 | 25 | 147 | 177 | 182 |
| Stall, exact | 4 | 28 | 156 | 177 | 182 |
| Stall, cautious | 4 | 29 | 156 | 177 | 182 |
| Stall per stock | 4 | 34 | 177 | 181 | 182 |
| One at a time | 4 | 36 | 177 | 181 | 182 |

- p99 is higher with *stall, cautious* in each of the 16 windows, by 1 to 30 cycles, so it is not the work of one burst.
- The far tail is the wait for the end of a full packet, about 180 cycles. It hides everything the book does. **"Forwarding improves the tail" is wrong for p99.99 and the maximum.**
- A crude detector more than doubles the loss at p99: 34 cycles if it only looks at the stock, 29 if it knows the distances.

**Where the 4 cycles come from** [model; cycles]:

| A message goes to the book | Book | p50 | p99 | p99.9 | p99.99 | max |
|---|---|---|---|---|---|---|
| after the end of its packet (today) | forward | 4 | 25 | 147 | 177 | 182 |
| | waits for the order table only | 4 | 25 | 147 | 177 | 182 |
| | waits for the top of book only | 4 | 29 | 156 | 177 | 182 |
| as soon as it is complete (before the fix of finding 3) | forward | 4 | 5 | 5 | 5 | 5 |
| | only a replace waits, for its own first half | 4 | 6 | 6 | 6 | 6 |
| | stall, cautious | 4 | 6 | 6 | 6 | 6 |

Of 4.7 million messages about orders 30.2 % concern the same stock as the message in front, but only 0.38 % the same order, and none of those has a time stamp within 3 cycles of it.

**Other packets, and every stock instead of eight** [model; cycles, forward / stall, cautious]:

| | p50 | p99 | p99.9 | p99.99 |
|---|---|---|---|---|
| 8 stocks, sender collects for 10 µs | 11 / 11 | 75 / 82 | 159 / 163 | 179 / 179 |
| 8 stocks, sender collects for 100 µs | 53 / 60 | 176 / 176 | 181 / 181 | 183 / 183 |
| every stock | 4 / 4 | 106 / 117 | 164 / 167 | 177 / 178 |
| every stock, 10 µs | 9 / 10 | 129 / 137 | 173 / 174 | 181 / 181 |
| every stock, 100 µs | 39 / 43 | 175 / 177 | 181 / 182 | 182 / 183 |

"Every stock" takes the traffic of each time once and a table of 262,144 sets.

At 40 Gb/s with the clock left at 156.25 MHz *stall, cautious* needs more than the 128 places of the hold FIFO on the same messages, and the forwarding one 43. At 100 Gb/s both do. That is a thought experiment: no such design exists here.

## 3. The cost, as far as the repository can tell

- **Nothing here says what forwarding costs.** From run 12 to run 15 the book went from 5,130 to 7,442 LUTs [post-route], but pipelining, forwarding and two more cached levels came together.
- **Area can be measured.** In runs 19, 21 and 22 the book is nearly the same, and its LUTs differ by 0.7 % (11,085 to 11,158).
- **Clock speed cannot, with one run each.** The slack of the same three runs at 4.0 ns is -0.320, -0.586 and -0.238 ns, a standard deviation of 0.18 ns. To see a difference of 0.2 ns at two standard errors takes about 7 runs of each
  design, for 0.1 ns about 27 [estimate, from only three runs].
- **A warning:** the worst path of runs 32 and 33 goes from the block RAM through the compare of the key to the choice between four entries ([TIMING_LOG.md](../TIMING_LOG.md)). A book that waits has that path as well. Forwarding may cost area and no clock speed at all.

- **Since estimated (R4), LUTs only:** forwarding the order table costs next to nothing compared with a detector that waits, forwarding the top of book 6 to 7 % of the book's LUTs [Yosys, not Vivado, no clock speed]:
  [GAPS.md](GAPS.md), gap 1.

## 4. What R3 has to show, and what would refute this

Comparing the commits before and after `deea6a5` answers the old question, not this one. It takes four books in RTL: forward both, wait for the order table, wait for the top of book, wait for both. `test_spacing.py` shows a cheap way:
tie the selects of a path to 0 and hold back messages in front of the book.

| Prediction [model] | Refuted if |
|---|---|
| Without forwarding of the top of book p99 is 4 cycles higher and p99.9 9 cycles, on these 16 windows | the RTL gives other numbers |
| Without forwarding of the order table no percentile up to p99.99 changes on them | one does |
| A book that waits for the top of book only never falls behind at 10 Gb/s | any legal traffic fills its FIFO beyond the largest packet |
| One that waits for the order table loses a message in a burst of Cancels on one order, when about 485 have come | it does not |
| Real packets do not change the first two | a capture of the feed does. This is the weakest point, and only a capture settles it |

**Since tried (R3):** the first two and the fourth hold in RTL, to the cycle. The third was not refuted. The last is open ([BEFORE_AFTER.md](BEFORE_AFTER.md)).

If forwarding of the order table turns out to be cheap, the result is dull: forward everything. If it is expensive, the honest result is that the most elaborate part of this book serves a case that 101 s of real traffic never came near.

## 5. Why the model can be believed, and where not

- **Forwarding book:** the RTL of today was run on the same 16 windows (`make replay-run`), and all 203,587 book updates come in the cycle that the model gives them (`make -C tests/question rtl`).
- **The distances 4 and 2:** the RTL with its forwarding switched off gives every result right at these distances, and wrong ones with 3 instead of 4 or 1 instead of 2 (`make -C tests/question spacing`; without replaces, whose halves cannot be
  moved apart from outside).
- **Old book:** the model gives the four figures of [LATENCY_REPORT.md](../LATENCY_REPORT.md) for its burst of Add, 3 Executes, Delete.
- **Waiting books:** checked against a second version of the rule, cycle by cycle, on 300 random sequences, and since R3 against RTL that waits: all 203,587 updates in the same cycle, in each of three such books (`make -C tests/stall real model`).
- **"Never falls behind"** was tried with all 780 mixes of one to four messages out of Delete, Cancel, Execute, Replace and a message without an order, in full packets without a gap. That is a search and an argument (2 cycles against the 2.6 of the
  shortest message that changes a book), not a proof.
- All traffic is one morning of one exchange, from 09:30 to 09:48, on a shortened trading day (the day after Thanksgiving). The waiting books are given the latency and the clock of the forwarding one. A simpler book might run faster, and that would count for waiting.
- p99.99 of 203,587 updates rests on 20 of them, and they come in bursts, so they are not independent.
- No second opinion from `agy` (quota).

`make -C tests/question check` needs no market data. `make real why` prints the tables from the windows that `tests/moonshot/real_windows.sh` cuts out of Nasdaq's file, `make rtl` compares with the RTL.

# The book before and after `deea6a5`, and the same pipeline without forwarding

Backlog item R3. **All figures are RTL simulation** (Verilator, one clock, 156.25 MHz, one cycle is 6.4 ns). Nothing is a hardware measurement. Real messages come from Nasdaq's file of 28 November 2025; their packets are rebuilt from the time stamps.

**Result**

- **On real messages the change moved p99 from 6 to 5 cycles and the maximum from 10 to 5. The median stayed at 4. Neither book lost a message.**
- **Most of what the change is known for is pipelining, not forwarding.** A third book, the new pipeline with stalls instead of forwarding, also keeps up with every burst except those about a single order.
- **Between messages, forwarding changed nothing on the real windows at `deea6a5`:** not one of 112,293 updates came earlier because of it. The cycle it gains at p99 is that of a replace, whose second half needs the result of its own first half.
- Forwarding in the order table is needed for the worst case only: without it the book loses messages when a few hundred Cancels for one order arrive at line rate.
- **Today's design** lets messages wait for the end of their packet and then go back to back. There, forwarding the top of book gains 4 cycles at p99 and 9 at p99.9, and forwarding the order table still gains nothing at any percentile up to p99.99.
  All of it is as predicted in [QUESTION.md](QUESTION.md), to the cycle.

## What was compared

| Book | RTL | A message waits |
|---|---|---|
| One message at a time | commit `bd9f519`, the one before `deea6a5` | until the one in front is done: 4 cycles, a replace 6, one that changes nothing 3 |
| Forwards | commit `deea6a5`; and today's (`22e1cf1`) | never. Only a replace takes two slots |
| Waits for the order table | the same RTL with the forwarding of the order table tied off | until 4 cycles after a message with the same set of the table |
| Waits for the top of book | the same with the forwarding of sizes and best levels tied off | until 2 cycles after a message about the same stock; the two halves of a replace are 2 cycles apart instead of 1 |
| Waits for both | both | both |

- The two commits differ in the book and one unused wire. Both run with today's sizes (8 stocks, 4,096 sets, queues of 128), or they could not take the same traffic. As committed they had 4 stocks, 1,024 orders and queues of 64 messages and 8 orders.
- `tests/stall/books.py` writes the waiting books from the RTL and stops if a line that it changes is not there. They look at type, set and stock only, so they also wait for messages that turn out to change nothing.
- **Why a third book:** before `deea6a5` every message waited for the one in front, needed or not. The pair alone cannot tell what forwarding is worth ([RELATED.md](RELATED.md), section 4).
- **Latency:** from the edge that captures the last byte of a message to the edge that registers the new best bid and ask, taken from the time stamp that the design carries along. Percentiles are nearest-rank.
- **"Lost":** the message found no place in the queue in front of the book. No percentiles are given then, they would describe the survivors only.

## Real messages

16 windows of 600,000 messages each (`tests/moonshot/real_windows.sh`), pooled. Cycles.

| Book | Book updates | p50 | p99 | p99.9 | p99.99 | max | Lost | Longest queue |
|---|---|---|---|---|---|---|---|---|
| **Before:** one message at a time | 112,293 | 4 | 6 | 6 | 7 | 10 | 0 | 2 |
| **After:** forwards | 112,293 | 4 | 5 | 5 | 5 | 5 | 0 | 0 |
| After, waits for the order table | 112,293 | 4 | 5 | 5 | 5 | 5 | 0 | 0 |
| After, waits for the top of book | 112,293 | 4 | 6 | 6 | 6 | 6 | 0 | 1 |
| After, waits for both | 112,293 | 4 | 6 | 6 | 6 | 6 | 0 | 1 |
| **Today:** forwards | 203,587 | 4 | 25 | 147 | 177 | 182 | 0 | 43 |
| Today, waits for the order table | 203,587 | 4 | 25 | 147 | 177 | 182 | 0 | 43 |
| Today, waits for the top of book | 203,587 | 4 | 29 | 156 | 177 | 182 | 0 | 43 |
| Today, waits for both | 203,587 | 4 | 29 | 156 | 177 | 182 | 0 | 43 |

**Do not read "after" against "today" as a loss of speed by the book.** Since the fix of finding 3 every message waits until the MAC has judged its packet ([FIXES.md](../FIXES.md)). Today's table also has four places per set instead of one and finds
more orders, so the updates are not the same ones.

Where the difference between before and after comes from:

| Of 112,293 updates | Before | After, waits for both | After |
|---|---|---|---|
| 110,236 | 4 | 4 | 4 |
| 377 (0.34 %) had to wait for the message in front | 5 to 10 | 4 | 4 |
| 1,680 (1.50 %) are replaces | 6 | 6 | 5 |

- The 377 are gained by pipelining alone: none of them needed the result of the one in front. They are the difference between 7 and 6 cycles at p99.99, and between 10 and 6 in the maximum.
- The 1,680 are gained by forwarding between the two halves of one message. They are the last cycle, from 6 to 5, and what moved p99 in 14 of the 16 windows; in the other two there are fewer than 1 % replaces and p99 is 4 in every book.
- Today the packets queue up, so conflicts between messages do happen: *waits for both* is later for 12,792 of 203,587 updates (6.3 %), by up to 48 cycles; 5,517 of them are replaces that are 1 cycle later. The order table alone delays 68 of them, by at most 3 cycles.

## Made-up traffic

**Quotes in bursts**, four times 200,000 messages, 241,713 updates (today 274,307), p50 / p99 / p99.9 / p99.99 / max. Nothing is lost.

| | One at a time | Forwards | Waits for the order table | Waits for the top of book | Waits for both |
|---|---|---|---|---|---|
| Before and after | 4 / 8 / 10 / 11 / 12 | 4 / 5 / 5 / 5 / 5 | 4 / 5 / 6 / 7 / 7 | 4 / 6 / 6 / 6 / 6 | 4 / 6 / 7 / 8 / 9 |
| Today | | 7 / 23 / 31 / 38 / 46 | 7 / 23 / 31 / 38 / 46 | 8 / 24 / 32 / 39 / 46 | 8 / 24 / 32 / 39 / 46 |

**Full packets back to back** with the smallest gap that Ethernet allows, about 4,000 messages. Messages lost, and the first one that is; or p50 / p99 / max if none is.

| Traffic | Before | After | After, waits for the order table | After, waits for the top of book | After, waits for both |
|---|---|---|---|---|---|
| Cancels, all for one order | **565 lost**, from 734 | 4 / 4 / 4 | **565 lost**, from 734 | 4 / 4 / 4 | **565 lost**, from 734 |
| Cancels for 8 orders of one stock in turn | **562 lost**, from 741 | 4 / 4 / 4 | 4 / 4 / 4 | 4 / 4 / 4 | 4 / 4 / 4 |
| Cancels for 8 stocks in turn | **562 lost**, from 741 | 4 / 4 / 4 | 4 / 4 / 4 | 4 / 4 / 4 | 4 / 4 / 4 |
| Add, 3 Executes, Delete of one order | 5 / 7 / 7 | 4 / 4 / 4 | 5 / 7 / 7 | 4 / 4 / 4 | 5 / 7 / 7 |
| Replaces, a chain of one order | **29 lost**, from 712 (*) | 5 / 5 / 5 | 165 / 316 / 322 | 6 / 6 / 6 | **449 lost**, from 712 (*) |

(*) The first lost replace breaks the chain. The rest are for an order that the book does not have, and take less time. These two counts say when it breaks, not how much faster one book is.

- Lines 2 and 3 show pipelining: a book that waits is as good there as one that forwards. Line 1 shows forwarding: without it, the pipeline is worth nothing.
- With the queue of 64 places that `bd9f519` had, lines 1 to 3 lose 629, 626 and 626 messages, from message 368, 375 and 375. `deea6a5` loses none with it either.
- Today: the forwarding book and the one that waits for the top of book lose nothing. The ones that wait for the order table lose 609 Cancels for one order, from message 485, sooner than above because the messages already wait for their packet.
  In the generated copy the RTL's own assertion "message FIFO overflow on one clock" had to go, because this is what it forbids.

## What was predicted, and what came out

From [QUESTION.md](QUESTION.md), section 4, written before there was RTL of a waiting book:

| Prediction | Result |
|---|---|
| Without forwarding of the top of book p99 is 4 cycles higher and p99.9 9 cycles | **holds:** 29 instead of 25, 156 instead of 147 |
| Without forwarding of the order table no percentile up to p99.99 changes | **holds** |
| A book that waits for the top of book only never falls behind at 10 Gb/s | **not refuted** by the five kinds of full packets here. The search over 780 mixes is still one in the model |
| One that waits for the order table loses a message when about 485 have come | **holds:** message 485 |
| Real packets do not change the first two | **open.** There is no capture |

The timing model of R2 gives the cycle of all 203,587 updates in each of today's four books, without an exception (`make model`). Two things in it had to be corrected first: it handed a full queue one place too many (it said 489), and it let a replace
whose two references share a set wait for itself, which moved 2 updates by 3 cycles. No percentile in QUESTION.md changed, only one maximum (8, now 6).

## Why the figures can be believed, and where not

- **Every result was compared** with the golden model of its commit: best prices, drops with their reason, and order frames, in all runs without a loss. Not one is wrong. The assertions in the RTL were on.
- **The waiting books really wait where they must:** with one cycle less for either conflict all eight variants give wrong results (`make faults`).
- **The bench agrees with others:** 5 / 7 / 7 and 4 / 4 / 4 for Add, 3 Executes, Delete are the figures of [LATENCY_REPORT.md](../LATENCY_REPORT.md), measured with another simulator and bench. Its number of lost Cancels is another one, because its
  packets have no gap between them and its burst is shorter.
- **The packets are an assumption.** For "today" they decide where the 4 cycles show up: with a sender that collects messages for 100 µs it is the median, not p99 [model, QUESTION.md].
- One morning of one exchange, 09:30 to 09:48, on a shortened trading day (the day after Thanksgiving), eight stocks at a time. NVDA and AAPL are in two lists and count twice. p99.99 rests on 11 updates (before and after) and 20 (today), which come in bursts.
- **Clock speed and area are not in here.** The waiting books get the same clock as the forwarding ones, and have not been through Vivado (an estimate of their LUTs with Yosys is in [GAPS.md](GAPS.md), gap 1). A simpler book might run faster; that would count for waiting.
- No second opinion: `agy` was out of quota.

`make -C tests/stall check` needs no Nasdaq file. `make real model` gives the tables of the windows.

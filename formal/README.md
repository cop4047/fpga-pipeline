# Proofs: FIFOs and forwarding

The checkers sit next to the design and read its registers by name; nothing in `rtl/` is changed for them. Run them with `make -C formal check`, `built` and `faults`.

"Proved" means: for every input, in every cycle, without a limit on the time, under the assumptions named here. Each proof has a **base** (the facts hold in the first cycles after the
reset) and a **step** (if they hold, they hold one cycle later). **Cover** points show that the situations it is about can come up, so that no assumption has ruled them out.

## What is proved

| File | Statement | Size | Assumed |
|---|---|---|---|
| `fifo.sv` | `mdp_fifo`: every accepted word comes out once, unchanged and in order; count, empty and the report of a dropped word are right in every cycle; a write while full and a read while empty do nothing | as built (120 bit x 128), and 8 x 8 | starts with a reset |
| `pkt_fifo.sv` | `mdp_pkt_fifo`: the same, and no word of an open or damaged packet is ever offered, none of a good one is withheld for a cycle, an abort takes away exactly the open packet | as built (344 x 128; 408 x 256 with two receive lines), and 8 x 8 | starts with a reset; never commit and abort at once, which `frame_end.sv` proves for the framer |
| `async_fifo.sv` | `mdp_async_fifo`: no unread word is overwritten, nothing is read that is not there, words come out unchanged and in order, a dropped word is reported, `wcount` is never too low and `rcount` never too high | as built (344 x 32 and 120 x 128; 74 x 16 with an output register for a receive line), and 4 x 4 | the two clocks may do anything; the model of the synchroniser and the length of a reset, both below |
| `rx_cdc.sv` | `mdp_rx_cdc`, in front of its FIFO: a frame of which a beat does not fit never arrives as a good one; its rest is left out and its end arrives, marked as damaged | as built | starts with a reset |
| `ab_arb.sv` | `mdp_ab_arb`: every message on either line comes out at most once, in order, as one of its two copies, and in the cycle in which it is due. No copy is thrown away before its message is dealt with. It gives a message up only if both lines are ahead, or after `cfg_hold` cycles with a silent line or one in doubt, or when the queue needs its places, and then no later than that; or if heartbeats say so while nothing is at hand. No word that is undecided or wrong is handed over, none in doubt is jumped over, and the arbiter vouches for one only for the two reasons in [ITCH50.md](../docs/ITCH50.md#two-receive-lines) | as built (64-bit numbers, 344 bits of data); cover points with 4 bits of data | the numbers of words that are not in doubt go up on one line and are never 0; a head stays until it is taken; a verdict does not change; when heartbeats are reported, which `frame_end.sv` proves for the framer |
| `book_orders.sv` | Order table: whatever the steps in front do, a step finds its order (or that there is none), what is left of it, and a free place, exactly as if all of them had been written already. Every write changes the one order it is meant for | as built, and the smallest | starts with a reset; nothing about the messages |
| `book_sums.sv` | Level RAM: total and count of every level are the sum over the orders in the table | as built, and the smallest | every write does what `book_orders.sv` proves |
| `book_rows.sv` | Cached book: in every cycle the four best levels of each side, three sizes and counts and the size total are those of the level RAM. In WR, where the trigger looks, best bid and ask with their sizes, the total and the spread are those after this very step | the smallest, both stocks; as built, stock 0 | what follows for a sum from its terms, below |

As built: 8 stocks, 64 levels, 4,096 sets of 4 orders. The smallest the design allows: 2 stocks, 32 levels, 128 sets of 2.

## What the proofs rest on

- **The way from orders to sums.** No solver adds up 16,384 orders. `book_sums.sv` lets the sum start at 0 and changes it with each write by "what the place holds now minus what it held before", which is what a
  sum does. `book_rows.sv` then takes three things for granted. They are arithmetic and not checked by a tool: a level's total is at least as large as each order on it, larger if there is another one (each has at
  least one share, `a_shares`), and equal if there is none; a level without orders has the total 0; 16,384 orders of 2^32 - 1 shares fit into the total.
- **Two clocks.** In every step of the model each clock may rise, fall or stay. A bit that changes within one step of the sampling edge arrives as its old or its new value, each bit on its own. That is what a
  two-flop synchroniser is used for. Whether real flops keep to it is a question of the mean time between failures and not of this proof.
- **Reset of the two-clock FIFO.** Both sides are in reset together, and each clock has three more edges after the first one of the other clock. With two the statement is false. The design does not make sure of it:
  [AUDIT.md](../docs/AUDIT.md), finding 12.
- **The tools:** the SystemVerilog front end and the SMT-LIB writer of Yosys, and the solvers. For `book_rows.sv`, `step.py` asks for each fact on its own instead of once for all.
- **Cover points of the book** start where the sweep after a reset has just ended (`AFTER_SWEEP`). The proofs do not: they include the sweep.

## What is not proved

- The trigger behind the best prices: price test, microprice, risk limits, the `fired` bit, trading halts.
- Decoding: that the bytes of a message are read as docs/ITCH50.md says, and which reason a refusal reports.
- That a packet in doubt gets the right verdict: the rule in the framer and `mdp_ab_trust` are tested, not proved. Proved is only that packets which were put off never wait without a number that the next packet is compared with (`frame_end.sv`).
- That the arbiter is wired to the right signals, and the numbers that the framer gives the messages (an assertion in the framer checks them in simulation).
- The framer (apart from `frame_end.sv`), the transmitter, the wiring in `mdp_itch_top.sv`, and Vivado's netlist.
- Whatever the design does as documented and the exchange does not: findings 7 and 11 of the audit stay as they are.

## Results

[formal] 2026-12-27 for `make built`; `make check` and `make faults` on 2026-12-29, on the RTL with the second witness ([FIXES.md](../docs/FIXES.md), 12); Yosys 0.72+141 (af1f8ac0d), Ryzen 9 8945HX under WSL2, other jobs running next to them. `mdp_itch_book.sv` has not changed since 2026-12-27.

| Command | Result | Time |
|---|---|---|
| `make check` | all proofs hold; all 49 cover points reached: 18 for the FIFOs and the framer, 14 for the crossing and the arbiter, 17 for the book | 7 min on a busy machine |
| `make built`, order table and level totals | hold | 9 min |
| `make built`, cached book, stock 0 | 573 of 573 facts hold | 12 min |
| `make faults` | 70 of 70 found | 21 min on a busy machine |

## Would they notice a wrong design?

`make faults` plants 70 faults in copies of the design, one at a time, and all 70 are found: 6 in `mdp_fifo`, 11 in `mdp_pkt_fifo`, 9 in `mdp_async_fifo` (2 in its output register), 4 in `mdp_rx_cdc`, 14 in `mdp_ab_arb`, 12 in the order table, 4 in the level totals and 10 in the
cached book. Among them is each forwarding path of the order table and of the level RAM, removed or given the wrong priority. In the FIFOs "found" means that the ports do something wrong in the cycles after a reset. In the
book it means that the step no longer goes through: there is a state that agrees with all facts and in which one of them breaks a cycle later.

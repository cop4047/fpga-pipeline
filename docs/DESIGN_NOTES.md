# Design notes: ITCH-lite pipeline

Rationale and trade-offs for the earlier fixed-format design (`mdp_top`, tags `v1`,
`v2`, `v2.1`). The current ITCH 5.0 design is described in [ITCH50.md](ITCH50.md);
the full ITCH-lite specification is [SPEC.md](SPEC.md).

## Datapath

64-bit AXI-Stream in, no back-pressure. `mdp_hdr_parse` checks ethertype, IHL,
protocol and UDP port over beats 1 to 4 while keeping the previous beat, then from
beat 6 emits realigned words. `mdp_msg_asm` pairs two words into a 16-byte message.
The book validates, updates the order table, level RAM and occupancy mask,
priority-encodes best bid/ask, and a per-symbol edge-armed trigger emits an order
request. `mdp_order_tx` streams a 60-byte frame. Two FIFOs smooth bursts and are
bypassed when empty.

## Why 64 bits at 156.25 MHz

64 bits x 156.25 MHz = 10 Gb/s exactly: one beat per clock at line rate, no clock
conversion arithmetic, and it matches the XGMII/PCS 64b/66b data rate of a 10G MAC.

## Realignment

Ethernet 14 + IP 20 + UDP 8 + count 2 = 44 bytes, and 44 mod 8 = 4, so every message
word straddles two beats. Keeping the previous beat's upper 4 bytes and emitting
`{cur[31:0], prev[63:32]}` realigns with one register and no added latency.

## No back-pressure

An exchange feed cannot be paused, so the choice is to keep up or to lose data
visibly. FIFO overflow drops the message and increments `cnt_ovf`;
`test_overload_is_counted` shows that it is detected and that the design recovers.
Capacity: book about 3 to 4 cycles per message, transmitter 8 cycles per order.

## Order book organisation

Per `{symbol, side}`: a 64-bit occupancy bitmap in flops plus a quantity RAM per
level. Best bid/ask is a priority encode over the bitmap: no RAM scan and constant
latency. Alternatives considered: a sorted list (insert is O(n) or needs shifting
registers), a CAM (expensive), a tree (variable latency). Cost of the choice: a
bounded price window.

## Finding the level for Delete and Execute

These messages carry only an order reference. A direct-mapped order table indexed by
the reference stores `{valid, sym, side, level, remaining}`. The limit is that
references must fit `ORD_AW` bits. A production design would hash 64-bit references
with collision handling, or use a CAM or chained hash table.

## What limits Fmax

Measured, not assumed: see the ITCH-lite history in [TIMING_LOG.md](TIMING_LOG.md).
The first hypothesis was the `BT` state (occupancy bitmap, 64-way priority encode,
level compare, `fired`/order register) or the async-read RAMs. The reports did not
support it. At 4.0 ns the worst path was input decode: message-FIFO read pointer
(fan-out 137), LUTRAM read, bypass mux, 32-bit price compare, drop-reason logic,
then `book/state` (13 logic levels). The trigger compare is done in the level domain
to keep a 32-bit adder out of the encode path.

## Where the 5 cycles go

Parse 0, assemble +1, accept +2, table/level update +3, encode and trigger +4, first
order beat +5. v1 took 10: both FIFOs were always in the path, decode was its own
state, and the best-price encode and trigger were separate stages. Further options:
speculative cut-through transmit (send the constant header before the decision and
poison the frame if the order does not fire), and merging assemble into parse.

## Verification approach

A Python golden model is fed identical frames; scoreboards check the top-of-book tap,
the drop tap, order bytes and counters. Directed tests cover each rule,
constrained-random tests carry functional-coverage assertions, and mutation testing
injects single-point bugs: 14 injected, all caught. The first run left two survivors,
the threshold boundary (`buy_px` exactly one window above base) and an order
enqueue/dequeue coincidence; they were closed with `test_threshold_edges` and
`test_order_storm`.

## cocotb rather than UVM

A Python model is easy to keep bit-exact with the RTL, and the free toolchain used
here has no UVM-capable simulator. cocotb with a golden model and mutation testing
covers the same ground: stimulus, scoreboarding, coverage and a check that the
checks themselves work.

## Clock-domain crossing

A MAC's receive clock is a transceiver clock, so the core's AXI-Stream must cross from
it through an async FIFO with Gray-coded pointers and two-flop synchronisers. That
block is implemented in this repository (`mdp_async_fifo`, see [PTP_CDC.md](PTP_CDC.md)).
Timestamps taken at the MAC boundary give true wire-to-wire latency.

## Scaling beyond one message per 3 cycles

Pipeline the book. Hazards appear when consecutive messages touch the same order or
level: RAM write-to-read forwarding (or a stall on conflict), and the occupancy update
must be visible to the next encode. The level-quantity to occupancy-bit invariant
should be proven formally before it is relied on.

## Known limitations

Simplified protocol (not ITCH 5.0, no sequence-gap handling in this design), fixed
price window, direct-mapped order table, placeholder trigger, no risk checks. Latency
is from RTL simulation. The ITCH 5.0 design removes the protocol limitation.

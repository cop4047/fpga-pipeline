# Is "what does stall-free forwarding cost, and what does it do for the tail?" a research question?

Backlog item R2. This version holds the test only. It was committed before anything was measured, so that the bar cannot move afterwards.

**The question as it stands:** *In an ITCH order book on an FPGA, what does forwarding instead of stalling on a conflict cost in area and clock, and what does it gain in tail latency?*

The books that are compared differ only in what they do when a message needs the result of one that is still in the pipeline:

| | Minimum distance between two messages, in cycles |
|---|---|
| **Forward** (today's RTL) | 1; a replace takes 2 |
| **Stall, exact** | 4 if the message in front really changed the same set of the order table, 2 if it changed the same stock, otherwise 1. The least that any stalling book can lose |
| **Stall, cautious** | the same distances, but on every order message with the same 12 low bits of the reference or the same stock code, whether or not it changes anything. All that is needed is known when the message arrives |
| **Stall per stock** | 4 between any two order messages with the same stock code or the same set. The simplest detector |
| **One at a time** (`bd9f519`, before `deea6a5`) | 4, a replace 6, a message that changes nothing 3 |

## What would kill it

| | The question fails if | Judged by |
|---|---|---|
| K1 | somebody has answered it | [RELATED.md](RELATED.md) and one more search |
| K2 | on real messages at 10 Gb/s, forward and *stall, cautious* have the same p50, p99, p99.9 and p99.99 from the last byte to the new best price, in whole cycles, and neither loses a message | 16 real windows, pooled |
| K3 | the answer to K2 hangs on how the packets were rebuilt, or on only eight stocks being watched | the same with a sender that collects messages for 10 and for 100 µs, and with every stock watched |
| K4 | no legal traffic makes a stalling book lose messages that a forwarding one keeps | a burst on one order at line rate; then how far real traffic is from it |
| K5 | the cost cannot be told from the noise of the tools | the Vivado runs in the repository |

K2 alone kills the word "benefit" for ordinary traffic, not the question about the worst case. K4 alone kills the worst case.

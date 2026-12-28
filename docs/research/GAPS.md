# What a sceptical FPL or FCCM reviewer would reject

Backlog item R4, in work. This version fixes the test of one gap before anything is measured: **nobody knows what forwarding costs** ([QUESTION.md](QUESTION.md), section 3).

## Pilot: the area of each forwarding path, with an open tool

The four books of [BEFORE_AFTER.md](BEFORE_AFTER.md) (`tests/stall/books.py`: forwards; waits for the order table; for the top of book; for both, detector included) go through Yosys for the 7 series, book alone, at the size
that is built. Each runs with five hash seeds, because the seed changes the result of the mapping without changing the design. The figure is LUTs, those used as memory counted apart.

| Criterion, fixed before measuring | Then |
|---|---|
| The ranges over the seeds of two books overlap | their difference is not a result |
| Yosys is more than 25 % away from Vivado's figure for the forwarding book (12,094 LUTs with its memories, run 33) | differences are given as a sign only |
| A path costs less than 5 % of the LUTs of the forwarding book | "dull" for this path: forward it, there is nothing to decide |
| A waiting book is larger than the forwarding one | forwarding this path is free, and the question of cost is dead for it |

Expected: the order table below 5 %, the top of book above. Whatever comes out is an *estimate*: another tool than Vivado, no placement, no clock speed.

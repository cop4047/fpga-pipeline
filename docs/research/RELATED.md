# Related work: what is already known about an order book that never stalls

**The technique is not new.** Forwarding a result to the messages right behind it, so that a block-RAM table takes one update per clock cycle, was published for an FPGA in 2015 [T1]. A public design document for
an ITCH order book chooses the same for its order table and names the same reason [O4]. Keeping the best levels in registers is older as well [O1, O3].

**The obvious objection to it is published too.** On real network traffic, designs that stall or flush instead lose little or nothing [S1, S3, S4, S5]. Whoever says that forwarding is worth its area has to show that
market data is different, or that the worst case counts. This repository has shown neither yet.

**Not found:** a measurement of stalling against forwarding for the same order book on the same device, with tail latency, drops, area and clock. "Not found" is the result of the search in section 6, not a proof
that there is none. Whether that gap is worth a paper is backlog item R2: [QUESTION.md](QUESTION.md).

Only sources that were opened for this list and read in the parts cited are used, on 2026-12-27; where in the source a figure stands is given with it. Figures are the authors' own. None was reproduced here. What could not be opened
is in section 5 and supports nothing.

Kinds of figures: *measured* (on hardware, by the authors), *simulation*, *post-route*, *plan* (a design document, nothing built or measured), *estimate* (this document).

## 1. Order books and trading systems in hardware

| | Source | What it is | Figures | What it says about consecutive messages that depend on each other |
|---|---|---|---|---|
| O1 | He, Fu, Luk, Li, Yang: [Exploring the Potential of Reconfigurable Platforms for Order Book Update](https://www.doc.ic.ac.uk/~wl/papers/17/fpl17ch.pdf), FPL 2017 | Order book of an exchange: one total per price tick, and a cache of the five best levels that is refilled from the sixth | 132 to 288 ns on average per kind of action, network subtracted, Stratix V at 200 MHz (Table IV) [measured] | nothing |
| O2 | Sherman, Sood, Wong, Iakovlev, Parashar: [Building the Book](https://www.cs.columbia.edu/~sedwards/classes/2013/4840/reports/Itch.pdf), Columbia University, student report, 2013 | Nasdaq ITCH, every order in a balanced tree | 180 to 205 ns, headed "Expected Achievements" (Table 1): the system was not finished [plan] | nothing |
| O3 | Kodde, Enyx: [US 10,846,795 B2](https://patents.google.com/patent/US10846795B2/en), priority 2013, granted 2020 | The top of each book in a cache next to the logic, the rest in slower memory behind it | top of the book in three clock cycles, "in a pipelined way" and in a fixed number of cycles (claims 10 and 19) | the top does not wait for the lower part. In the lower part all commands for one book go to the same processing core, which "avoids processing successive commands concerning the same book at the same time with their results overwriting each other". How the top handles two in a row is not said |
| O4 | [Cyllocoding, ITCH feed handler and order book](https://github.com/Cyllocoding/Nasdaq-ITCH-5.0-Feed-Handler-Order-Book-on-FPGA) (README at 701c26d46d07) | ITCH 5.0, 8 stocks, 10G, 64 bits at 156.25 MHz, four-way order table, planned for a KR260 | about 130 ns from the last byte to the new best price [plan] | **forwarding, for the reason given in this repository**, see below |
| O5 | [Azari, Ethernet-to-Order-Book](https://github.com/RodeanAzari/fpga-itch-orderbook) (README at 03fde9211481) | ITCH 5.0 book for one stock on an Arty A7, 100 Mb/s Ethernet | p50 / p99 / max 136 / 192 / 232 ns at 125 MHz over a whole day's file of 302,347,067 messages [measured, according to its README] | **one at a time**: `order_table.sv` takes the next message when the last one is finished, as this repository did before `deea6a5`. Its order table is proved never to return a deleted order, "any ref, any record sequence" |
| O6 | [JFong21, fpga-order-book](https://github.com/JFong21/fpga-order-book) (README at 807647db4539) | Early prototype: totals per price level only, no table of orders; one event per cycle, fixed latency | none | **forwarding, in public RTL**: `order_book.sv` takes the total from the event in front if side and price are the same, and does not stall. Its README still calls this planned |
| O7 | Denholm, Inoue, Takenaka, Becker, Luk: [Network-level FPGA Acceleration of Low Latency Market Data Feed Arbitration](https://www.doc.ic.ac.uk/~wl/papers/15/ieice14.pdf), IEICE Transactions, 2015 | Merges the A and B feeds of ITCH, OPRA and ARCA. No book | 42 ns for ITCH in the reliable mode, 6 ns in the fast one (abstract) [measured inside the FPGA] | not applicable |
| O8 | Morris, Thomas, Luk: [FPGA accelerated low-latency market data feed processing](https://www.doc.ic.ac.uk/~wl/papers/09/hoti09dt.pdf), HOTI 2009 | Decodes and filters OPRA, passes messages to the PC. No book | hardware part constant at 4 µs whatever the load; 99 % of the packets below 26 µs through the whole system (abstract) [measured] | not applicable |
| O9 | Litz, Leber, Geib: [DSL Programmable Engine for High Frequency Trading Acceleration](https://hlitz.github.io/papers/dsl_hft.pdf), WHPCF 2011 | Decoder for the FAST protocol. No book | about 40 ns for a message of 21 bytes | not applicable |
| O10 | Yoo et al.: [LightTrader](https://rebellions.ai/wp-content/uploads/2023/11/RebellionsIONHPCA23_LightTrader.pdf), HPCA 2023 | FPGA with separate chips for a neural network that picks the trades | up to 99.5 % of the inputs answered in time (abstract) | nothing. It is the one trading paper here that takes bursts and missed deadlines as its subject, but the time goes into the network, not into the book |

**O4 in its own words** (its section 4.10). The hazard: "two back-to-back executions on the same order, or two adds picking the same free way, would corrupt the table". The choice: "forwarding at slot granularity",
from a window of five operations. And the alternative: "stall the younger op until the older has written. Acceptable in practice because message spacing on the wire is ≥ ~2.6 cycles on average, but it makes
throughput data-dependent". That is the design decision of `rtl/mdp_itch_book.sv`, both halves of it, *and* the objection. It is a plan with an estimate for a latency and no comparison.

**O5 is ahead of this repository in one respect:** it ran on a board, and an oscilloscope agreed with its time stamps. Nothing here has (README, "What this is not"). It also shows that a book which takes one message at a
time is enough at 100 Mb/s.

## 2. Tables that must see their own last write: the known answers

The problem is general: read, compute, write takes several cycles, and the next message may need the result. Flow tables in switches, key-value stores and histograms all have it.

| | Source | Answer | What it cost or saved |
|---|---|---|---|
| T1 | Tong, Prasanna: [High Throughput Sketch Based Online Heavy Change Detection on FPGA](https://ceng.usc.edu/techreports/2015/Prasanna%20CENG-2015-04.pdf), USC report CENG-2015-04, 2015 | **Forward.** The count in the write stage goes to the read and to the compute stage if the address is the same (section 5.3) | one update per cycle, 301 to 327 MHz (Figures 11 and 12) [post-route]. No version that stalls is compared, no latency given |
| T2 | Han, Qian, Zink, Leeser: [Memory-efficient Sketch Acceleration for Handling Large Network Flows on FPGAs](https://arxiv.org/pdf/2504.16896), ICFPT 2024 | **Forward**, with a queue per bucket that is as long as an update takes and merges accesses to the same entry | keeps up with 100 Gb/s on an Alveo U280 (abstract) [measured]. No version that stalls is compared |
| S1 | Cascone, Bifulco, Pontarelli, Capone: [Relaxing state-access constraints in stateful programmable data planes](https://arxiv.org/pdf/1703.05442), 2017 | **Stall**, with queues in front | on one ordinary backbone trace conflicts come up in about 1 % of the cycles (section 3.2). With queues of 100 places a function may take 20 cycles there and nothing is lost (section 5) [simulation] |
| S2 | Sivaraman et al.: [Packet Transactions](https://people.csail.mit.edu/alizadeh/papers/domino-sigcomm16.pdf), SIGCOMM 2016 | **Make it one cycle.** Read, change and write in a single stage, or the compiler refuses the program (section 2.3) | no hazard at all, but only for operations that fit into one cycle; for switch chips at 1 GHz |
| S3 | Pontarelli et al.: [FlowBlaze](https://www.usenix.org/system/files/nsdi19-pontarelli.pdf), NSDI 2019 | **Stall**, only if both packets belong to the same flow | at 40 Gb/s and 156.25 MHz 0 to 1.8 % of the packets lost; 4.6 to 10.2 % if every packet has to wait for the last one. At 166 MHz none for any definition of a flow (section 5.1) [measured]. Throughput and 99th percentile of the latency in Appendix B [simulation] |
| S4 | Rivitti et al.: [eHDL](https://pontarelli.di.uniroma1.it/publication/asplos23/asplos23.pdf), ASPLOS 2023 | **Flush** and repeat | two real traces at 100 Gb/s: 350,000 and 124,000 flushes a second, nothing lost. All packets on one address: from 29 to 12 million packets a second (section 5.3) [measured] |
| S5 | István, Alonso, Blott, Vissers: [A Flexible Hash Table Design for 10Gbps Key-Value Stores on FPGAs](https://zistvan.github.io/doc/paperM3C_3.pdf), FPL 2013 | **Stall** while a write to the same address is under way (section 4.5) | line rate as long as no more than about 5 % of the operations stall; a formula for that probability (section 5.2) |
| S6 | Feng et al.: [RAPID](https://www.usenix.org/system/files/nsdi24spring_prepub_feng-yong.pdf), NSDI 2024 | **Speculate**, repeat what was wrong | ten traces: 1.5 to 69 % of the packets come within 16 cycles of one of the same flow (Table 8). LUTs of one stage: 15.8 % one-cycle [S2], 27.3 % stalling [S3], 20.2 % speculating (Table 2) |

S6 matters most here. It says that the share of conflicts depends on the traffic by a factor of 47, so the "about 1 %" of S1 cannot be carried over to market data. And in its implementation the design that stalls is
the *largest*: detecting a conflict and queueing also cost logic. It is a hint only, since the three differ in more than that. "Stalling is cheap, forwarding is expensive" is a guess until both are built.

## 3. The same question in high-level synthesis

| | Source | Result for a histogram, the simplest table of this kind |
|---|---|---|
| H1 | Dai et al.: [Dynamic Hazard Resolution for Pipelining Irregular Loops in High-Level Synthesis](https://www.csl.cornell.edu/~zhiruz/pdfs/dynhazard-fpga2017.pdf), FPGA 2017 | Squash and replay, with forwarding from stores to loads where it helps: 39,382 instead of 78,014 cycles, 652 instead of 508 LUTs, clock period 4.2 instead of 3.9 ns (Table 1) [simulation, post-route] |
| H2 | Pelton et al.: [Wavefront Threading Enables Effective High-Level Synthesis](https://arxiv.org/pdf/2405.19514), 2024 | Lists the options: fixed schedule, stall on conflict, one copy of the table per cycle of the loop, speculate. **The tail decides between them.** Stalling: best case 530, worst 5,640 cycles. Copies: always 852. Fixed schedule: 4,102 with Vitis HLS. LUTs: 537, 825, 334 (Table 1) |
| H3 | Szafarczyk, Nabi, Vanderbauwhede: [Compiler Discovered Dynamic Scheduling of Irregular Code in High-Level Synthesis](https://arxiv.org/pdf/2308.15120), FPL 2023 | Dynamic scheduling only where the code needs it: on average 1.3 times the area and 0.74 times the clock of a fixed schedule, over ten programs (abstract) |

H2 is the closest thing to the comparison that is missing: the same function, the same device, best and worst case, area. It has no forwarding variant among its four options, reports cycles for a whole loop rather than a
latency per item, and all its variants are built for 200 MHz, so it does not show what each costs in clock speed.

## 4. What follows for this repository

**Must not be claimed**

- That stall-free forwarding, one message per cycle, or cached best levels are new, or a first. T1, T2, O1, O3, O4 and O6 stand against it.
- That a design which stalls loses messages on real market data. Nobody has shown it here, and S1, S3, S4 and S5 suggest the opposite for other traffic.
- That `deea6a5` measures the benefit of *forwarding*. **It does not.** The book before it, `bd9f519`, is a state machine with one message in flight: an Add takes 4 cycles whether or not it depends on anything
  (header of `rtl/mdp_itch_book.sv` in that commit). The change brought pipelining and forwarding at once. The messages lost before it (130 to 716 in five of eight bursts) and the 29 % more LUTs after it
  ([BREAKTHROUGH_LOG.md](../BREAKTHROUGH_LOG.md), item 4) belong to both together.

**What can be claimed:** that this book does it, for the order table over three messages and for level totals and best levels over one, and that this is proved rather than only tested ([formal/README.md](../../formal/README.md),
with its assumptions). A proof for an order table is not new either [O5]. There the messages do not overlap, so there is nothing to forward. A proof of *forwarding* in an order book was not found in the sources above.

**What an honest comparison needs (for R2 and R3)**

1. A third design: *today's pipeline, but stalling on a conflict*. Before and after `deea6a5` alone cannot answer the question, however good the traffic is.
2. The share of conflicts in real ITCH, at distances of 1, 2 and 3 messages, on the same order, the same set of the table and the same level, *with the time between the messages*. S1 and S6 did this for network
   traffic. No such figure for market data was found.
3. A result that may come out against forwarding. In a pipeline of this depth one stall costs at most 3 cycles, 19.2 ns [estimate, from the distances in the header of the book]. The line is busy 0.4 to 5.4 % of the
   time in the eight real windows ([LATENCY_REPORT.md](../LATENCY_REPORT.md)). The median is not expected to move, and p99 may not either.
   *Since tried in a model: the median stays, p99 moves by 4 cycles, and not because of the order table ([QUESTION.md](QUESTION.md)). RTL agrees ([BEFORE_AFTER.md](BEFORE_AFTER.md)).*
4. The worst case, kept apart from the usual one. Cancels for one order arrive every 3.1 cycles at line rate, and a book that waits for each to be written takes one every 4: the queue grows for as long as the burst
   lasts [estimate]. This is where stalling must lose. How often a market does this is question 2.
5. Area and clock of all three from the same flow, several runs each. Placement noise here is about ±0.5 ns, more than the 0.3 ns that the change seemed to cost.

## 5. Not read, so not used

| Source | Why not |
|---|---|
| Lockwood et al., HOTI 2012 ([doi](https://doi.org/10.1109/hoti.2012.15)); Boutros et al., ReConFig 2017 ([doi](https://doi.org/10.1109/reconfig.2017.8279781)); Kao et al., VLSI-DAT 2022 ([doi](https://doi.org/10.1109/vlsi-dat54769.2022.9768065)) | no open copy found or the link is dead. [MOONSHOT.md](MOONSHOT.md) quotes their abstracts and says so |
| Tong, Zhou, Prasanna: High-Throughput Online Hash Table on FPGA, IPDPS Workshops 2015 ([IEEE](https://ieeexplore.ieee.org/abstract/document/7284297/)) | not openly available. A later paper ([FASTHash](https://par.nsf.gov/servlets/purl/10194056)) says that it has a forwarding unit. **Read this first:** it is a hash table, closer to the order table than T1 |
| Tong, Prasanna: Sketch Acceleration on FPGA and its Applications in Network Anomaly Detection, IEEE TPDS 29(4), 2018 | not opened. By its title the journal version of T1; T2 says that it forwards |
| Pottathuparambil et al.: Low-Latency FPGA Based Financial Data Feed Handler, FCCM 2011 ([listing](https://computer.org/csdl/proceedings-article/fccm/2011/4301a093/12OmNzzP5QB)) | not opened. A feed handler for ITCH |
| An FPGA-Based High-Performance Stateful Packet Processing Method, Micromachines 2023 ([MDPI](https://www.mdpi.com/2072-666x/14/11/2074)); High-Throughput and Memory-Efficient Pipeline Key-Value Store Architecture on FPGA, Micromachines 2025 ([MDPI](https://www.mdpi.com/2072-666X/16/12/1398)) | the publisher refuses automated access. Open to a person with a browser, and both on the subject |
| "Liu et al., 2024", an order book with 26 to 209 ns | known only from a citation in another paper; the paper itself was not found |

## 6. How the search was done, and what it can miss

Web searches on 2026-12-27 for: order books, feed handlers and trading systems on FPGAs; hazards, stalling and forwarding in stateful packet processing, key-value stores, sketches, histograms and high-level
synthesis; tail latency of such pipelines. Then the full texts were downloaded and read in the parts cited. 62 quotations and figures were compared with the text of the sources by a script, the rest by eye.

- IEEE Xplore and the ACM library were not searched, and references were not followed systematically. Most FPL, FCCM and FPT papers are only there. **A reviewer may know the paper that this list lacks.**
- Trading firms do not publish. What they have built is unknown, and stall-free order books are likely among it.
- O4, O5 and O6 are not reviewed by anyone. They count here as proof that an idea is public, not as proof of a figure.
- No second opinion from `agy` (quota).

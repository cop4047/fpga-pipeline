# Moonshot: can this design match the best published FPGA tick-to-trade?

**No.** The best audited figure is **13.9 ns**. This design comes to an estimated **126 to 150 ns** from wire to wire on a Kintex-7 that can carry 10G,
and to 107 to 119 ns on the cheapest suitable UltraScale+ board: 8 to 11 times the record. Nothing of this design has been measured on hardware.

1. The part all timing results are for, `xc7k70tfbg676-2`, cannot run 10GBASE-R at all ([audit](../AUDIT.md), finding 1).
2. On a Kintex-7 that can, the transceiver alone takes 49 to 61 ns, before any logic [datasheet, lower end estimate].
3. With AMD's fastest transceiver and a decision in a single 1.55 ns cycle the sum is 13.4 to 15.7 ns *before* optics and board traces, which the
   record includes [estimate]. A tie is the best case for a device that waits for the whole message.
4. According to Eurex, its fastest members can start their answer with the first bit of a packet, not the last. The record is not the finish line.

Worth keeping: **deciding without the book** saves 19 to 26 ns for about 100 lines of RTL. With the price-only trigger and settings that stay as they are it
decided exactly like the book in every test [simulation]; its timing has not been tried (section 5).

Kinds of figures: *measured* (on hardware, by the party named), *audited* (measured by STAC), *datasheet*, *claim* (vendor, conditions not given),
*simulation* (RTL, this repository), *model* (Python, this repository), *post-route* (Vivado, this repository), *estimate*. Links were read on 2026-12-23.

## 1. End points

Every latency of this design runs from the **last bit of the message that triggers** to the **first bit of the order frame's destination address**. These are the end
points of STAC-T0 ([definition](https://stacresearch.com/system/files/central/STAC-T0%20backgrounder.pdf): last bit of the data needed to decide, first
bit of the order). That the preamble counts is inferred from Exegy's breakdown of the record, which contains 6.4 ns for it.

STAC-T0 is a floor for input and output, not a trading system: the device looks for one number in a UDP packet and answers over TCP, with "essentially
no trading logic or market-specific protocol handling in between" (STAC XLX200514). There is no book in any of the audited figures.

## 2. Published results

| Result | System | Inside | From, to | Kind | Source |
|---|---|---|---|---|---|
| **13.9 ns** min (507-byte frames), 14.1 (68-byte) | AMD UL3524, Exegy, 2024 | no book | section 1 | audited | [STAC AMD240422](https://docs.stacresearch.com/news/AMD240422) |
| 24.2 ns min, 27.9 to 29.2 mean (68-byte) | VU9P, LDA, 2020 | no book | section 1 | audited | [STAC XLX200514](https://docs.stacresearch.com/news/XLX200514) |
| 31 ns min, 44 max | ExaNIC V5P, 2019 | no book | section 1 | audited | [STAC EXA181106](https://docs.stacresearch.com/news/2019/10/08/EXA181106) |
| 98 ns max (68-byte, 1 Gb/s) | Kintex UltraScale, LDA, Solarflare, 2017 | no book | section 1 | audited | [STAC SFC170831](https://docs.stacresearch.com/news/2017/10/13/SFC170831) |
| about 12 ns above the exchange's own minimum | fastest members of Eurex, 2026 | real trading | trigger packet to order, at the exchange's taps; which bit is not stated | measured by Eurex | [slide 13](https://www.eurex.com/resource/blob/48918/29de469336f30d21ea1b8e0225899b4c/data/presentation-insights-into-trading-system-dynamics.pdf) |
| 132 to 288 ns | He et al., FPL 2017, Stratix V | book only | book update, network subtracted | measured | [paper](https://www.doc.ic.ac.uk/~wl/papers/17/fpl17ch.pdf) |
| 433 ns | Kao et al., VLSI-DAT 2022 | feed to order | packet analysis to order, PHY not included | abstract only | [doi](https://doi.org/10.1109/vlsi-dat54769.2022.9768065) |
| below 870 ns | Boutros et al., ReConFig 2017, Kintex UltraScale | feed to order | round trip, on the board | abstract only | [doi](https://doi.org/10.1109/reconfig.2017.8279781) |
| 1 µs | Lockwood et al., HOTI 2012 | example application on an IP library | end to end | abstract only | [doi](https://doi.org/10.1109/hoti.2012.15) |
| 800 ns | NovaSparks, 2016 | ITCH book for all stocks, no order | wire to wire | claim | [press release](https://www.marketsmedia.com/novasparks-slashes-feed-handler-latency-25) |
| "deep sub-microsecond" | Algo-Logic, 2017 | CME book, order | wire to wire | claim | [press release](https://prnewswire.com/news-releases/algo-logic-systems-launches-fourth-generation-fpga-accelerated-cme-tick-to-trade-system-at-the-fia-expo-2017-300534459.html) |

No audited figure was found for a system that keeps a book *and* sends an order. Next to those that do, the estimate for this design looks good, but it is
an estimate next to measurements. **It must not be claimed before a hardware run.**

## 3. Budget of this design on a Kintex-7

`tests/moonshot` puts the unchanged `mdp_itch_top` between the receive and the transmit side of an open 10GBASE-R MAC/PCS
([verilog-ethernet](https://github.com/alexforencich/verilog-ethernet), 64 bits at 156.25 MHz) and feeds it 66-bit line blocks. The harness makes and checks the
line code, scrambler and checksum with its own code. For a message alone in its packet the digital part takes 77.0 to 82.4 ns for an Add and 83.4 to 88.8 ns for a Replace, depending on
the byte lane, and up to 92.1 ns if the market-data frame starts in lane 4 [simulation]. The table is printed by `scripts/moonshot_budget.py`; in brackets: Replace.

| Stage | ns | How | Kind | Source |
|---|---|---|---|---|
| Transceiver, receive (GTX, 32 bit) | 27.5 to 39.6 | 408.5 UI, less 125 if that is an 8b/10b figure | datasheet, lower end estimate | PG056 |
| Rest of the 66-bit block behind the message | 0.0 to 5.4 | 0 to 56 bits, by byte lane | simulation | `make lanes` |
| PCS, receive | 12.8 | 2 cycles: descrambler, block decoder | simulation | `make lanes` |
| MAC, receive | 12.8 | 2 cycles: look-ahead for the end of the frame, output register | simulation | `make lanes` |
| Parse (framer) | 6.4 | 1 cycle | simulation | `make lanes` |
| Book | 12.8 (19.2) | 2 cycles, 3 for a Replace | simulation | `make lanes` |
| Trigger and risk gate | 6.4 | 1 cycle, both at once: the risk gate adds none | simulation | `make lanes` |
| MAC, transmit | 6.4 | 1 cycle | simulation | `make lanes` |
| PCS, transmit | 12.8 | 2 cycles: encoder, scrambler | simulation | `make lanes` |
| Preamble | 6.6 | 8 bytes, fixed by IEEE 802.3, plus sync bits | simulation | `make lanes` |
| Transceiver, transmit (GTX, 32 bit) | 21.5 | 221.5 UI | datasheet | PG056 |
| **Sum, Add** | **126.0 to 143.5** | | | |
| **Sum, Replace** | **132.4 to 149.9** | | | |

Source of the transceiver figures: AMD PG056, [GTX](https://docs.amd.com/r/en-US/pg056-cpri/Delay-Through-the-GTXE2-Transceiver),
[GTH](https://docs.amd.com/r/en-US/pg056-cpri/Delay-Through-the-GTHE4-Transceiver), [GTY](https://docs.amd.com/r/en-US/pg056-cpri/Delay-Through-the-GTYE4-Transceiver).

A real board would be slower than this sum: the gearbox of the transceiver, optics and traces are left out, and the simulation runs receive and transmit on one clock.
Unless the transmitter is clocked from the received signal, a clock-crossing FIFO adds 2 to 3 cycles, 12.8 to 19.2 ns (`docs/PTP_CDC.md`).

**Added on 2026-12-24: the budget holds for a message that is alone in its packet.** Since then every message waits until the MAC has judged its packet by the checksum at the end
([FIXES.md](../FIXES.md)). That adds 6.4 ns for each beat behind the message and for each message in front of it in the packet, 12.8 for a Replace: nothing for 202 of the 214 orders on
real messages, 6 to 77 ns for 8, 1.03 to 1.08 µs for 4 [simulation, packets rebuilt from timestamps].

The sum is for an order that finds the line free. An order frame occupies the line for 92 ns, so orders fired by consecutive messages queue: together with the wait for the checksum the
digital part then took up to 1.30 µs in the stress runs [simulation]. None of the 214 orders on real messages had to wait for another order.

## 4. The gap

*Word fill* is the wait for the rest of the word that holds the message's last byte.

| Platform | Transceiver | PCS + MAC | Preamble | Word fill | Parse, book, risk | Sum, ns | Times 13.9 ns | Kind |
|---|---|---|---|---|---|---|---|---|
| **Kintex-7 GTX, open MAC/PCS: this design as simulated** | 49.0 to 61.1 | 44.8 | 6.6 | 0.0 to 5.4 | 25.6 to 32.0 | **126.0 to 149.9** | 9.1 to 10.8 | datasheet (lower end estimate) + simulation |
| **UltraScale+ GTH (KR260), the same logic** | 30.0 | 44.8 | 6.6 | 0.0 to 5.4 | 25.6 to 32.0 | **107.0 to 118.9** | 7.7 to 8.6 | datasheet + simulation |
| UltraScale+ GTH, AMD's 64-bit MAC/PCS | 30.0 | 188.8 | 0.0 to 6.6 | 0.0 to 5.4 | 25.6 to 32.0 | **244.5 to 262.9** | 17.6 to 18.9 | estimate (a) |
| UltraScale+ GTY, 32 bit at 322 MHz, open MAC/PCS | 27.8 | 30.4 | in PCS + MAC | 0.0 to 2.3 | 12.4 to 15.5 | **70.6 to 76.0** | 5.1 to 5.5 | estimate (b) |
| **KR260 with changes 1 to 3 of section 5** | 30.0 | 30.4 | in PCS + MAC | 0.0 to 2.3 | 3.1 | **63.5 to 65.8** | 4.6 to 4.7 | estimate (b) |
| UltraScale+ GTY, 16 bit at 644 MHz, LDA MAC/PCS | 15.6 | 6.2 | 0.0 to 6.4 | 0.0 to 0.8 | 6.2 to 7.8 | **28.0 to 36.7** | 2.0 to 2.6 | estimate (b) |
| GTF card (UL3422, UL3524), 16 bit at 644 MHz | 5.4 to 7.0 | in the transceiver | 6.4 | 0.0 to 0.8 | 6.2 to 7.8 | **18.0 to 21.9** | 1.3 to 1.6 | estimate (b) |
| The same, decision in one 1.55 ns cycle | 5.4 to 7.0 | in the transceiver | 6.4 | 0.0 to 0.8 | 1.6 | **13.4 to 15.7** | 1.0 to 1.1 | estimate (b) |

(a) Whether AMD's figure includes the preamble is not stated, hence the range. (b) Uses this design's cycle counts at a clock it has never met. On the Kintex-7 even
222 MHz depends on luck in placement: +0.134 ns in run 19, -0.045 ns in run 21, with almost the same RTL [post-route, `syn/runs`].

Sources: [AMD's MAC/PCS, PG210](https://docs.amd.com/r/en-US/pg210-25g-ethernet/Latency) [datasheet]; [open 32-bit MAC/PCS](https://ttchisholm.github.io/ethernet/2023/05/07/designing-10g-eth-4.html),
58.2 ns with its GTY [measured by its author]; GTY 27.83 ns with 32 bits, 18.43 with 20, 14.83 with 16, [AMD 2019](https://web.archive.org/web/2024/https://www.amd.com/en/blogs/2019/low-latency-transceiver-designs-for-fintech.html)
[measured; 16 bits violate pulse-width timing]; [LDA](https://docs.stacresearch.com/system/files/resource/files/STAC-Summit-1-November-2022-LDA.pdf), 6.2 + 15.6 ns [claim];
[GTF](https://xilinx.github.io/Alveo-Cards/cards/ul3524/build/html/docs/GTF_Latency/README.html), 5.44 ns with its MAC, 2.34 without [measured by AMD, minimum].

**The record is close to the floor.** [Exegy](https://docs.stacresearch.com/system/files/resource/files/STAC-Summit-14-May-2024-Exegy.pdf) splits its 13.883 ns into its logic,
transceiver, serialisation, 6.4 ns of preamble, connector and traces [claim]. Without the preamble and the 2.34 ns of a bare GTF, 5.1 ns are left: 3.3 cycles of 644 MHz
for PCS, MAC, decision and traces. Better logic can no longer win much there.

**And it is not the finish line.** Eurex tells its members that the fastest "may react and send a response as early as the first bit of market data has been received,
dynamically reading the market data packet while already streaming out the response" (slide 10). This design waits for the last byte of the message, in the median
80 ns behind the first bit of the frame [model, 214 orders on real Nasdaq messages, packets rebuilt from timestamps]. No change to the logic behind that byte wins this time back.

## 5. Changes, ranked by nanoseconds against effort and risk

Savings are against the first line of section 4, each change alone, so they do not add up.

| Change | Saves, ns | Effort | Risk | What kills it | Tested so far |
|---|---|---|---|---|---|
| 1. Decide without the book | 19.2 to 25.6 | small: about 100 lines, and copies of four fields of the order table (about 8 block RAMs, estimate) | a wrong decision is a wrong order | one decision that differs from the book's, or negative slack for one cycle at 6.4 ns | **alive** with fixed settings: no difference in any test (section 6). Dead with the microprice signal on. Timing not tried |
| 2. UltraScale+ GTH instead of the GTX | 18.9 to 31.0 | medium: first board, constraints, clocking | low: the design's Kintex-7 utilisation is 12 % of the LUTs and 8 % of the block RAM of a K26 | a KR260 loopback of transceiver, PCS and MAC above 100 ns | not tried |
| 3. Low-latency MAC/PCS, 32 bit at 322 MHz | 21.0 to 24.1 | medium: 32-bit framer; the book can stay at 156.25 MHz only after change 1 | timing: today's RTL does not reliably meet 222 MHz | the framer and the decision do not close at 322 MHz, or the loopback gains less than 10 ns | not tried |
| 4. Start the frame before the trigger is known | 32.0 to 45.6 | medium: a MAC that can abort a frame | **rules**: 52 to 170 aborted frames for every order | the exchange forbids or charges for aborted frames, or counts them against a limit that they exceed | within Eurex's limit on Nasdaq traffic [model]; no rule of Nasdaq was found, so ask first. The saving is an estimate |
| 5. GTF card: transceiver, PCS and MAC in one hard block | 86.8 to 105.1 | large: a card for about $69,000, a new 16-bit data path | high: one cycle is 1.55 ns | decision and start of the frame do not close in one cycle at 644 MHz: then 15 ns or more, no tie | not tried |
| 6. The whole book at 16 bit and 644 MHz | 19.4 to 24.2 | very large | very high | change 1: the book is no longer in the path, so this saves nothing | **dead** |

**Change 1.** With the price-only trigger and fixed settings, "this symbol has fired" equals "its best ask is at or below the threshold". An order therefore needs a sell Add, or a
Replace of a sell order, whose own price is at or below the threshold while the symbol is armed. The message, one bit per symbol and one or two table look-ups are enough; the
level totals and the best-price logic are not. The book is still kept, but behind the decision. `tests/moonshot/fast_trigger.sv` decides 3 cycles earlier for an Add and
4 for a Replace (1 and 2 right behind other messages of the same packet), runs beside the real book and drives nothing. It also reads the kill switch that much earlier, so an order decided in the last 4 cycles before a
kill would still leave.

The equality does not hold right after the trigger is enabled, or the threshold raised, over a book that already has a low sell order: the bit is out of date until the stock's next
message. The book then orders on that message, whatever it is; the shortcut missed one order and put a wrong price on another [simulation, `make enable`]. Only that first message is
affected [model, exhaustive for a small market], so one more bit per stock that leaves it to the book would cure this. Not built.
**Trading halts need the same.** The design honours them since 2026-12-24 ([FIXES.md](../FIXES.md), 4), the shortcut does not know them: it would order during a halt and be out of date on the first message after it.

**Change 4.** The first 62 bytes of the order frame are known before the message arrives (the token is a counter), so the decision may come up to 56 ns after the preamble starts.
The saving is for a start one cycle after the beat with byte 19 or byte 2. It contains that of change 1, because the frame no longer waits for the book. Counted on real messages [model]:

| Frame starts at | ns before the end of an Add | Aborted frames per order | Starts in the busiest second |
|---|---|---|---|
| byte 0: any Add or Replace | 28.0 | 15,015 | 494,778 |
| byte 2: stock is watched and armed | 26.4 | 170 | 2,056 |
| byte 19: and it is a sell order | 12.8 | 52 | 648 |

Eurex allows [30,000 frames per second and 600,000 per minute](https://www.eurex.com/resource/blob/2567096/5de02ac4043b6fd117b92063dc25d743/data/2026_01_01_efag_agb_betranv_en.pdf)
on a line, and since 20 April 2026 it [counts every start block](https://www.eurex.com/ex-en/find/circulars/circular-4841076), "regardless of whether assembled into a full Ethernet packet".
Without the "armed" rule, byte 19 stays below both limits over 20 minutes after the open (24,072 and 230,553 at most), byte 2 does not (67,708 in one second).

## 6. Attempts to prove this wrong

| Claim | Attack | Outcome |
|---|---|---|
| The digital part takes 77 to 89 ns | A harness that shares no code with the MAC; 108 orders in all 54 cases (three message types, alone or behind another message in 8 byte lanes, 2 start lanes); 8 real windows of 600,000 messages | Every order frame valid and equal to the model. All 108 + 214 latencies as in the budget, to which the wait for the checksum was added on 2026-12-24 |
| The sum is complete | Followed one bit from pin to pin, because a register behind the transceiver seemed to be missing | It cancels against the time to collect a word, except for the GTF: there up to a cycle was missing, and the upper end got **1.55 ns worse** |
| The GTX needs 61 ns | Compared AMD's tables for newer transceivers, which list both line codes | It may be 12 ns less; the budget now has a range. AMD's record with the theoretical minimum (AR 42662) could not be read, its tables are missing images |
| AMD's delay tables can be trusted | GTY: 30.6 ns by the table, 27.83 on AMD's oscilloscope | 10 % on the safe side |
| Change 1 decides like the book | Every message in every one of the 2,401 states of a small market; 12 runs of damaged and dependent traffic at line rate; 8 real windows | 0 wrong in 1,745,527 steps, 14,321 stress decisions and 214 real orders. All 5 + 4 planted faults were noticed |
| Change 1 always works | Microprice signal on | **Wrong**: 1,970 wrong decisions in one run. Price-only trigger only |
| Change 1 needs nothing but the price-only trigger | Trigger switched on while two stocks already had a low sell order | **Wrong**: both first decisions differed. Needs the extra bit of section 5 |
| 13.9 ns is what it takes to win | Eurex's own statistics | **Wrong**, see section 4 |

This answer would be wrong if a GTX loopback measured below 13.9 ns, if a device that waits for the last bit were audited well below 13 ns, or if change 5 closed timing with
less than 0.5 ns of optics and traces.

## 7. Bugs found on the way

Details and tests are in [docs/AUDIT.md](../AUDIT.md). Four matter here:

- The target part is limited to 6.6 Gb/s in its package. The timing results hold for the logic, but no board with this part can run the design at 10G.
- A frame with a wrong checksum still sent an order. **Fixed on 2026-12-24** ([FIXES.md](../FIXES.md)): messages wait for the MAC's verdict. A low-latency MAC (changes 3 and 5) hands data on before
  the checksum has arrived; the design then has to wait for it, at least the 3.2 ns that the checksum itself takes on the line [estimate].
- `m_axis` needs a FIFO in front of a MAC, or orders vanish. The budget contains one: it is bypassed while empty and adds no cycle.
- The Alveo U50, the second target so far, is discontinued: last orders were due on 30 October 2026, no replacement.

## 8. Board and price

| For | Board | Price | Why |
|---|---|---|---|
| **The first real measurement** | AMD Kria KR260 | [$349](https://www.cnx-software.com/2022/05/18/349-amd-kria-kr260-robotics-starter-kit-takes-on-nvidia-jetson-agx-xavier-devkit/) list; $431 at DigiKey (search result) | GTH up to [12.5 Gb/s](https://docs.amd.com/r/en-US/ds987-k26-som/GTH-Transceivers), one SFP+ port, 117,120 LUTs; [in every Vivado tier](https://docs.amd.com/r/en-US/ug973-vivado-release-notes-install-license/Device-Availability-by-Subscription-Tier) |
| Trying to tie the record | Alveo UL3422, or UL3524 | $69,192 and $119,874 at CDW (search results, 0 in stock at another shop) | the only cards found with GTF transceivers; needs Vivado's Alveo tier |
| Not worth buying | KC705 ($2,995); U50 | | slower transceiver than the KR260; discontinued |

Shop pages refuse automated access, so those prices were seen in search results only.

**Next experiment: one KR260 and an SFP+ loopback plug, no other equipment.** The FPGA sends the market-data frame itself; it comes back through the plug, triggers, and the order comes back
the same way. The time from the return of the message's last byte to the return of the order, both read at the same receiver, is the wire-to-wire latency plus the plug, to about one cycle (6.4 ns).
Prediction: **107 to 119 ns** [datasheet + simulation]. More than 140 ns would mean that this budget is wrong. Both directions run from one clock here, so the clock crossing of a real link
(section 3) is not in the figure.

## 9. Reproduce

Everything runs in WSL with Verilator 5, g++, Python 3 with cocotb and pytest; the MAC is downloaded once and checked against `mac.sha256`.

```
cd tests/moonshot
make check                                   # rule, lanes, stress, faults, microprice, enable, direct, badfcs
./real_windows.sh build <Nasdaq daily file>  # the 8 windows of docs/LATENCY_REPORT.md
./real_windows.sh run                        # one simulation after another
make aborts; make rates ITCH=<file>          # section 5, change 4
```

## 10. Not shown

No hardware, no UltraScale+ timing, and no synthesis of `fast_trigger.sv`. The real messages are 8 windows of one day (28 November 2025), and their packets are rebuilt from timestamps. In those
windows the book itself is not always right (README), so they test latency and agreement, not trading.

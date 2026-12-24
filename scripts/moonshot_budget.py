#!/usr/bin/env python3
"""Wire-to-wire budget of docs/research/MOONSHOT.md.  Every figure carries its kind and its source, and every sum is made here.

Time runs from the last bit of the triggering message on the wire to the first bit of the order frame's destination address,
the end points of the STAC-T0 results it is compared with.  Optics and board traces are left out.

Kinds   measured    on hardware, by the party named in the source
        datasheet   vendor documentation
        claim       vendor slide or web page, conditions not given
        simulation  this repository, cycle-accurate RTL simulation (tests/moonshot)
        estimate    a conversion or an assumption made here

Why transceiver delay + simulated cycles is the whole sum.  The delay of a transceiver is that of one and the same bit from pin to pin with
RXDATA wired to TXDATA.  A design adds one cycle from RXDATA into its first register, which the simulation does not count; but the last bit
of a word arrives one word after its first bit, and the simulation starts at the last bit.  With words of one cycle the two cancel.
AMD's GTF figure leaves out both hand-overs, into and out of the transceiver.  Two of half a cycle each (AMD's benchmark shifts the clocks by
180 degrees) cancel in the same way: the lower end.  With two full cycles one cycle comes on top: the upper end.

  moonshot_budget.py                     print the tables
  moonshot_budget.py --check             exit 1 unless docs/research/MOONSHOT.md holds all of them exactly as printed here
  moonshot_budget.py --samples FILE ...  exit 1 unless the orders simulated by tests/moonshot/w2w.cpp took the cycles used here
"""
import os
import sys

GBPS = 10.3125
UI = 1 / GBPS                               # ns per bit of 10GBASE-R
CYC = 66 * UI                               # 6.4 ns: one 66-bit block, one cycle at 156.25 MHz
CYC322, CYC644 = 32 * UI, 16 * UI           # 32 and 16 bits of the line per cycle: 322.27 and 644.53 MHz
RECORD = 13.9                               # STAC-T0, minimum, 507-byte frame, SUT AMD240422 [measured, audited]

# cycles of 6.4 ns in the simulated chain; which register belongs to PCS or MAC was read from the MAC's source
RX_PCS, RX_MAC, PARSE, BOOK, DECIDE, TX_MAC, TX_PCS = 2, 2, 1, 2, 1, 1, 2
DESIGN = PARSE + BOOK + DECIDE              # 4 cycles; a Replace takes one more, in the book
MAC_PCS = RX_PCS + RX_MAC + TX_MAC + TX_PCS
FILL = 56 * UI                              # message ends in the first byte of a block: 7 more bytes arrive before the block is complete
PREAMBLE = 68 * UI                          # the block with start character and preamble, and the 2 sync bits of the next one

# transceivers, receive + transmit.  PG056 gives the fixed part; gearbox and barrel shifter come on top, without a figure
GTX_RX, GTX_TX = 408.5 * UI, 221.5 * UI     # PG056, GTXE2, 32 bit; line code not stated [datasheet]
CODE = 125 * UI                             # PG056, GTYE4, 32 bit: receive path 242.5 UI with 8b/10b, 117.5 with 64b/66b (GTHE4: 248.5, 125.5)
GTX = (GTX_RX - CODE + GTX_TX, GTX_RX + GTX_TX)     # lower end: if the GTX figure is an 8b/10b one [estimate]
RATE = (GBPS - 2) * UI                      # PG056: 1 UI more for every Gb/s above 2 Gb/s, UltraScale+ only
GTH = (176 + 125.5) * UI + RATE             # PG056, GTHE4, 64 bit, 64b/66b [datasheet]
GTY_PG056 = (190 + 117.5) * UI + RATE       # PG056, GTYE4, 32 bit, 64b/66b [datasheet]: checked against the next line
GTY32, GTY20, GTY16 = 27.83, 18.43, 14.83   # AMD 2019, UltraScale+, 32, 20 and 16 bit [measured]; 16 bit violates pulse-width timing
GTF = (5.44, 5.44 + CYC644)                 # UL3524 GTF, MAC mode, minimum, near-end loopback [measured by AMD]; upper end: hand-over cycle
PG210_64 = 188.82                           # AMD 10G MAC + PCS, 64 bit at 156.25 MHz, without transceiver [datasheet]
OPEN32 = 58.2                               # T. Chisholm, 32-bit MAC + PCS + GTY + clock crossing, user data in to out, so with the preamble [measured]
LDA_CORE, LDA_GTY = 6.2, 15.6               # LDA, 16 bit at 644 MHz, round trip [claim]

STAGES = (  # stage, ns for an Add, extra ns for a Replace, how, kind, source
    ("Transceiver, receive (GTX, 32 bit)", (GTX_RX - CODE, GTX_RX), 0, "408.5 UI, less 125 if that is an 8b/10b figure", "datasheet, lower end estimate", "PG056"),
    ("Rest of the 66-bit block behind the message", (0, FILL), 0, "0 to 56 bits, by byte lane", "simulation", "`make lanes`"),
    ("PCS, receive", RX_PCS * CYC, 0, "2 cycles: descrambler, block decoder", "simulation", "`make lanes`"),
    ("MAC, receive", RX_MAC * CYC, 0, "2 cycles: look-ahead for the end of the frame, output register", "simulation", "`make lanes`"),
    ("Parse (framer)", PARSE * CYC, 0, "1 cycle", "simulation", "`make lanes`"),
    ("Book", BOOK * CYC, CYC, "2 cycles, 3 for a Replace", "simulation", "`make lanes`"),
    ("Trigger and risk gate", DECIDE * CYC, 0, "1 cycle, both at once: the risk gate adds none", "simulation", "`make lanes`"),
    ("MAC, transmit", TX_MAC * CYC, 0, "1 cycle", "simulation", "`make lanes`"),
    ("PCS, transmit", TX_PCS * CYC, 0, "2 cycles: encoder, scrambler", "simulation", "`make lanes`"),
    ("Preamble", PREAMBLE, 0, "8 bytes, fixed by IEEE 802.3, plus sync bits", "simulation", "`make lanes`"),
    ("Transceiver, transmit (GTX, 32 bit)", GTX_TX, 0, "221.5 UI", "datasheet", "PG056"),
)

NOW = (DESIGN * CYC, (DESIGN + 1) * CYC)
PLATFORMS = (  # platform, transceiver, MAC + PCS, preamble, word fill, parse + book + risk, weakest kind
    ("**Kintex-7 GTX, open MAC/PCS: this design as simulated**", GTX, MAC_PCS * CYC, PREAMBLE, (0, FILL), NOW, "datasheet (lower end estimate) + simulation"),
    ("**UltraScale+ GTH (KR260), the same logic**", GTH, MAC_PCS * CYC, PREAMBLE, (0, FILL), NOW, "datasheet + simulation"),
    ("UltraScale+ GTH, AMD's 64-bit MAC/PCS", GTH, PG210_64, (0, PREAMBLE), (0, FILL), NOW, "estimate (a)"),
    ("UltraScale+ GTY, 32 bit at 322 MHz, open MAC/PCS", GTY32, OPEN32 - GTY32, "in PCS + MAC", (0, 24 * UI), (DESIGN * CYC322, (DESIGN + 1) * CYC322),
     "estimate (b)"),
    ("**KR260 with changes 1 to 3 of section 5**", GTH, OPEN32 - GTY32, "in PCS + MAC", (0, 24 * UI), CYC322, "estimate (b)"),
    ("UltraScale+ GTY, 16 bit at 644 MHz, LDA MAC/PCS", LDA_GTY, LDA_CORE, (0, CYC), (0, 8 * UI), (DESIGN * CYC644, (DESIGN + 1) * CYC644), "estimate (b)"),
    ("GTF card (UL3422, UL3524), 16 bit at 644 MHz", GTF, "in the transceiver", CYC, (0, 8 * UI), (DESIGN * CYC644, (DESIGN + 1) * CYC644), "estimate (b)"),
    ("The same, decision in one 1.55 ns cycle", GTF, "in the transceiver", CYC, (0, 8 * UI), CYC644, "estimate (b)"),
)

BYTE = CYC / 8                              # 0.8 ns of frame data
CHANGES = (  # change, ns saved from the first line of PLATFORMS; each one alone, so they do not add up
    ("1. Decide without the book", ((DESIGN - 1) * CYC, DESIGN * CYC)),
    ("2. UltraScale+ GTH instead of the GTX", (GTX[0] - GTH, GTX[1] - GTH)),
    ("3. Low-latency MAC/PCS, 32 bit at 322 MHz", (MAC_PCS * CYC + PREAMBLE - (OPEN32 - GTY32), MAC_PCS * CYC + PREAMBLE + FILL - (OPEN32 - GTY32 + 24 * UI))),
    # one cycle after the beat with byte 19 or byte 2 of a 36-byte Add, so the frame waits neither for the rest of the message nor for the book
    ("4. Start the frame before the trigger is known", ((DESIGN - 1) * CYC + 16 * BYTE, (DESIGN - 1) * CYC + 33 * BYTE)),
    ("5. GTF card: transceiver, PCS and MAC in one hard block", (GTX[0] + MAC_PCS * CYC - GTF[1], GTX[1] + MAC_PCS * CYC + FILL - GTF[0] - 8 * UI)),
    ("6. The whole book at 16 bit and 644 MHz", (DESIGN * (CYC - CYC644), (DESIGN + 1) * (CYC - CYC644))),
)


def span(x):
    return x if isinstance(x, tuple) else (0, 0) if isinstance(x, str) else (x, x)


def ns(x):
    if isinstance(x, str):                  # contained in another column
        return x
    lo, hi = span(x)
    return f"{lo:.1f}" if f"{lo:.1f}" == f"{hi:.1f}" else f"{lo:.1f} to {hi:.1f}"


def total(parts):
    return sum(span(p)[0] for p in parts), sum(span(p)[1] for p in parts)


def wire_to_wire(replace=False, lane=7):
    """Digital part (everything but the transceiver) for a message whose last byte is in `lane` of its block; frames start in lane 0."""
    return (MAC_PCS + DESIGN + replace) * CYC + (7 - lane) * 8 * UI + PREAMBLE


def budget():
    lo, hi = total([s[1] for s in STAGES])
    more = sum(s[2] for s in STAGES)
    out = ["| Stage | ns | How | Kind | Source |", "|---|---|---|---|---|"]
    out += [f"| {s[0]} | {ns(s[1])}{f' ({ns(span(s[1])[0] + s[2])})' if s[2] else ''} | {s[3]} | {s[4]} | {s[5]} |" for s in STAGES]
    out += [f"| **Sum, Add** | **{ns((lo, hi))}** | | | |", f"| **Sum, Replace** | **{ns((lo + more, hi + more))}** | | | |"]
    return "\n".join(out)


def platforms():
    out = ["| Platform | Transceiver | PCS + MAC | Preamble | Word fill | Parse, book, risk | Sum, ns | Times 13.9 ns | Kind |",
           "|---|---|---|---|---|---|---|---|---|"]
    for name, *parts, kind in PLATFORMS:
        lo, hi = total(parts)
        cells = " | ".join(map(ns, parts))
        out.append(f"| {name} | {cells} | **{ns((lo, hi))}** | {lo / RECORD:.1f} to {hi / RECORD:.1f} | {kind} |")
    return "\n".join(out)


def changes():
    """The first two cells of each row; effort, risk and the result that kills it are written by hand in the document."""
    return "\n".join(f"| {name} | {ns(saved)} |" for name, saved in CHANGES)


def check():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "research", "MOONSHOT.md")
    text = open(path, encoding="utf-8").read().replace("\r\n", "\n")
    bad = [f.__name__ for f in (budget, platforms) if f() not in text] + [r for r in changes().split("\n") if r not in text]
    print("MOONSHOT.md: " + ("all tables are up to date" if not bad else f"out of date: {', '.join(bad)}"))
    return bool(bad)


def samples(files):
    """Lines of w2w.cpp: type, wire lane of the message's last byte, start lane, cycles in RX, beats of the packet behind that byte, cycles the
    book needs for the messages in front of it in the packet, cycles in the design / TX, ns.  The budget is for a message that is alone in
    its packet.  Others wait for the rest of the packet (its checksum is at the end) and for the messages in front."""
    n, bad, alone = 0, 0, 0
    for f in files:
        for line in open(f):
            t, lane, start, rx, rest, front, design, tx, got = line.split()
            late = int(rx) - RX_PCS - RX_MAC           # a frame that starts in lane 4 is moved by half a block: up to one cycle more
            hold = int(rest) + int(front)
            want = wire_to_wire(t == "U", int(lane)) + (late + hold) * CYC
            ok = (late == 0 or (start == "4" and late == 1)) and int(design) == DESIGN + (t == "U") + hold and int(tx) == TX_MAC + TX_PCS + 1
            n, bad, alone = n + 1, bad + (not ok or abs(float(got) - want) > 0.01), alone + (hold == 0)
    print(f"{n} simulated orders ({alone} from a message that waits for nothing), {bad} that do not fit the budget")
    return bad > 0 or n == 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        sys.exit(check())
    if sys.argv[1:2] == ["--samples"] and len(sys.argv) > 2:
        sys.exit(samples(sys.argv[2:]))
    if len(sys.argv) > 1:
        sys.exit(__doc__)
    print("\n\n".join((budget(), platforms(), changes())))

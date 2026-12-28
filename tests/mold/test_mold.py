"""Packets that do not come as they should, one small case for each rule:  make -C tests/mold cases

Every case goes through the RTL, the C++ port and the Python model (tests/shared/trio.py).  The result is held against Nasdaq's specification (MoldUDP64, V 1.00), against docs/ITCH50.md
where the design is stricter, and against the exchange's book.  packets.cpp and line.cpp go through far more of them, but there it is harder to see what is being asked.

test_bug_*    strict xfail, a finding of docs/AUDIT.md: green while the bug is there, red once it is fixed
Late packets, short blocks, a new session and wrong sequence numbers (finding 8) are in tests/shared/test_shared.py.
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
from test_shared import AAPL, CFG, SYSTEM, bug, buy, control, frame, px, same, sell          # noqa: E402
from trio import ROOT, I                                                                     # noqa: E402

EOS = I.EOS_COUNT
KINDS = {"data": lambda n: frame(n, SYSTEM), "heartbeat": lambda n: frame(n), "end of session": lambda n: frame(n, count=EOS)}
seen = lambda r: (r.n["msgs"], r.n["gaps"], r.n["dups"], r.n["trunc"])


# ------------------------------------------------------------------ sequence numbers
@pytest.mark.parametrize("kind", KINDS)
def test_a_loss_shows_with_the_next_packet_of_any_kind(kind):
    """Pages 3 and 4: heartbeats and end of session carry the next expected number, so that a loss shows when nothing else follows."""
    n = kind == "data"
    first, lost, last = frame(1, sell(1, 30)), frame(2, SYSTEM, SYSTEM), KINDS[kind](4)
    after = frame(4 + n, sell(2, 28))
    assert seen(same([first, lost, last, after])) == (4 + n, 0, 0, 0)
    assert seen(same([first, last, after])) == (2 + n, 1, 0, 0)          # one gap, and the packet behind it is none
    assert seen(same([first, last, last, after])) == (2 + n, 1, n, 0)


@pytest.mark.parametrize("kind", KINDS)
def test_an_old_number_never_moves_the_design_back(kind):
    r = same([frame(100, sell(1, 30), SYSTEM), KINDS[kind](90), frame(102, sell(2, 28))])
    assert seen(r) == (3, 1, kind == "data", 0) and r.best() == (None, px(28))      # the gap: messages 1 to 99


@pytest.mark.parametrize("kind", KINDS)
def test_a_late_start_needs_two_packets(kind):
    """The day begins with message 1.  A first packet of any kind that is far from it shows a place, and the first message there or behind it is used."""
    n = kind == "data"
    r = same([KINDS[kind](500), frame(500 + n, sell(1, 30)), frame(499, sell(2, 20))])
    assert seen(r) == (1, 1, 1, 0) and r.n["far"] == 1 and r.best() == (None, px(30))
    r = same([KINDS[kind](100), frame(100 + n, sell(1, 30)), frame(99, sell(2, 20))])               # near: a gap, and used at once
    assert seen(r) == (1 + n, 1, 1, 0) and r.n["far"] == 0 and r.best() == (None, px(30))


def test_the_same_messages_cut_into_other_packets():
    m = [sell(i, 40 - i) for i in range(1, 9)]                       # number i, level 40 - i
    cuts = [(1, 3), (1, 3), (2, 5), (4, 4), (1, 8), (7, 8)]          # first and last message of each packet
    r = same([frame(a, *m[a - 1:b]) for a, b in cuts])
    assert seen(r) == (8, 0, sum(b - a + 1 for a, b in cuts) - 8, 0) and [t[4] for t in r.tob] == [px(40 - i) for i in range(1, 9)]


# ------------------------------------------------------------------ lengths and counts that do not fit the packet
@pytest.mark.parametrize("length", (0, 1, 11, 26, 30, 61, 62, 63, 64, 255, 0x2400, 0xFFFF))
def test_a_wrong_length_ends_the_packet(length):
    """Three messages of 36, 25 and 36 bytes, and the length of the second is wrong.  11 or less ends the packet by the rule of docs/ITCH50.md, 64 is one byte more than there is.  With 26 to 63
    the second message takes a part of the third one with it.  The next length is then read from what is left: bytes of the third message, a single byte, or nothing."""
    msgs = [sell(1, 30), I.pack_other(ord("H")), sell(3, 20)]
    good, bad = frame(1, *msgs), bytearray(frame(1, *msgs))
    assert seen(same([good])) == (3, 0, 0, 0)
    bad[100:102] = length.to_bytes(2, "big")
    whole = 26 <= length <= 63                                       # the second message is complete for the design, though not the one that was sent
    r = same([bytes(bad), frame(4, SYSTEM)])
    assert seen(r) == (2 + whole, 1, 0, 1) and r.best() == (None, px(30)) and r.n["orders"] == 0
    r = same([bytes(bad), good])                                     # the intact packet right behind it brings the rest
    assert seen(r) == (3, 0, 1 + whole, 1) and r.best() == (None, px(20)) and r.n["orders"] == 1


@pytest.mark.parametrize("count, want", ((1, (1, 0, 0, 0)), (2, (2, 0, 0, 0)), (3, (2, 0, 0, 1)), (0xFFFE, (2, 0, 0, 1)), (0, (0, 0, 0, 0)), (EOS, (0, 0, 0, 0))))
def test_the_count_decides(count, want):
    assert seen(same([frame(1, sell(1, 30), sell(2, 28), count=count)])) == want


@pytest.mark.parametrize("cut", range(1, 38))
def test_a_cut_packet_brings_its_complete_messages(cut):
    r = same([frame(1, sell(1, 30), sell(2, 20))[:-cut]])
    assert seen(r) == (1, 0, 0, 1) and r.best() == (None, px(30)) and r.n["orders"] == 0


# ------------------------------------------------------------------ what a lost packet leaves behind
GONE = {"Delete": I.pack_delete(1), "Execute": I.pack_exec(1, 100), "Cancel": I.pack_cancel(1, 100), "Replace": I.pack_replace(1, 7, 100, px(50))}


@bug(11, "after a lost packet the book keeps orders that are gone")
@pytest.mark.parametrize("lost", GONE)
def test_bug_an_order_that_is_gone_stays_the_best(lost):
    first, last = frame(1, sell(1, 30), sell(2, 40)), frame(4, sell(3, 45))
    control(same([first, frame(3, GONE[lost]), last]).best() == (None, px(40)))
    r = same([first, last])
    control(r.n["gaps"] == 1)
    assert r.best() != (None, px(30))                                # docs/FIXES.md, 2: the book "never holds one that is gone"


@bug(11, "an order that is gone uses up the trigger")
def test_bug_no_order_after_a_lost_delete():
    first, lost, rest = frame(1, sell(1, 20), sell(2, 40)), frame(3, I.pack_delete(1)), [frame(4 + i, sell(10 + i, 24 - i)) for i in range(4)]
    due = [(AAPL, 100, px(20)), (AAPL, 100, px(24))]
    control(same([first, lost] + rest).orders() == due)
    assert same([first] + rest).orders() == due                      # four offers below the limit, and no order


@bug(11, "the design buys from an order that is gone")
def test_bug_buys_where_nobody_sells():
    first, lost, last = frame(1, sell(1, 20), sell(2, 40), buy(3, 19, shs=1)), frame(4, I.pack_delete(1)), frame(5, buy(4, 19, shs=5000))
    cfg = I.Cfg(sig_en=1)                                            # the microprice condition only holds once many want to buy
    control(same([first, last], cfg).n["gaps"] == 1 and same([first, lost, last], cfg).orders() == [])
    assert same([first, last], cfg).orders() == []                   # it buys at level 20, the exchange's best offer is at level 40


@bug(11, "docs/ITCH50.md: on a gap the design raises a counter and flag.  There is only the counter")
def test_bug_no_flag_for_a_gap():
    ports = re.findall(r"^\s*output logic\s+(?:signed\s+)?(?:\[.*?\]\s+)?(\w+)", open(os.path.join(ROOT, "rtl", "mdp_itch_top.sv"), encoding="utf-8").read(), re.M)
    control("cnt_gap" in ports and len(ports) > 40)
    assert [p for p in ports if re.search("gap|seq|stale", p) and p != "cnt_gap" and not p.startswith("ox_")]      # ox_gap is about the answers of the exchange, not the feed

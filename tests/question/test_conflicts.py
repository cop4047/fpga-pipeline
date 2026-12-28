"""The timing model of conflicts.py by hand and against figures of the RTL in docs/LATENCY_REPORT.md:  python3 -m pytest -q tests/question"""
import collections
import itertools
import os
import random
import re
import sys

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conflicts as C  # noqa: E402
from conflicts import I, R  # noqa: E402

CFG = I.Cfg()
A, B = CFG.watch[:2]


def msgs(*raw, hit=True):
    out = [C.Msg(m) for m in raw]
    for m in out:
        m.hit = hit and m.ref is not None
    return out


def add(ref, name=A, stock=1):
    m = bytearray(I.pack_add(ref, I.SIDE_S, 100, name, CFG.base_px))
    m[1:3] = stock.to_bytes(2, "big")
    return bytes(m)


def first(ms, book):
    """Cycle in which the book takes each message, if all are there in cycle 0."""
    return [a for a, _ in C.run(ms, [0] * len(ms), [0] * len(ms), book)]


def test_distances():
    same = msgs(add(1), add(1), add(1))
    stock = msgs(add(1), add(2), add(3))
    other = msgs(add(1), add(2, B, 2), add(3, B, 3))
    kin = msgs(add(1), add(1 + C.SETS, B, 2))              # another stock, the same set of the table
    want = {"forward": ([0, 1, 2], [0, 1, 2], [0, 1, 2], [0, 1]), "stall, exact": ([0, 4, 8], [0, 2, 4], [0, 1, 2], [0, 4]),
            "stall, cautious": ([0, 4, 8], [0, 2, 4], [0, 1, 2], [0, 4]), "stall per stock": ([0, 4, 8], [0, 4, 8], [0, 1, 2], [0, 4]),
            "one at a time": ([0, 4, 8], [0, 4, 8], [0, 4, 8], [0, 4])}
    for book, w in want.items():
        assert tuple(first(x, book) for x in (same, stock, other, kin)) == w, book


def test_a_conflict_with_the_second_and_third_message_in_front():
    ms = msgs(add(1), add(2, B, 2), add(1), add(4, B, 4))
    assert first(ms, "stall, cautious") == [0, 1, 4, 5] and first(ms, "forward") == [0, 1, 2, 3]


def test_only_the_cautious_book_waits_for_a_message_that_changes_nothing():
    ms = msgs(add(1), add(1), hit=False)
    assert first(ms, "stall, exact") == [0, 1] and first(ms, "stall, cautious") == [0, 4]


def test_a_message_without_an_order_never_waits_nor_makes_others_wait():
    ms = msgs(add(1), I.pack_other(ord("P")), add(9, B, 2))
    assert first(ms, "stall, cautious") == [0, 1, 2]


def test_replace():
    ms = msgs(add(1), I.pack_replace(1, 2, 5, CFG.base_px), add(9, B, 2))
    ms[1].stock = 1
    assert C.run(ms, [0] * 3, [0] * 3, "forward") == [(0, 0), (1, 2), (3, 3)]
    assert C.run(ms, [0] * 3, [0] * 3, "stall, cautious") == [(0, 0), (4, 6), (7, 7)]       # its second half needs the first one


def slow(ms, seen, free, near):
    """The cautious books again, cycle by cycle, from the rule alone: one step a cycle, and none while a step it needs is too young."""
    todo = [(i, k, r % C.SETS if r is not None else None, m.stock) for i, m in enumerate(ms) for k, r in enumerate((m.ref, m.ref2)) if k == 0 or r is not None]
    done, t, out = [], 0, [[] for _ in ms]
    while todo:
        i, k, s, stock = todo[0]
        if free[i] <= t and (s is None or all(t - c >= (near if i == i0 else 4 if s == s0 else near if stock == k0 else 1) for c, s0, k0, i0 in done)):
            todo.pop(0)
            out[i].append(t)
            if s is not None:
                done.append((t, s, stock, i))
        t += 1
    return [(x[0], x[-1]) for x in out]


def test_stalling_books_against_a_second_version():
    rng = random.Random(5)
    for _ in range(300):
        ms, t, free = [], 0, []
        for _ in range(40):
            r = rng.randrange(1, 6)
            m = C.Msg(rng.choice((I.pack_cancel(r, 1), I.pack_delete(r), I.pack_replace(r, rng.randrange(1, 6), 1, CFG.base_px), I.pack_other(ord("P")))))
            m.stock, m.hit = rng.randrange(3), m.ref is not None
            t += rng.choice((0, 0, 0, 1, 2, 9))
            ms.append(m)
            free.append(t)
        assert C.run(ms, free, free, "stall, cautious") == slow(ms, free, free, 2)
        assert C.run(ms, free, free, "stall per stock") == slow(ms, free, free, 4)


def test_packets_are_those_of_the_replay():
    raw = R.gen_burst(random.Random(3), CFG, 3000)
    frames, starts = R.packetise(raw, CFG, 1, 0)
    m = I.Model(CFG)
    for f in frames:
        m.process_frame(f)
    seen, free = C.wire([C.Msg(x) for _, x in raw])
    assert seen == [starts[f] + e // 8 for f, e in m.emit_pos] and free == [starts[f] + R.beats(frames[f]) - 1 for f, _ in m.emit_pos]


def packed(raw, limit=1500):
    """(last byte, last beat) if packets of at most `limit` bytes follow each other without a gap, as in test_line_rate_burst."""
    seen, free, t, i = [], [], 0, 0
    while i < len(raw):
        size, ends = I.BLOCKS_OFF, []
        while i < len(raw) and size + len(raw[i]) + 2 <= limit:
            size += len(raw[i]) + 2
            ends.append(size - 1)
            i += 1
        seen += [t + e // 8 for e in ends]
        free += [t + (size - 1) // 8] * len(ends)
        t += (size + 7) // 8
    return seen, free


@pytest.mark.parametrize("name, raw, before, now, places", [
    ("Add, 3 Executes, Delete", [add(7), I.pack_exec(7, 10), I.pack_exec(7, 10), I.pack_exec(7, 10), I.pack_delete(7)] * 200, (4, 5, 7, 7), (13, 112, 177, 177), 44),
    ("Cancels only", [add(7)] + [I.pack_cancel(7, 1)] * 1200, None, (43, 119, 179, 179), 56)])
def test_against_the_rtl_in_the_latency_report(name, raw, before, now, places):
    """min / p50 / p99 / max of two bursts.  `before`: the book of bd9f519, when messages did not wait for the end of their packet.
    places: peak of the hold FIFO."""
    ms = msgs(*raw)
    seen, free = packed(raw)

    def stat(book, ready):
        h = {}
        C.count(C.latencies(ms, seen, C.run(ms, seen, ready, book)), h)
        return min(h), C.pct(h, 50), C.pct(h, 99), max(h)
    assert stat("forward", free) == now, name
    assert C.peak(seen, C.run(ms, seen, free, "forward")) == places, name
    if before:
        assert stat("one at a time", seen) == before, name


def test_first_lost_message_is_that_of_the_rtl():
    """485 with the wait for the end of the packet, 734 without: tests/stall, line-one-order, where the RTL waits for the order table or takes one message at a time."""
    ms = C.cancels(4000)
    seen, free = C.wire(ms)
    for book in ("waits for the order table only", "stall, cautious", "one at a time"):
        assert [C.first_lost(seen, C.run(ms, seen, ready, book)) for ready in (free, seen)] == [485, 734], book
    assert C.first_lost(seen, C.run(ms, seen, free, "forward")) == 0


def test_only_the_order_table_can_make_a_waiting_book_lose_messages():
    """Full packets without a gap, from every mix of the messages that take the book longest for their length, all for one stock.  A book that waits for the top of book only is
    done with a packet before the next one has come: 2 cycles for the 21 bytes of a Delete, 4 for the 37 of a replace.  One that waits for the order table is not."""
    kinds = {"D": I.pack_delete(7), "X": I.pack_cancel(7, 1), "U": I.pack_replace(7, 7, 1, CFG.base_px), "E": I.pack_exec(7, 1), "S": I.pack_other(ord("S"))}
    grew = []
    for n in range(1, 5):
        for mix in itertools.product(kinds, repeat=n):
            raw = [kinds[k] for k in mix] * (1500 // n)
            ms = msgs(*raw)
            for m in ms:
                m.stock = 1
            seen, free = packed(raw)
            largest = max(collections.Counter(free).values())
            assert C.peak(seen, C.run(ms, seen, free, "waits for the top of book only")) <= largest, mix
            if C.peak(seen, C.run(ms, seen, free, "waits for the order table only")) >= C.HOLD:
                grew.append("".join(mix))
    assert "D" in grew and "X" in grew and "S" not in grew and "E" not in grew


def test_sizes_are_those_of_the_design():
    with open(os.path.join(C.ROOT, "rtl", "mdp_itch_top.sv"), encoding="utf-8") as fh:
        size = {k: 1 << int(v) for k, v in re.findall(r"parameter int (ORD_AW|MSGQ_AW) *= *(\d+)", fh.read())}
    assert size == {"ORD_AW": C.SETS, "MSGQ_AW": C.HOLD}


def test_percentile():
    h = {1: 9_999, 7: 1}
    assert [C.pct(h, p) for p in (50, 99.99)] == [1, 1] and C.pct({1: 9_998, 7: 2}, 99.99) == 7

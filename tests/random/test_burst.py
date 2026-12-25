"""How long a burst of orders may be before the queue loses one:  make -C tests/random burst

docs/ITCH50.md gives a number for *any* burst.  It comes from one way to cut the burst into packets: full ones, and the rest in the last (test_order_burst in
tb_itch/test_pipeline.py).  Here the same Deletes come in the packets that bring them through the book in the least time, out of all ways to cut them (densest() in
storm.cpp).  That is exact for one clock.  For two clocks it is only a good attempt, so a length without a loss proves nothing there.

test_bug_*  strict xfail, finding 10 of docs/AUDIT.md: green while the documented number is too high, red once it is right
"""
import itertools
import os
import re
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = (3000, 4000, 5000, 6400)                                      # two clocks: periods of the core clock in ps
LINE = 3                                                             # idle cycles between two frames on a real line: preamble, checksum and gap are 24 bytes


def documented():
    with open(os.path.join(HERE, "..", "..", "docs", "ITCH50.md"), encoding="utf-8") as fh:
        text = " ".join(fh.read().split())
    m = re.search(r"any burst of up to (\d+) orders without a loss, (\d+) with two clocks", text)
    if not m:
        raise RuntimeError("docs/ITCH50.md does not give the longest burst in the words this test looks for")
    return {"fast": int(m[1]), "two": int(m[2])}


def output(build, *args):
    p = subprocess.run([os.path.join(HERE, "build", build, "storm"), *map(str, args)], capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(p.stdout[-500:] + p.stderr[-500:])        # RTL, C++ port and reference differ: never the expected failure
    return p.stdout


def storm(build, *args):
    """(orders decided, orders lost)"""
    m = re.search(r"(\d+) orders, (\d+) lost", output(build, *args))
    return int(m[1]), int(m[2])


def cores(build):
    return CORE if build == "two" else (6400,)


def worst(build, gap, orders):
    res = [storm(build, "worst", gap, core, orders) for core in cores(build)]
    if {n for n, _ in res} != {orders}:
        raise RuntimeError(f"{res}: not {orders} orders")
    return max(lost for _, lost in res)


@pytest.mark.parametrize("build, most", (("fast", 213), ("two", 212)))
def test_the_cut_of_test_order_burst(build, most):
    """The control: for full packets with the rest in the last one the documented numbers are right."""
    for orders, lost in ((most, 0), (most + 1, 1)):
        deletes = 2 * orders - 8                                     # the first order of each stock takes one Delete, every other one two
        assert {storm(build, "burst", 0, core, *[68] * (deletes // 68), deletes % 68) for core in cores(build)} == {(orders, lost)}


@pytest.mark.parametrize("gap", range(LINE + 1))
def test_no_cut_is_denser(gap):
    """Bursts of up to 14 Deletes, cut in every possible way: none is through the book sooner than the one that densest() picks."""
    def through(cut):                                                # cycles from the end of the first packet on, written down again without looking at densest()
        ends = book = 0
        for i, k in enumerate(cut):
            ends += (gap + -(-(62 + 21 * k) // 8)) if i else 0       # 62 bytes of headers, 21 per Delete, 8 bytes per cycle
            book = max(book, ends) + k                               # a packet is released with its last bytes, then one message per cycle
        return book

    for orders in range(5, 12):
        n = 2 * orders - 8
        every = [[b - a for a, b in itertools.pairwise((0, *at, n))] for r in range(n) for at in itertools.combinations(range(1, n), r)]
        assert len(every) == 2 ** (n - 1)
        picked = [int(k) for k in re.search(r"^cuts([ \d]+)$", output("fast", "worst", gap, 6400, orders), re.M)[1].split()]
        assert sum(picked) == n and through(picked) == min(map(through, every))


@pytest.mark.parametrize("gap, most", ((0, 207), (LINE, 210)))
def test_longest_burst_without_a_loss(gap, most):
    """One clock, every way to cut the burst."""
    assert [worst("fast", gap, n) for n in (most - 7, most - 1, most, most + 1)] == [0, 0, 0, 1]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="BUG, docs/AUDIT.md, finding 10: shorter bursts than documented lose orders")
@pytest.mark.parametrize("gap", (0, LINE))
@pytest.mark.parametrize("build", ("fast", "two"))
def test_bug_documented_limit(build, gap):
    assert worst(build, gap, documented()[build]) == 0

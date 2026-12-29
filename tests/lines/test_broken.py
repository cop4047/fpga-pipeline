"""Two receive lines (AB = 1), one of them broken.  Line B is perfect: every message comes on it, intact, once, in order and 100 cycles behind line A.  So the book has to get exactly what line B
brings, whatever line A does.  A design with line B alone gets it (test_line_b_alone).

Fixed before the first run:
  * harm is a message of line B that the book does not get, gets twice or out of order, or gets with other bytes; and only if no queue overflowed (cnt_ovf = 0) and line B's crossing cut nothing
  * suspicion 18: ONE packet of line A, intact, with a sequence number that is k too high, 1 <= k <= 127.  Below 128 a framer believes it (the fix of finding 8).  Line A is then "ahead", line B is
    silent between two packets, and after cfg_ab_hold cycles the arbiter jumps: what line B brings next is "old".  Without a pause that long the wrong message is used where its number says, and
    line B's right one is thrown away.  Refuted if no k between 1 and 127 does harm.  Controls: k = 0 and k >= 128 must do none, nor may a heartbeat with a wrong number
  * suspicion 19: line A's clock stops inside a packet, and what comes when it runs again is the start of a new packet, because the MAC has started afresh and never ended the old one.  The two are
    glued together and carry the verdict of the second.  Harm only if it comes back within a few packets.  It needs a MAC that does not end its packet, so it is a requirement on the MAC that nobody
    has written down, rather than a fault of the logic
  * a clock that stops and stays away, a packet that does not end, a clock that is too fast: no harm expected.  Any harm is a finding
  * reset while line A's clock stands still: rtl/mdp_itch_top.sv says that all clocks have to run then.  What happens otherwise is reported as the weight of that sentence, not as a bug
18 is fixed since 2026-12-29 (docs/FIXES.md, section 12): its marks are gone.  Numbers that are too low, a case that was found with the fix, were added then.
What came out: 18 as suspected.  19 as suspected.  A reset with a dead clock replays an old packet: added to finding 12.  Nothing else.
"""
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from test_lines import bug, control, run

KS = [*range(1, 128)]
BEATS = range(32)                                                                # of the packet in which line A dies: all it has


def harm(r):
    control(r["cnt_ovf"] == r["cut_b"] == 0 and r["due"] > 150, r)
    return r["missing"], r["wrong"], r["altered"]


def many(build, cases):
    with ThreadPoolExecutor(int(os.environ.get("J", "4"))) as pool:
        return list(pool.map(lambda c: run(build, *c), cases))


def test_line_b_alone():
    assert harm(run("one", "number", 0, 1000, 0)) == (0, 0, 0)


@pytest.mark.parametrize("gap", [40, 1000])
def test_one_wrong_number_on_line_a(gap):
    bad = [r for r in many("two", [("number", k, gap, 0) for k in KS]) if any(harm(r))]
    assert not bad, f"{len(bad)} of {len(KS)} numbers do harm; the worst: {max(bad, key=lambda r: r['missing'] + r['wrong'])}"


@pytest.mark.parametrize("gap", [40, 1000])
def test_a_number_that_is_too_low(gap):
    """Looks like a packet of which the first messages are old."""
    for r in many("two", [("number", 2**64 - j, gap, 0) for j in (*range(1, 8), *range(25, 33), 100)]):                  # from 27 on the number is just below 2^64
        assert harm(r) == (0, 0, 0), r


@pytest.mark.parametrize("gap", [40, 1000])
def test_controls_of_the_wrong_number(gap):
    for r in many("two", [("number", k, gap, 0) for k in (0, 128, 129, 1000, 2**16, 2**40, 2**63)] + [("number", k, gap, 1) for k in (1, 5, 60, 127, 128, 2**40)]):
        assert harm(r) == (0, 0, 0), r


@pytest.mark.parametrize("k, pause", [(1, 40), (1, 1000), (60, 1000), (127, 1000)])
def test_does_not_buy_what_both_lines_say_is_gone(k, pause):
    for ok in (0, 128):
        control(run("two", "misled", ok, pause)["orders"] == 0, "no order is due")
    r = run("two", "misled", k, pause)
    control(r["cnt_ovf"] == 0, r)
    assert r["orders"] == 0


@pytest.mark.parametrize("seeds", [range(k, k + 10) for k in range(1, 41, 10)], ids=lambda s: f"{s[0]}..{s[-1]}")
def test_a_line_that_loses_and_lies(seeds):
    """Line A loses bursts of packets, some arrive damaged, and one packet in 25 has a wrong number.  Two holes of the first draft of the fix were only found by this traffic."""
    for r in many("two", [("liar", s, 3000, 0) for s in seeds]):
        control(r["lies"] > 40 and r["wrong_a"] > 20, r)
        assert harm(r) == (0, 0, 0) and r["wrong_b"] == 0, r


def test_line_a_dies():
    for r in many("two", [("clock", beat, 0) for beat in BEATS]):
        assert harm(r) == (0, 0, 0), r


@bug(19, "a packet that the MAC never ended is glued to the next one")
def test_bug_line_a_dies_and_comes_back():
    bad = [r for r in many("two", [("clock", beat, back) for beat in BEATS for back in (1, 50, 100, 200, 400, 1000)]) if any(harm(r))]
    assert not bad, f"{len(bad)} of 192 cases do harm: {bad[:3]}"


@pytest.mark.parametrize("beats", [40, 200, 3000])
def test_a_packet_without_an_end(beats):
    assert harm(run("two", "endless", beats)) == (0, 0, 0)


def test_line_a_is_too_fast():
    """The crossing cuts its packets.  Many clocks, because each one cuts all packets at about the same byte."""
    rs = many("two", [("fast", ps) for ps in range(2130, 6400, 40)])
    control(sum(r["cut_a"] for r in rs) > 10000, "line A was cut")
    for r in rs:
        assert harm(r) == (0, 0, 0), r


def test_reset_with_all_clocks_running():
    for r in many("two", [("reset", n, 0, first) for n in range(1, 33) for first in (1, 10**6)]):
        assert r["before"] >= r["packets"] - 1 and r["after"] == r["frm_good"] == r["frm_bad"] == 0, r


@bug(12, "two lines: a reset while the clock of a line stands still, which the head of mdp_itch_top.sv forbids, repeats a packet from before the reset")
def test_bug_reset_while_the_clock_of_line_a_stands_still():
    late = many("two", [("reset", n, 1, 10**6) for n in range(1, 33)])
    control(all(r["after"] == 0 for r in late), "a number of 128 or more is not believed from one packet")
    assert not [r for r in many("two", [("reset", n, 1, 1) for n in range(1, 33)]) if r["after"]]

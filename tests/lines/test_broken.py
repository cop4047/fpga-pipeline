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
"""
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from test_lines import control, run

KS = [*range(1, 128)]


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
def test_controls_of_the_wrong_number(gap):
    for r in many("two", [("number", k, gap, 0) for k in (0, 128, 129, 1000, 2**16, 2**40, 2**63)] + [("number", k, gap, 1) for k in (1, 5, 60, 127, 128, 2**40)]):
        assert harm(r) == (0, 0, 0), r


def test_line_a_dies():
    for r in many("two", [("clock", beat, 0) for beat in range(0, 38)]):
        assert harm(r) == (0, 0, 0), r


def test_line_a_dies_and_comes_back():
    bad = [r for r in many("two", [("clock", beat, back) for beat in range(0, 38) for back in (1, 50, 100, 200, 400, 1000)]) if any(harm(r))]
    assert not bad, f"{len(bad)} of 228 cases do harm: {bad[:3]}"


@pytest.mark.parametrize("beats", [40, 200, 3000])
def test_a_packet_without_an_end(beats):
    assert harm(run("two", "endless", beats)) == (0, 0, 0)


@pytest.mark.parametrize("ps", [6200, 5800, 4000, 3200, 2133])
def test_line_a_is_too_fast(ps):
    assert harm(run("two", "fast", ps)) == (0, 0, 0)


def test_reset_with_all_clocks_running():
    for r in many("two", [("reset", n, 0, first) for n in range(1, 33) for first in (1, 10**6)]):
        assert r["before"] >= r["packets"] - 1 and r["after"] == r["frm_good"] == r["frm_bad"] == 0, r

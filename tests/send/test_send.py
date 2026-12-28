"""The way of an order out of the design: order queue, transmitter, TX FIFO, kill switch; and what a reset does to a frame that is on its way.

Fixed before the first run:
  * random traffic (send.cpp, `random`): each order that is decided leaves whole, unchanged, once and in order, or is counted in cnt_ovf (only while the queue is full) or in cnt_kill.  No order that was
    decided before a kill begins on m_axis later than one cycle behind the edge that registers the kill.  An offered beat stays until it is taken.  Whether an order is due at all (threshold and
    collar per stock, halts, the guard against a crossed book) comes from a reference written for this test.  Any difference is a finding
  * the traffic counts only if every situation comes up: orders discarded, lost, refused by the kill, held back by the guard, held back by a halt, and a full queue
  * suspicion 20: `rst` while an order is on its way takes m_tvalid away in the middle of the frame, and no beat with m_tlast ever follows.  A MAC that is not reset as well still waits for that end,
    so it swallows the first order after the reset, or glues it to the old one, while the design counts it as sent.  Refuted if order 2 leaves whole for each of the 11 places at which the frame can be
    cut, with the open-source MAC and with a plain sink.  Controls: no order on its way (0 beats), the frame just finished (12), and the MAC reset together with the design: there order 2 has to leave
  * order 3 is there to see whether only one order is lost
What came out: 20 as suspected, at all 11 places, and only one order is lost.  Nothing else.
test_bug_* are strict xfails, open findings of docs/AUDIT.md: green while the bug is there, red once it is fixed.
"""
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SEEDS, PACKETS = range(1, 25), int(os.environ.get("PACKETS", "3000"))
CUT = range(1, 12)                                                               # beats of the frame that the MAC has when the reset comes


def bug(number, why):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=f"docs/AUDIT.md, {number}: {why}")


def control(ok, what):
    """Something that has to hold for the case to mean anything.  Not an AssertionError, so it never passes for the bug."""
    if not ok:
        raise RuntimeError(f"the case itself is wrong: {what}")


def run(build, *args):
    p = subprocess.run([os.path.join(HERE, "build", build, "send"), *map(str, args)], capture_output=True, text=True)
    last = [x for x in p.stdout.splitlines() if x.startswith("RESULT ")]
    if p.returncode or not last:
        raise RuntimeError(f"{build} {args}: exit code {p.returncode}\n{p.stdout[-800:]}\n{p.stderr[-800:]}")
    return {k: int(v) for k, v in (w.split("=") for w in last[0].split()[1:])}


def many(build, cases):
    with ThreadPoolExecutor(int(os.environ.get("J", "4"))) as pool:
        return list(pool.map(lambda c: run(build, *c), cases))


@pytest.mark.parametrize("build", ["one", "two"])
def test_random(build):
    rs = many(build, [("random", s, PACKETS) for s in SEEDS])
    total = {k: sum(r[k] for r in rs) for k in rs[0]}
    print(build, total)
    assert min(total.values()) >= 100, total                                     # every situation has come up


@pytest.mark.parametrize("build", ["one", "two"])
@pytest.mark.parametrize("mac", [0, 1])
def test_reset_between_two_frames_or_of_both(build, mac):
    for r in many(build, [("reset", n, mac, 0) for n in (0, 12)]):
        assert (r["order2"], r["order3"], r["other"], r["lat_cnt"]) == (1, 1, 0, 2), r
    for r in many(build, [("reset", n, mac, 1) for n in CUT]):
        assert (r["order2"], r["order3"], r["other"]) == (1, 1, 0), r


@bug(20, "a reset cuts the order frame on its way, and the MAC takes the first order after the reset for the rest of it")
@pytest.mark.parametrize("build", ["one", "two"])
@pytest.mark.parametrize("mac", [0, 1])
def test_bug_reset_cuts_a_frame(build, mac):
    rs = many(build, [("reset", n, mac, 0) for n in CUT])
    control(all(r["cnt_ord"] == 2 and r["cnt_ovf"] == r["cnt_kill"] == 0 for r in rs), rs)
    bad = [(n, r) for n, r in zip(CUT, rs) if (r["order2"], r["order3"], r["other"]) != (1, 1, 0)]
    assert not bad, f"{len(bad)} of {len(CUT)} places: {bad}"

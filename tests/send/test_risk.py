"""The live risk controls while orders are on their way: the limit on the exposure, its clear (risk_exp_clr) and the kill switch, with one clock and with core clocks from 3 to 10 ns.
No test had cleared an exposure in the middle of traffic: tb_itch/test_pipeline.py drains the design and holds the clear for more than 1,000 cycles, and send_top.sv tied it to 0.

Fixed before the first run:
  * the promise is docs/ITCH50.md, risk gate: "shares sent for this symbol since the last clear, plus this order, not above the limit", "cleared by a rising edge on risk_exp_clr[symbol]".  Orders that
    are lost or discarded later stay counted
  * random traffic (send.cpp, `limits`): an order above the limit, one that is refused although it fits, or a clear that acts on another stock is a finding.  One clock: a clear takes effect at the
    cycle that the RTL names.  Two clocks: up to 6 core cycles behind the edge both answers are right, and at most 5 % of the decisions may be of that kind, or the test says nothing.  Pulses are at
    least 2 network cycles long there and 20 apart, so that suspicion 21 does not hide anything.  The rules of test_send.py hold as well
  * suspicion 21: risk_exp_clr goes through a register of the network clock and two flops of the core clock.  A pulse of one network cycle (6.4 ns) is shorter than a core cycle of 8 or 10 ns, so some
    pulses fall between two edges and are never seen: about 1 - 6.4/period of them.  The stock then stays refused.  Refuted if none of 300 pulses is missed at 7.997 and at 9.973 ns.  Controls: none
    may be missed with one clock, at 3.0 and at 5.0 ns, nor at any period if the pulse lasts 2 cycles; and without a clear the order has to be refused
  * the kill switch: ITCH50.md asks for "at least about 20 network clocks" with two clocks, whatever the core clock.  An order decided before the end of the kill that begins later than one cycle
    behind the edge that registers it is a finding if the pulse has 20 cycles or more.  With fewer it only measures what the sentence is worth
What came out: 21 as suspected, 63 and 106 of 300.  Nothing else.  Corrected after the first run: with one clock no order ever waits in the test of the kill, so none can be discarded there.
test_bug_* are strict xfails, open findings of docs/AUDIT.md: green while the bug is there, red once it is fixed.
"""
import pytest

from test_send import PACKETS, bug, control, many, run

SEEDS = range(101, 113)
CORES = [2999, 5000, 7997, 9973]                                                 # ps; not multiples of the network clock, so that every phase comes up
CASES = [("one", 6400)] + [("two", c) for c in CORES]


@pytest.mark.parametrize("build, core", CASES)
def test_limits(build, core):
    rs = many(build, [("limits", s, PACKETS, core) for s in SEEDS])
    total = {k: sum(r[k] for r in rs) for k in rs[0]}
    print(build, core, total)
    assert min(total[k] for k in ("frames", "discarded", "refused", "clears", "over", "sure")) >= 1000, total
    assert total["either"] <= (0.05 * total["sure"] if build == "two" else 0), total


@pytest.mark.parametrize("build, core", CASES)
def test_a_clear_of_two_cycles_is_seen(build, core):
    r = run(build, "clear", core, 2, 300)
    control((r["first"], r["second"], r["other"]) == (1, 1, 0), r)
    assert (r["sent"], r["missed"]) == (300, 0), r


@pytest.mark.parametrize("build, core", CASES[:3])
def test_a_clear_of_one_cycle_is_seen(build, core):
    r = run(build, "clear", core, 1, 300)
    control((r["first"], r["second"], r["other"]) == (1, 1, 0), r)
    assert (r["sent"], r["missed"]) == (300, 0), r


@bug(21, "a core clock slower than the network clock misses clears of one cycle")
@pytest.mark.parametrize("core", CORES[2:])
def test_bug_a_short_clear_is_missed(core):
    r = run("two", "clear", core, 1, 300)
    print(core, r)
    control((r["first"], r["second"], r["other"], r["sent"] + r["missed"]) == (1, 1, 0, 300), r)
    assert r["missed"] == 0, r


@pytest.mark.parametrize("build, core", CASES)
def test_kill_of_20_cycles(build, core):
    r = run(build, "kill", core, 20, 900)
    control(r["orders"] > 100 and r["before"] > 100 and r["cnt_rej"] > 100, r)      # some leave before the kill, some are refused
    control((r["cnt_kill"] > 100) == (build == "two"), r)                           # and with two clocks it meets some on their way.  With one clock none waits: test_limits has those
    assert r["late"] == 0, r

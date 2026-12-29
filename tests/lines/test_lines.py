"""Two receive lines (AB = 1).  The promise is the one at the top of rtl/mdp_itch_top.sv: "The first intact copy of every message is used, and what one line loses the other one brings."

Fixed before the first run:
  * a message counts as lost by the design if it came intact on at least one line, both lines are less than cfg_ab_hold apart, no queue overflowed, and the book never gets it
  * suspicion 16: each framer doubts a packet 128 or more messages ahead by itself, so the first packet behind an outage of that length is not used although it is intact.  Refuted if nothing is
    missing at 128 and more, or if the same is missing in the build that doubts only from 65,536 on (then the cause is another one)
  * suspicion 17: a loss on both lines that only heartbeats report moves neither cnt_gap nor cnt_ab_lost.  Refuted if one of them moves within 70,000 cycles
  * random traffic: anything missing that the build "believe" does not miss belongs to 16; anything that it misses as well is a further bug
test_bug_* are strict xfails, open findings of docs/AUDIT.md: green while the bug is there, red once it is fixed.
16 and 17 are fixed since 2026-12-29 (docs/FIXES.md, section 12), so their marks are gone and the tests have to pass.  One is left: the random traffic ends without a heartbeat, and in one of the
40 runs its very last packet comes behind a loss, on one line only.  Nothing behind it can confirm its number, so it is not used.
"""
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SEEDS = range(1, 41)


def bug(number, why):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=f"docs/AUDIT.md, {number}: {why}")


def control(ok, what):
    """Something that has to hold for the case to mean anything.  Not an AssertionError, so it never passes for the bug."""
    if not ok:
        raise RuntimeError(f"the case itself is wrong: {what}")


def run(build, *args):
    p = subprocess.run([os.path.join(HERE, "build", build, "lines"), *map(str, args)], capture_output=True, text=True)
    lines = [x.split()[1:] for x in p.stdout.splitlines() if x.startswith("RESULT ")]
    if p.returncode or not lines:
        raise RuntimeError(f"{build} {args}: exit code {p.returncode}\n{p.stdout[-800:]}\n{p.stderr[-800:]}")
    out = [{k: v if k in ("late",) else int(v) for k, v in (w.split("=") for w in x[1:] if "=" in w)} for x in lines]
    return out[0] if len(out) == 1 else out


# ------------------------------------------------------------------ 16: an intact copy that is not used
@pytest.mark.parametrize("size, packets", [(1, 127), (10, 12), (100, 1)])
def test_a_short_outage_is_repaired(size, packets):
    r = run("two", "outage", size, packets, 1)
    control(r["cnt_ovf"] == 0 and r["messages_a_lost"] < 128, r)
    assert (r["missing"], r["wrong"], r["cnt_ab_lost"]) == (0, 0, 0)


@pytest.mark.parametrize("size, packets", [(1, 128), (10, 13), (100, 2)])
def test_a_long_outage_of_one_line_alone_is_repaired(size, packets):
    r = run("two", "outage", size, packets, 0)
    assert (r["missing"], r["wrong"], r["cnt_ab_lost"], r["cnt_far"]) == (0, 0, 0, 1)


@pytest.mark.parametrize("size, packets", [(1, 128), (10, 13), (100, 2)])
def test_an_intact_copy_behind_a_long_outage_is_used(size, packets):
    r = run("believe", "outage", size, packets, 1)
    control((r["missing"], r["wrong"], r["cnt_ovf"]) == (0, 0, 0), r)            # the packet is there, and only the doubt keeps it out
    r = run("two", "outage", size, packets, 1)
    control((r["wrong"], r["cnt_ovf"]) == (0, 0), r)
    assert r["missing"] == 0


def test_does_not_buy_what_line_a_says_is_gone():
    control(run("two", "trade", 0)["orders"] == 0, "no order is due")
    control(run("believe", "trade", 1)["orders"] == 0, "no order is due")
    assert run("two", "trade", 1)["orders"] == 0


# ------------------------------------------------------------------ 17: a loss that nothing reports
def test_one_line_reports_a_loss_with_the_next_heartbeat():
    before, after = run("one", "silence", 1)
    assert before["cnt_gap"] == 1 and after["cnt_gap"] == 1


@pytest.mark.parametrize("beats", [1, 10])
def test_heartbeats_report_a_loss(beats):
    before, after = run("two", "silence", beats)
    control(before["used"] == 15 and before["miss_a"] == before["miss_b"] == 1, before)       # both framers know it
    control(after["cnt_gap"] == 1 and after["cnt_ab_lost"] == 5, after)
    assert before["cnt_gap"] or before["cnt_ab_lost"]


# ------------------------------------------------------------------ bursts of losses on both lines
@lru_cache(None)
def random_runs(build, *closing):
    with ThreadPoolExecutor(int(os.environ.get("J", "4"))) as pool:
        return list(pool.map(lambda s: run(build, "random", s, 3000, *closing), SEEDS))


@pytest.mark.parametrize("seed", SEEDS)
def test_random_losses(seed):
    """Nothing may be missing, twice or out of order.  One heartbeat on each line at the end, as a feed sends after a second of silence."""
    r = random_runs("two", 1)[seed - SEEDS[0]]
    control(r["cnt_ovf"] == r["cut"] == 0 and r["due"] > 5000, r)
    assert (r["missing"], r["wrong"]) == (0, 0), r


def test_only_the_last_packet_can_be_missing():
    """The same traffic without that heartbeat: a missing message belongs to the last packet that was sent."""
    for r in random_runs("two"):
        control(r["cnt_ovf"] == r["cut"] == 0, r)
        assert r["wrong"] == 0 and (r["missing"] == 0 or r["first"] + r["missing"] - 1 == r["sent"]), r


@bug(16, "what is left of it: a last packet behind a loss waits for something behind it, a heartbeat for example, and here nothing comes")
def test_bug_random_losses():
    rs = random_runs("two")
    control(all(r["cnt_ovf"] == r["cut"] == r["wrong"] == 0 for r in rs), "overflow, or a message twice")
    assert sum(r["missing"] for r in rs) == 0

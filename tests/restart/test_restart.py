"""A reset while orders, answers and both receive lines are busy (rtl/mdp_itch_top.sv as of commit 5846ea0), in all four builds: one or two clocks, one or two receive lines.

Fixed before the first run:
  * suspicion 27: a fill can be in neither run.  `ox_next` goes up when a packet has been judged good, but its answers are booked one every three cycles behind that.  docs/ITCH50.md asks the host to set
    `cfg_ox_first` to the `ox_next` from before the reset, and promises that a fill of an order from before it sets `pos_err`.  If the reset comes while answers wait, they are in front of `ox_next`, so nobody asks
    for them again, and they are in no `pos_shares`.  Confirmed if for some number of cycles between a packet and the reset the shares bought are more than `pos_shares` just before the reset and `pos_err` stays
    0 behind it, although every answer that was asked for has come.  Refuted if in every cycle one of the two holds.  Controls: a reset long after the packet (all in the position), and one before the packet
    has been judged (asked for again, and `pos_err` is set)
  * random traffic (restart.cpp, `random`): orders, a MAC that is not always ready, the kill switch, clears, lost and damaged answers, core clocks of 5.000, 4.003 and 7.997 ns, two lines up to 100 cycles
    apart of which one at a time loses or damages packets; and resets of 4 to 43 cycles in any cycle.  Any difference is a finding:
      - every offer that came intact on one line brings one decision, in order; no order from before a reset leaves behind it; the numbers of the orders start at 1 again
      - the exposure is never below the shares at risk since the reset or the last clear, never above the limit, and above the shares at risk only by answers on their way
      - position and warnings are in every 256th cycle and at every reset exactly those behind some message in front of `ox_next`, with at most 66 answers still to be booked; the warning is there if and
        only if a trade was broken or a fill or broken trade of an order from before a reset has come
      - once every answer has arrived: all counters, the exposure and `pos_open` (0) are exact
      - every share bought is in the position of its run, or was reported by `pos_err` behind a reset, or was in front of `ox_next` and not booked at the reset.  The last kind is suspicion 27 and is counted
        (`vanished`, `silent`), not called a difference
  * the traffic counts only if every situation comes up at least 100 times in each build, resets with orders on their way among them
Corrected after the first runs, in the bench only: a packet that is arriving when the reset comes is sent to its end instead of being cut (a cut one is finding 19), and before every other busy reset a long packet is sent, because a reset that ends in the
middle of a packet came up less than 100 times in three builds.
Left out on purpose, because they are open findings: outages of 128 messages and wrong numbers on a line (16 to 19), a MAC that is not reset together with the design (20), clears of one cycle (21), answers that
overtake each other (26).  After a reset the feed starts at number 1 again.
Finding 27 is fixed (docs/FIXES.md, 10): `ox_next` goes up only when everything in front of it is booked.  So test_fill_in_neither_run is a plain test now, and the random traffic asks for more than before: no answer in front of
`ox_next` may be missing in the books, where 66 were allowed; an answer counts in the exposure 40 cycles behind it, not 300; and every share bought is in the position noted at a reset or reported by `pos_err` behind it, without a remainder.
Shares that are in the noted position and are reported again, because the reset came while their packet was being booked, are counted (`again`); they have to come up.
Since docs/FIXES.md, 12, a packet behind a loss waits until its line or the other one confirms it.  So with two lines the random traffic ends with one heartbeat per line; the traffic as it was stays as a strict xfail.
A new open finding gets a strict xfail (`bug`): green while the bug is there, red once it is fixed.
"""
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SEEDS = range(int(os.environ.get("FIRST", "1")), int(os.environ.get("FIRST", "1")) + int(os.environ.get("SEEDS", "12")))
PACKETS = int(os.environ.get("PACKETS", "3000"))
BUILDS = pytest.mark.parametrize("build", ["00", "01", "10", "11"])


def bug(number, why):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=f"docs/AUDIT.md, {number}: {why}")


def control(ok, what):
    """Something that has to hold for the case to mean anything.  Not an AssertionError, so it never passes for the bug."""
    if not ok:
        raise RuntimeError(f"the case itself is wrong: {what}")


def run(build, *args):
    p = subprocess.run([os.path.join(HERE, "build", build, "restart"), *map(str, args)], capture_output=True, text=True)
    last = [x for x in p.stdout.splitlines() if x.startswith("RESULT ")]
    if p.returncode or not last:
        raise RuntimeError(f"{build} {args}: exit code {p.returncode}\n{p.stdout[-800:]}\n{p.stderr[-800:]}")
    return {k: int(v) for k, v in (w.split("=") for w in last[0].split()[1:])}


def many(build, cases):
    with ThreadPoolExecutor(int(os.environ.get("J", "8"))) as pool:
        return list(pool.map(lambda c: run(build, *c), cases))


def known(r):
    """Is every share in the position from before the reset, or does a warning say that one is not?"""
    return r["before"] == r["bought"] or r["pos_err"] != 0


@BUILDS
@pytest.mark.parametrize("fills", [1, 8, 34])
def test_reset_long_after_a_fill(build, fills):
    r = run(build, "cut", fills, 400)
    assert (r["before"], r["after"], r["pos_err"], r["judged"], r["gap"]) == (r["bought"], 0, 0, 1, 0), r


@BUILDS
@pytest.mark.parametrize("fills", [1, 8, 34])
def test_reset_before_the_verdict(build, fills):
    r = run(build, "cut", fills, 0)
    assert r["judged"] == 0 and r["before"] == 0 and r["asked"] and r["pos_err"] == 255 and r["next"] == r["said"] + 1 and not r["gap"], r


@BUILDS
@pytest.mark.parametrize("fills", [1, 8, 34])
def test_fill_in_neither_run(build, fills):
    rs = many(build, [("cut", fills, w) for w in range(161)])
    control(all(r["next"] == r["said"] + 1 and not r["gap"] and not r["err_before"] and r["after"] == 0 for r in rs), "every answer that was asked for has to come")
    control(known(rs[0]) and known(rs[-1]), "the first and the last cycle")
    bad = [r for r in rs if not known(r)]
    print(build, fills, "fills: resets", [r["wait"] for r in bad], "cycles behind the packet lose shares, at most", max([r["bought"] - r["before"] for r in bad], default=0))
    assert not bad


@BUILDS
def test_random(build):
    closing = (1,) if build[1] == "1" else ()                            # two lines: a heartbeat at the end, see test_bug_the_last_packet_waits
    rs = many(build, [("random", s, PACKETS, *closing) for s in SEEDS])
    total = {k: sum(r[k] for r in rs) for k in rs[0]}
    total["most_ahead"] = max(r["most_ahead"] for r in rs)
    print(build, total)
    free = {"strict", "again_resets", "most_ahead", "paused"} | (set() if build[1] == "1" else {"only_a", "only_b"})
    assert all(total[k] >= 100 for k in total if k not in free) and total["again_resets"] >= 5, total


@bug(16, "what is left of it: a last packet behind a loss waits for something behind it, and here nothing comes")
@pytest.mark.parametrize("build, seed", [("01", 1), ("11", 5)])
def test_bug_the_last_packet_waits(build, seed):
    try:
        run(build, "random", seed, 3000)
    except RuntimeError as e:
        assert "at the end: 0 orders wait, 0 answers are due" not in str(e), e
        raise

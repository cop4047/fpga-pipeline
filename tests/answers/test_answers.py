"""The way back from the exchange: position, open shares, and an exposure that goes down again (rtl/mdp_ouch_rx.sv, rtl/mdp_order_track.sv, commit 03d55cf).

Fixed before the first run:
  * random traffic (answers.cpp, `random`), with what tb_itch/test_exec.py leaves out: a MAC that is not always ready, a kill switch, full order queues, broken trades, orders that live longer than the
    1,024 the design remembers, holes inside a packet.  In every cycle of the book the exposure is at least the shares decided since the last clear minus those the exchange has cancelled or refused, and
    at most the limit; no order is refused for its exposure while that has room.  Once every answer has arrived: exposure, position and warnings are exactly those of the exchange, or, if the design has
    forgotten an order, every position without a warning is right.  An intact packet never counts as a bad one.  Any difference is a finding
    Added after the first runs, because planted faults passed: in every cycle the exposure is above that only by shares whose answer has not arrived, or not longer than 300 cycles ago; clears aimed at the
    cycle of a decision, and in every other run long times without one; every intact packet is counted as used or as too early.  Corrected after them: packets on the way back that lost their first beat in
    the bench, a host so slow that answers came more than 1,024 orders late in every run (now every fourth), and a refusal in the one cycle in which the gate knows a new order and not yet the release that came
    with it, which a comment in mdp_itch_book.sv describes (counted as `strict`)
  * the traffic counts only if every situation comes up, 256 clears of one stock among them (but never while one of its orders is open)
  * suspicion 22: an order carries 8 bits of the number of clears.  If it is open for 256 clears, its cancel comes off the new count, and more shares than the limit are out.  The head of
    mdp_order_track.sv says "never too loose", a comment in mdp_itch_book.sv names the 256.  Refuted if no order above the limit leaves after 256 and 512 clears.  Controls: 0, 1, 255 and 257
  * suspicion 23: `pos_open` is "shares of orders on their way or at the exchange".  An order whose frame waits for the MAC when the kill switch throws it away stays in it, also behind a clear of the
    exposure, and no warning says so.  Refuted if pos_open is 0 once every order that left has been cancelled.  Control: the same without a kill
  * suspicion 24: `pos_shares` is "shares bought since the reset".  An order from before a reset that is filled behind it is not in it, and pos_err stays 0, because the prefix has to change and the token
    then counts as foreign.  Refuted if the position is 100 or pos_err is set.  Control: the same without a reset
  * suspicion 25: one packet with a right checksum and too high a number, the case of findings 8 and 18: `ox_gap` stays 1 for good although nothing is missing.  Refuted if it is 0 once every message has
    arrived and a heartbeat says so.  Control: a heartbeat with the right number
test_bug_* are strict xfails, open findings of docs/AUDIT.md: green while the bug is there, red once it is fixed.
"""
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SEEDS, PACKETS = range(1, 25), int(os.environ.get("PACKETS", "3000"))
BUILDS = pytest.mark.parametrize("build", ["one", "two"])


def bug(number, why):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=f"docs/AUDIT.md, {number}: {why}")


def control(ok, what):
    """Something that has to hold for the case to mean anything.  Not an AssertionError, so it never passes for the bug."""
    if not ok:
        raise RuntimeError(f"the case itself is wrong: {what}")


def run(build, *args):
    p = subprocess.run([os.path.join(HERE, "build", build, "answers"), *map(str, args)], capture_output=True, text=True)
    last = [x for x in p.stdout.splitlines() if x.startswith("RESULT ")]
    if p.returncode or not last:
        raise RuntimeError(f"{build} {args}: exit code {p.returncode}\n{p.stdout[-800:]}\n{p.stderr[-800:]}")
    return {k: int(v) for k, v in (w.split("=") for w in last[0].split()[1:])}


def many(build, cases):
    with ThreadPoolExecutor(int(os.environ.get("J", "4"))) as pool:
        return list(pool.map(lambda c: run(build, *c), cases))


@BUILDS
def test_random(build):
    rs = many(build, [("random", s, PACKETS) for s in SEEDS])
    total = {k: sum(r[k] for r in rs) for k in rs[0]}
    total["most_clears"] = max(r["most_clears"] for r in rs)
    print(build, total)
    few = ("forgot", "flagged")                                                  # these count runs and stocks
    assert all(total[k] >= (3 if k in few else 100) for k in total if k not in ("stray", "strict")) and total["most_clears"] > 256, total


@BUILDS
def test_clears_while_an_order_is_open(build):
    for r in many(build, [("wrap", n, 3) for n in (0, 1, 255, 257)]):
        most = 3 if r["clears"] else 2                                           # without a clear order 1 has a part of the limit
        assert r["before"] == 300 and r["since"] == most, r
        assert (r["after"], r["more"]) == ((300, 0) if r["clears"] else (200, 1)), r


@bug(22, "after 256 clears the cancel of an old order comes off the new count")
@BUILDS
@pytest.mark.parametrize("clears", [256, 512])
def test_bug_epoch_comes_round(build, clears):
    r = run(build, "wrap", clears, 3)
    control(r["before"] == 300 and r["since"] == 3 and r["open"] == 100 * r["more"] + 300, r)
    assert r["shares_since_clear"] <= r["limit"] and r["after"] == 300, r


@BUILDS
def test_no_kill(build):
    for r in many(build, [("kill", n, 0) for n in (1, 3, 5, 8)]):
        assert r["left"] == r["cancelled"] == r["decided"] and (r["open"], r["exposure"], r["pos_err"], r["cnt_kill"]) == (0, 0, 0, 0), r


@bug(23, "orders that the kill switch throws away stay in pos_open until a reset")
@BUILDS
def test_bug_killed_orders_stay_open(build):
    rs = many(build, [("kill", n, 1) for n in (3, 5, 8)])
    control(all(r["decided"] == r["left"] + r["cnt_kill"] and r["cnt_kill"] and r["cancelled"] == r["left"] and r["exposure"] == 0 for r in rs), rs)
    assert all(r["open"] == 0 or r["pos_err"] for r in rs), rs


@BUILDS
def test_fill_without_a_reset(build):
    r = run(build, "reset", 0)
    assert (r["position"], r["open"], r["pos_err"], r["unk"]) == (100, 0, 0, 0), r


@bug(24, "a fill behind a reset of an order from before it is in no position, and no warning says so")
@BUILDS
def test_bug_fill_behind_a_reset(build):
    r = run(build, "reset", 1)
    control(r["left"] == 1 and r["msg"] == 1 and r["gap"] == 0 and r["next"] == 3, r)
    assert r["position"] == 100 or r["pos_err"], r


@BUILDS
def test_right_heartbeat(build):
    r = run(build, "far", 0)
    assert (r["gap_at_once"], r["gap"], r["position"], r["next"]) == (0, 0, 100, r["said"] + 1), r


@bug(25, "one packet with too high a number, and ox_gap stays 1 although nothing is missing")
@BUILDS
@pytest.mark.parametrize("ahead", [1000, 1 << 30])
def test_bug_gap_for_good(build, ahead):
    r = run(build, "far", ahead)
    control(r["position"] == 100 and r["next"] == r["said"] + 1, r)
    assert r["gap"] == 0, r

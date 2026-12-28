"""The receiver of the exchange's answers (rtl/mdp_ouch_rx.sv, commit 5846ea0), which docs/AUDIT.md lists as not covered.

Fixed before the first run:
  * the reference (receiver.cpp, `Ref`) is written from docs/ITCH50.md and the comments at the ports, with the offsets of ../answers, which come from Nasdaq's OUCH 4.2 and UFO 1.0 documents.  Any difference is a finding: a record that is wrong, missing,
    there twice or before its frame has been judged; `nxt` in any cycle; `gap` and the four events from 6 cycles behind the end of a frame on
  * whether a packet finds room for its records is left to the design only while that depends on the cycle: it has to be used if everything fits with what waited when it began, and it has to
    count as not received if it does not fit with what waits when it ends
  * `random`: the traffic counts only if every kind of packet comes up at least 100 times, the hold FIFO too full among them
  * `shapes`: every type, in every lane, with every length from 0 to 90 bytes and around the limits, in front of every type (and, added after the first runs because a planted fault passed, as the last message and as the only one); cut after every byte, damaged or not; a reset of one cycle in every
    cycle; every bit of the header flipped.  The packet behind it has to be read as if nothing had been
  * `seq`: every sequence of 5 packets out of 17 (every run of messages 1 to 4, heartbeats, ends), without a pause: records, `nxt` and `gap` by the rule in ITCH50.md
  * corrected after the first run, all in the bench: the first record of a packet comes a cycle in front of its event, which the comparison took for a mistake while it left it to the design whether there was
    room; for the packet right behind such a one it counted too few waiting records; and the hold FIFO was too rarely nearly full, so every third run has a slow reader and is four times as long
  * suspicion 26: the rule that takes `ox_gap` back asks for "something else that has fitted", because "one heartbeat alone may just be late".  A message that was used counts as that, but it lies in front of the
    gap and says nothing about what is behind it.  The exchange sends message 1, a heartbeat, message 2; nothing is lost, but message 2 arrives first.  It is not used.  Then 1 and the late heartbeat arrive.
    Refuted if `gap` is 1 as long as message 2 has not been used.  Controls: without the heartbeat; the heartbeat without message 1; everything in order; the next right heartbeat; message 2 once more
Finding 26 is fixed (docs/FIXES.md, 10), so its case is a plain test now, and the reference follows the new rule in docs/ITCH50.md.  Added with the fix: `seq` runs a second time with 2 instead of 16 packets as the
limit, because no short sequence reaches 16; the random traffic has to take gaps back in both ways; and a heartbeat behind exactly 15 and 16 used packets.

Suspicion about the new rule (RTL of 1b67452), written before the first run of `truth` and `before`:
  * `seq` compares `ox_gap` with the rule, so it cannot find a mistake in the rule.  `truth` compares it with what the exchange has really sent: a message that a right packet has shown to exist and that is not used is
    missing, and then `ox_gap` has to be 1.  The two ways to be deceived that docs/ITCH50.md names are excused: two late heartbeats, or one behind 16 (here also 2) used packets, both counted since the loss could be known
  * what speaks against a number (`agree_q`, `fits_q`) is forgotten only when the highest number rises.  After one packet with a wrong number that is too high (the case of finding 25) a loss below that number does not raise it.
    So a heartbeat or 16 packets from BEFORE the loss should count against the loss, and one heartbeat that is late by one packet should hide it: the case that the fix of finding 26 is meant to exclude
  * refuted if `hidden` is 0 in all sequences with one wrong number, and `gap` is 1 in cases 0 and 2 of `before`.  Expected without a wrong number: `hidden` 0, since every loss then raises the highest number
  * controls: `stuck` 0 (two heartbeats on time end a wrong number: finding 25 stays fixed) and `empty` 0 (no gap without a loss or a wrong number); `missing` and `excused` above 0; and the receiver with the rule
    from before the fix (one used packet is enough) has to show `hidden` without a wrong number, else `truth` is blind
Result of the first run: not refuted, all controls as expected.  It is finding 29, and its cases are strict xfails: green while the bug is there, red once it is fixed.
"""
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
EXE, EXE2 = (os.path.join(HERE, "build", x) for x in ("receiver", "receiver2"))
SEEDS, FRAMES, DEPTH = range(1, 25), int(os.environ.get("FRAMES", "60000")), int(os.environ.get("DEPTH", "5"))


def run(*args, exe=EXE):
    p = subprocess.run([exe, *map(str, args)], capture_output=True, text=True)
    last = [x for x in p.stdout.splitlines() if x.startswith("RESULT ")]
    if p.returncode or not last:
        raise RuntimeError(f"{args}: exit code {p.returncode}\n{p.stdout[-800:]}\n{p.stderr[-800:]}")
    return {k: int(v) for k, v in (w.split("=") for w in last[0].split()[1:])}


def many(cases, exe=EXE):
    with ThreadPoolExecutor(int(os.environ.get("J", "16"))) as pool:
        rs = list(pool.map(lambda c: run(*c, exe=exe), cases))
    total = {k: sum(r.get(k, 0) for r in rs) for k in sorted(set().union(*rs))}
    print(cases[0][0], total)
    return total


def test_random():
    total = many([("random", s, FRAMES * (4 if s % 3 == 0 else 1)) for s in SEEDS])
    assert len(total) == 21 and all(v >= 100 for v in total.values()), total


def test_shapes():
    assert many([("shapes", p, 24) for p in range(24)])["tries"] > 100000


@pytest.mark.parametrize("exe", [EXE, EXE2], ids=["16", "2"])
def test_every_sequence(exe):
    t = many([("seq", DEPTH, p, 24) for p in range(24)], exe)
    assert t["tries"] == 17 ** DEPTH and t["end_with_gap"] and t["gap_taken_back"], t


@pytest.mark.parametrize("case, nxt, gap, records", [(1, 2, 1, 1), (2, 1, 1, 0), (3, 3, 0, 2), (4, 2, 1, 1), (5, 3, 0, 2)])
def test_late_controls(case, nxt, gap, records):
    r = run("late", case)
    assert (r["next"], r["gap"], r["records"]) == (nxt, gap, records), r


def test_late_heartbeat():
    r = run("late", 0)
    if (r["next"], r["records"]) != (2, 1):
        raise RuntimeError(f"the case itself is wrong: {r}")
    assert r["gap"] == 1, r


OLD = os.path.join(HERE, "build", "receiver26")                                  # the rule of finding 26, planted again


bug = pytest.mark.xfail(strict=True, raises=AssertionError, reason="docs/AUDIT.md, finding 29: what has fitted before a loss counts against it, if a wrong number came before")


def truth(exe, wrong, depth=DEPTH + 1):
    t = many([("truth", depth, p, 24, wrong) for p in range(24)], exe)
    if t["tries"] != (9 ** (depth - 1) * depth if wrong else 9 ** depth) or not t["missing"] or t["stuck"] or t["empty"]:
        raise RuntimeError(f"not what was expected of the controls: {t}")
    return t


@pytest.mark.parametrize("exe", [EXE, EXE2], ids=["16", "2"])
def test_truth_without_a_wrong_number(exe):
    t = truth(exe, 0)
    assert t["hidden"] == 0 and t["excused"], t


def test_truth_sees_finding_26():
    assert truth(OLD, 0)["hidden"]


@bug
@pytest.mark.parametrize("exe", [EXE, EXE2], ids=["16", "2"])
def test_truth_with_a_wrong_number(exe):
    t = truth(exe, 1)
    assert t["hidden"] == 0, t


@pytest.mark.parametrize("case, nxt, gap", [(1, 1, 1), (3, 17, 1), (4, 16, 1), (5, 1, 1), (6, 3, 0)])
def test_before_controls(case, nxt, gap):
    r = run("before", case)
    assert (r["next"], r["gap"]) == (nxt, gap), r


@bug
@pytest.mark.parametrize("case, nxt", [(0, 1), (2, 17)], ids=["a heartbeat", "16 packets"])
def test_before(case, nxt):
    r = run("before", case)
    if r["next"] != nxt:
        raise RuntimeError(f"the case itself is wrong: {r}")
    assert r["gap"] == 1, r

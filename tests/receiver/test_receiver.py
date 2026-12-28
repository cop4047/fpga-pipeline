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
test_bug_* are strict xfails, open findings of docs/AUDIT.md: green while the bug is there, red once it is fixed.
"""
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
EXE = os.environ.get("RECEIVER", os.path.join(HERE, "build", "receiver"))
SEEDS, FRAMES, DEPTH = range(1, 25), int(os.environ.get("FRAMES", "60000")), int(os.environ.get("DEPTH", "5"))


def run(*args):
    p = subprocess.run([EXE, *map(str, args)], capture_output=True, text=True)
    last = [x for x in p.stdout.splitlines() if x.startswith("RESULT ")]
    if p.returncode or not last:
        raise RuntimeError(f"{args}: exit code {p.returncode}\n{p.stdout[-800:]}\n{p.stderr[-800:]}")
    return {k: int(v) for k, v in (w.split("=") for w in last[0].split()[1:])}


def many(cases):
    with ThreadPoolExecutor(int(os.environ.get("J", "16"))) as pool:
        rs = list(pool.map(lambda c: run(*c), cases))
    total = {k: sum(r.get(k, 0) for r in rs) for k in sorted(set().union(*rs))}
    print(cases[0][0], total)
    return total


def test_random():
    total = many([("random", s, FRAMES * (4 if s % 3 == 0 else 1)) for s in SEEDS])
    assert len(total) == 19 and all(v >= 100 for v in total.values()), total


def test_shapes():
    assert many([("shapes", p, 24) for p in range(24)])["tries"] > 100000


def test_every_sequence():
    t = many([("seq", DEPTH, p, 24) for p in range(24)])
    assert t["tries"] == 17 ** DEPTH and t["end_with_gap"] and t["gap_taken_back"], t


@pytest.mark.parametrize("case, nxt, gap, records", [(1, 2, 1, 1), (2, 1, 1, 0), (3, 3, 0, 2), (4, 2, 1, 1), (5, 3, 0, 2)])
def test_late_controls(case, nxt, gap, records):
    r = run("late", case)
    assert (r["next"], r["gap"], r["records"]) == (nxt, gap, records), r


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="docs/AUDIT.md, 26: one late heartbeat takes a real gap back")
def test_bug_late_heartbeat():
    r = run("late", 0)
    if (r["next"], r["records"]) != (2, 1):
        raise RuntimeError(f"the case itself is wrong: {r}")
    assert r["gap"] == 1, r

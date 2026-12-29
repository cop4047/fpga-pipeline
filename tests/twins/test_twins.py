"""Two receive lines after the second witness (b1c2464): does it matter what the messages say?

mdp_ab_arb.sv: a word in doubt is right "if that one [the other line] shows the same message under the same number and is in doubt as well (both have lost the same) ... (*_trust, two cycles)".
Every message of tb_itch/test_arb.py's twins, of tb_itch/test_ab.py's test_two_lines_vouch_for_each_other and of tests/witness is looked at here again with messages of other lengths: tests/witness
sends Adds of 36 bytes only.  The arbiter compares all 36 bytes that a word has room for (CMP = MW - TS_W in mdp_itch_top.sv).

Fixed before the first run.  "Twins" are the two intact copies of a packet in front of which BOTH lines have lost the packet with the messages before it.
  P4  the first message of twins is used less than 20 cycles after the end of the second copy, whatever its type is, whatever either line has lost before that, and whatever the MAC drives on byte lanes
      with tkeep = 0 (the limit of 20 is that of test_the_second_line_is_the_second_witness in tests/witness)
  P5  the losses-only promise P1 of tests/witness for mixed message types: nothing that arrived is missing, repeated, out of order or altered
Suspicion, from reading:
  S38 P4 fails for a message shorter than 36 bytes (all but A and F of those that change a book).  mdp_itch_unit never clears `msg`, so behind the end of a short message stands what an earlier, longer
      message of the same line has left there, or what the lanes behind tlast carried.  If the lines have lost different packets before, these bytes differ, the copies do not count as the same, and the
      message waits for the next packet of the line, in a quiet market the next heartbeat.  Refuted if P4 holds for D, X, E and U.
      It is another bug, not this one, if P4 fails for messages of 36 bytes as well, or for short ones although both lines have received exactly the same and lanes with tkeep = 0 are 0
Also counted, no promise: the same histories with the RTL before the change (93a0798), which had no doubt and so no comparison.

What came out, all of it [simulation, RTL of b1c2464]: S38 as suspected for D, X and E; P5 holds.  A Replace (35 bytes) is late only if it is
  the last message of its packet and the lanes behind tlast differ: its last word is written in one go, so nothing old stays in it.  For it S38 was half wrong.
Corrected after the first runs, both in the bench or in the words of P4:
  - The clock of the 20 cycles starts at the end of the second copy or when the message in front was used, whichever is later.  A packet that only one line has brought may still be waiting its
    cfg_ab_hold then, which is documented and hits Adds just the same: as first written, P4 failed for 2 of 31 twins that were Adds, in the first shard that was played.
  - The Adds of the first bench all had the same stock and price, so what they left behind was the same on both lines and hid most of the cases.
test_bug_* are strict xfails, open findings of docs/AUDIT.md: green while the bug is there, red once it is fixed.
"""
import os
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
J = int(os.environ.get("J", "8"))
SHARDS = 24
FIRST, SEEDS = int(os.environ.get("FIRST", "1")), int(os.environ.get("SEEDS", "24"))
HARM = ("missing", "extra", "altered", "overflow")
SHORT = "DXEU"
bug = pytest.mark.xfail(strict=True, raises=AssertionError, reason="docs/AUDIT.md, 38: the arbiter also compares the bytes behind the end of a short message")


def control(ok, what):
    """Something that has to hold for the case to mean anything.  Not an AssertionError, so it never passes for the bug."""
    if not ok:
        raise RuntimeError(f"the case itself is wrong: {what}")


def run(build, *args):
    p = subprocess.run([os.path.join(HERE, "build", build, "twins"), *map(str, args)], capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"{build} {args}: exit code {p.returncode}\n{p.stdout[-800:]}\n{p.stderr[-800:]}")
    return p.stdout


@lru_cache(None)
def every(build, *args):
    """All shards of an enumeration, or all seeds of the random histories, added up."""
    cases = [("random", s, *args[1:]) for s in range(FIRST, FIRST + SEEDS)] if args[0] == "random" else [(*args, i, SHARDS) for i in range(SHARDS)]
    n, example, longest = Counter(), {}, 0
    with ThreadPoolExecutor(J) as pool:
        for out in pool.map(lambda c: run(build, *c), cases):
            for line in out.splitlines():
                what, _, history = line.removeprefix("COUNT ").partition(" | ")
                k, v = what.split("=")
                if k == "max_delay":
                    longest = max(longest, int(v))
                    continue
                n[k] += int(v)
                if history:
                    example.setdefault(k, history)
    print(f"\n{build} {' '.join(map(str, args))}: longest wait {longest}, " + ", ".join(f"{k} {v}" + (f" ({example[k]})" if k in example else "") for k, v in sorted(n.items())))
    control(n["histories"] > 1000 and sum(v for k, v in n.items() if k.startswith("twins_")) > 1000, n)
    return n


def slow(n, types):
    return sum(v for k, v in n.items() if k.startswith("slow_") and k[5] in types)


def play(build, *args):
    first, used, _, _, twins = run(build, "play", *args).splitlines()
    r = {k: int(v) for k, v in (w.split("=") for w in first.split())}
    r["at"] = {int(n): int(c) for n, c in (w.split("@") for w in used.split()[1:])}
    r["twins"] = [(int(n), t, int(d)) for n, t, d in (w.split(":") for w in twins.split()[1:])]
    control(r["cnt_ovf"] == r["missing"] == 0, r)
    return r


# ------------------------------------------------------------------ what holds
@pytest.mark.parametrize("junk", [0, 1])
@pytest.mark.parametrize("short", SHORT)
def test_nothing_is_lost_and_adds_are_quick(short, junk):
    """P5, and P4 for the 36 bytes of an Add."""
    n = every("new", "every", short, junk)
    assert not any(n[k] for k in (*HARM, "not_accounted")) and slow(n, "A") == 0


@pytest.mark.parametrize("short", SHORT)
def test_lines_with_the_same_past(short):
    """Without anything on the lanes behind tlast, and if both lines have received the same up to there, a short message is as quick as a long one: so it is what stands behind its end."""
    n = every("new", "every", short, 0)
    control(n[f"twins_{short}_same_past"] > 1000, n)
    assert n[f"slow_{short}_same_past"] == 0


@pytest.mark.parametrize("junk", [0, 1])
@pytest.mark.parametrize("build", ["old", "idea"])
@pytest.mark.parametrize("short", SHORT)
def test_the_rtl_before_and_the_idea(build, short, junk):
    n = every(build, "every", short, junk)
    assert not any(n[k] for k in HARM) and slow(n, short + "A") == 0


@pytest.mark.parametrize("junk", [0, 1])
def test_random(junk):
    """P5 for packets of 1 to 6 messages of all types."""
    n = every("new", "random", 150, junk, "ADXEUF")
    assert not any(n[k] for k in (*HARM, "not_accounted")) and slow(n, "AF") == 0
    n = every("idea", "random", 150, junk, "ADXEUF")
    assert not any(n[k] for k in (*HARM, "not_accounted")) and slow(n, "ADXEUF") == 0


def test_a_replace_with_zeros_behind_it():
    assert slow(every("new", "every", "U", 0), "U") == 0


# ------------------------------------------------------------------ 38
@bug
@pytest.mark.parametrize("short, junk", [("D", 0), ("X", 0), ("E", 0), ("D", 1), ("X", 1), ("E", 1), ("U", 1)])        # junk 1: something stands on the lanes behind tlast
def test_bug_a_short_message_waits(short, junk):
    assert slow(every("new", "every", short, junk), short) == 0


@bug
@pytest.mark.parametrize("junk", [0, 1])
def test_bug_random(junk):
    assert slow(every("new", "random", 150, junk, "ADXEUF"), SHORT) == 0


# Line A loses packets 2 and 3, line B packet 3.  Packet 4 is a Delete and an offer that the trigger buys; the next packet comes PAUSE cycles later.
PAUSE = 20000


def order(build, types="AAADW"):
    r = play(build, 600, PAUSE, 0, 0, types, "1,1,1,2,1", "1..11", "11.11")
    control(r["order"] > 3 * PAUSE and r["twins"][0][0] == 4, r)
    return r["order"] - 3 * PAUSE


def test_an_order_behind_a_loss():
    assert all(order(b, t) < 100 for b, t in (("old", "AAADW"), ("idea", "AAADW"), ("new", "AAAAW")))


@bug
def test_bug_the_order_waits_for_the_next_packet():
    late = order("new")
    print(f"\ncycles from the start of the packet to the first beat of the order: {late}, before {order('old')}, with the idea {order('idea')}, with an Add in place of the Delete {order('new', 'AAAAW')}")
    assert late < 100

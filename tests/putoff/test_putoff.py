"""Two receive lines after the fix of finding 37 (0146eb7): packets that are put off, because the next one of their line starts 128 messages or more behind them.

The fix lets such packets wait, and all that wait get one verdict later.  The author's tests play long outages with losses only (tests/witness, `wide`; tb_itch/test_ab.py) and wrong numbers without long
outages.  Here both come together, and copies, and the time that a message waits.  The author's own target 3 (docs/FIXES.md, 13): "One wrong number does no more harm than before the change."
"Before" is b1c2464.  A message is due if a line brought it intact under its true number.

Fixed before the first run:
  P9  line B brings everything, line A has one wrong number and any outages: no history misses more messages than before
  P10 the same with a dead line B, or one that has the long outages too
  P11 losses only, short and long: nothing that is due is missing, unless more than 7 packets of a line have to wait (documented); nothing is used twice, out of order or altered
  P12 losses only: a message that both lines brought is not used later than before, but for cfg_ab_hold and a few cycles
  P13 a second copy of a packet, behind the next one, costs no message that was used before
Suspicions, from reading mdp_itch_frame.sv and mdp_ab_arb.sv:
  S40 P10 fails.  A wrong number that is too low, between what the line has got to and the end of the newest packet that waits, contradicts all that wait (w_all_no: !ppast_q).  Before, only the newest packet
      was lost, since each one in front had been confirmed by the next.  Refuted if P10 holds
  S41 P12 fails.  A packet that waits stays at the head of its line.  The packet behind it, which the other line has brought too, is not seen by the arbiter, so the two copies cannot vouch for each other
      and wait for the next packet, in a quiet market for a heartbeat.  Before, the packet in front was confirmed at once.  Refuted if P12 holds
  S42 P13 fails: the copy of a packet that waits starts in front of prev_q, and does what S40 says

What came out, all of it [simulation, RTL of 0146eb7]: P9 and P11 hold.  S40, S41 and S42 as suspected, S42 only next to a dead line B.  P10 also fails if line B has the same outages, but as often the other
way round, so that is counted and no finding.  P12 was compared with a slack of 20 cycles behind cfg_ab_hold.  Corrected after the first run, in the bench: S40 says that before the change the newest packet
was lost; in the directed histories (`waiting`) none was, so the difference is larger than suspected.  None of the promises was changed.
test_bug_* are strict xfails, open findings of docs/AUDIT.md: green while the bug is there, red once it is fixed.  "idea" is the RTL of 0146eb7 ("was") with the change of idea.py.

Fixed on 2026-12-29 (docs/FIXES.md, 14): findings 40, 41 and 42.  Their tests guard the fix now, and next to each one a control shows that the RTL of 0146eb7 ("was") still fails it.  Two things in the tests changed:
  * finding 40 with 6 and 7 packets that wait: none of them is lost any more, but the packet behind the wrong number is the eighth in doubt and finds no place (finding 35).  `control` allowed only packets that wait
    to be missing; now it is counted which ones are
  * nothing may be used EARLIER than before by more than the wait: that was a control.  It happens now, because a word in doubt behind a certain one does not start the wait again, and is only counted
With 18,000 histories of other seeds (FIRST=1001 SEEDS=120) 6 of 61,087 messages are still later than before by more than the wait and 20 cycles: a packet that has waited is used at last, and then the ordinary wait
for what is missing behind it begins.  It is at most one cfg_ab_hold for each packet that waited, and does not depend on when the next packet comes.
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
P = 6 if os.environ.get("LONG") else 5
HOLD = 260                                                                     # cfg_ab_hold of the random histories
LINE_B = {"complete": 0, "dead": 1, "same outages": 2}


def bug(number, why):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=f"docs/AUDIT.md, {number}: {why}")


def control(ok, what):
    """Something that has to hold for the case to mean anything.  Not an AssertionError, so it never passes for the bug."""
    if not ok:
        raise RuntimeError(f"the case itself is wrong: {what}")


def run(build, *args, tool="putoff"):
    p = subprocess.run([os.path.join(HERE, "build", build, tool), *map(str, args)], capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"{build} {args}: exit code {p.returncode}\n{p.stdout[-800:]}\n{p.stderr[-800:]}")
    return p.stdout


def histories(build, *args):
    out = []
    for line in run(build, *args).splitlines():
        if line.startswith("H "):
            history, bad, put_off, gone, used = (x.strip() for x in line[2:].split("|"))
            out.append((history, [int(x) for x in bad.split()], int(put_off), [int(x) for x in gone.split()], dict(tuple(map(int, x.split("@"))) for x in used.split())))
    return out


def both_lines(history):
    """First messages of the packets that both lines have brought."""
    _, _, _, sizes, a, b = history.split()[:6]
    n, out = 1, set()
    for m, x, y in zip(map(int, sizes.split(",")), a, b if b != "dead" else "." * len(a)):
        if m and x != "." and y != ".":
            out.add(n)
        n += m
    return out


@lru_cache(None)
def compare(build, *args):
    """The same histories on `build` (called new here) and on the RTL before the change, counted.  Example: the history of each kind with the fewest losses."""
    cases = [("random", s, 150) for s in range(FIRST, FIRST + SEEDS)] if args[0] == "random" else [(*args, i, SHARDS) for i in range(SHARDS)]
    n, example = Counter(), {}

    def add(what, history, by=1):
        n[what] += by
        cost = history.count("."), len(history)
        if what not in example or cost < example[what][0]:
            example[what] = cost, history

    with ThreadPoolExecutor(J) as pool:
        for new, before in zip(pool.map(lambda c: histories(build, *c), cases), pool.map(lambda c: histories("before", *c), cases)):
            control(len(new) == len(before) > 0, "the two designs did not play the same histories")
            for (h, bad, put_off, gone, used), (h2, bad2, _, gone2, used2) in zip(new, before):
                control(h == h2, (h, h2))
                n["histories"] += 1
                n["missing"] += len(gone)
                n["missing before"] += len(gone2)
                n["put off"] += put_off > 0
                if bad[4] or bad2[4]:
                    add("overflow", h)
                    continue
                if len(gone) > len(gone2):
                    add("misses more", h)
                if len(gone) < len(gone2):
                    add("misses fewer", h)
                if any(bad[1:4]):
                    add("extra, altered or not accounted", h)
                if any(bad2[1:4]):
                    add("extra, altered or not accounted, before", h)
                if gone:
                    add("missing, more than 7 put off" if put_off > 7 else "missing, up to 7 put off", h)
                if gone2:
                    add("missing before the change", h)
                if args[0] == "random":
                    late = [used[x] - used2[x] for x in both_lines(h) if x in used and x in used2]
                    n["on both lines"] += len(late)
                    n["later"] += sum(x > 0 for x in late)
                    n["later than the wait"] += sum(x > HOLD + 20 for x in late)
                    n["earlier than the wait"] += sum(x < -HOLD - 20 for x in late)
                    n["latest"] = max(n["latest"], *late, 0)
                    if any(x > HOLD + 20 for x in late):
                        add("a late history", h)
    print(f"\n{build} {args}: {dict(n)}")
    for what, (_, h) in sorted(example.items()):
        print(f"    {what}: {h}")
    return n


def play(build, sizes, a, b, *lies, hold=60, gap=70, lag=20):
    out = run(build, "play", hold, gap, lag, ",".join(map(str, sizes)), a, b, *lies)
    r = {k: int(v) for k, v in (x.split("=") for x in out.splitlines()[0].split())}
    r["gone"] = [int(x) for x in out.split("GONE")[1].splitlines()[0].split()]
    return r


def waiting(k):
    """Line B is dead.  Line A brings k packets of 2 messages, each behind an outage of 130, one more behind another outage, and three right behind that one: sizes, what line A brings, first messages."""
    sizes = [130, 2] * (k + 1) + [2, 2, 2]
    return sizes, ".1" * (k + 1) + "111", [131 + 132 * i for i in range(k + 1)]


# ------------------------------------------------------------------ P9, P10 and S40: one wrong number
def test_one_wrong_number_next_to_a_complete_line():
    n = compare("new", "lie", P, 130, LINE_B["complete"])
    control(n["put off"] > 1000 and n["missing before the change"] > 0, n)
    assert n["misses more"] == 0


def test_one_wrong_number_next_to_a_dead_line():
    """Finding 40"""
    control(compare("was", "lie", P, 130, LINE_B["dead"])["misses more"] > 0, "the RTL with the finding passes")
    n = compare("new", "lie", P, 130, LINE_B["dead"])
    control(n["put off"] > 1000 and n["missing before the change"] > 0, n)
    assert n["misses more"] == 0


def test_one_wrong_number_if_both_lines_have_the_same_outages():
    """P10 fails here too, but as often the other way round: packets that wait give a wrong number that a loss confirms (finding 33) more time, or less.  So this one only counts."""
    n = compare("new", "lie", P, 130, LINE_B["same outages"])
    control(n["put off"] > 1000 and n["missing before the change"] > 0, n)
    assert n["missing"] <= n["missing before"]


def lose_all(build, k):
    sizes, a, first = waiting(k)
    say = 9                                                                    # with k = 1 the packet has number 265, and one flipped bit makes 9 of it
    r = play(build, sizes, a, "dead", f"A:{2 * k + 2}:{say - (first[-1] + 2)}")
    control(r["sent"] == 132 * (k + 1) + 6 and r["due"] == 2 * (k + 1) + 4 and r["altered"] == r["cnt_ovf"] == 0, r)
    waited = {m + i for m in first for i in (0, 1)}
    control(set(r["gone"]) <= waited | {first[-1] + 4, first[-1] + 5}, r)      # or the packet behind the wrong number
    return len(set(r["gone"]) & waited) // 2, len(set(r["gone"]) - waited) // 2


@pytest.mark.parametrize("k", range(1, 7))
def test_before_the_change_the_same_number_did_no_harm(k):
    """Each outage had confirmed the packet in front of it, so number 9 was long behind, and the packet passed for a repeat."""
    assert lose_all("before", k) == (0, 0)


@pytest.mark.parametrize("k", range(1, 7))
def test_one_low_number_against_all_that_wait(k):
    """Finding 40.  Here the wrong number is the last but three, and k + 1 packets wait: from k = 5 on the packet behind it is the eighth in doubt and finds no place, which is finding 35."""
    control(lose_all("was", k)[0] == k + 1, "the RTL with the finding passes")
    assert lose_all("new", k) == (0, k >= 5)


# ------------------------------------------------------------------ P13 and S42: a packet that comes twice
@pytest.mark.parametrize("b", ["complete", "same outages"])
def test_a_second_copy(b):
    n = compare("new", "copy", P, 130, LINE_B[b])
    control(n["put off"] > 20, n)
    assert n["misses more"] == 0


def test_a_second_copy_next_to_a_dead_line():
    """Finding 42"""
    control(compare("was", "copy", P, 130, LINE_B["dead"])["misses more"] > 0, "the RTL with the finding passes")
    n = compare("new", "copy", P, 130, LINE_B["dead"])
    control(n["put off"] > 20 and n["missing before"] == 0, n)
    assert n["misses more"] == n["missing"] == 0


# ------------------------------------------------------------------ P11, P12 and S41: losses only
def test_losses_only():
    n = compare("new", "random")
    control(n["put off"] > 5 * SEEDS and n["on both lines"] > 100 * SEEDS, n)
    assert n["missing, up to 7 put off"] == n["extra, altered or not accounted"] == n["overflow"] == 0


def test_losses_only_nothing_is_late():
    """Finding 41, P12.  For the regular seeds; others: see the head."""
    n, was = compare("new", "random"), compare("was", "random")
    control(n["on both lines"] > 100 * SEEDS and was["later than the wait"] > 0, (n, was))
    assert n["later than the wait"] <= (0 if (FIRST, SEEDS) == (1, 24) else was["later than the wait"] // 2)
    assert n["latest"] <= 3 * HOLD


def order(build, a, b, pause=20000):
    """Packets of one message, `pause` cycles from start to start, cfg_ab_hold 40.  Packet 4 are 128 messages that both lines lose, packet 5 is an offer that the trigger buys.
    First beat of the order, cycles behind the start of packet 5."""
    out = run(build, "play", 40, pause, 0, 0, "A" * 131 + "W" + "A" * 20, "1,1,1,128,1,1", a, b, tool="twins")
    r = {k: int(v) for k, v in (x.split("=") for x in out.splitlines()[0].split())}
    control(r["missing"] == r["extra"] == r["altered"] == r["cnt_ovf"] == 0 and r["order"] > 4 * pause, r)
    return r["order"] - 4 * pause


def test_the_order_leaves_without_a_packet_that_waits():
    """The same outage on both lines, and before the change also with one packet of line A in the middle of it."""
    late = order("new", "1...11", "1...11"), order("before", "1...11", "1...11"), order("before", "1.1.11", "1...11")
    print("\norder:", late)
    assert max(late) < 40 + 60


@pytest.mark.parametrize("pause", [2000, 20000])
def test_the_order_behind_a_packet_that_waits(pause):
    """Finding 41.  The other way round as well, since the arbiter is not symmetrical"""
    was, late = order("was", "1.1.11", "1...11", pause), [order("new", *lines, pause) for lines in (("1.1.11", "1...11"), ("1...11", "1.1.11"))]
    print("\norder:", was, late)
    control(pause <= was < pause + 100, was)
    assert max(late) <= 80


# ------------------------------------------------------------------ the idea for 40 and 42 (idea.py)
def test_idea():
    """On the RTL of 0146eb7.  Packets that wait survive a low number and a copy.  The newest one is lost, for a copy too, so it is only a part of the answer.  Nowhere does it miss more than the RTL without it."""
    assert [lose_all("idea", k)[0] for k in range(1, 5)] == [1] * 4                # from 5 on one more packet finds no tag: 8 are in doubt
    for what, b in (("lie", "complete"), ("lie", "dead"), ("lie", "same outages"), ("copy", "complete"), ("copy", "dead"), ("copy", "same outages")):
        idea, was, new = (compare(x, what, P, 130, LINE_B[b]) for x in ("idea", "was", "new"))
        assert idea["missing"] <= was["missing"] and idea["extra, altered or not accounted"] <= was["extra, altered or not accounted"], (what, b)
        assert new["missing"] <= idea["missing"], (what, b)                    # what was built does more
    assert compare("idea", "random")["missing"] == 0

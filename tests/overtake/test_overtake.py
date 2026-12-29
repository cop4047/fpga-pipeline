"""Two receive lines after the second witness (b1c2464): what if packets overtake each other on a line?

Every number is right here, nothing is damaged and nothing comes twice: packets are only lost, or arrive behind one that was sent after them.  docs/AUDIT.md has named this as not covered since findings
33 to 37.  The RTL's own promise is the head of rtl/mdp_itch_top.sv: "The first intact copy of every message is used, and what one line loses the other one brings."

Fixed before the first run.  A packet is "late" on a line if one that was sent after it has arrived there in front of it, else "punctual".  cfg_ab_hold is longer than any delay in these histories, and
at the end each line sends two heartbeats.
  P6  line B brings everything in order: nothing is missing, whatever line A does
  P7  a packet that is punctual on at least one line is used.  (For a late one there is no promise: the expected number of a line never goes back, and that was so before the change)
  P8  nothing is used twice, out of order or altered, and messages used + cnt_ab_lost = messages sent
Suspicion, from reading mdp_itch_frame.sv:
  S39 P7 fails.  Q overtakes P: Q is in doubt, then P starts exactly where the line has got to, and Q counts as contradicted (w_no) although both are right.  If the line has lost the packet in front of P
      as well, P is in doubt too, in front of the end of Q, so only an exact fit confirms it; the packet behind Q does not fit, and both are thrown away.  Refuted if P7 holds.
      It is no matter of the change if the RTL before it (93a0798) misses punctual packets as well
Also counted, no promise: histories in which the new RTL misses more than the old one, and the other way round; cnt_ab_wrong_a/b, which should stay 0 because no number is wrong.

What came out, all of it [simulation, RTL of b1c2464]: P6 and P8 hold.  S39 as suspected, and wider: it needs no lost packet at all, if each line has another pair the wrong way round (NO_LOSS below).  The RTL
before the change never misses a punctual packet, but it never uses a late one, which the new one sometimes does; so both directions are counted.  Nothing above was changed after the first run.
test_bug_* are strict xfails, open findings of docs/AUDIT.md: green while the bug is there, red once it is fixed.  "idea" is the RTL of b1c2464 ("was") with the change of idea.py:
the framer has changed since (docs/FIXES.md, 13 and 14), so the change does not fit it any more, and the idea is compared with the RTL that it was written for.  Finding 39 is still open.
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
SIZES = [4, 5] if os.environ.get("LONG") else [4]
HISTORIES = {4: 65 * 65 * 6, 5: 326 * 326 * 6}                                  # every subset of the packets in every order, on each line, at six timings
MIXES = [(20, 0), (20, 20), (100, 100)]                                         # one packet in so many is late, a burst of losses starts at one in so many
bug = pytest.mark.xfail(strict=True, raises=AssertionError, reason="docs/AUDIT.md, 39: a packet that has overtaken another one is taken for one with a wrong number and thrown away")


def control(ok, what):
    """Something that has to hold for the case to mean anything.  Not an AssertionError, so it never passes for the bug."""
    if not ok:
        raise RuntimeError(f"the case itself is wrong: {what}")


def run(build, *args):
    p = subprocess.run([os.path.join(HERE, "build", build, "overtake"), *map(str, args)], capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"{build} {args}: exit code {p.returncode}\n{p.stdout[-800:]}\n{p.stderr[-800:]}")
    return [line for line in p.stdout.splitlines() if line.startswith("H ")]


def fields(line):
    history, missing, bad, wrong = line[2:].split(" | ")
    m, p, n = missing.split()
    return history, int(m, 16), int(p, 16), int(n), bad, wrong


def arrivals(history):
    return [[int(x) for x in s.split(",") if x != "0"] for s in history.split()[3:]]


@lru_cache(None)
def compare(build, *args):
    """The same histories on `build` (called new here) and on the RTL before the change, counted.  examples: the first history of each kind with the most arrivals."""
    cases = [("random", s, *args[1:]) for s in range(FIRST, FIRST + SEEDS)] if args[0] == "random" else [(*args, i, SHARDS) for i in range(SHARDS)]
    n, example = Counter(), {}

    def add(what, history, by=1):
        n[what] += by
        cost = -sum(map(len, arrivals(history)))
        if what not in example or cost < example[what][0]:
            example[what] = cost, history

    with ThreadPoolExecutor(J) as pool:
        for new, old in zip(pool.map(lambda c: run(build, *c), cases), pool.map(lambda c: run("old", *c), cases)):
            control(len(new) == len(old) > 0, args)
            for a, b in zip(new, old):
                history, miss_n, punct_n, k_n, bad_n, wrong = fields(a)
                h_old, miss_o, punct_o, k_o, bad_o, _ = fields(b)
                control(history == h_old, history)
                n["histories"] += 1
                n["messages missing, new"] += k_n
                n["messages missing, old"] += k_o
                for name, bad in (("new", bad_n), ("old", bad_o)):
                    for what, v in zip(("extra", "altered", "not accounted", "overflow"), bad.split()):
                        if v != "0":
                            add(f"{what}, {name}", history)
                if punct_n:
                    add("punctual one missing, new", history)
                    if all(len(on) == len(history.split()[2].split(",")) for on in arrivals(history)):
                        add("punctual one missing, new, and no line has lost anything", history)
                    if any(on[on.index(p) + 1:][:1] > [p] or on[-1] == p for on in arrivals(history) for p in on if punct_n >> (p - 1) & 1 and p > max(on[:on.index(p)], default=0)):
                        add("missing without a late one right behind it", history)
                if punct_o:
                    add("punctual one missing, old", history)
                if miss_n & ~miss_o:
                    add("only new misses something", history)
                if miss_o & ~miss_n:
                    add("only old misses something", history)
                if k_n > k_o:
                    add("new misses more", history)
                if k_n < k_o:
                    add("old misses more", history)
                if wrong != "0 0":
                    add("cnt_ab_wrong is not 0", history)
    print(f"\n{build} {args}")
    for k, v in sorted(n.items()):
        print(f"  {k}: {v}" + (f"   ({example[k][1]})" if k in example and len(example[k][1]) < 60 else ""))
    return n


def clean(n):
    return not any(n[f"{what}, {name}"] for what in ("extra", "altered", "overflow") for name in ("new", "old")) and n["not accounted, new"] == 0


# ------------------------------------------------------------------ what holds
@pytest.mark.parametrize("packets", [4, 5])
def test_line_b_is_perfect(packets):
    """P6"""
    n = compare("new", "every", packets, 1)
    control(n["histories"] == {4: 65, 5: 326}[packets] * 6, n)
    assert clean(n) and n["messages missing, new"] == 0


@pytest.mark.parametrize("packets", SIZES)
def test_nothing_twice_or_altered(packets):
    """P8, and P7 for the RTL before the change.  What is missing without need has always been overtaken by itself: a late packet comes right behind it."""
    n = compare("new", "every", packets, 0)
    control(n["histories"] == HISTORIES[packets], n)
    assert clean(n) and n["punctual one missing, old"] == 0 and n["missing without a late one right behind it"] == 0


@pytest.mark.parametrize("late, lose", MIXES)
def test_random(late, lose):
    n = compare("new", "random", 150, late, lose)
    assert clean(n) and n["punctual one missing, old"] == 0


def test_random_without_late_ones():
    """The control: losses only, and both designs are right."""
    n = compare("new", "random", 150, 0, 20)
    assert clean(n) and n["messages missing, new"] == n["messages missing, old"] == n["cnt_ab_wrong is not 0"] == 0


@pytest.mark.parametrize("args", [("every", 4, 1), ("every", 5, 1), ("random", 150, 0, 20)], ids=str)
def test_the_idea_does_no_harm(args):
    """Next to a perfect line B, and with losses only."""
    n = compare("idea", *args)
    assert clean(n) and n["messages missing, new"] == 0


@pytest.mark.parametrize("args", [("every", 4, 0), *(("random", 150, *m) for m in MIXES)], ids=str)
def test_the_idea_helps(args):
    n = compare("idea", *args)
    was = compare("was", *args)
    if args[0] == "every":                                                     # here the RTL without the idea makes up for much with late packets that it uses
        assert clean(n) and n["punctual one missing, new"] < was["punctual one missing, new"] / 2
    else:
        assert clean(n) and n["messages missing, new"] < was["messages missing, new"]


# ------------------------------------------------------------------ 39
def used(build, *history):
    out = subprocess.run([os.path.join(HERE, "build", build, "overtake"), "play", *map(str, history)], capture_output=True, text=True, check=True).stdout.splitlines()
    return [int(w.split("@")[0]) for w in out[1].split()[1:]]


# Line A brings everything, but packet 3 in front of packet 2.  Line B loses packet 3 and nothing else.
SHORTEST = 120, 25, "1,1,1,1", "1,3,2,4", "1,2,4"
# Nothing is lost at all: each line brings all five, with one pair the wrong way round.
NO_LOSS = 120, 25, "1,1,1,1,1", "1,2,4,3,5", "1,2,3,5,4"
# Line A loses packet 2 as well, in front of the pair.  Line B loses packet 4: A has brought it, and before 3.
LOSS_IN_FRONT = 120, 25, "1,1,1,1,1", "1,4,3,5", "1,2,3,5"


def test_the_rtl_before_the_change_and_the_idea():
    for build in ("old", "idea"):
        assert used(build, *SHORTEST) == [1, 2, 3, 4] and used(build, *NO_LOSS) == [1, 2, 3, 4, 5]
    assert used("old", *LOSS_IN_FRONT) == [1, 2, 3, 4, 5] and used("idea", *LOSS_IN_FRONT) == [1, 2, 3, 5]      # the idea does not help here


@bug
@pytest.mark.parametrize("history", [SHORTEST, NO_LOSS, LOSS_IN_FRONT], ids=["shortest", "no_loss", "loss_in_front"])
def test_bug_single_cases(history):
    assert used("new", *history) == list(range(1, len(history[2].split(",")) + 1))


@bug
@pytest.mark.parametrize("packets", SIZES)
def test_bug_a_punctual_packet_is_thrown_away(packets):
    """P7"""
    assert compare("new", "every", packets, 0)["punctual one missing, new"] == 0


@bug
@pytest.mark.parametrize("late, lose", MIXES)
def test_bug_random(late, lose):
    assert compare("new", "random", 150, late, lose)["punctual one missing, new"] == 0


@bug
def test_bug_right_numbers_count_as_wrong():
    """Line A brings everything, one packet late; line B is perfect.  "intact packets of line A that were not used, because the next one contradicted their number" """
    assert compare("new", "every", 4, 1)["cnt_ab_wrong is not 0"] == 0

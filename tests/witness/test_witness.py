"""Two receive lines after the second witness (b1c2464, docs/FIXES.md, section 12): which short histories of the two lines cost a message that arrived?

The RTL's own promise is the head of rtl/mdp_itch_top.sv: "The first intact copy of every message is used, and what one line loses the other one brings."  The author's tests are single cases and
random traffic; tests/lines/lines.cpp leaves out, in its regular run, every wrong number that a loss behind it seems to confirm.  Here every history of a few packets is played.

Fixed before the first run.  "Intact" is what the MAC passes, "lie" is an intact packet of line A with a wrong number, "hole" is a run of packets with messages that a line does not bring.
The lines are always less than cfg_ab_hold apart, and at the end each line that lives sends two heartbeats.
  P1  losses only, no lie: every message that came on at least one line reaches the book once, in order, with its own bytes.  used + cnt_ab_lost = sent, cnt_ab_wrong_a/b = 0,
      cnt_ab_miss_a/b = number of holes of each line, cnt_gap = 0 exactly if nothing was lost.  Also if line B is dead from the start, then without its heartbeats
  P2  the same with intact packets that come twice in a row on a line, apart from cnt_ab_wrong and cnt_ab_miss (no document says what a repeat does to them)
  P3  one lie, line B perfect: nothing that line B brings is missing, repeated or altered.  This is target 1 of section 12 without its condition that line A loses nothing else
Suspicions, from reading, and what refutes them:
  S33 P3 fails if line A loses at least k messages right behind a packet whose number is k too high: the next packet then starts behind the lie and confirms it.  Refuted if no history does harm,
      or if one does that is not of this kind (then the cause is another one)
  S34 P2 fails: a repeat of the packet in doubt contradicts it (w_no), and the copy is only confirmed by a packet exactly behind it.  With a loss there both copies are thrown away.
      Refuted if P2 holds
  S35 P1 fails if more than 7 packets in doubt wait on one line: the next one gets no tag and is not used, although the hold FIFO has room.  Refuted if nothing is missing with cnt_ovf = 0 and
      line B less than cfg_ab_hold behind
  S36 a line that is ahead waits longer than cfg_ab_hold if every packet of the other one has a wrong number of its own: each new word in doubt starts the wait again.  Refuted if a message
      leaves no later than cfg_ab_hold + 200 cycles after it became certain
Also counted, no promise: the same histories with the RTL before the change (93a0798), and lies while line B loses packets too.  A history in which the new RTL loses more than the old one is reported.

What came out, all of it [simulation, RTL of b1c2464]: P1 holds.  S33 to S36 as suspected, but S33 was too narrow: a number that is too low, with a loss in front of it, does the same harm.  S37 was found by
accident, by the first history that was played for S36, and has no criterion from before the first run:
  S37 two wrong numbers in a row that have nothing to do with each other are taken for two witnesses if the second one is larger.  The RTL before the change asked for less than 128 between them.
      Fixed on 2026-12-29 (docs/FIXES.md, 13): these tests guard it now, and `wide` plays P1 with outages of 128 messages and more, which the fix could have broken
S36 is fixed as well since 2026-12-29 (docs/FIXES.md, 14): a word in doubt behind the other line's certain one does not start the wait again.
Corrected after the first runs, all in the bench: it stopped too early where the waits for several holes add up; its book was smaller than the design allows (no number changed); and more traffic for planted
faults that had passed: many lies in one run, a late copy, lies while line B loses packets, the time that two witnesses take.
test_bug_* are strict xfails, open findings of docs/AUDIT.md: green while the bug is there, red once it is fixed.
LONG=1 plays the larger enumerations as well.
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


def bug(number, why):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=f"docs/AUDIT.md, {number}: {why}")


def control(ok, what):
    """Something that has to hold for the case to mean anything.  Not an AssertionError, so it never passes for the bug."""
    if not ok:
        raise RuntimeError(f"the case itself is wrong: {what}")


def run(build, *args):
    p = subprocess.run([os.path.join(HERE, "build", build, "witness"), *map(str, args)], capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"{build} {args}: exit code {p.returncode}\n{p.stdout[-800:]}\n{p.stderr[-800:]}")
    return p.stdout


@lru_cache(None)
def every(build, *args):
    """All shards of an enumeration, or all seeds of the random histories, added up."""
    cases = [(args[0], s, *args[1:]) for s in range(FIRST, FIRST + SEEDS)] if args[0] in ("random", "liar") else [(*args, i, SHARDS) for i in range(SHARDS)]
    n, example = Counter(), {}
    with ThreadPoolExecutor(J) as pool:
        for out in pool.map(lambda c: run(build, *c), cases):
            for line in out.splitlines():
                what, _, history = line.removeprefix("COUNT ").partition(" | ")
                k, v = what.split("=")
                n[k] += int(v)
                if history:
                    example.setdefault(k, history)
    print(f"\n{build} {' '.join(map(str, args))}: " + ", ".join(f"{k} {v}" + (f" ({example[k]})" if k in example else "") for k, v in sorted(n.items())))
    control(n["histories"] > 1000 and not n["overflow"], n)
    return n


def two_witnesses(build="new"):
    """Both lines lose message 5.  Cycles from the end of line B's copy of message 6, the second witness, until 6 is used.  The next packet comes 400 cycles later."""
    r = play(build, 600, 400, 20, [1] * 12, "1111.1111111", "1111.1111111")
    return r["at"][6] - r["end_b"][5]


def play(build, hold, gap, lag, sizes, a, b, *lies):
    first, used, gone, end_a, end_b = run(build, "play", hold, gap, lag, ",".join(map(str, sizes)), a, b, *lies).splitlines()
    r = {k: int(v) for k, v in (w.split("=") for w in first.split())}
    r["at"] = {int(n): int(c) for n, c in (w.split("@") for w in used.split()[1:])}
    r["gone"] = [*map(int, gone.split()[1:])]
    r["end_a"] = [*map(int, end_a.split()[1:])]
    r["end_b"] = [*map(int, end_b.split()[1:])]
    control(r["cnt_ovf"] == 0, r)
    return r


# what a history without a lie may show, whatever else is counted
FINE = {"histories", "due", "holes", "lost_on_both", "big_losses"}


# ------------------------------------------------------------------ P1: losses only
@pytest.mark.parametrize("args", [("loss", 5, 2, 0), ("loss", 6, 1, 0) if os.environ.get("LONG") else ("loss", 4, 1, 0), ("random", 250, 0)], ids=str)
def test_losses(args):
    n = every("new", *args)
    control(n["holes"] > 10000 and n["lost_on_both"] > 10000, n)
    assert set(n) <= FINE, n


@pytest.mark.parametrize("big", [127, 128, 130])
def test_long_outages(big):
    """Outages of 127, 128 and 130 messages on both lines, as many as fit: a packet between two of them is used, also if line B is dead."""
    n = every("new", "wide", 5 if os.environ.get("LONG") or big == 130 else 4, 2, big)
    control(n["big_losses"] > 10000 and n["holes"] > 10000, n)
    assert set(n) <= FINE, n


def test_the_second_line_is_the_second_witness():
    assert 0 < two_witnesses() < 20


def test_a_copy_that_comes_late():
    """Line B is dead, line A loses 2 and 4, and behind 5 comes a late copy of 3: it is old and contradicts nobody."""
    assert play("new", 60, 40, 0, [1] * 12, "1.1.r1111111", "dead")["missing"] == 0


@pytest.mark.parametrize("args", [(40, 4, -20, [2] * 4, "1111", "1.11"), (60, 4, -50, [2] * 5, "11111", "1..11")], ids=["same number, other text", "behind a lie in doubt"])
def test_a_lie_while_line_b_is_in_doubt(args):
    """Line B has lost packets, line A lies about one of them, and the next packet of line A gives it away a few cycles later."""
    r = play("new", *args, "A:1:2")
    assert (r["missing"], r["extra"], r["altered"], r["wrong_a"]) == (0, 0, 0, 1)


def test_lies_that_nothing_confirms():
    """Many of them in one run, so every tag is used again."""
    n = every("new", "liar", 250)
    control(n["lies"] > 10 * n["histories"] / 4, n)
    assert n["harm"] == n["wrong_counted"] == 0


# ------------------------------------------------------------------ 34: a packet that comes twice
def test_repeats_with_the_rtl_before():
    n = every("old", "loss", 4, 2, 1)
    assert n["missing_histories"] == n["extra"] == n["altered"] == 0


@bug(34, "a repeat of the packet in doubt contradicts it, and behind another loss both copies are thrown away")
@pytest.mark.parametrize("args", [("loss", 4, 2, 1), ("random", 250, 1)], ids=str)
def test_bug_repeats(args):
    n = every("new", *args)
    control(n["extra"] == n["altered"] == n["not_accounted"] == 0, n)
    assert n["missing_histories"] == 0


# ------------------------------------------------------------------ 33: one lie, line B perfect
LIE = ("lie", 5 if os.environ.get("LONG") else 4, 2, 0)


def test_one_lie_does_no_harm_unless_a_loss_confirms_it():
    n = every("new", *LIE)
    control(n["confirmed"] > 1000, n)
    assert n["harm_of_another_kind"] == 0
    assert n["harm"] < every("old", *LIE)["harm"] / 50                          # the change is worth it all the same


@bug(33, "a wrong number is believed if the same line loses the right packet next to it, and no counter shows it")
def test_bug_one_lie_and_a_loss():
    assert every("new", *LIE)["harm"] == 0


# ------------------------------------------------------------------ 37: two lies in a row, line B perfect
@pytest.mark.parametrize("k", [1000, 10**12])
def test_two_wrong_numbers_with_the_rtl_before(k):
    assert play_pair("old", k, 5 * k)["missing"] == 0


def play_pair(build, k1, k2):
    return play(build, 600, 700, 30, [1] * 20, "1" * 20, "1" * 20, f"A:3:{k1}", f"A:4:{k2}")


@pytest.mark.parametrize("k1, k2", [(5000, 1000), (1000, 999)])
def test_two_wrong_numbers_that_go_down(k1, k2):
    assert play_pair("new", k1, k2)["missing"] == 0


@pytest.mark.parametrize("k, times", [(1000, 5), (10**12, 5), (10**12, 2)])
def test_two_wrong_numbers_that_go_up(k, times):
    r = play_pair("new", k, times * k)
    control(r["sent"] == r["due"] == 20, r)
    assert (r["missing"], r["extra"], r["altered"], r["wrong_a"], r["cnt_ab_lost"]) == (0, 0, 0, 2, 0)


def test_flipped_bits():
    """One flipped bit in each number, all pairs.  70 still do harm: the two numbers fit each other to within 128."""
    new, old = every("new", "bits"), every("old", "bits")
    assert new["silent_until_a_reset"] <= old["silent_until_a_reset"]
    assert new["harm"] <= 70


def test_two_wrong_numbers_of_every_kind():
    """Distances of -6 to 2^63, packets with and without messages.  Harm only where line A alone looks right: the second number fits behind the first one to within 128, or goes on where the line was."""
    n = every("new", "two")
    control(n["histories"] > 40000 and n["harm_they_fit"] > 0, n)
    assert n["harm_otherwise"] == 0, n


@pytest.mark.parametrize("k1, k2", [(1, 2**62), (2, 1000), (1, 2**63 - 1)])
@pytest.mark.parametrize("gap, lag", [(4, 30), (4, 200), (60, 200), (700, 200)])
def test_a_small_mistake_and_a_large_one(k1, k2, gap, lag):
    """The first number is only a little too high.  That shows in the messages of the second packet: they came, so the third one cannot start right behind the first."""
    r = play("new", 600, gap, lag, [2] * 10, "1" * 10, "1" * 10, f"A:4:{k1}", f"A:5:{k2}")
    control(r["sent"] == r["due"] == 20, r)
    assert (r["missing"], r["extra"], r["altered"], r["wrong_a"], r["cnt_ab_lost"]) == (0, 0, 0, 2, 0)


def test_the_line_is_of_use_again_behind_two_lies():
    """Line B loses packet 9, a while after the two wrong numbers on line A: line A has it."""
    r = play("new", 600, 400, 20, [1] * 12, "1" * 12, "11111111.111", "A:3:1000", "A:4:5000")
    assert (r["missing"], r["extra"], r["altered"], r["wrong_a"], r["cnt_ab_lost"]) == (0, 0, 0, 2, 0)


# ------------------------------------------------------------------ 35: more than 7 packets in doubt
HALF = "1." * 11 + "11"                                                          # line A loses every second packet


def half(build, lag, lost):
    r = play(build, 600, 4, lag, [1] * 24, HALF, "1" * (lost - 1) + "." + "1" * (24 - lost))
    control(r["due"] == r["sent"], r)
    return r


@pytest.mark.parametrize("build, lag", [("old", 400), ("new", 200)])
def test_half_of_line_a_is_lost(build, lag):
    assert [half(build, lag, n)["gone"] for n in range(3, 24, 2)] == [[]] * 11


@bug(35, "the eighth packet in doubt finds no tag and is not used, with room in the queue and line B less than cfg_ab_hold behind")
def test_bug_more_than_seven_in_doubt():
    assert [half("new", 400, n)["gone"] for n in range(3, 24, 2)] == [[]] * 11


# ------------------------------------------------------------------ 36: how long a line that is ahead waits
def wait(build, lies):
    """Line A loses message 3; message 4 is certain when 5 has come.  Cycles from there until it is used."""
    r = play(build, 600, 400, 0, [1] * 20, "11." + "1" * 17, "1" * 20, *(f"B:{i}:{1000 - 30 * i}" for i in range(20) if lies))
    control(lies or r["at"][3], r)
    return r["at"][4] - r["end_a"][4], r


def test_the_wait_with_the_rtl_before():
    w, r = wait("old", True)
    assert w <= 600 + 200 and r["missing"] == 0


def test_the_wait_does_not_start_again():
    """Finding 36: 6,807 cycles with the RTL of b1c2464"""
    w, r = wait("new", True)
    control(r["missing"] == 0, r)
    assert w <= 600 + 200, w

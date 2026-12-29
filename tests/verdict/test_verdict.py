"""One receive line of two, RTL of 0146eb7: which packets are believed?  The framer (WITNESS = 1) and mdp_ab_trust alone, no arbiter.  formal/README.md says that this rule is "tested, not proved".

Here every short history is played, with 2^FAR_W = 4 in place of 128 so that all distances of the rule fit into it, and random ones at the size that is built.  "Before" is b1c2464.

Fixed before the first run:
  P14 behind every packet of every history (numbers 1 to 14 and 2^63, 0 to 2 messages, 4 packets; 5 with LONG=1) the RTL has given the verdicts that the text of the rule asks for, and has handed over the messages
      with the numbers that it asks for.  The text: docs/ITCH50.md in the version of the fix, and the head of "sequence tracking" in mdp_itch_frame.sv
  P15 the same for random histories of 12 packets with 2^FAR_W = 128, with and without pauses, and with more packets in doubt than there are places
  P16 packets are only lost, whatever the length of the outages: no packet that arrived is thrown away
  P17 two wrong numbers, and outages: no wrong number is believed in a history in which the RTL before the fix believed none
  P18 two wrong numbers on a line that loses nothing: one is believed only if the second one starts at the end of the first one or fewer than 2^FAR_W behind it
Suspicions, from reading mdp_itch_frame.sv:
  S43 one packet that arrives one place too late, next to an outage of 2^FAR_W messages or more, throws away more than one packet that arrived in time (findings 39 and 40 together; no wrong number and no copy
      is needed).  Refuted if every history with one late packet and any outages loses at most one packet more than with the RTL before the fix
  S44 since_q stops at 2^FAR_W, so with that many messages in between a number that is contradicted by them is put off instead.  The text does not say so.  Refuted if P14 holds without an exception for it

What came out, all of it [simulation, RTL of 0146eb7]: P14, P15 and P16 hold.  P17 fails (finding 43), and nobody had suspected it: the place where the line stands stays behind while packets wait.
First taken for one case, a number that is exactly that place; LONG=1 showed a second one, with two wrong numbers, and that the idea does not cure all of those.  S43 as suspected (finding 44).  S44 as suspected: test_the_count_stops.
P18 was too narrow: a number that points at the place where the line has got to is believed as well, because then the line alone looks right.  It is so before the fix too, so this is only counted.
Found by the comparison: a repeat that arrives while no place is free counts as a packet that was not used (finding 45).
Corrected after the first run, in the reference: with no place free, a packet that starts in front of where the line has got to is ignored; the text does not say what it does to the packet in doubt.  And the
limit of S44 had been in it from the start, which would have hidden S44: now STRICT=1 plays the text and without it the comment in the RTL.  No promise was changed.
test_bug_* are strict xfails, open findings of docs/AUDIT.md: green while the bug is there, red once it is fixed.

Fixed on 2026-12-29 (docs/FIXES.md, 14): findings 43 and 44.  Their tests guard the fix now, and the reference in verdict.cpp has the rule of that fix.  What changed in the tests, and why:
  * P17 holds for one wrong number.  With two it still fails, now for another reason (test_two_wrong_numbers_against_before): the packet in front of those that wait is not proof enough to throw them away, so one of
    them that is wrong can still be confirmed.  Less often than before the fix of finding 37, a little more often than with 0146eb7
  * the whole design: a late packet next to a line B that has only the later part costs its own 2 messages, before the fix of finding 37 none.  With 0146eb7 it was 4
"""
import os
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
J = int(os.environ.get("J", "8"))
LONG = bool(os.environ.get("LONG"))
FIRST, SEEDS = int(os.environ.get("FIRST", "1")), int(os.environ.get("SEEDS", "16"))
FAR = 4                                                                        # 2^FAR_W of the builds that end in 2
SHARDS = 16


def bug(number, why):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=f"docs/AUDIT.md, {number}: {why}")


def control(ok, what):
    """Something that has to hold for the case to mean anything.  Not an AssertionError, so it never passes for the bug."""
    if not ok:
        raise RuntimeError(f"the case itself is wrong: {what}")


def run(tool, *args, strict=False):
    env = {k: v for k, v in os.environ.items() if k != "STRICT"} | ({"STRICT": "1"} if strict else {})
    p = subprocess.run([os.path.join(HERE, "build", tool), *map(str, args)], capture_output=True, text=True, env=env)
    if p.returncode:
        raise RuntimeError(f"{tool} {args}: exit code {p.returncode}\n{p.stdout[-800:]}\n{p.stderr[-800:]}")
    return p.stdout


def several(tool, cases, strict=False):
    with ThreadPoolExecutor(J) as pool:
        return list(pool.map(lambda c: run(tool, *c, strict=strict), cases))


def against_the_rule(tool, cases, strict=False):
    n, kinds = Counter(), {}
    for out in several(tool, cases, strict):
        for line in out.splitlines():
            if line.startswith("D "):
                k, why, history = (x.strip() for x in line[2:].split("|"))
                n[why] += int(k)
                kinds.setdefault(why, history)
            else:
                n.update({k: int(v) for k, v in (x.split("=") for x in line.split()[1:])})
    print(f"\n{tool} {cases[0]} ...: {dict(n)} {kinds}")
    return n


# ------------------------------------------------------------------ P14, P15 and S44: RTL and reference
def test_every_short_history():
    p = 5 if LONG else 4
    n = against_the_rule("new2/verdict", [("rule", p, 14, i, SHARDS) for i in range(SHARDS)])
    control(n["steps"] == sum(45**k for k in range(1, p + 1)) and min(n[k] for k in ("sure", "open", "right", "wrong", "dropped", "waiting")) > 10000, n)
    assert n["differ"] == 0


@pytest.mark.parametrize("far_w", [2, 7])
def test_random_histories(far_w):
    n = against_the_rule(f"new{far_w}/verdict", [("random", s, 20000) for s in range(FIRST, FIRST + SEEDS)])
    control(n["waiting"] > 1000 * SEEDS and n["dropped"] > 1000 * SEEDS, n)
    assert n["differ"] == 0


def test_the_count_stops():
    """S44.  docs/ITCH50.md: "a later packet that starts closer behind the one in doubt than there have been messages since contradicts it".  The RTL counts no further than 2^FAR_W, so with more messages in between
    a packet that starts 2^FAR_W or more behind only puts the one in doubt off.  It takes 129 messages under wrong numbers, two packets at least.  Not the text, but the comment in the RTL ("stops at 2^FAR_W")."""
    n = against_the_rule("new2/verdict", [("random", s, 20000) for s in range(FIRST, FIRST + SEEDS)], strict=True)
    assert n["differ"] > 0                                                     # all of it is this: test_random_histories plays the same ones with the limit, without a difference
    history = "2:2", "w:100", "w:100", "154:2"                                  # 200 messages have been here since, but 154 is only 150 behind
    assert run("new7/verdict", "play", *history).strip().splitlines()[-1].count("packet") == 0
    assert "packet 1 is open, not wrong" in run("new7/verdict", "play", *history, strict=True)


# ------------------------------------------------------------------ P16 to P18: the feed is known, so it is known what is wrong
@lru_cache(None)
def truth(tool, packets, wrong, late):
    """{history: (lost, verdicts, wrong numbers believed, right ones not used)}, only those with one of the two; and the number of all."""
    bad, n = {}, Counter()
    for out in several(f"{tool}/verdict", [("truth", packets, 6, wrong, late, i, SHARDS) for i in range(SHARDS)]):
        for line in out.splitlines():
            if line.startswith("H "):
                h, lost, verdicts, counts = (x.strip() for x in line[2:].split("|"))
                bad[h] = (int(lost), verdicts, *map(int, counts.split()))
            else:
                n.update({k: int(v) for k, v in (x.split("=") for x in line.split()[1:])})
    return bad, n


def packets_of(history):
    """[(true number, number it says)]"""
    return [tuple(map(int, (x.split(">") * 2)[:2])) for x in history.split()]


NOTHING = (0, "", 0, 0)
P = 6 if LONG else 5


@pytest.mark.parametrize("packets", range(1, 9))
def test_losses_only(packets):
    bad, n = truth("new2", packets, 0, 0)
    control(n["histories"] == 3**packets, n)
    assert not bad


def believed_more_often(tool, wrong):
    (new, n), (before, m) = truth(tool, P, wrong, 0), truth("before2", P, wrong, 0)
    more = {h: x for h, x in new.items() if x[2] > before.get(h, NOTHING)[2]}
    print(f"\n{wrong} wrong: {tool} {dict(n)} before {dict(m)}; believed more often in {len(more)}, less often in {sum(x[2] > new.get(h, NOTHING)[2] for h, x in before.items())}: {sorted(more, key=len)[:3]}")
    control(n["histories"] == m["histories"] > 10000 and m["believed"] > 0, n)
    others = []
    for h, (_, verdicts, _, _) in more.items():
        p, at = packets_of(h), 1
        for i, (true, says) in enumerate(p):
            if true != says and verdicts[i] == "S" and says == at and "W" in verdicts[:i]:
                break
            if verdicts[i] in "SR":                                            # R in front of such a packet: confirmed before it came, since it decides about everything that is open
                at = max(at, says + 2)
        else:
            others.append(h)
    print(f"    {len(others)} of them do not say exactly where the line stood: {sorted(others, key=len)[:2]}")      # a number between there and the packets that wait, confirmed later
    return more, others, n, m


def test_one_wrong_number_is_not_believed_more_often():
    """P17, finding 43.  With 0146eb7 the same comparison finds the histories in which a number says the place where the line stood in front of its outages."""
    more, others, *_ = believed_more_often("was2", 1)
    control(more and not others, others[:3])
    assert not believed_more_often("new2", 1)[0]


def test_two_wrong_numbers_against_before():
    """P17 with two of them does not hold: a packet that waits under a wrong number is not thrown away any more because of one packet in front of it, and a later one can confirm it.  So this counts: for each
    history that is worse than before the fix of finding 37 at least ten are better, fewer wrong numbers are believed than before it, and fewer right packets are thrown away than with 0146eb7."""
    more, _, n, m = believed_more_often("new2", 2)
    was = truth("was2", P, 2, 0)[1]
    less = sum(x[2] > truth("new2", P, 2, 0)[0].get(h, NOTHING)[2] for h, x in truth("before2", P, 2, 0)[0].items())
    print(f"    with 0146eb7: {dict(was)}")
    assert len(more) * 10 <= less and n["believed"] < m["believed"] and n["killed"] < was["killed"]


def test_two_wrong_numbers_without_a_loss():
    """P18, with what it had left out: the second number fits the first one, or a wrong number is the one that is due, so that the line alone looks right.  The same histories as before the fix."""
    kinds = {}
    for tool in ("new2", "before2"):
        bad, _ = truth(tool, P, 2, 0)
        kinds[tool] = Counter()
        for h, (lost, verdicts, believed, _) in bad.items():
            if lost or not believed:
                continue
            p = packets_of(h)
            x, y = (i for i, (true, says) in enumerate(p) if true != says)
            kinds[tool]["fits" if y == x + 1 and 0 <= p[y][1] - p[x][1] - 2 < FAR else "does not fit"] += 1
    print("\n", kinds)
    assert 0 < kinds["new2"]["fits"] and kinds["new2"].total() <= kinds["before2"].total()


def test_one_late_packet():
    """Finding 44: S43 is refuted now."""
    (new, n), (before, m) = truth("new2", P + 1, 0, 1), truth("before2", P + 1, 0, 1)
    more = {h: x for h, x in new.items() if x[3] > before.get(h, NOTHING)[3] + 1}
    print(f"\nlate: new {dict(n)} before {dict(m)}; more than one more in {len(more)}: {sorted(more, key=len)[:3]}")
    control(n["histories"] == m["histories"] > 500 and truth("was2", P + 1, 0, 1)[1]["killed"] > m["killed"] > 0, n)
    assert not more and n["killed"] <= m["killed"]


# ------------------------------------------------------------------ the same on the whole design, with 2^FAR_W = 128
def whole(build, a, b, *lies, sizes="130,2,130,2,2,2,2,2", hold=60, gap=70, lag=20):
    out = run(f"{build}/putoff", "play", hold, gap, lag, sizes, a, b, *lies)
    r = {k: int(v) for k, v in (x.split("=") for x in out.splitlines()[0].split())}
    r["times"] = Counter(int(x.split("@")[0]) for x in out.splitlines()[1].split()[1:])
    return r


# Line A misses 130 messages, brings 131 and 132, misses 130 more, brings 263 and 264, and the packet behind them, 265 and 266, says that it is number 1.  Line B has a longer outage and brings everything from 265 on.
TWICE = ".1.11111", "....1111", "A:4:-264"


@pytest.mark.parametrize("lag", [20, -20])
def test_before_the_fix_the_wrong_number_did_no_harm(lag):
    r = whole("before", *TWICE, lag=lag)
    assert r["missing"] == r["extra"] == r["altered"] == 0 and max(r["times"].values()) == 1


@pytest.mark.parametrize("lag", [20, -20])
def test_a_message_is_not_used_twice(lag):
    """Finding 43"""
    r = whole("new", *TWICE, lag=lag)
    control(r["times"][267] == 1 and r["altered"] == r["cnt_ovf"] == 0, r)
    assert max(r["times"].values()) == 1 and r["missing"] == r["extra"] == 0


def test_a_complete_line_covers_it():
    for b in ("11111111", ".1.11111"):
        r = whole("new", TWICE[0], b, TWICE[2])
        assert r["missing"] == r["extra"] == r["altered"] == 0 and max(r["times"].values()) == 1, (b, r)


def late(build, a, b):
    """Packets 1 and 4 are outages of 130 messages, the others have 2.  Returns the missing messages and cnt_ab_wrong_a."""
    first = run(f"{build}/overtake", "play", 120, 20, "130,2,2,130,2,2,2,2", a, b).splitlines()[0].split("|")
    control(first[2].split() == ["0", "0", "0", "0"], first)                   # nothing extra, altered, not accounted
    return int(first[1].split()[2]), int(first[3].split()[0])


LATE = "2,5,3,6,7,8"                                                           # packet 3 behind packet 5


def test_a_late_packet_before_the_fix_and_next_to_a_complete_line():
    assert late("before", LATE, "0") == (2, 1) and late("before", LATE, "5,6,7,8") == (0, 1)
    assert late("new", LATE, "1,2,3,4,5,6,7,8")[0] == 0 and late("new", "2,3,5,6,7,8", "0") == (0, 0)


@pytest.mark.parametrize("b", ["0", "5,6,7,8"])
def test_a_late_packet_costs_itself(b):
    """Finding 44.  Three packets were lost with 0146eb7 (6 and 4 messages).  Now it is the late one, whatever line B does; before the fix of finding 37 nothing was lost if line B has the later part, because any
    later number confirmed the late packet.  That was finding 37."""
    assert late("new", LATE, b) == (2, 1)


# ------------------------------------------------------------------ 45: the counter
SEVEN = ".1.1.1.1.1.1.1"                                                       # seven packets in doubt, each behind a loss: every place is taken while the first one waits for cfg_ab_hold


@bug(45, "cnt_ab_wrong counts repeats while no place is free")
@pytest.mark.parametrize("build", ["new", "before"])
def test_bug_repeats_count_as_wrong(build):
    sizes = ",".join("2" * 20)
    control(whole(build, SEVEN + "111111", "dead", sizes=sizes, hold=6000, gap=4)["wrong_a"] == 0, "without the repeats")
    r = whole(build, SEVEN + "1rrrr1", "dead", sizes=sizes, hold=6000, gap=4)   # r: and behind it the packet in front once more
    control(r["missing"] == r["extra"] == r["altered"] == r["cnt_ovf"] == 0 and r["wrong_a"] in (0, 4), r)
    assert r["wrong_a"] == 0


# ------------------------------------------------------------------ the idea for 43 (idea.py)
def test_idea():
    """On the RTL of 0146eb7, which had the finding.  One wrong number is never believed where the RTL before the fix did not, nothing is used twice, and no more right packets are lost than without the idea.  With two wrong numbers most of the cases go, not all.
    It does nothing for 44 and 45."""
    for wrong in (1, 2):
        (idea, n), (new, m), (before, _) = (truth(t, P, wrong, 0) for t in ("idea2", "was2", "before2"))
        print(f"\nidea, {wrong} wrong: {dict(n)}, without it {dict(m)}")
        left, without = (sum(x[2] > before.get(h, NOTHING)[2] for h, x in y.items()) for y in (idea, new))
        print(f"    believed more often than before the fix in {left}, without the idea in {without}")
        assert without > 0 and (left == 0 if wrong == 1 else left * 10 < without)
        assert n["believed"] <= m["believed"] and n["killed"] <= m["killed"]
    assert not truth("idea2", P, 0, 0)[0]
    for lag in (20, -20):
        r = whole("idea", *TWICE, lag=lag)
        assert max(r["times"].values()) == 1 and r["extra"] == r["altered"] == 0

"""Settings that change while the design is idle, without a reset (rtl/mdp_itch_top.sv as of commit 1b67452; the book and everything that reads a setting are byte for byte the same in 34f03d9).

rtl/mdp_itch_top.sv says that every cfg_* is "written while the pipeline is idle", docs/PTP_CDC.md that it is changed while traffic is stopped.  docs/ITCH50.md names one setting that needs a reset, the base price.
Until now nothing looked at the others: the proofs of tests/trigger and tests/epoch take most of them for fixed while running (`e_cfg` in both), and the random traffic of tests/random, tests/mold, tests/send
and tests/restart sets them once for each reset.

Fixed before the first run:
  * idle: every result of the messages so far is out, no order waits or is being sent, and nothing arrives.  A change then acts on every message that comes later, and on nothing else:
      - the book, the exposure, the numbers of orders and messages, and the used-up triggers stay as they are.  Nothing leaves on the change itself, and a trigger that was used up does not fire again because
        a setting went away and came back with no message of the stock in between
      - from the next message on the decision is the one of docs/ITCH50.md with the new values: on or off, microprice and its edge, guard, order size, both limits, threshold, collar, kill switch; and the
        frame carries the new addresses, ports, prefix and other fixed fields.  The feed is taken from the new port and session, with numbers that go on
      - threshold and collar are in force after 1,024 cycles of the book's clock "plus a few" with 8 stocks, for which 16 are allowed here.  For the others the documents name no time: it is measured
      - cfg_trading and cfg_ox_first are taken over by a reset only, so they get random values with every change
    Any difference is a finding.  With one clock the cycle of every result is compared as well
  * the runs count only if for each setting at least 100 decisions in each build would have been different with the old value
  * suspicion 30: names.  No document says that a new name in the watch list needs a reset.  The book, the used-up trigger, the trading state and the exposure belong to the place in the list and not to the name.  So
    after AAPL has been replaced by MSFT, the offers of AAPL would count as offers of MSFT.  Confirmed if an order for MSFT leaves at a price at which only AAPL was ever offered, or if one leaves for MSFT
    although the feed has said that it is halted.  Refuted if none does.  Controls: with a reset none leaves; with the old name left in place the first case brings the order for AAPL, which is right
Left out: the base price (needs a reset, documented), a new session whose numbers start at 1 (docs/research/SHARED.md, 5), changes while messages or orders are in the design (excluded by the documents), cfg_ab_hold,
cfg_pos_en, the clock settings, metastability.

Added after the first run, which confirmed suspicion 30 and showed no difference otherwise; none of the promises above changed.  `agy` had read the bench and missed two things: packets with the port or the session from
before a change, which have to count as bad and do nothing else; and two more cases of a new name, both of which lose an order that is due: the old stock has used up the trigger, or the limit on the exposure.
One of the planted faults showed a third hole: a new session differed from the old one in every byte, so a design that compares only some of them passed; now half of them differ in one bit.
Of the times measured the first run gave 0 for everything but threshold and collar, and that is asked for since.
"""
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
FIRST, N, MESSAGES = (int(os.environ.get(k) or v) for k, v in (("FIRST", 1), ("SEEDS", 12), ("MESSAGES", 150000)))
FIELDS = ["en", "signal", "edge", "guard", "qty", "max_qty", "max_exp", "buy", "collar", "kill", "order", "feed"]
BUILDS = pytest.mark.parametrize("build", ["one", "two", "small"])


def bug(number, why):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=f"docs/AUDIT.md, {number}: {why}")


def control(ok, what):
    """Something that has to hold for the case to mean anything.  Not an AssertionError, so it never passes for the bug."""
    if not ok:
        raise RuntimeError(f"the case itself is wrong: {what}")


def call(build, *args):
    p = subprocess.run([os.path.join(HERE, "build", build, "settings"), *map(str, args)], capture_output=True, text=True)
    last = [x for x in p.stdout.splitlines() if x.startswith("RESULT ")]
    if p.returncode or not last:
        return None, f"{build} {args}: exit code {p.returncode}\n{p.stdout[-3000:]}\n{p.stderr[-800:]}"
    return {k: int(v) for k, v in (w.split("=") for w in last[0].split()[1:])}, ""


def many(cases):
    with ThreadPoolExecutor(int(os.environ.get("J") or 8)) as pool:
        return list(pool.map(lambda c: call(*c), cases))


@BUILDS
def test_random_changes(build):
    rs = many([(build, "run", s, MESSAGES) for s in range(FIRST, FIRST + N)])
    assert all(r for r, _ in rs), next(e for r, e in rs if not r)
    total = {k: sum(r[k] for r, _ in rs) for k in rs[0][0]}
    print(build, total)
    assert min(total[f"m_{f}"] for f in FIELDS) >= 100 and min(total["silent"], total["strangers"]) >= 100, total


@BUILDS
def test_how_long_a_change_takes(build):
    """The shortest pause, in cycles of the book's clock between the change and the first byte of the next packet, with which no seed shows a difference.  0: nothing has to be waited for."""
    walk = 64 * (2 if build == "small" else 8)
    seeds = range(FIRST, FIRST + 4)
    took = {}
    for i, f in enumerate(FIELDS):
        ok = lambda k: all(r for r, _ in many([(build, "run", s, MESSAGES // 5, k, i) for s in seeds]))
        low, high = -1, 0
        if not ok(0):
            low, high = 0, 2 * walk + 16
            assert ok(high), f
            while high - low > 1:
                mid = (low + high) // 2
                low, high = (low, mid) if ok(mid) else (mid, high)
        took[f] = high
    print(build, took)
    assert not any(k for f, k in took.items() if f not in ("buy", "collar")), took


def name(build, how, case):
    r, e = call(build, "name", how, case)
    control(r, e)
    control(r["before"] == (case in ("used", "limit")) and r["at_change"] == 0, r)
    return r


@BUILDS
def test_controls_of_the_names(build):
    r = name(build, "stay", "offer")
    assert (r["after"], r["new_stock"], r["level"]) == (1, 0, 30), r
    for case, orders in (("offer", 0), ("halt", 0), ("used", 1), ("limit", 1)):
        r = name(build, "reset", case)
        assert (r["after"], r["new_stock"]) == (orders, orders), (case, r)


@bug(30, "a new name in the watch list takes over the book of the old one")
@BUILDS
def test_bug_a_new_name_takes_over_the_offers(build):
    r = name(build, "live", "offer")
    print(build, r)
    control(r["after"] == 0 or (r["new_stock"], r["level"]) == (1, 30), r)
    assert r["after"] == 0, r


@bug(30, "a new name in the watch list takes over the trading state of the old one")
@BUILDS
def test_bug_a_new_name_takes_over_the_trading_state(build):
    r = name(build, "live", "halt")
    print(build, r)
    control(r["after"] == 0 or (r["new_stock"], r["level"]) == (1, 30), r)
    assert r["after"] == 0, r


@bug(30, "a new name in the watch list finds the trigger used up, or the limit, by the old one")
@BUILDS
@pytest.mark.parametrize("case", ["used", "limit"])
def test_bug_a_new_name_loses_its_order(build, case):
    r = name(build, "live", case)
    print(build, case, r)
    control(r["after"] or (r["refused"], r["reason"]) == ((1, 4) if case == "limit" else (0, 0)), r)      # 4: the exposure
    assert (r["after"], r["new_stock"], r["level"]) == (1, 1, 19), r

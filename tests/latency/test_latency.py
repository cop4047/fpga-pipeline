"""The latency that the hardware reports, against the time that passes on the ports (rtl/ of 34f03d9).

The headline numbers of this project are read from these outputs: lat_value, lat_last, lat_min, lat_max, lat_sum, lat_cnt and the histogram.  tb_itch/test_pipeline.py compares them with the simulator's clock on
one line, but steps the hardware clock only while nothing is in flight and never makes an order wait for long; tb_itch/test_ab.py does not compare the values of random traffic; and docs/AUDIT.md says twice
"not covered: the values of the latencies".

Fixed before the first run.  A bench that knows only the ports: it notes the clock edge that captures the last byte of every message that can cause an order, finds the message of an order by stock and price, and
counts from there to the edge that launches beat 0, or, if the MAC does not take that beat at once, to the last edge in front of the one at which it does (docs/PTP_CDC.md, section 2).
  1. one receive line, one clock or two: lat_value is that time in the units of 1/256 ns, for every order: behind any start lane, holes in a frame, damaged frames with a good copy behind them, repeated packets, an
     Add, a Replace, or the first message behind the end of a halt as the cause, full queues, a MAC that is not ready, the kill switch (an order that was cut has none), a trim of the clock that changes while
     orders are in flight, and a clock that comes round
  2. two receive lines: the same from the copy that was used, less "3 to 4 cycles" (docs/ITCH50.md) for the crossing of the line, with one core clock and two
  3. last, min, max, sum, count and all 64 bins, read through the port, are those of the orders since the last stat_clear, wherever the clear falls: an order is in all of them or in none.  Bins as in the table of
     docs/PTP_CDC.md
  4. suspicion 31: ptp_set_en while an order is in flight.  The documents call set_en / set_time one of "the two controls a PTP servo uses" and name no time at which it may not be used; the latency is "capture edge of
     the last market-data byte -> launch edge of the first order beat".  Confirmed if the reported value moves with the step; refuted if it does not, or if something says that the value is not to be trusted.
     Control: without a step the same traffic gives the right value
  5. suspicion 32: docs/PTP_CDC.md, section 5, and the fault list say that "a latency above 2^32 units (0.5 s) cannot occur", and count a sum without its upper bits as a fault that changes nothing.  2^32 units of
     1/256 ns are 16.8 ms, and since 2026-12-27 an order waits for its MAC.  Confirmed if a MAC that stands still for 17 ms makes the design report more than 2^32 units, and that planted fault then shows in lat_sum
  6. an order that waits for longer than 2^40 units (4.29 s): the documents say "modulo 2^40".  What the host then reads is recorded, not judged
Any difference in 1 to 3 is a finding.  The runs count only if each of the situations named in 1 to 3 has come up at least 100 times in the builds where it can.

Added after the first runs, which confirmed 31 and 32 and showed no difference in 1 to 3; none of the promises above changed.  Corrected in the bench: it sent the causes of three open stocks in the wrong order, held the
read enable of the histogram up, cleared the statistics while it compared them, sent a frame without a gap behind one that was lost, and let the two receive lines drift further apart than cfg_ab_hold allows, so that messages were lost, as docs/ITCH50.md says.  Now a lost
message or lines that far apart fail the run.  The limit for two lines is exact: more than 3 and at most 4 cycles, and what a line that is faster than clk gains within its frame (1 ps for each beat).
"""
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
FIRST, N, ORDERS = (int(os.environ.get(k) or v) for k, v in (("FIRST", 1), ("SEEDS", 12), ("ORDERS", 20000)))
BUILDS = pytest.mark.parametrize("build", ["one", "two", "lines", "both"])
INC = 0x666666666                                                                # 6.4 ns
NS = 256


def bug(number, why):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=f"docs/AUDIT.md, {number}: {why}")


def control(ok, what):
    """Something that has to hold for the case to mean anything.  Not an AssertionError, so it never passes for the bug."""
    if not ok:
        raise RuntimeError(f"the case itself is wrong: {what}")


def call(build, *args):
    p = subprocess.run([os.path.join(HERE, "build", build, "latency"), *map(str, args)], capture_output=True, text=True)
    last = [x for x in p.stdout.splitlines() if x.startswith("RESULT ")]
    if p.returncode or not last:
        return None, f"{build} {args}: exit code {p.returncode}\n{p.stdout[-3000:]}\n{p.stderr[-800:]}"
    return {k: float(v) if "." in v else int(v) for k, v in (w.split("=") for w in last[0].split()[2:])}, ""


def many(cases):
    with ThreadPoolExecutor(int(os.environ.get("J") or 8)) as pool:
        return list(pool.map(lambda c: call(*c), cases))


def directed(*args):
    r, e = call(*args)
    control(r and r["bad"] == 0 and r["frames"] == r["lat_cnt"] == 2 and r["lat_sum"] == r["said0"] + r["said1"], (args, r, e))
    return r


@BUILDS
def test_random_traffic(build):
    rs = many([(build, "random", s, ORDERS) for s in range(FIRST, FIRST + N)])
    assert all(r for r, _ in rs), next(e for r, e in rs if not r)
    total = {k: sum(r.get(k, 0) for r, _ in rs) for r, _ in rs for k in r}
    for k, of in (("least", min), ("most", max), ("apart", max)):
        if k in total:
            total[k] = of(r[k] for r, _ in rs)
    print(build, total)
    need = ["by_add", "by_replace", "by_the_end_of_a_halt", "damaged_copy_too", "repeated", "trim_changed", "clock_came_round", "mac_not_ready", "kills", "clears", "clear_in_the_very_cycle", "clear_one_cycle_later",
            "read_during_traffic", "checked_statistics"] + (["used_a", "used_b"] if build in ("lines", "both") else ["queued_100_cycles"])
    assert min(total.get(k, 0) for k in need) >= 100, total


@BUILDS
def test_when_a_step_does_harm(build):
    """The clock is stepped by 100 ns in the n-th cycle behind the last byte: which n change the value of the order, and is the next order right?"""
    plain, rs = ([directed(build, "step", n, by) for n in range(40)] for by in (0, 100 * NS))
    hit = [n for n in range(40) if rs[n]["said0"] != plain[n]["said0"]]
    print(build, "without a step", plain[0]["said0"] / NS, "ns; wrong for a step in the cycles", hit)
    assert all(abs(r["said1"] - p["said1"]) <= 1 for r, p in zip(rs, plain))
    assert all(rs[n]["said0"] - plain[n]["said0"] == 100 * NS for n in hit) and hit == list(range(hit[0], hit[-1] + 1))


@bug(31, "a step of the clock while an order is in flight goes into its latency")
@BUILDS
@pytest.mark.parametrize("ns", [100, -12, -100])
def test_bug_a_step_of_the_clock_is_reported_as_latency(build, ns):
    plain, r = directed(build, "step", 5, 0), directed(build, "step", 5, ns * NS)
    print(build, ns, {k: r[k] / NS for k in ("said0", "said1", "lat_min", "lat_max")})
    control(abs(r["said1"] - plain["said1"]) <= 1 and r["said0"] in (plain["said0"], (plain["said0"] + ns * NS) % 2**40), (plain, r))
    assert r["said0"] == plain["said0"]


@BUILDS
def test_a_long_wait_is_reported_right(build):
    """17 ms, more than 2^32 units.  The value itself is compared by the bench (`bad`), the sum here."""
    r = directed(build, "wait", 2656250, INC)
    print(build, r)
    assert abs(r["said0"] - 17_000_000 * NS) < 200 * NS and r["said0"] == r["lat_max"] and r["last_bin"] == 1


@bug(32, "the documents say that a latency above 2^32 units cannot occur")
def test_bug_the_documents_rule_a_long_wait_out():
    r = directed("one", "wait", 2656250, INC)
    control(r["said0"] > 2**32, r)
    with open(os.path.join(HERE, "../../docs/PTP_CDC.md"), encoding="utf-8") as f:
        assert "a latency above 2^32 units (0.5 s) cannot occur" not in f.read()


def test_a_wait_beyond_the_range_is_recorded():
    """2^40 units are 4.29 s.  So that this does not take an hour each cycle counts as 256 ns less 2^-32: 17,000,000 cycles are 4.35 s."""
    r = directed("one", "wait", 17_000_000, 2**40 - 1)
    print("4.352 s are reported as", r["said0"] / NS / 1e9, "s")
    assert r["said0"] < 0.06e9 * NS

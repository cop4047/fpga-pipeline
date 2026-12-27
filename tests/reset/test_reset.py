"""A short reset on the two-clock build:  make -C tests/reset

The design has sent three orders and is idle.  Then `rst` is high for a moment, and nothing comes in on s_axis any more.  So nothing may go out either.
The pulse starts at 16 moments of a network clock period, 400 ps apart.  The core clock runs freely, so its
phase differs from start to start.  Its length, the clocks and how long to look come from the Makefile.  One line of result:
    pulse <ps> core <ps> starts 16 with_orders <starts after which orders left> most <orders after one of them> orders <all of them> identical <those that are bit for bit, token
    included, a frame from before the reset> first <those that are the first one of these frames>
"""
import os
import sys

import cocotb
from cocotb.triggers import RisingEdge, Timer

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path[:0] = [os.path.join(ROOT, "tb_itch"), os.path.join(ROOT, "model")]
import itch50 as I                                                   # noqa: E402
from test_pipeline import CORE_PERIOD_PS, PERIOD_PS, Env, add, parse_ouch        # noqa: E402

SENT = 3
PULSE = int(os.environ["PULSE_PS"])
WATCH = int(os.environ.get("WATCH_CYCLES", "60"))                    # network clock cycles after the pulse; an order frame takes 12
STARTS = [int(x) for x in os.environ.get("STARTS", ",".join(map(str, range(100, PERIOD_PS, 400)))).split(",")]


def what(order):
    f = parse_ouch(order)
    return f["stock"], f["shares"], f["price"]


# Strict in both directions: a test that is expected to fail and passes is reported as failed
@cocotb.test(expect_fail=os.environ.get("EXPECT_BUG") == "1")
async def test_short_reset(dut):
    env, hit, most, total, same, first = Env(dut), [], 0, 0, 0, 0
    for start in STARTS:
        await env.start()
        cfg = env.cfg
        for i in range(SENT):                                        # an offer that brings an order, and its end
            msgs = [add(2 * i + 1, I.SIDE_S, 100, 1, 20 - i, cfg), I.pack_delete(2 * i + 1)]
            await env.send_frame(I.build_frame(msgs, cfg, 1 + len(env.model.emitted)), gap=3)
        await env.drain()
        env.check()
        old = list(env.orders)
        assert len(set(map(what, old))) == SENT
        env.orders.clear()
        await RisingEdge(dut.clk)
        await Timer(start, unit="ps")
        dut.rst.value = 1
        await Timer(PULSE, unit="ps")
        dut.rst.value = 0
        for _ in range(WATCH):
            await RisingEdge(dut.clk)
        new = list(env.orders)
        if new:
            hit.append(start)
        most, total = max(most, len(new)), total + len(new)
        same, first = same + sum(o in old for o in new), first + sum(o == old[0] for o in new)
        if os.environ.get("SHOW") and new:
            dut._log.info(f"RESULT start {start}: before the reset {list(map(what, old))}, after it {list(map(what, new))}, orders counted by the design: {int(dut.cnt_ord.value)}")
    dut._log.info(f"RESULT pulse {PULSE} core {CORE_PERIOD_PS} starts {len(STARTS)} with_orders {len(hit)} most {most} orders {total} identical {same} first {first} at {hit}")
    assert not hit

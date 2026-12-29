"""cocotb test for mdp_ab_trust: which packets of one line are in doubt, against a model that keeps the packets in a list.

The bench plays the framer (packets with and without doubt, the verdict about the newest one in doubt when the next one comes), the hold FIFO in between, and the arbiter,
which reads, and now and then vouches for the word at the head.  Two rules are checked in every cycle: a word shows exactly the verdict of its own packet, whatever became
of the packets that had the same tag before; and all words of a packet show the same one: the first verdict counts.  `full` may not come later than the tags run out.
"""
import random
from collections import Counter, deque

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

TAGS = 4


class Packet:
    def __init__(self, doubt):
        self.doubt, self.verdict = doubt, None                          # None: not decided


@cocotb.test()
async def test_against_a_list(dut):
    d, seen = dut, Counter()
    cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
    for seed in range(12):
        rng = random.Random(seed)
        for s in (d.w_yes, d.w_no, d.w_new, d.empty, d.h_doubt, d.h_tag, d.h_rd, d.trust):
            s.value = 0
        d.rst.value = 1
        for _ in range(2):
            await RisingEdge(d.clk)
        d.rst.value = 0
        fifo, newest, dead_due = deque(), None, 0                       # words: (packet, tag)
        plan, vouch, read = deque(), None, rng.choice((0.1, 0.5, 0.95))
        for _ in range(4000):
            if not plan:                                                # the next packet: words, verdict of the MAC, then two cycles later what the framer says
                await Timer(1, "ns")
                full, doubt = bool(int(d.full.value)), rng.random() < 0.7
                n, p = rng.randrange(1, 5), Packet(doubt)
                if doubt and full:
                    seen["no tag"] += 1
                    n = 0                                               # w_drop: nothing of it is stored
                plan.extend([("word", p)] * n + [("idle", None), ("verdict", p if n else None)] + [("idle", None)] * rng.randrange(1, 6))
            what, p = plan.popleft()
            yes = no = new = 0
            if what == "verdict":
                if newest is not None:
                    yes = rng.getrandbits(1)
                    no = 1 - yes
                new = int(p is not None and p.doubt)
            head = fifo[0] if fifo else None
            d.empty.value = int(not fifo)
            d.h_doubt.value = int(bool(head and head[0].doubt))
            d.h_tag.value = head[1] if head else rng.randrange(TAGS)
            d.w_yes.value, d.w_no.value, d.w_new.value = yes, no, new
            d.trust.value = int(vouch is not None and head is not None and vouch is head[0])
            await Timer(1, "ns")
            pend, dead = int(d.h_pend.value), int(d.h_dead.value)
            if head:
                q = head[0]
                assert pend == (q.doubt and q.verdict is None), f"seed {seed}: pend"
                assert dead == (q.doubt and q.verdict is False), f"seed {seed}: dead"
                seen["pend" if pend else "dead" if dead else "in doubt, right" if q.doubt else "sure"] += 1
            assert int(d.ev_dead.value) == dead_due
            tags = {t for q, t in fifo if q.doubt}
            assert len(tags) < TAGS or int(d.full.value), f"seed {seed}: every tag is in use, and `full` is not set"
            pop = head is not None and rng.random() < (read if not pend else 0.05)              # an undecided word leaves only if it is old
            d.h_rd.value = int(pop)
            await Timer(1, "ns")
            # ---- the edge
            trusted = vouch if int(d.trust.value) else None
            vouch = head[0] if head and pend and not pop and rng.random() < 0.05 else None       # comes one cycle late, as from the arbiter
            if trusted is not None and trusted.verdict is None:
                trusted.verdict = True
                seen["vouched for"] += 1
                if no and trusted is newest:
                    trusted.verdict = False                             # both in one cycle: the line contradicts itself
            elif trusted is not None:
                seen["vouched for too late"] += 1
            dead_due = 0
            if (yes or no) and newest is not None:
                if newest.verdict is None:
                    newest.verdict, dead_due = bool(yes), no
                elif trusted is newest and no and newest.verdict is False:
                    dead_due = 1
                newest = None
            if new:
                newest = p
            tag = int(d.tag.value)
            await RisingEdge(d.clk)
            if pop:
                fifo.popleft()
            if what == "word":
                fifo.append((p, tag))
    dut._log.info(f"{dict(seen)}")
    assert all(seen[x] > 20 for x in ("pend", "dead", "in doubt, right", "sure", "no tag", "vouched for", "vouched for too late")), seen

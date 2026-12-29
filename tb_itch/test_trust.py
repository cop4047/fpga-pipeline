"""cocotb test for mdp_ab_trust: which packets of one line are in doubt, against a model that keeps the packets in a list.

The bench plays the framer (packets with and without doubt, the verdict about the newest one in doubt when the next one comes, or that it is put off, and the one verdict for all
that were put off), the hold FIFO in between, and the arbiter,
which reads, and now and then vouches for the word at the head.  Two rules are checked in every cycle: a word shows exactly the verdict of its own packet, whatever became
of the packets that had the same tag before; and all words of a packet show the same one: the first verdict counts.  `full` may not come later than the tags run out,
and it has to go again: now and then the FIFO has no room, and several packets in a row get a tag that no word ever brings back.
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
        self.freed = False                                              # its tag belongs to a later packet now


@cocotb.test()
async def test_against_a_list(dut):
    d, seen = dut, Counter()
    cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
    for seed in range(12):
        rng = random.Random(seed)
        for s in (d.w_yes, d.w_no, d.w_keep, d.w_all_yes, d.w_all_no, d.w_new, d.empty, d.h_doubt, d.h_tag, d.h_rd, d.trust):
            s.value = 0
        d.rst.value = 1
        for _ in range(2):
            await RisingEdge(d.clk)
        d.rst.value = 0
        fifo, newest, dead_due = deque(), None, 0                       # words: (packet, tag)
        chain, owner = [], {}                                           # packets that were put off; tag -> packet that has it
        plan, vouch, read, no_room, was_empty = deque(), None, rng.choice((0.1, 0.5, 0.95)), 0, False
        for _ in range(4000):
            if not plan:                                                # the next packet: words, verdict of the MAC, then two cycles later what the framer says
                await Timer(1, "ns")
                full, doubt = bool(int(d.full.value)), bool(no_room) or rng.random() < 0.7
                n, p = rng.randrange(1, 5), Packet(doubt)
                if doubt and full:
                    seen["no tag"] += 1
                    n, p = 0, None                                      # w_drop: nothing of it is stored
                elif no_room:
                    seen["no room"] += 1
                    n, no_room = 0, no_room - 1                         # the framer does not know that: it gives the tag away
                elif rng.random() < 0.02:
                    no_room = rng.randrange(1, 2 * TAGS)
                plan.extend([("word", p)] * n + [("idle", None), ("verdict", p)] + [("idle", None)] * rng.randrange(1, 6))
            what, p = plan.popleft()
            yes = no = new = keep = all_yes = all_no = 0
            if what == "verdict":
                keep = int(newest is not None and rng.random() < 0.4)
                if newest is not None and not keep:
                    yes = rng.getrandbits(1)
                    no = 1 - yes
                if chain and not keep and rng.random() < 0.7:           # the same packet that decides about the newest one, or a heartbeat that comes twice
                    all_yes = rng.getrandbits(1)                        # the newest one can be right and those that wait wrong: then it stands in front of them
                    all_no = 1 - all_yes
                elif yes and chain:
                    all_yes = rng.getrandbits(1)
                    all_no = 1 - all_yes
                seen["newest right, those that wait wrong"] += yes and all_no
                new = int(p is not None and p.doubt)
            head = fifo[0] if fifo else None
            d.empty.value = int(not fifo)
            d.h_doubt.value = int(bool(head and head[0].doubt))
            d.h_tag.value = head[1] if head else rng.randrange(TAGS)
            d.w_yes.value, d.w_no.value, d.w_new.value = yes, no, new
            d.w_keep.value, d.w_all_yes.value, d.w_all_no.value = keep, all_yes, all_no
            d.trust.value = int(vouch is not None and head is not None and vouch is head[0])
            await Timer(1, "ns")
            pend, dead, put = int(d.h_pend.value), int(d.h_dead.value), int(d.h_put.value)
            if head:
                q = head[0]
                assert pend == (q.doubt and q.verdict is None), f"seed {seed}: pend"
                assert dead == (q.doubt and q.verdict is False), f"seed {seed}: dead"
                assert put == (pend and q in chain), f"seed {seed}: put off"
                seen["head put off"] += put
                seen["pend" if pend else "dead" if dead else "in doubt, right" if q.doubt else "sure"] += 1
            else:
                assert not (pend or dead or put), f"seed {seed}: nothing is there"
            assert int(d.ev_dead.value) == dead_due
            tags = {t for q, t in fifo if q.doubt}
            assert len(tags) < TAGS or int(d.full.value), f"seed {seed}: every tag is in use, and `full` is not set"
            assert not (was_empty and int(d.full.value)), f"seed {seed}: nothing is in the FIFO, and no tag is free"
            was_empty = not fifo
            pop = head is not None and rng.random() < (read if not pend else 0.05)              # an undecided word leaves only if it is old
            d.h_rd.value = int(pop)
            await Timer(1, "ns")
            # ---- the edge
            trusted = vouch if int(d.trust.value) else None
            vouch = head[0] if head and pend and not pop and rng.random() < 0.05 else None       # comes one cycle late, as from the arbiter
            if trusted is not None and trusted.verdict is None:
                trusted.verdict = True
                seen["vouched for"] += 1
                if (no and trusted is newest) or (all_no and trusted in chain):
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
            if keep:
                chain.append(newest)
                newest = None
                seen["put off"] += 1
            if all_yes or all_no:
                due = [q for q in chain if not q.freed and (q.verdict is None or (q is trusted and all_no and q.verdict is False))]
                for q in due:
                    q.verdict = bool(all_yes)
                dead_due += all_no * len(due)
                seen["several wrong at once"] += dead_due > 1
                seen["several right at once"] += all_yes and len(due) > 1
                chain = []
            tag = int(d.tag.value)
            if new:
                newest = p
                owner[tag] = p
                later = owner.pop((tag + 1) % TAGS, None)               # its words are all gone, and the next packet gets its tag
                if later is not None:
                    later.freed = True
            await RisingEdge(d.clk)
            if pop:
                fifo.popleft()
            if what == "word":
                fifo.append((p, tag))
    dut._log.info(f"{dict(seen)}")
    assert all(seen[x] > 20 for x in ("pend", "dead", "in doubt, right", "sure", "no tag", "no room", "vouched for", "vouched for too late",
                                      "put off", "head put off", "several wrong at once", "several right at once", "newest right, those that wait wrong")), seen

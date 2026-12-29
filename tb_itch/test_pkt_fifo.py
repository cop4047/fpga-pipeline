"""cocotb tests for mdp_pkt_fifo, the FIFO that holds the messages of a frame until the MAC has judged it.

The rule under test: a word can be read once its packet has been committed, never before, and never if it was aborted.

  test_every_step      every state the FIFO can be in (read position, readable words, hidden words) times every combination of its inputs,
                       one clock cycle each, against a reference written from the rule.  The state is put into the registers directly, and
                       the state afterwards has to be again one of those tried here.  Together with the state after reset that covers every
                       sequence of inputs of any length, for this depth (8 places).
  test_random_packets  long random runs against the same reference, with packets longer than the FIFO and resets in the middle
"""
import random
from collections import Counter

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

W, AW = 16, 3
DEPTH, WRAP = 1 << AW, 2 << AW
PHASES = [(0.9, 0.2, 5), (0.2, 0.9, 3), (0.5, 0.5, 4), (1.0, 1.0, 1), (1.0, 0.0, 6), (0.6, 1.0, 14), (1.0, 0.5, 12), (0.1, 0.1, 2)]


class Ref:
    """stored: the words in order, the first `vis` of them readable."""

    def __init__(self, stored=(), vis=0):
        self.stored, self.vis, self.lost = list(stored), vis, 0

    def outputs(self, wr, data, commit):
        """(rd_valid, rd_data) in the cycle with these inputs"""
        new = [data] if wr and len(self.stored) < DEPTH else []
        words = self.stored + new
        n = len(words) if commit else self.vis
        return int(n > 0), words[0] if n else None

    def step(self, wr, data, commit, abort, rd):
        full = len(self.stored) == DEPTH
        valid, _ = self.outputs(wr, data, commit)
        if wr and not full:
            self.stored.append(data)
        self.lost = int(wr and full)
        if commit:
            self.vis = len(self.stored)
        if abort:
            del self.stored[self.vis:]
        if rd and valid:
            self.stored.pop(0)
            self.vis -= 1


def drive(dut, wr, data, commit, abort, rd):
    dut.wr_en.value, dut.wr_data.value, dut.wr_commit.value, dut.wr_abort.value, dut.rd_en.value = wr, data, commit, abort, rd


@cocotb.test()
async def test_every_step(dut):
    rng = random.Random(1)
    dut.clk.value = 0
    dut.rst.value = 1
    drive(dut, 0, 0, 0, 0, 0)
    for v in (1, 0, 1, 0):
        dut.clk.value = v
        await Timer(10, unit="ns")
    dut.rst.value = 0
    regs = {r: int(getattr(dut, r).value) for r in ("wp", "cp", "rp", "rp_p1", "rp_p2", "any_q", "vis_q", "ovf")}
    assert regs == dict(wp=0, cp=0, rp=0, rp_p1=1, rp_p2=2, any_q=0, vis_q=0, ovf=0), f"state after reset: {regs}"
    steps, reached = 0, set()
    for rp in range(WRAP):
        for n in range(DEPTH + 1):
            for vis in range(n + 1):
                for wr, end, rd in ((w, e, r) for w in (0, 1) for e in ("", "commit", "abort") for r in (0, 1)):
                    mem = rng.sample(range(1 << W), DEPTH + 3)
                    data, *junk = [mem.pop() for _ in range(3)]
                    ref = Ref([mem[(rp + i) % DEPTH] for i in range(n)], vis)
                    for i, x in enumerate(mem):
                        dut.mem[i].value = x
                    dut.rp.value, dut.rp_p1.value, dut.rp_p2.value = rp, (rp + 1) % WRAP, (rp + 2) % DEPTH
                    dut.cp.value, dut.wp.value = (rp + vis) % WRAP, (rp + n) % WRAP
                    dut.any_q.value, dut.vis_q.value = int(n > 0), int(vis > 0)
                    # a register whose word is not stored holds something that is nowhere else: nobody may rely on it
                    dut.head.value = mem[rp % DEPTH] if n else junk[0]
                    dut.nxt.value = mem[(rp + 1) % DEPTH] if n > 1 else junk[1]
                    dut.ck_vis.value, dut.ck_hid.value, dut.ck_lost_q.value, dut.ovf.value = vis, n - vis, 0, 0
                    commit, abort = int(end == "commit"), int(end == "abort")
                    drive(dut, wr, data, commit, abort, rd)
                    await Timer(10, unit="ns")
                    where = f"rp={rp} stored={n} readable={vis} wr={wr} {end or 'open'} rd={rd}"
                    valid, word = ref.outputs(wr, data, commit)
                    assert int(dut.count.value) == n and int(dut.rd_valid.value) == valid, where
                    assert not valid or int(dut.rd_data.value) == word, where
                    dut.clk.value = 1
                    ref.step(wr, data, commit, abort, rd)
                    await Timer(10, unit="ns")
                    g = {r: int(getattr(dut, r).value) for r in ("wp", "cp", "rp", "rp_p1", "rp_p2", "any_q", "vis_q", "ovf", "count", "head", "nxt")}
                    m = [int(dut.mem[i].value) for i in range(DEPTH)]
                    left, ready = len(ref.stored), ref.vis
                    assert g["count"] == left and [m[(g["rp"] + i) % DEPTH] for i in range(left)] == ref.stored, f"{where}: stored words"
                    assert (g["cp"] - g["rp"]) % WRAP == ready and (g["wp"] - g["rp"]) % WRAP == left, f"{where}: pointers {g}"
                    assert g["rp_p1"] == (g["rp"] + 1) % WRAP and g["rp_p2"] == (g["rp"] + 2) % DEPTH and g["any_q"] == (left > 0) and g["vis_q"] == (ready > 0), f"{where}: flags {g}"
                    assert (not left or g["head"] == ref.stored[0]) and g["ovf"] == ref.lost, f"{where}: head or overflow {g}"
                    assert left < 2 or g["nxt"] == ref.stored[1], f"{where}: second register {g}"
                    reached.add((g["rp"], left, ready))
                    dut.clk.value = 0
                    await Timer(10, unit="ns")
                    steps += 1
    tried = {(rp, n, v) for rp in range(WRAP) for n in range(DEPTH + 1) for v in range(n + 1)}
    dut._log.info(f"{steps} steps from {len(tried)} states; {len(reached)} states reached")
    assert reached == tried and steps == 12 * len(tried)            # closed: no step leaves the set, and none of the set is unreachable


@cocotb.test()
async def test_random_packets(dut):
    cocotb.start_soon(Clock(dut.clk, 6400, unit="ps").start())
    seen = Counter()
    for seed in range(6):
        rng = random.Random(seed)
        dut.rst.value = 1
        drive(dut, 0, 0, 0, 0, 0)
        for _ in range(3):
            await RisingEdge(dut.clk)
        dut.rst.value = 0
        ref, inp, room = Ref(), (0, 0, 0, 0, 0), 3
        for i in range(5000):
            await RisingEdge(dut.clk)                                # values before this edge
            wr, data, commit, abort, rd = inp
            valid, word = ref.outputs(wr, data, commit)
            assert int(dut.count.value) == len(ref.stored) and int(dut.rd_valid.value) == valid and int(dut.ovf.value) == ref.lost
            assert not valid or int(dut.rd_data.value) == word
            hidden = len(ref.stored) - ref.vis
            seen["word goes straight through"] += not ref.stored and wr and commit and rd
            seen["it has to wait"] += not ref.stored and wr and commit and not rd
            seen["first of several leaves with the verdict"] += not ref.vis and hidden and commit and rd
            seen["abort with good words waiting"] += ref.vis > 0 and hidden > 0 and abort
            seen["abort of everything, last word included"] += not ref.vis and hidden and abort and wr
            seen["abort while a good word is read"] += ref.vis > 0 and hidden > 0 and abort and rd
            seen["full of hidden words"] += hidden == DEPTH
            seen["full of hidden words, abort"] += hidden == DEPTH and abort
            seen["full of hidden words, commit"] += hidden == DEPTH and commit
            seen["word lost"] += wr and len(ref.stored) == DEPTH
            seen["reader waits while everything is hidden"] += rd and hidden > 0 and not ref.vis and not commit
            ref.step(*inp)
            p_w, p_r, mean = PHASES[(i // 60) % len(PHASES)]
            end = room <= 0
            room = rng.randint(0, 2 * mean) if end else room - 1
            commit = int(end and rng.random() < 0.6)
            inp = (int(rng.random() < p_w), rng.getrandbits(W), commit, int(end and not commit), int(rng.random() < p_r))
            drive(dut, *inp)
    dut._log.info(f"coverage: {dict(seen)}")
    assert len(seen) == 11 and min(seen.values()) >= 20, seen

#!/usr/bin/env python3
"""Traffic for the wire-to-wire simulation (w2w.cpp), as replay folders that hold the golden model's answers.

  lanes   one trigger at a time in an idle pipeline: Add, Add with attribution and Replace; alone in the packet, and behind another message
          with the last byte in each of the 8 lanes
  pairs   packets with 2 to 8 triggers of different symbols back to back: orders are decided faster than a frame can leave
  stress  gen_traffic (wrong lengths, collisions, unknown references, damaged headers, ...) without a pause between frames
  hot     messages that nearly all depend on the ones just in front of them, in full packets without a pause
  enable  the trigger is switched on while two stocks already have a sell order below the threshold (w2w.cpp --enable-at 2)
  badfcs  a sell Add at $151.00 that arrives as $150.00, to be sent with a wrong checksum.  The design must discard that frame: no
          order, no book update.  Then the same frame comes intact.  $151.00 is far above the threshold (and the price window of the book)

  gen_cases.py CASE -o FOLDER [--seed N] [--frames N] [--sig-edge E]
"""
import argparse
import os
import random
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "model"))
import itch50 as I  # noqa: E402
import itch_replay as R  # noqa: E402

IDLE = 60                                       # cycles between frames when the pipeline has to be empty


class Model(I.Model):
    """The golden model plus the one list R.write_replay needs.  (R.Checked also keeps an unlimited book, which expects a valid feed.)"""

    def __init__(self, cfg):
        super().__init__(cfg)
        self.tob_msg = []

    def _message(self, m):
        n = len(self.tobs)
        super()._message(m)
        if len(self.tobs) > n:
            self.tob_msg.append(len(self.emitted) - 1)


class Feed:
    """Frames with consecutive sequence numbers and their start cycles."""

    def __init__(self, cfg):
        self.cfg, self.frames, self.starts, self.seq, self.t = cfg, [], [], 1, 0

    def send(self, msgs, gap=IDLE):
        self.raw(I.build_frame(msgs, self.cfg, self.seq), gap)
        self.seq += len(msgs)

    def raw(self, f, gap):
        self.t += gap
        self.frames.append(f)
        self.starts.append(self.t)
        self.t += R.beats(f)


def lanes(cfg, a):
    fd, ref, lo, hi = Feed(cfg), 1000, cfg.buy_px - 300, cfg.buy_px + 300
    for _ in range(2):                          # twice, so that with --lane4 every case starts in both lanes
        for kind in "AFU":
            for pad in (None, *range(8)):
                ref += 2
                front = [] if pad is None else [I.pack_other(ord("S"), 12 + pad)]    # a message the book ignores, only to move the next one
                sym = cfg.watch[(pad or 0) % len(cfg.watch)]
                if kind == "U":
                    fd.send([I.pack_add(ref, I.SIDE_S, 100, sym, hi)])
                    fd.send(front + [I.pack_replace(ref, ref + 1, 100, lo)])
                    fd.send([I.pack_delete(ref + 1)])
                else:
                    fd.send(front + [I.pack_add(ref, I.SIDE_S, 100, sym, lo, mpid=kind == "F")])
                    fd.send([I.pack_delete(ref)])
        assert len(fd.frames) % 2 or _          # odd number of frames per round: the start lanes swap
    return fd


def pairs(cfg, a):
    fd, ref = Feed(cfg), 5000
    for n in range(2, 9):
        fd.send([I.pack_add(ref + i, I.SIDE_S, 100, cfg.watch[i], cfg.buy_px) for i in range(n)], 400)
        fd.send([I.pack_delete(ref + i) for i in range(n)], 400)
        ref += 8
    return fd


def stress(cfg, a):
    fd = Feed(cfg)
    for f in I.gen_traffic(random.Random(a.seed), cfg, a.frames):
        fd.raw(f, R.GAP_CYCLES)
    return fd


def hot(cfg, a):
    """tb_itch/test_book.py's messages that depend on each other (two sets of the order table with eight references each, eight levels around the
    threshold, two symbols), in full packets without a pause: every hazard the wire allows."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tb_itch"))
    import test_book                            # needs cocotb, for its imports only
    fd, msgs = Feed(cfg), test_book.hot_traffic(random.Random(a.seed), cfg, 6 * a.frames)
    while msgs:
        n, size = 0, I.BLOCKS_OFF
        while n < len(msgs) and size + 2 + len(msgs[n]) <= R.MAX_FRAME:
            size += 2 + len(msgs[n])
            n += 1
        fd.send(msgs[:n], R.GAP_CYCLES)
        msgs = msgs[n:]
    return fd


def enable(cfg, a):
    """The book orders on the next message of each stock, here a buy order and a higher sell order, at the price of the old one.  Behind
    that, one normal trigger for each stock."""
    fd, lo, (x, y) = Feed(cfg), cfg.buy_px - 300, cfg.watch[:2]
    for m in (I.pack_add(1, I.SIDE_S, 100, x, lo), I.pack_add(2, I.SIDE_S, 100, y, lo),                      # frames 0 and 1: off
              I.pack_add(3, I.SIDE_B, 100, x, lo - 100), I.pack_add(4, I.SIDE_S, 100, y, lo + 100),
              I.pack_delete(1), I.pack_delete(2), I.pack_delete(4),
              I.pack_add(5, I.SIDE_S, 100, x, lo), I.pack_add(6, I.SIDE_S, 100, y, lo)):
        fd.send([m])
    return fd


def badfcs(cfg, a):
    fd = Feed(cfg)
    fd.send([I.pack_other(ord("S"))])
    fd.send([I.pack_add(77, I.SIDE_S, 100, cfg.watch[0], 1_500_000)])      # 0x16E360; $151.00 is 0x16E360 + 10,000
    fd.seq -= 1
    fd.send([I.pack_add(77, I.SIDE_S, 100, cfg.watch[0], 1_510_000)])
    return fd


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("case", choices=("lanes", "pairs", "stress", "hot", "enable", "badfcs"))
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--frames", type=int, default=3000)
    ap.add_argument("--sig-edge", type=int, default=0)
    a = ap.parse_args()
    cfg = I.Cfg(sig_en=int(a.sig_edge > 0), sig_edge=a.sig_edge or 8)
    if a.seed % 2 == 0:                         # even seeds: a price collar and an exposure limit that both bite
        cfg.col_lo = cfg.base_px + (22 if a.case == "hot" else 8) * cfg.tick
        cfg.max_exp = (400 if a.case == "hot" else 25) * cfg.qty
    fd = globals()[a.case](cfg, a)
    m = Model(cfg)
    for i, f in enumerate(fd.frames):
        cfg.en = int(a.case != "enable" or i >= 2)
        if a.case == "badfcs" and i == 1:       # what a receiver that honours the checksum hands on: nothing
            m.nframes += 1
            continue
        m.process_frame(f)
    R.write_replay(a.out, cfg, fd.frames, fd.starts, 0, m, dict(source=f"{a.case}, seed {a.seed}"))
    print(f"{a.out}: {len(fd.frames)} frames, {len(m.emitted)} messages, {len(m.orders_tx)} orders, {len(m.rejects)} refused")


if __name__ == "__main__":
    main()

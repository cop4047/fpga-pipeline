#!/usr/bin/env python3
"""Write ITCH 5.0 / MoldUDP64 test vectors for the C++ baseline from model/itch50.py.

  frames.bin    repeated [u32 little-endian length][frame bytes]
  With --signal the microprice signal and all risk limits are active and the traffic is an uncrossed market.
  With --halts P a share P of the messages are Trading Actions, and only every second stock trades at the start.
  With --own every stock has its own price window, threshold and collar, and no order leaves on a locked or crossed book.
  With --jumps P packets with wrong sequence numbers and long outages come between, in front of a share P of the packets.
  expected.txt  CFG lines, then the event streams and the final counters:
                  TOB sym bid_vld bid_px ask_vld ask_px | DROP reason | ORD <hex> | REJ sym mask
                  COUNTS frm_good frm_bad msgs ignored gaps dups heartbeats eos trunc drops orders far
"""
import argparse
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "model"))
import itch50 as I  # noqa: E402
import itch_replay as R  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default=os.path.join(HERE, "vectors_itch"))
    ap.add_argument("--signal", action="store_true")
    ap.add_argument("--own", action="store_true")
    ap.add_argument("--halts", type=float, default=0.0)
    ap.add_argument("--jumps", type=float, default=0.0)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    cfg = I.Cfg(qty=100)
    if a.signal:
        cfg = I.Cfg(qty=100, sig_en=1, sig_edge=1 + a.seed % 15, buy_px=1_504_000, max_exp=100 * (a.frames // 100),
                    col_lo=1_500_500, col_hi=1_503_000)
    if a.own:
        r = random.Random(a.seed + 1000)
        move = [r.choice((-300, 0, 100, 5_000, 1_234_567, 98_765_432, 2_795_000_000)) for _ in range(I.N_SYM)]
        for k in ("base_px", "buy_px") + (("col_lo", "col_hi") if a.signal else ()):
            setattr(cfg, k, [x + d for x, d in zip(I.each(getattr(cfg, k)), move)])
        cfg.x_guard = 1
    if a.halts:
        cfg.trading = I.N_SYM_ALL // 3
    more = {} if a.signal else {"jumps": a.jumps}
    frames = (I.gen_quotes if a.signal else I.gen_traffic)(random.Random(a.seed), cfg, a.frames, halts=a.halts, **more)
    m = I.Model(cfg)
    for f in frames:
        m.process_frame(f)

    R.write_vectors(a.out, cfg, frames, m)
    print(f"frames={len(frames)} {m.st} tob={len(m.tobs)} drops={len(m.drops)} "
          f"orders={len(m.orders_tx)} rejects={len(m.rejects)} -> {a.out}")


if __name__ == "__main__":
    main()

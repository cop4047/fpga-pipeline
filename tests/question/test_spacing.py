"""The distances that conflicts.py assumes for a book that waits, against the RTL (cocotb, make -C tests/question spacing).

The four selects through which mdp_itch_book takes a result from a message in front are tied to 0 in a copy of the RTL.  Then every message is
offered in the cycle that the model gives it.  With 4 cycles for the same set of the order table and 2 for the same stock every result has to be right
and in its cycle; with one cycle less of either, one has to be wrong.  Without replaces: their two halves are always neighbours here.
"""
import os
import random
import sys

import cocotb

HERE = os.environ["QUESTION_DIR"]
sys.path[:0] = [HERE, os.path.join(HERE, "..", "..", "tb_itch")]
import conflicts as C  # noqa: E402
import test_book as T  # noqa: E402
from conflicts import I  # noqa: E402


class Gaps:
    """In the place of a random generator in Bench.run: one call per cycle in which a message could be offered, 0 waits and 1 offers."""

    def __init__(self, at):
        self.say = [x for a, b in zip([-1] + at, at) for x in [0.0] * (b - a - 1) + [1.0]]
        self.k = 0

    def random(self):
        self.k += 1
        return self.say[self.k - 1]


def distances(msgs, cfg, far, near):
    """Cycle for every message, as conflicts.run gives it for "stall, cautious", with the two distances as arguments."""
    m, out, t, last = I.Model(cfg), [], -1, []
    for x in msgs:
        t += 1
        if x[0] in C.ORDER and len(x) == I.MSG_LEN[x[0]]:
            ref = I.be(x[11:19])
            e = m._lookup(ref)
            stock = cfg.watch.index(x[24:32]) if x[0] in b"AF" and x[24:32] in cfg.watch else e[1] if e else None
            for c, s0, k0 in last:
                t = max(t, c + (far if s0 == ref % C.SETS else near if k0 == stock and stock is not None else 1))
            last = [y for y in last if y[0] > t - 4] + [(t, ref % C.SETS, stock)]
        m._message(x)
        out.append(t)
    return out


@cocotb.test()
async def spacing(dut):
    b, waits = T.Bench(dut), 0
    for seed in range(8):
        rng = random.Random(seed)
        cfg = I.Cfg(sig_en=seed % 2, sig_edge=9, buy_px=1_500_000 + 25 * 100, max_exp=0xFFFFFFFF, qty=100)
        await b.start(cfg)
        msgs = [m for m in T.hot_traffic(rng, cfg, 2500, sets=(1, 6)[seed % 2], levels=(3, 20)[seed % 2], syms=(1, 2, I.N_SYM)[seed % 3],
                                         crossed=seed % 4 < 2, deep=seed % 2 == 1) if m[0] != 85]
        at = distances(msgs, cfg, int(os.environ["FAR"]), int(os.environ["NEAR"]))
        waits += at[-1] + 1 - len(msgs)
        await b.run(msgs, 0.5, Gaps(at))
        assert len(b.model.tobs) > 400, "hardly any message changes the book"
    assert waits > 1000
    dut._log.info(f"{waits} cycles waited")

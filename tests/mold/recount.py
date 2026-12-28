#!/usr/bin/env python3
"""The counts of loss.cpp once more for some of the losses:  recount.py FOLDER go:PACKET|reset:PACKET ...

With the Python model instead of the C++ port, whole packets instead of single messages, and the exchange's book of model/itch_replay.py.  One line per loss: COLUMNS below, which run.py
compares with the same columns of loss.cpp.
"""
import json
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "model"))
import itch50 as I                                                   # noqa: E402
import itch_replay as R                                              # noqa: E402

COLUMNS = "packet held steps own wrong gone ghosts holes off ghost_top stuck orders missing more empty".split()


class Design(I.Model):
    """The golden model, and next to it the exchange's book, which gets the lost packet as well."""

    def __init__(self, cfg, full=None, nframes=0):
        super().__init__(cfg)
        self.full, self.nframes = full or R.FullBook(cfg.watch), nframes
        self.top = [(None, None)] * I.N_SYM                          # best bid and ask of each stock
        self.steps = {}                                              # by place in the feed, for each message that changes the exchange's book: stock, top, is one of its prices empty?
        self.sent = {}                                               # and for each message that sends an order: does nobody sell at its price?

    def _message(self, m):
        tobs, orders = len(self.tobs), len(self.orders_tx)
        super()._message(m)
        sym, at = self.full.apply(m), self.emit_pos[-1]
        if len(self.tobs) > tobs:
            t = self.tobs[-1]
            self.top[t.sym] = (t.bid_px if t.bid_vld else None, t.ask_px if t.ask_vld else None)
        if sym is not None:
            self.steps[at] = (sym, self.top[sym], any(self.empty(sym)))
        if len(self.orders_tx) > orders:
            self.sent[at] = min(self.full.lvl[sym][1], default=1 << 32) > I.be(self.orders_tx[-1][70:74])

    def empty(self, sym):
        """Is the best bid, the best ask a price at which nobody has an order?"""
        return [px is not None and px not in side for px, side in zip(self.top[sym], self.full.lvl[sym])]


def blocks(f):
    at = I.BLOCKS_OFF
    for _ in range(I.be(f[60:62])):
        n = I.be(f[at:at + 2])
        yield f[at + 2:at + 2 + n]
        at += 2 + n


def main():
    folder, jobs = sys.argv[1], [(how, int(n)) for how, n in (a.split(":") for a in sys.argv[2:])]
    k = json.load(open(os.path.join(folder, "replay.json")))["cfg"]
    cfg = I.Cfg(base_px=k["base_px"], buy_px=k["buy_px"], sig_en=k["sig_en"], sig_edge=k["sig_edge"], watch=[bytes.fromhex(w) for w in k["watch"]])
    raw, pos, frames = open(os.path.join(folder, "frames.bin"), "rb").read(), 0, []
    while pos < len(raw):
        n, = struct.unpack_from("<I", raw, pos)
        frames.append(raw[pos + 4:pos + 4 + n])
        pos += 4 + n
    whole = Design(cfg)
    for f in frames:
        whole.process_frame(f)
    for how, lost in jobs:
        d, held = Design(cfg), []
        for f in frames[:lost]:
            d.process_frame(f)
        if how == "reset":
            d = Design(cfg, d.full, d.nframes)
        for m in blocks(frames[lost]):
            held.append(d.full.apply(m))
        d.nframes += 1
        if how == "reset":                                          # the next packet is far ahead of number 1: the design waits for a second one that agrees, and its messages are lost, too
            at = I.BLOCKS_OFF
            for m in blocks(frames[lost + 1]):
                sym, at = d.full.apply(m), at + 2 + len(m)
                if sym is not None:
                    d.steps[lost + 1, at - 1] = (sym, d.top[sym], any(d.empty(sym)))
        for f in frames[lost + 1:]:
            d.process_frame(f)
        if d.st["gaps"] != 1 or d.st["far"] != (how == "reset"):
            sys.exit(f"packet {lost}: {d.st['gaps']} gaps")
        steps = {at: s for at, s in d.steps.items() if at[0] > lost}
        due, sent = ({at for at in x.sent if at[0] > lost} for x in (whole, d))
        gone = [d.empty(s) for s in range(I.N_SYM)]
        limit = lambda s: min(d.full.lvl[s][1], default=1 << 32) > cfg.buy_px                       # nobody sells at the trigger's limit or below
        print(lost, sum(s is not None for s in held), len(steps), sum(s[0] in held for s in steps.values()), sum(s[1] != whole.steps[at][1] for at, s in steps.items()),
              sum(s[2] for s in steps.values()), sum(e[0] not in d.full.orders for e in d.tbl.values()), sum(d._lookup(e[0]) is None for e in whole.tbl.values()),
              sum(a != b for a, b in zip(d.top, whole.top)), sum(map(any, gone)), sum(gone[s][1] and d.top[s][1] <= cfg.buy_px and limit(s) for s in range(I.N_SYM)),
              len(due), len(due - sent), len(sent - due), sum(d.sent[at] for at in sent), flush=True)


if __name__ == "__main__":
    main()

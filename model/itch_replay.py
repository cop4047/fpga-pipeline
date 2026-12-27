"""Replay of recorded or generated ITCH 5.0 traffic: readers, packetiser, burst generator, vector files, analysis.

Used by scripts/replay_itch_pcap.py (command line) and tb_itch/test_pipeline.py (test_replay_*).  Standard library only.

  read_itch(path)     Nasdaq's daily files: [u16 big-endian length][message] ..., plain or gzip, may be cut off
  read_pcap(path)     pcap (us or ns, either byte order) and pcapng, plain or gzip -> (ns, Ethernet frame)
  gen_burst(...)      synthetic multi-symbol messages with bursty arrival times
  packetise(...)      messages with times -> MoldUDP64 frames with the clock cycle in which each one starts
  Checked(...)        golden model plus an unlimited order book, to measure what the design's limits cost
  write_vectors(...)  everything the C++ baseline and the RTL harnesses need, from the same frames

Time unit on the wire: one cycle = 6.4 ns = 8 bytes at 10 Gb/s.
"""
from __future__ import annotations

import gzip
import json
import math
import os
import random
import struct
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

import itch50 as I

CYCLE_PS = 6400
GAP_CYCLES = 3                 # preamble 8 + checksum 4 + inter-frame gap 12 bytes
MAX_FRAME = 1514               # without checksum
TimedMsg = Tuple[int, bytes]   # (ns since midnight, message)


# ------------------------------------------------------------------ readers
def _open(path: str):
    with open(path, "rb") as fh:
        magic = fh.read(2)
    return gzip.open(path, "rb") if magic == b"\x1f\x8b" else open(path, "rb")


def msg_ns(m: bytes) -> int:
    return int.from_bytes(m[5:11], "big")


def read_itch(path: str, chunk: int = 1 << 22) -> Iterator[bytes]:
    """Messages of a length-prefixed file.  A download that stops in the middle of the gzip stream is read up to there."""
    buf = b""
    with _open(path) as fh:
        while True:
            try:
                new = fh.read1(chunk) if hasattr(fh, "read1") else fh.read(chunk)
            except EOFError:
                return
            if not new:
                return
            buf += new
            pos, n = 0, len(buf)
            while pos + 2 <= n:
                end = pos + 2 + (buf[pos] << 8 | buf[pos + 1])
                if end > n:
                    break
                yield buf[pos + 2:end]
                pos = end
            buf = buf[pos:]


def read_pcap(path: str) -> Iterator[Tuple[int, bytes]]:
    with _open(path) as fh:
        head = fh.read(4)
        kinds = {b"\xd4\xc3\xb2\xa1": ("<", 1000), b"\xa1\xb2\xc3\xd4": (">", 1000),
                 b"\x4d\x3c\xb2\xa1": ("<", 1), b"\xa1\xb2\x3c\x4d": (">", 1)}
        if head in kinds:
            e, mul = kinds[head]
            link = struct.unpack(e + "HHiIII", fh.read(20))[5] & 0xFFFF
            if link != 1:
                raise ValueError(f"{path}: link type {link}, only Ethernet (1) is supported")
            while len(h := fh.read(16)) == 16:
                sec, frac, cap, orig = struct.unpack(e + "IIII", h)
                data = fh.read(cap)
                if len(data) < cap:
                    return                                  # file cut off
                if cap < orig:
                    raise ValueError(f"{path}: frames were cut at {cap} bytes when they were captured")
                yield sec * 10**9 + frac * mul, data
        elif head == b"\x0a\x0d\x0d\x0a":
            yield from _read_pcapng(fh, path)
        else:
            raise ValueError(f"{path}: neither pcap nor pcapng")


def _read_pcapng(fh, path: str) -> Iterator[Tuple[int, bytes]]:
    e, ifs, typ = "<", [], 0x0A0D0D0A
    while True:
        raw = fh.read(4)
        if typ == 0x0A0D0D0A:                               # section header: byte order comes with the magic
            magic = fh.read(4)
            e = "<" if magic == b"\x4d\x3c\x2b\x1a" else ">"
            ifs = []
            total = struct.unpack(e + "I", raw)[0]
            fh.read(total - 12)
        else:
            if len(raw) < 4:
                return
            total = struct.unpack(e + "I", raw)[0]
            body = fh.read(total - 12)
            fh.read(4)
            if len(body) < total - 12:
                return
            if typ == 1:                                    # interface: link type and time resolution
                link, _, _snap = struct.unpack(e + "HHI", body[:8])
                if link != 1:
                    raise ValueError(f"{path}: link type {link}, only Ethernet (1) is supported")
                per_s, pos = 10**6, 8
                while pos + 4 <= len(body):
                    code, ln = struct.unpack(e + "HH", body[pos:pos + 4])
                    if code == 9:
                        r = body[pos + 4]
                        per_s = 1 << (r & 0x7F) if r & 0x80 else 10 ** r
                    pos += 4 + (ln + 3) // 4 * 4
                    if code == 0:
                        break
                ifs.append(per_s)
            elif typ == 6:                                  # enhanced packet
                i, hi, lo, cap, orig = struct.unpack(e + "IIIII", body[:20])
                if cap < orig:
                    raise ValueError(f"{path}: frames were cut at {cap} bytes when they were captured")
                yield (hi << 32 | lo) * 10**9 // ifs[i], body[20:20 + cap]
        raw = fh.read(4)
        if len(raw) < 4:
            return
        typ = struct.unpack(e + "I", raw)[0]


def write_pcap(path: str, frames: Iterable[Tuple[int, bytes]]) -> None:
    with open(path, "wb") as fh:
        fh.write(struct.pack("<IHHiIII", 0xA1B23C4D, 2, 4, 0, 0, 65535, 1))
        for ns, f in frames:
            fh.write(struct.pack("<IIII", ns // 10**9, ns % 10**9, len(f), len(f)) + f)


# ---------------------------------------------------------------- wire timing
def beats(f: bytes) -> int:
    return (len(f) + 7) // 8


def packetise(msgs: List[TimedMsg], cfg: I.Cfg, seq: int, start_cycle: int) -> Tuple[List[bytes], List[int]]:
    """MoldUDP64 frames on a 10 Gb/s link: whenever the link is free, everything that is due goes out in one frame.

    There is nothing to tune: a lone message gets its own frame, a burst fills larger frames while the link is busy.
    Nasdaq's files do not record the packets of the real feed, so this rule is an assumption."""
    frames, starts = [], []
    if not msgs:
        return frames, starts
    t0 = msgs[0][0]
    due = [start_cycle + -(-(t - t0) * 1000 // CYCLE_PS) for t, _ in msgs]
    i, free = 0, start_cycle
    while i < len(msgs):
        now, j, size = max(due[i], free), i, I.BLOCKS_OFF
        while j < len(msgs) and due[j] <= now and size + 2 + len(msgs[j][1]) <= MAX_FRAME:
            size += 2 + len(msgs[j][1])
            j += 1
        f = I.build_frame([m for _, m in msgs[i:j]], cfg, seq + i)
        frames.append(f)
        starts.append(now)
        free = now + beats(f) + GAP_CYCLES
        i = j
    return frames, starts


def starts_from_times(caps: List[Tuple[int, bytes]], start_cycle: int = 0) -> List[int]:
    """Start cycles of captured frames; a frame never starts before the previous one has left a 10 Gb/s link."""
    out, free = [], start_cycle
    for ns, f in caps:
        s = max(start_cycle + -(-(ns - caps[0][0]) * 1000 // CYCLE_PS), free)
        out.append(s)
        free = s + beats(f) + GAP_CYCLES
    return out


# ------------------------------------------------------------- the real book
class FullBook:
    """Every order of the watched stocks: no price window, no table size."""

    def __init__(self, watch: List[bytes]):
        self.sym = {w: i for i, w in reversed(list(enumerate(watch)))}
        self.orders: Dict[int, list] = {}                                   # ref -> [sym, side, px, shares]
        self.lvl = [({}, {}) for _ in watch]

    def _move(self, sym: int, side: int, px: int, d: int) -> None:
        q = self.lvl[sym][side]
        v = q.get(px, 0) + d
        if v:
            q[px] = v
        else:
            del q[px]

    def _add(self, ref: int, sym: int, side: int, px: int, shs: int) -> None:
        self.orders[ref] = [sym, side, px, shs]
        self._move(sym, side, px, shs)

    def apply(self, m: bytes) -> Optional[int]:
        """Symbol whose book changed, or None."""
        t = m[0]
        if t in (65, 70):                                                   # A F
            sym = self.sym.get(m[24:32])
            if sym is not None:
                self._add(I.be(m[11:19]), sym, int(m[19] == I.SIDE_S), I.be(m[32:36]), I.be(m[20:24]))
            return sym
        if t not in (68, 69, 67, 88, 85):                                   # D E C X U
            return None
        ref = I.be(m[11:19])
        o = self.orders.get(ref)
        if o is None:
            return None
        sym, side, px, rem = o
        d = min(rem, I.be(m[19:23])) if t in (69, 67, 88) else rem
        self._move(sym, side, px, -d)
        o[3] -= d
        if o[3] == 0 or t in (68, 85):
            del self.orders[ref]
        if t == 85:
            self._add(I.be(m[19:27]), sym, side, I.be(m[31:35]), I.be(m[27:31]))
        return sym

    def best(self, sym: int) -> Tuple[int, int, int, int]:
        b, a = self.lvl[sym]
        return (1, max(b)) + ((1, min(a)) if a else (0, 0)) if b else (0, 0) + ((1, min(a)) if a else (0, 0))

    def as_adds(self, ts: int) -> List[bytes]:
        """The live orders as Add messages, oldest reference first."""
        names = {i: w for w, i in self.sym.items()}
        return [I.pack_add(r, I.SIDE_S if o[1] else I.SIDE_B, o[3], names[o[0]], o[2], ts=ts) for r, o in sorted(self.orders.items())]


class Checked(I.Model):
    """The golden model next to a FullBook fed with the same messages: how often is the design's best bid and ask the real one?"""

    def __init__(self, cfg: I.Cfg):
        super().__init__(cfg)
        self.full = FullBook(cfg.watch)
        self.tob = [(0, 0, 0, 0)] * I.N_SYM
        self.on = False                                 # start counting (after the opening book)
        self.open_drops: List[int] = []                 # reasons for opening orders the design could not hold
        self.n = dict(watched=0, bbo_right=0, adds=0, add_bad_price=0, add_collision=0, best_in_window=0,
                      bbo_right_in_window=0)
        self.types: Dict[str, int] = {}
        self.tob_msg: List[int] = []                    # per top-of-book event: index into `emitted`
        self.half_msg: set = set()                      # those of them where a replace only took the old order out (the new one cannot be stored)

    def _message(self, m: bytes) -> None:
        nt, nd = len(self.tobs), len(self.drops)
        super()._message(m)
        if len(self.tobs) > nt:
            t = self.tobs[-1]
            self.tob[t.sym] = (t.bid_vld, t.bid_px, t.ask_vld, t.ask_px)
            self.tob_msg.append(len(self.emitted) - 1)
            if len(self.drops) > nd:
                self.half_msg.add(len(self.emitted) - 1)
        sym = self.full.apply(m)
        if not self.on:
            self.open_drops += self.drops[nd:]
            return
        k = chr(m[0])
        self.types[k] = self.types.get(k, 0) + 1
        if sym is None:
            return
        n = self.n
        n["watched"] += 1
        if k in "AF":
            n["adds"] += 1
            if len(self.drops) > nd:
                n["add_bad_price"] += self.drops[-1] == I.R_BAD_PRICE
                n["add_collision"] += self.drops[-1] in (I.R_COLLISION, I.R_DUP_REF)
        best = self.full.best(sym)
        right = self.tob[sym] == best
        inside = best[0] and best[2] and self._level(best[1], sym) is not None and self._level(best[3], sym) is not None
        n["bbo_right"] += right
        n["best_in_window"] += bool(inside)
        n["bbo_right_in_window"] += bool(inside and right)


# ------------------------------------------------- window of a recorded session
def shift_price(m: bytes, off: int) -> bytes:
    at = {65: 32, 70: 32, 85: 31}.get(m[0])
    if at is None or not off:
        return m
    return m[:at] + struct.pack(">I", max(0, I.be(m[at:at + 4]) - off)) + m[at + 4:]


def cut_window(msgs: Iterable[bytes], cfg: I.Cfg, start_ns: int, count: int, shift: bool, own: bool = False):
    """(opening book as Adds, [(ns, message)], price offset per symbol) for `count` messages of the full feed from start_ns.

    The opening book and the offsets use only messages before start_ns.  With `shift` every watched stock is moved by a whole
    number of ticks, so that its mid price at start_ns is the middle of the design's price window; sizes, order,
    spreads and price changes stay as they are.  That is how eight stocks fit one common base price.
    With `own` the prices stay as they are, and every stock gets a window of its own instead: base price, threshold and collar in `cfg` move by the same
    number of ticks the other way, so the design has the same levels and the same orders to decide as with `shift`."""
    book, off = FullBook(cfg.watch), [0] * len(cfg.watch)
    opening: Optional[List[bytes]] = None
    out: List[TimedMsg] = []
    start = start_ns.to_bytes(6, "big")
    for m in msgs:
        if opening is None and m[5:11] >= start:
            if shift or own:
                for s in range(len(cfg.watch)):
                    bv, bp, av, ap = book.best(s)
                    if bv and av:
                        off[s] = ((bp + ap) // 2 - I.at(cfg.base_px, s)) // cfg.tick * cfg.tick - I.N_LVL // 2 * cfg.tick
                if own:
                    moved = lambda v: [min(max(x + d, 0), 2**32 - 1) for x, d in zip(I.each(v), off)]
                    cfg.base_px, cfg.buy_px = moved(cfg.base_px), moved(cfg.buy_px)
                    if cfg.col_lo != 0 or cfg.col_hi != 0xFFFFFFFF:
                        cfg.col_lo, cfg.col_hi = moved(cfg.col_lo), moved(cfg.col_hi)
                    off = [0] * len(off)
            opening = [shift_price(a, off[book.sym[a[24:32]]]) for a in book.as_adds(start_ns)]
        sym = book.apply(m)
        if opening is not None:
            out.append((msg_ns(m), m if sym is None else shift_price(m, off[sym])))
            if len(out) == count:
                break
    if opening is None:
        raise ValueError("the file ends before the start of the window")
    return opening, out, off


# ------------------------------------------------------------------ generator
def gen_burst(rng: random.Random, cfg: I.Cfg, count: int, *, others: int = 40, watched_share: float = 0.5,
              burst_len: float = 12.0, burst_gap_ns: float = 60.0, quiet_ns: float = 4000.0,
              start_ns: int = 34_200_000_000_000) -> List[TimedMsg]:
    """Synthetic full-feed traffic: the watched stocks and `others` more share one stream of order references.

    Messages arrive in bursts (geometric length, exponential gaps) with quiet periods between them, and a burst stays mostly on one
    stock.  Each stock has a mid price that walks, uncrossed quotes that crowd around it, small and large sizes, and orders that
    leave by delete, cancel, execution at the best price, or replace.  Everything is well-formed; damaged traffic is gen_traffic's job."""
    names = list(cfg.watch) + [b"%-8s" % (b"ZZ%03d" % i) for i in range(others)]
    nw = len(cfg.watch)
    w = [watched_share / nw / (1 + i * 0.3) for i in range(nw)] + [(1 - watched_share) / max(others, 1)] * others
    mid = [rng.uniform(22, 42) if i < nw else 30.0 for i in range(len(names))]
    book: List[Dict[int, list]] = [{} for _ in names]                         # ref -> [side, level, shares]
    ref, ns, left, sym = 3_000_000, float(start_ns), 0, 0
    out: List[TimedMsg] = []

    def shares() -> int:
        return rng.choice((1, rng.randint(1, 99), 100, 100, 100, 200, 100 * rng.randint(1, 20), rng.randint(1, 5000)))

    while len(out) < count:
        if left <= 0:
            left = 1 + int(rng.expovariate(1 / burst_len))
            ns += rng.expovariate(1 / quiet_ns)
            sym = rng.choices(range(len(names)), w)[0]
        else:
            ns += rng.expovariate(1 / burst_gap_ns)
            if rng.random() < 0.15:
                sym = rng.choices(range(len(names)), w)[0]
        left -= 1
        t, live, r = int(ns), book[sym], rng.random()
        if r < 0.03:
            out.append((t, I.pack_other(rng.choice((ord("P"), ord("I"), ord("Q"), ord("H"))), ts=t)))
            continue
        mid[sym] = min(max(mid[sym] + rng.gauss(0, 0.12), 14), 50)
        bids = [o[1] for o in live.values() if o[0] == 0]
        asks = [o[1] for o in live.values() if o[0] == 1]
        bb, ba = max(bids, default=-1000), min(asks, default=1000)

        def level(side: int) -> int:
            d = int(rng.expovariate(1 / 2.5)) + (0 if rng.random() < 0.98 else 40)      # a few far outside the window
            lv = int(mid[sym]) - d if side == 0 else int(mid[sym]) + 1 + d
            return min(lv, ba - 1) if side == 0 else max(lv, bb + 1)

        if len(live) < 6 or r < 0.03 + 0.46 * min(1.0, 40 / len(live)):
            side = int(len(asks) < len(bids)) if len(live) < 6 else rng.randrange(2)
            ref += rng.randint(1, 4)
            lv, q = level(side), shares()
            live[ref] = [side, lv, q]
            out.append((t, I.pack_add(ref, I.SIDE_S if side else I.SIDE_B, q, names[sym], cfg.px(sym if sym < nw else 0, lv),
                                      mpid=rng.random() < 0.02, ts=t)))
            continue
        side = rng.randrange(2)
        touch = [k for k, o in live.items() if o[0] == side and o[1] == (ba if side else bb)]
        x = rng.random()
        k = rng.choice(touch) if touch and x < 0.5 else rng.choice(list(live))
        o = live[k]
        kind = rng.choices("DEXUC", (68, 10, 4, 17, 1))[0]
        if kind == "U":
            ref += rng.randint(1, 4)
            lv, q = level(o[0]), shares()
            del live[k]
            live[ref] = [o[0], lv, q]
            out.append((t, I.pack_replace(k, ref, q, cfg.px(sym if sym < nw else 0, lv), ts=t)))
        elif kind == "D":
            del live[k]
            out.append((t, I.pack_delete(k, ts=t)))
        else:
            q = rng.choice((o[2], max(1, o[2] // 2), 1))
            o[2] -= q
            if o[2] == 0:
                del live[k]
            out.append((t, I.pack_cancel(k, q, ts=t) if kind == "X" else
                        I.pack_exec(k, q, with_price=kind == "C", px=cfg.px(sym if sym < nw else 0, o[1]), ts=t)))
    return out


# ---------------------------------------------------------------- vector files
CFG_KEYS = ("base_px", "buy_px", "qty", "en", "md_dport", "dst_mac", "src_mac", "src_ip", "dst_ip", "sport", "o_dport", "tick",
            "sig_en", "sig_edge", "x_guard", "max_qty", "max_exp", "col_lo", "col_hi", "kill", "tif", "min_qty", "trading")


def cfg_text(v: I.PerStock) -> str:
    """One number for all stocks, or one per stock with commas between them."""
    return str(int(v)) if isinstance(v, int) else ",".join(map(str, I.each(v)))


def cfg_value(s: str) -> I.PerStock:
    return [int(x) for x in s.split(",")] if "," in s else int(s)


def write_vectors(out: str, cfg: I.Cfg, frames: List[bytes], m: I.Model) -> None:
    """frames.bin and expected.txt (format: baseline/gen_itch_vectors.py) from a model that has processed the frames."""
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "frames.bin"), "wb") as fh:
        for f in frames:
            fh.write(struct.pack("<I", len(f)) + f)
    with open(os.path.join(out, "expected.txt"), "w") as fh:
        for k in CFG_KEYS:
            fh.write(f"CFG {k} {cfg_text(getattr(cfg, k))}\n")
        fh.write(f"CFG session {cfg.session.hex()}\n")
        ouch = cfg.tok_prefix + cfg.firm + cfg.display + cfg.capacity + cfg.iso + cfg.cross + cfg.customer
        fh.write(f"CFG ouch {ouch.hex()}\n")
        for i, w in enumerate(cfg.watch):
            fh.write(f"CFG watch{i} {w.hex()}\n")
        for t in m.tobs:
            fh.write(f"TOB {t.sym} {t.bid_vld} {t.bid_px} {t.ask_vld} {t.ask_px}\n")
        for r in m.drops:
            fh.write(f"DROP {r}\n")
        for o in m.orders_tx:
            fh.write(f"ORD {o.hex()}\n")
        for sym, why in m.rejects:
            fh.write(f"REJ {sym} {why}\n")
        s = m.st
        fh.write("COUNTS {} {} {} {} {} {} {} {} {} {} {} {}\n".format(
            s["frm_good"], s["frm_bad"], s["msgs"], s["ignored"], s["gaps"], s["dups"],
            s["heartbeats"], s["eos"], s["trunc"], len(m.drops), len(m.orders_tx), s["far"]))


def write_replay(out: str, cfg: I.Cfg, frames: List[bytes], starts: List[int], opening_frames: int, m: Checked, info: dict) -> None:
    """The vectors plus the time axis, for baseline/cpu_itch50 --replay and tb_itch/replay (both read the binary files):

    starts.bin   u64 per frame: cycle in which its first beat is on the wire
    tobpos.bin   u32 frame, u32 byte per top-of-book event: where the last byte of the message that caused it is
    ordpos.bin   the same per order
    replay.json  configuration, number of opening frames (loaded before the measurement starts), free-form info"""
    write_vectors(out, cfg, frames, m)
    with open(os.path.join(out, "expected.txt"), "a") as fh:
        fh.write(f"OPEN {opening_frames}\n")
    with open(os.path.join(out, "starts.bin"), "wb") as fh:
        fh.write(struct.pack(f"<{len(starts)}Q", *starts))
    for name, idx in (("tobpos.bin", m.tob_msg), ("ordpos.bin", m.order_msg)):
        with open(os.path.join(out, name), "wb") as fh:
            fh.write(b"".join(struct.pack("<II", *m.emit_pos[i]) for i in idx))
    d = {k: getattr(cfg, k) for k in CFG_KEYS}
    d.update(session=cfg.session.hex(), watch=[w.hex() for w in cfg.watch])
    with open(os.path.join(out, "replay.json"), "w") as fh:
        json.dump(dict(cfg=d, opening_frames=opening_frames, info=info), fh, indent=1)


def pct(v: List[float], p: float) -> float:
    """Nearest-rank percentile of a sorted list."""
    return v[max(0, math.ceil(len(v) * p / 100 - 1e-9) - 1)]

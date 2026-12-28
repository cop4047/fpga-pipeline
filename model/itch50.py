"""Golden model for the ITCH 5.0 / MoldUDP64 version of mdpipe.

Rules are written up in docs/ITCH50.md; layouts follow Nasdaq's TotalView-ITCH
5.0 and MoldUDP64 specifications.  This module is the single source of truth for
the C++ baseline (baseline/cpu_itch50.cpp) and, later, the RTL testbench.

Frame:  Ethernet 14 | IPv4 20 | UDP 8 | MoldUDP64 20 | blocks
Block:  length[2] + message[length]            (big-endian, packed back to back)
Orders: Ethernet 14 | IPv4 20 | UDP 8 | OUCH 4.2 Enter Order 49
"""
from __future__ import annotations

import os
import random
import struct
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Union

import mdp_model as L  # legacy ITCH-lite model: Cfg, Tob

# ----------------------------------------------------------------- parameters
# SYM_W and ORD_AW follow the RTL parameters; the environment selects another size (the testbench Makefile sets both)
SYM_W = int(os.environ.get("SYM_W", "3"))
N_SYM = 1 << SYM_W
N_SYM_ALL = (1 << N_SYM) - 1
LVL_W = 6
N_LVL = 1 << LVL_W
ORD_AW = int(os.environ.get("ORD_AW", "12"))
N_SET = 1 << ORD_AW            # the order table has N_SET sets, picked by the low bits of the reference,
WAY_W = 2
N_WAY = 1 << WAY_W             # of N_WAY orders each,
N_ORD = N_SET * N_WAY
KEY_W = 12                     # which must differ in the next KEY_W bits
N_KEY = 1 << (ORD_AW + KEY_W)  # so two references that are equal modulo N_KEY are never stored at the same time

MOLD_OFF = 42          # MoldUDP64 header
BLOCKS_OFF = 62        # first message block
MIN_BLOCK = 12         # shortest real ITCH message; shorter blocks end the packet (counted as trunc)
EOS_COUNT = 0xFFFF

SIDE_B, SIDE_S = 0x42, 0x53
# length of the messages about orders; every other type is counted as "ignored", also H, which only says whether a stock trades
MSG_LEN = {ord("A"): 36, ord("F"): 40, ord("E"): 31, ord("C"): 36,
           ord("X"): 23, ord("D"): 19, ord("U"): 35}
TRADING_ACTION, TRADING_ACTION_LEN = ord("H"), 25
# lengths used when generating messages the book ignores
IGNORED_LEN = {ord("S"): 12, ord("R"): 39, ord("H"): 25, ord("Y"): 20, ord("P"): 44,
               ord("Q"): 40, ord("B"): 19, ord("I"): 50, ord("N"): 20}

# drop reasons (4-bit code on the RTL drop port)
R_BAD_LEN, R_BAD_SIDE, R_NOT_WATCHED, R_BAD_PRICE = 1, 2, 3, 4
R_BAD_QTY, R_COLLISION, R_DUP_REF, R_UNK_REF = 5, 6, 7, 8
REASON_NAMES = {1: "BAD_LEN", 2: "BAD_SIDE", 3: "NOT_WATCHED", 4: "BAD_PRICE",
                5: "BAD_QTY", 6: "COLLISION", 7: "DUP_REF", 8: "UNK_REF"}

# risk-reject reasons (bit mask on the RTL reject port; several can be set at once)
RJ_QTY, RJ_COLLAR, RJ_EXPOSURE, RJ_KILL = 1, 2, 4, 8

SIG_MAX_SPREAD = 31            # ticks; a wider (or locked / crossed) book gives no microprice signal
SIG_QW = 24                    # best bid + best ask size must be below 2^SIG_QW shares, else no signal

# limits of OUCH 4.2, enforced on top of the configured risk limits
OUCH_MAX_QTY = 999_999         # shares must be below 1,000,000
OUCH_MAX_PX = 1_999_999_900    # $199,999.9900; from $200,000 on an order is treated as a market order
ORDER_FRAME_LEN = 91

STOCKS = [b"AAPL    ", b"MSFT    ", b"NVDA    ", b"TSLA    ", b"AMZN    ", b"META    ", b"GOOGL   ", b"AVGO    "][:N_SYM]
OTHER_STOCKS = [b"IBM     ", b"ORCL    ", b"AMD     ", b"INTC    ", b"F       "]


def be(b: bytes) -> int:
    return int.from_bytes(b, "big")


PerStock = Union[int, List[int]]     # a price setting: one value for all stocks, or one per stock


def at(v: PerStock, sym: int) -> int:
    return v if isinstance(v, int) else v[sym]


def each(v: PerStock) -> List[int]:
    v = [v] * N_SYM if isinstance(v, int) else list(v)
    assert len(v) == N_SYM and all(0 <= x < 1 << 32 for x in v), v
    return v


def bus(v: PerStock) -> int:
    """The setting as the RTL takes it: stock i at bits [32*i +: 32]."""
    return sum(x << (32 * i) for i, x in enumerate(each(v)))


# --------------------------------------------------------------------- config
@dataclass
class Cfg(L.Cfg):
    # Prices.  base_px, buy_px, col_lo and col_hi may be a list with one value per stock
    base_px: PerStock = 1_500_000      # Price(4): $150.0000 = level 0
    buy_px: PerStock = 1_500_000 + 25 * 100  # fire when best ask <= buy_px
    tick: int = 100                    # $0.01
    session: bytes = b"MDPIPE0001"
    watch: List[bytes] = field(default_factory=lambda: list(STOCKS))
    trading: int = N_SYM_ALL           # bit i: stock i trades when the reset ends; 0: not before the feed says so
    far: int = 128                     # a packet this many messages ahead, or more, is not used unless the one before it confirms its number
    # microprice signal: with sig_en, also require  best ask - microprice <= sig_edge / 16 tick
    sig_en: int = 0
    sig_edge: int = 8                  # 0..15 sixteenths of a tick; 0 never fires
    x_guard: int = 0                   # 1: no order for a stock whose own book is locked or crossed
    # pre-trade risk limits (defaults: wide open)
    max_qty: int = 0xFFFFFFFF          # largest order; an order of 0 shares is always refused
    max_exp: int = 0xFFFFFFFF          # largest sum of order shares sent per symbol since the last clear
    col_lo: PerStock = 0               # price collar, inclusive
    col_hi: PerStock = 0xFFFFFFFF
    kill: int = 0
    # OUCH 4.2 Enter Order fields that are the same for every order
    tok_prefix: bytes = b"MDPIPE"      # 6 characters; must change whenever the order counter restarts within a day
    tif: int = 0                       # 0 = immediate or cancel
    firm: bytes = b"    "              # blank = default firm of the OUCH account
    display: bytes = b"Y"              # anonymous, price to comply
    capacity: bytes = b"P"             # principal
    iso: bytes = b"N"
    min_qty: int = 0
    cross: bytes = b"N"                # continuous market
    customer: bytes = b"N"

    def px(self, sym: int, lvl: int) -> int:
        """Price of a level of a stock."""
        return at(self.base_px, sym) + lvl * self.tick

    def ip_csum(self) -> int:
        """IPv4 header checksum of the (constant) outbound header."""
        h = struct.pack(">BBHHHBBHII", 0x45, 0, ORDER_FRAME_LEN - 14, 0, 0x4000, 64, 17, 0, self.src_ip, self.dst_ip)
        s = sum(struct.unpack(">10H", h))
        while s >> 16:
            s = (s & 0xFFFF) + (s >> 16)
        return ~s & 0xFFFF


# ------------------------------------------------------------ message packers
def _hdr(t: int, locate: int = 0, tracking: int = 0, ts: int = 0) -> bytes:
    return bytes([t]) + struct.pack(">HH", locate, tracking) + (ts & (2**48 - 1)).to_bytes(6, "big")


def pack_add(ref: int, side: int, shs: int, stock: bytes, px: int, *, mpid: bool = False,
             ts: int = 0, locate: int = 0) -> bytes:
    m = _hdr(ord("F") if mpid else ord("A"), locate, 0, ts)
    m += struct.pack(">QBI", ref, side, shs) + stock + struct.pack(">I", px)
    return m + (b"NSDQ" if mpid else b"")


def pack_exec(ref: int, shs: int, *, with_price: bool = False, px: int = 0, ts: int = 0) -> bytes:
    m = _hdr(ord("C") if with_price else ord("E"), 0, 0, ts) + struct.pack(">QIQ", ref, shs, 77)
    return m + (b"Y" + struct.pack(">I", px) if with_price else b"")


def pack_cancel(ref: int, shs: int, ts: int = 0) -> bytes:
    return _hdr(ord("X"), 0, 0, ts) + struct.pack(">QI", ref, shs)


def pack_delete(ref: int, ts: int = 0) -> bytes:
    return _hdr(ord("D"), 0, 0, ts) + struct.pack(">Q", ref)


def pack_replace(old: int, new: int, shs: int, px: int, ts: int = 0) -> bytes:
    return _hdr(ord("U"), 0, 0, ts) + struct.pack(">QQII", old, new, shs, px)


def pack_trading_action(stock: bytes, state: bytes, reason: bytes = b"    ", ts: int = 0, locate: int = 0) -> bytes:
    """state: T trading, H halted, P paused, Q quotation only."""
    return _hdr(TRADING_ACTION, locate, 0, ts) + stock + state + b" " + reason


def pack_other(t: int, n: Optional[int] = None, ts: int = 0) -> bytes:
    n = IGNORED_LEN[t] if n is None else n
    return (_hdr(t, 0, 0, ts) + bytes(max(0, n - 11)))[:n]


# ------------------------------------------------------------- frame builder
def build_frame(msgs: List[bytes], cfg: Cfg, seq: int, *, count: Optional[int] = None,
                session: Optional[bytes] = None, ethertype: int = 0x0800, ihl: int = 0x45,
                proto: int = 17, dport: Optional[int] = None) -> bytes:
    """Ethernet+IPv4+UDP+MoldUDP64 frame; `count` overrides the header count."""
    n = len(msgs) if count is None else count
    sess = cfg.session if session is None else session
    payload = sess + struct.pack(">QH", seq, n)
    payload += b"".join(struct.pack(">H", len(m)) + m for m in msgs)
    udp_len = 8 + len(payload)
    ip_len = 20 + udp_len
    dp = cfg.md_dport if dport is None else dport
    f = struct.pack(">6s6sH", (0x01005E000001).to_bytes(6, "big"),
                    (0x020000000099).to_bytes(6, "big"), ethertype)
    f += struct.pack(">BBHHHBBHII", ihl, 0, ip_len, 0, 0x4000, 64, proto, 0, 0x0A000063, 0xEFC00001)
    f += struct.pack(">HHHH", 50000, dp, udp_len, 0)
    f += payload
    if len(f) < 60:
        f += bytes(60 - len(f))
    return f


def build_order_frame(cfg: Cfg, sym: int, px: int, qty: int, cid: int) -> bytes:
    """Ethernet+IPv4+UDP frame with one OUCH 4.2 Enter Order; the token is the prefix plus `cid` as 8 hex digits."""
    f = cfg.dst_mac.to_bytes(6, "big") + cfg.src_mac.to_bytes(6, "big") + b"\x08\x00"
    f += struct.pack(">BBHHHBBHII", 0x45, 0, ORDER_FRAME_LEN - 14, 0, 0x4000, 64, 17, cfg.ip_csum(), cfg.src_ip, cfg.dst_ip)
    f += struct.pack(">HHHH", cfg.sport, cfg.o_dport, ORDER_FRAME_LEN - 34, 0)
    f += struct.pack(">c14scI8sII4scccIcc", b"O", cfg.tok_prefix + b"%08X" % cid, b"B", qty, cfg.watch[sym], px,
                     cfg.tif, cfg.firm, cfg.display, cfg.capacity, cfg.iso, cfg.min_qty, cfg.cross, cfg.customer)
    assert len(f) == ORDER_FRAME_LEN
    return f


# ----------------------------------------------------------------- the model
class Model:
    def __init__(self, cfg: Cfg):
        self.cfg = cfg
        self.tbl: Dict[int, list] = {}              # reference modulo N_KEY -> [ref, sym, side(0=B,1=S), lvl, rem]
        self.used: Dict[int, int] = {}              # set -> orders in it
        self.lvl: Dict[Tuple[int, int, int], int] = {}
        self.fired = [False] * N_SYM
        self.trading = [bool(cfg.trading >> i & 1) for i in range(N_SYM)]
        self.exposure = [0] * N_SYM
        self.rejects: List[Tuple[int, int]] = []    # (symbol, reason mask) of every order the risk gate refused
        self.sig_stats = {"true": 0, "false": 0, "no_signal": 0}   # evaluations with the price condition true
        self.cid = 1
        self.expected = 1                           # number of the next message that has not been used; it never goes back
        self.cand: Optional[int] = None             # the same for a feed that is far ahead and that only one packet has shown so far
        self.emitted: List[bytes] = []              # messages handed to the book, in order
        self.emit_pos: List[Tuple[int, int]] = []   # per emitted message: (frame number, offset of its last byte)
        self.order_msg: List[int] = []              # per order: index into `emitted` of the message that triggered it
        self.nframes = 0
        self.tobs: List[L.Tob] = []
        self.drops: List[int] = []
        self.orders_tx: List[bytes] = []
        self.st = dict(frm_good=0, frm_bad=0, msgs=0, ignored=0, gaps=0, dups=0,
                       heartbeats=0, eos=0, trunc=0, far=0)

    # ---- packet level ------------------------------------------------------
    def process_frame(self, f: bytes) -> None:
        fno = self.nframes
        self.nframes += 1
        n = len(f)
        c = self.cfg
        if n < BLOCKS_OFF:
            self.st["frm_bad"] += 1
            return
        ok = (f[12:14] == b"\x08\x00" and f[14] == 0x45 and f[23] == 17
              and be(f[36:38]) == c.md_dport and f[42:52] == c.session)
        if not ok:
            self.st["frm_bad"] += 1
            return
        self.st["frm_good"] += 1
        seq, count = be(f[52:60]), be(f[60:62])
        has_msgs = count not in (0, EOS_COUNT)
        blocks: List[Tuple[bytes, int]] = []        # the complete ones: (message, offset of its last byte)
        pos = BLOCKS_OFF
        for _ in range(count if has_msgs else 0):
            ln = be(f[pos:pos + 2])
            if pos + 2 > n or ln < MIN_BLOCK or pos + 2 + ln > n:
                self.st["trunc"] += 1
                break
            blocks.append((f[pos + 2:pos + 2 + ln], pos + 1 + ln))
            pos += 2 + ln

        ahead = seq - self.expected
        confirmed = self.cand is not None and 0 <= seq - self.cand < c.far and len(blocks) > 0
        if ahead >= c.far and not confirmed:
            self.st["far"] += 1                     # perhaps a wrong number: nothing is used, but the next packet can confirm it
            self.cand = (seq + len(blocks)) % 2**64
            return
        if ahead >= 0:
            self.cand = None
        self.st["gaps"] += ahead > 0
        if not has_msgs:
            self.st["eos" if count == EOS_COUNT else "heartbeats"] += 1
        used = max(-ahead, 0)                       # so many at the front have been used already
        self.st["dups"] += len(blocks[:used])
        self.expected = (max(seq, self.expected) + len(blocks[used:])) % 2**64
        for m, end in blocks[used:]:
            self.st["msgs"] += 1
            self.emitted.append(m)
            self.emit_pos.append((fno, end))
            self._message(m)

    # ---- message level -----------------------------------------------------
    def _drop(self, r: int) -> None:
        self.drops.append(r)

    def _level(self, px: int, sym: int) -> Optional[int]:
        c = self.cfg
        base = at(c.base_px, sym)
        if px < base:
            return None
        d = px - base
        if d % c.tick:
            return None
        lv = d // c.tick
        return lv if lv < N_LVL else None

    def _lookup(self, ref: int):
        e = self.tbl.get(ref % N_KEY)
        return e if (e is not None and e[0] == ref) else None

    def _no_place(self, ref: int, gone: Optional[int] = None) -> Optional[int]:
        """Why the table cannot take a new order with this reference (None: it can), once the stored order `gone` has left."""
        o = self.tbl.get(ref % N_KEY)
        if o is not None and o[0] != gone:
            return R_DUP_REF if o[0] == ref else R_COLLISION
        left = gone is not None and gone % N_SET == ref % N_SET
        return R_COLLISION if self.used.get(ref % N_SET, 0) - left == N_WAY else None

    def _store(self, ref: int, sym: int, sd: int, lv: int, shs: int) -> None:
        self.tbl[ref % N_KEY] = [ref, sym, sd, lv, shs]
        self.used[ref % N_SET] = self.used.get(ref % N_SET, 0) + 1
        self.lvl[(sym, sd, lv)] = self.lvl.get((sym, sd, lv), 0) + shs

    def _forget(self, ref: int) -> None:
        del self.tbl[ref % N_KEY]
        self.used[ref % N_SET] -= 1

    def _message(self, m: bytes) -> None:
        t = m[0]
        if t not in MSG_LEN:
            self.st["ignored"] += 1
            if t == TRADING_ACTION and len(m) == TRADING_ACTION_LEN:
                for i, stock in enumerate(self.cfg.watch):
                    if stock == m[11:19]:
                        self.trading[i] = m[19] == ord("T")     # halted, paused, quotation only, anything else: no orders
            return
        if len(m) != MSG_LEN[t]:
            return self._drop(R_BAD_LEN)
        ch = chr(t)
        if ch in "AF":
            ref, side, shs = be(m[11:19]), m[19], be(m[20:24])
            stock, px = m[24:32], be(m[32:36])
            if side not in (SIDE_B, SIDE_S):
                return self._drop(R_BAD_SIDE)
            if stock not in self.cfg.watch:
                return self._drop(R_NOT_WATCHED)
            sym = self.cfg.watch.index(stock)
            lv = self._level(px, sym)
            if lv is None:
                return self._drop(R_BAD_PRICE)
            if shs == 0:
                return self._drop(R_BAD_QTY)
            why = self._no_place(ref)
            if why is not None:
                return self._drop(why)
            self._store(ref, sym, 1 if side == SIDE_S else 0, lv, shs)
            return self._post_update(sym)
        if ch in "EC" or ch == "X":
            ref, shs = be(m[11:19]), be(m[19:23])
            if shs == 0:
                return self._drop(R_BAD_QTY)
            return self._reduce(ref, shs)
        if ch == "D":
            return self._reduce(be(m[11:19]), None)
        # 'U' replace: the exchange has cancelled the old order in any case, so it goes even if the new one cannot be stored
        old, new, shs, px = be(m[11:19]), be(m[19:27]), be(m[27:31]), be(m[31:35])
        e = self._lookup(old)
        if e is None:
            return self._drop(R_UNK_REF)            # before the price is looked at: only the old order tells the stock, and with it the window
        _, sym, sd, olv, rem = e
        lv = self._level(px, sym)
        why = R_BAD_PRICE if lv is None else R_BAD_QTY if shs == 0 else self._no_place(new, gone=old)
        if why is not None:
            self._drop(why)
        self.lvl[(sym, sd, olv)] -= rem
        self._forget(old)
        if why is None:
            self._store(new, sym, sd, lv, shs)
        self._post_update(sym)

    def _reduce(self, ref: int, shs: Optional[int]) -> None:
        e = self._lookup(ref)
        if e is None:
            return self._drop(R_UNK_REF)
        _, sym, sd, lv, rem = e
        delta = rem if (shs is None or shs >= rem) else shs
        k = (sym, sd, lv)
        self.lvl[k] = self.lvl[k] - delta
        if rem - delta == 0:
            self._forget(ref)
        else:
            e[4] = rem - delta
        self._post_update(sym)

    def _best(self, sym: int):
        c = self.cfg
        bids = [l for (s, sd, l), q in self.lvl.items() if s == sym and sd == 0 and q]
        asks = [l for (s, sd, l), q in self.lvl.items() if s == sym and sd == 1 and q]
        bid = (1, c.px(sym, max(bids))) if bids else (0, 0)
        ask = (1, c.px(sym, min(asks))) if asks else (0, 0)
        return bid, ask

    def signal(self, sym: int, bp: int, ap: int) -> Optional[bool]:
        """Size-weighted microprice test, exact, no division.  None: the book gives no signal.

        micro = (bid_px * ask_sz + ask_px * bid_sz) / (bid_sz + ask_sz), therefore
        ask_px - micro = spread * ask_sz / (bid_sz + ask_sz), and with the spread S in ticks
        ask_px - micro <= sig_edge/16 tick   <=>   16 * S * ask_sz <= sig_edge * (bid_sz + ask_sz).
        For S = 1 this is a pure order-book-imbalance threshold.
        """
        c = self.cfg
        s = (ap - bp) // c.tick
        b = self.lvl[(sym, 0, (bp - at(c.base_px, sym)) // c.tick)]
        a = self.lvl[(sym, 1, (ap - at(c.base_px, sym)) // c.tick)]
        if not 1 <= s <= SIG_MAX_SPREAD or a + b >= 1 << SIG_QW or c.sig_edge == 0:
            return None
        return 16 * s * a <= c.sig_edge * (a + b)

    def risk(self, sym: int, px: int) -> int:
        """Pre-trade checks; 0 = send, otherwise the mask of every limit the order breaks."""
        c = self.cfg
        return ((RJ_QTY if c.qty == 0 or c.qty > min(c.max_qty, OUCH_MAX_QTY) else 0)
                | (RJ_COLLAR if not at(c.col_lo, sym) <= px <= min(at(c.col_hi, sym), OUCH_MAX_PX) else 0)
                | (RJ_EXPOSURE if self.exposure[sym] + c.qty > c.max_exp else 0)
                | (RJ_KILL if c.kill else 0))

    def clear_exposure(self, sym: int) -> None:
        self.exposure[sym] = 0

    def _post_update(self, sym: int) -> None:
        (bv, bp), (av, ap) = self._best(sym)
        self.tobs.append(L.Tob(sym, bv, bp, av, ap))
        cond = bool(self.cfg.en and self.trading[sym] and av and ap <= at(self.cfg.buy_px, sym))
        if self.cfg.x_guard and bv and bp >= ap:
            cond = False                        # an exchange that trades has no such book: what this one offers is gone
        if cond and self.cfg.sig_en:
            sig = self.signal(sym, bp, ap) if bv else None
            self.sig_stats["no_signal" if sig is None else "true" if sig else "false"] += 1
            cond = bool(sig)
        if cond and not self.fired[sym]:
            self.fired[sym] = True              # a refused order uses up the trigger: it must not fire later
            why = self.risk(sym, ap)
            if why:
                self.rejects.append((sym, why))
                return
            self.exposure[sym] += self.cfg.qty
            self.orders_tx.append(build_order_frame(self.cfg, sym, ap, self.cfg.qty, self.cid))
            self.order_msg.append(len(self.emitted) - 1)
            self.cid += 1
        elif not cond:
            self.fired[sym] = False


# ------------------------------------------------------------------ generator
def gen_traffic(rng: random.Random, cfg: Cfg, nframes: int, max_msgs: int = 10, halts: float = 0.0, jumps: float = 0.0) -> List[bytes]:
    """Constrained-random MoldUDP64/ITCH stream.

    A private model tracks the exact book so the generator can target live
    orders, delete the best ask to flip the trigger off and on again, and
    produce every kind of anomaly: wrong lengths, bad sides, unwatched stocks,
    off-tick and out-of-window prices, zero shares, duplicate and colliding
    refs, unknown refs, ignored message types, sequence gaps, duplicate and
    overlapping packets, heartbeats, end-of-session, and damaged headers.
    halts: the share of messages that are Trading Actions, see gen_halt; 0 changes nothing in the stream.
    jumps: how often packets with a wrong sequence number or a long outage come between, see jump; 0 changes nothing either.
    """
    gm = Model(cfg)
    tick = cfg.tick
    own = not isinstance(cfg.base_px, int)                        # every stock has its own window
    thrs = [(b - a) // tick for a, b in zip(each(cfg.base_px), each(cfg.buy_px))]
    st = {"ref": 10**12, "ts": 34_200_000_000_000, "seq": 1}
    frames: List[bytes] = []
    last_data: List[Optional[bytes]] = [None]
    unwatched_refs: List[int] = []

    def ts() -> int:
        st["ts"] += rng.randint(50, 5000)
        return st["ts"]

    def fresh_ref() -> int:                                       # one in four goes to one of four crowded sets of the order table
        st["ref"] += 1
        return st["ref"] * N_SET + rng.randrange(4) if rng.random() < 0.25 else st["ref"]

    def px_of(lvl: int, who=0) -> int:                            # who: a stock, or the reference of an order that a replace takes out
        if isinstance(who, bytes):
            who = cfg.watch.index(who) if who in cfg.watch else 0
        return cfg.px(who, lvl) % 2**32

    def px_for(lvl: int, ref: int) -> int:
        e = gm._lookup(ref)
        return px_of(lvl, e[1] if e else 0)

    def add(side: int, lo: int, hi: int, stock: Optional[bytes] = None, thr: bool = False) -> bytes:       # thr: lo and hi count from the threshold
        stock = stock or rng.choice(cfg.watch)
        d = thrs[cfg.watch.index(stock)] if thr else 0
        lvl = rng.randint(max(lo + d, 0) if lo > -N_LVL else 0, min(max(hi + d, 1 if side == SIDE_B else 0), N_LVL - 1))
        return pack_add(fresh_ref(), side, rng.randint(1, 5000), stock, px_of(lvl, stock),
                        mpid=rng.random() < 0.2, ts=ts())

    def odd(side: int, shs: int, lvl: int, ref: Optional[int] = None) -> bytes:
        ref = fresh_ref() if ref is None else ref
        stock = rng.choice(cfg.watch)
        return pack_add(ref, side, shs, stock, px_of(lvl, stock), ts=ts())

    def live_refs() -> List[int]:
        return [e[0] for e in gm.tbl.values()]

    def best_ask_ref(sym: int) -> Optional[int]:
        cand = [(e[3], e[0]) for e in gm.tbl.values() if e[1] == sym and e[2] == 1]
        return min(cand)[1] if cand else None

    def bad_msg() -> bytes:
        kind = rng.randrange(11)
        if kind == 0:                                             # wrong length for a known type
            t = rng.choice(list(MSG_LEN))
            return pack_other(t, MSG_LEN[t] + rng.choice((-3, -1, 1, 5)), ts())
        if kind == 1:
            return odd(0x58, 10, 5)
        if kind == 2:                                             # off-tick / below / beyond window
            k = rng.randrange(8 if own else 6)
            ref, stock = fresh_ref(), rng.choice(cfg.watch)
            other = rng.choice(cfg.watch) if k > 5 else stock     # a level of another stock is mostly none of this one
            p = (px_of(7, stock) + 1, px_of(7, stock) + tick - 1, px_of(-1, stock), px_of(N_LVL, stock), 0, 0xFFFFFFFF, px_of(20, other), px_of(20, other))[k]
            return pack_add(ref, SIDE_S, 10, stock, p % 2**32, ts=ts())
        if kind == 3:
            return odd(SIDE_B, 0, 5)
        if kind == 4:                                             # duplicate ref
            lr = live_refs()
            return odd(SIDE_B, 5, 9, rng.choice(lr) if lr else fresh_ref())
        if kind == 5:                                             # same set and key, different ref
            lr = live_refs()
            r = (rng.choice(lr) if lr else 7) + N_KEY * rng.randint(1, 3)
            return odd(SIDE_B, 5, 9, r)
        if kind == 6:                                             # unknown refs
            r = rng.choice([10**11 + rng.randrange(10**6), (unwatched_refs or [123])[-1]])
            return rng.choice((pack_delete(r, ts()), pack_exec(r, 5, ts=ts()),
                               pack_cancel(r, 5, ts()), pack_replace(r, fresh_ref(), 5, px_of(4), ts())))
        if kind == 7:                                             # zero shares
            lr = live_refs()
            r = rng.choice(lr) if lr else 5
            return rng.choice((pack_exec(r, 0, ts=ts()), pack_cancel(r, 0, ts()),
                               pack_replace(r, fresh_ref(), 0, px_for(4, r), ts())))
        if kind == 8:                                             # replace with bad price
            lr = live_refs()
            r = rng.choice(lr) if lr else 5
            if own and rng.random() < 0.5:                        # a level of another stock
                return pack_replace(r, fresh_ref(), 5, px_of(20, rng.choice(cfg.watch)), ts())
            return pack_replace(r, fresh_ref(), 5, px_for(N_LVL + 3, r), ts())
        if kind == 9:                                             # replace by a reference that is in use
            lr = live_refs()
            if len(lr) >= 2:
                a, b = rng.sample(lr, 2)
                return pack_replace(a, b, 5, px_for(6, a), ts())
            return pack_other(ord("S"), ts=ts())
        return pack_add(fresh_ref(), SIDE_S, 10, rng.choice(OTHER_STOCKS), px_of(5), ts=ts())

    def pick_msg() -> bytes:
        if halts and rng.random() < halts:
            return gen_halt(rng, cfg, gm.trading, ts())
        # Keep the live-order count bounded (like a real feed, orders leave the
        # book); otherwise the order table fills and everything collides.
        if len(gm.tbl) > 100 and rng.random() < 0.8:
            lr = live_refs()
            ref = rng.choice(lr)
            rem = gm.tbl[ref % N_KEY][4]
            return rng.choice((pack_delete(ref, ts()), pack_exec(ref, rem, ts=ts()),
                               pack_cancel(ref, max(rem // 2, 1), ts())))
        r = rng.random()
        if r < 0.07:
            return pack_other(rng.choice(list(IGNORED_LEN)), ts=ts())
        if r < 0.13:
            return bad_msg()
        if r < 0.22:                                              # unwatched stock add
            m = add(rng.choice((SIDE_B, SIDE_S)), 0, 40, rng.choice(OTHER_STOCKS))
            unwatched_refs.append(be(m[11:19]))
            return m
        r = rng.random()
        if r < 0.26:
            return add(SIDE_S, -10, 25, thr=True)
        if r < 0.38:
            return add(SIDE_S, -N_LVL, 0, thr=True)              # re-fire candidate
        if r < 0.52:
            return add(SIDE_B, -N_LVL, -3, thr=True)
        if r < 0.72:                                              # delete best ask (flips condition)
            ref = best_ask_ref(rng.randrange(N_SYM))
            if ref is not None:
                return pack_delete(ref, ts())
        if r < 0.74:
            lr = live_refs()
            if lr:
                return pack_delete(rng.choice(lr), ts())
        lr = live_refs()
        if lr:
            ref = rng.choice(lr)
            rem = gm.tbl[ref % N_KEY][4]
            q = rng.choice((1, max(rem // 2, 1), rem, rem + 7))
            k = rng.randrange(4)
            if k == 0:
                return pack_exec(ref, q, ts=ts())
            if k == 1:
                return pack_exec(ref, q, with_price=True, px=px_of(rng.randint(0, 63)), ts=ts())
            if k == 2:
                return pack_cancel(ref, q, ts())
            new, shs = fresh_ref(), rng.randint(1, 3000)
            return pack_replace(ref, new, shs, px_for(rng.randint(0, max(thrs[gm.tbl[ref % N_KEY][1]] + 20, 0)), ref), ts())
        return add(SIDE_B, 0, 20)

    def jump() -> List[bytes]:
        """Packets with wrong numbers, or with right ones after a long outage.  st["seq"] is the number that the exchange gives the next message."""
        def data(seq: int, n: int = 0) -> bytes:
            return build_frame([pick_msg() for _ in range(n or rng.randint(1, 3))], cfg, seq % 2**64)
        far, seq = cfg.far, st["seq"]
        wrong = rng.choice((1 << rng.randrange(64), far, far - 1, rng.randint(1, 4 * far), rng.getrandbits(64)))
        kind = rng.randrange(8)
        if kind < 3:                                              # one packet with a wrong number instead of the right one
            f = data(seq + wrong if kind else seq ^ wrong)
            st["seq"] += be(f[60:62])
            return [f] * rng.choice((1, 1, 2))                    # sometimes it comes twice
        if kind == 3:                                             # a heartbeat or an end of session with a wrong number
            return [build_frame([], cfg, (seq + wrong) % 2**64, count=rng.choice((0, EOS_COUNT)))] * rng.choice((1, 1, 2))
        if kind == 4:                                             # two in a row that agree: silence until the feed gets there, so not too far
            f, g = data(seq + far + rng.randint(-2, 2 * far), 1), None
            g = data(be(f[52:60]) + 1)
            st["seq"] += 1 + be(g[60:62])
            return [f, g]
        # an outage: the numbers go on far ahead, or just not far; between the first packets behind it may be an old one, a heartbeat, a copy, a wrong one
        st["seq"] += rng.choice((far - 2, far - 1, far, far + 1, rng.randint(far, 100 * far), rng.randint(far, 1 << 40)))
        out: List[bytes] = []
        for _ in range(3):
            f = data(st["seq"])
            st["seq"] += be(f[60:62])
            out.append(f)
            k = rng.randrange(8)
            if k == 0 and last_data[0] is not None:
                out.append(last_data[0])
            elif k == 1:
                out.append(build_frame([], cfg, st["seq"]))
            elif k == 2:
                out.append(f)
            elif k == 3:
                out.append(data(st["seq"] + wrong))
        return out

    for _ in range(nframes):
        if jumps and rng.random() < jumps:
            for f in jump():
                gm.process_frame(f)
                frames.append(f)
        r = rng.random()
        seq = st["seq"]
        if r < 0.03:                                              # heartbeat
            f = build_frame([], cfg, seq)
        elif r < 0.035:                                           # end of session
            f = build_frame([], cfg, seq, count=EOS_COUNT)
        elif r < 0.06 and last_data[0] is not None:               # whole-packet duplicate
            f = last_data[0]
        else:
            msgs: List[bytes] = []
            room = 1452
            for _k in range(rng.randint(1, 40 if rng.random() < 0.03 else max_msgs)):
                m = pick_msg()
                if room < len(m) + 2:
                    break
                room -= len(m) + 2
                msgs.append(m)
            kw = {}
            if rng.random() < 0.03:                               # lost messages -> gap
                seq += rng.randint(1, 6)
            elif rng.random() < 0.03:                             # overlapping retransmit
                seq = max(1, seq - rng.randint(1, 2))
            if rng.random() < 0.04:                               # damaged header
                kind = rng.randrange(8)
                if kind == 0:
                    kw["ethertype"] = 0x86DD
                elif kind == 1:
                    kw["ihl"] = 0x46
                elif kind == 2:
                    kw["proto"] = 6
                elif kind == 3:
                    kw["dport"] = cfg.md_dport + 1
                elif kind == 4:                                   # session differs in one byte
                    sess = bytearray(cfg.session)
                    sess[rng.choice((0, 5, 6, 9))] ^= 0x01        # high half, its edge, low half
                    kw["session"] = bytes(sess)
                elif kind == 5:
                    kw["count"] = len(msgs) + rng.randint(1, 3)
                elif kind == 6:
                    kw["count"] = rng.randint(0, max(len(msgs) - 1, 0))
            f = build_frame(msgs, cfg, seq, **kw)
            if rng.random() < 0.01:                               # truncated / runt
                f = f[:rng.choice((20, 40, 61, rng.randint(62, max(63, len(f) - 1))))]
            last_data[0] = f
            if len(f) >= BLOCKS_OFF and be(f[60:62]) not in (0, EOS_COUNT):
                st["seq"] = max(st["seq"], seq + be(f[60:62]))
        gm.process_frame(f)
        frames.append(f)
    return frames


def gen_halt(rng: random.Random, cfg: Cfg, trading: List[bool], ts: int = 0, syms: int = N_SYM) -> bytes:
    """A Trading Action.  Most are about a watched stock, and end a halt more often than they begin one, so that stocks trade most of the time.  The others must
    change nothing: another stock, a name that differs in one bit, a wrong length."""
    i = rng.randrange(syms)
    stop = trading[i] and rng.random() < 0.7
    m = pack_trading_action(cfg.watch[i], rng.choice((b"H", b"P", b"Q", b"H", b"P", b"Q", b"t", b"\x00", b"U")) if stop else b"T", rng.choice((b"LUDP", b"T1  ")), ts)
    kind = rng.randrange(12)
    if kind == 0:
        return pack_trading_action(rng.choice(OTHER_STOCKS), b"H", ts=ts)
    if kind == 1:
        b = bytearray(m)
        b[11 + rng.randrange(8)] ^= 1 << rng.randrange(8)
        return bytes(b)
    if kind == 2:
        return m[:24] if rng.random() < 0.5 else m + b" "
    return m


def damaged(rng: random.Random, frames: List[bytes], i: int) -> bytes:
    """A frame that a bad link may deliver in front of frames[i], and that the MAC flags.

    The rule is that such a frame counts as never received, so the model does not get to see it.  Every kind would do harm if somebody
    believed it: the next frame with nothing but its checksum wrong (the good copy behind it must not look like a duplicate), wrong
    bits, a cut, a later frame or a number far ahead (gap), an earlier frame, a heartbeat.
    """
    f = frames[i]
    kind = rng.randrange(8)
    if kind == 0:
        return f
    if kind == 1:                                                 # one wrong bit, anywhere
        b = bytearray(f)
        b[rng.randrange(len(b))] ^= 1 << rng.randrange(8)
        return bytes(b)
    if kind == 2:                                                 # a burst of errors behind the headers
        b = bytearray(f)
        at = rng.randrange(min(BLOCKS_OFF, len(b) - 1), len(b))
        for k in range(at, min(at + rng.randint(1, 12), len(b))):
            b[k] = rng.randrange(256)
        return bytes(b)
    if kind == 3:                                                 # cut off
        return f[:rng.randint(1, len(f))]
    if kind == 4:
        return frames[min(i + rng.randint(1, 5), len(frames) - 1)]
    if kind == 5:
        return frames[max(i - rng.randint(1, 5), 0)]
    b = bytearray(f + bytes(max(0, BLOCKS_OFF - len(f))))
    b[52:60] = ((be(bytes(b[52:60])) + rng.randint(1, 1 << 40)) & (2**64 - 1)).to_bytes(8, "big")
    if kind == 7:
        b[60:62] = rng.choice((b"\x00\x00", b"\xff\xff"))
    return bytes(b)


def gen_quotes(rng: random.Random, cfg: Cfg, nframes: int, max_msgs: int = 10, halts: float = 0.0) -> List[bytes]:
    """Valid traffic around an uncrossed, moving inside market, for the microprice signal.

    gen_traffic mostly produces crossed books, where the signal is undefined.  Here every add and replace keeps
    bid < ask, spreads are mostly 1 to 3 ticks, sizes differ by orders of magnitude between the sides, and the
    best orders are the ones that get executed, cancelled and deleted.
    """
    gm = Model(cfg)
    ref, seq, frames = 10**6, 1, []
    for _ in range(nframes):
        msgs: List[bytes] = []
        for _k in range(rng.randint(1, max_msgs)):
            if halts and rng.random() < halts:
                msgs.append(gen_halt(rng, cfg, gm.trading))
                gm._message(msgs[-1])
                continue
            sym = rng.randrange(N_SYM)
            own = [e for e in gm.tbl.values() if e[1] == sym]
            bids, asks = [e for e in own if e[2] == 0], [e for e in own if e[2] == 1]
            bb = max((e[3] for e in bids), default=None)
            ba = min((e[3] for e in asks), default=None)
            side = rng.randrange(2)
            mine = asks if side else bids
            r = rng.random()
            if side:
                lo = bb + 1 if bb is not None else rng.randint(5, 30)
                lvl = min(lo + rng.choice((0, 0, 0, 1, 2, rng.randint(0, 40))), N_LVL - 1)
            else:
                hi = ba - 1 if ba is not None else rng.randint(5, 30)
                lvl = max(hi - rng.choice((0, 0, 0, 1, 2, rng.randint(0, 40))), 0)
            fits = (bb is None or lvl > bb) if side else (ba is None or lvl < ba)
            shs = rng.randint(1, 10 ** rng.randint(1, 5))
            best = [e for e in mine if e[3] == (ba if side else bb)]
            if fits and (len(mine) < 2 or (r < 0.45 and len(mine) < 12)):
                ref += 1
                m = pack_add(ref, SIDE_S if side else SIDE_B, shs, cfg.watch[sym], cfg.px(sym, lvl))
            elif best:
                e = rng.choice(best if r < 0.9 else mine)
                q = rng.choice((1, max(e[4] // 2, 1), e[4]))
                if fits and r > 0.75:
                    ref += 1
                    m = pack_replace(e[0], ref, shs, cfg.px(sym, lvl))
                else:
                    m = rng.choice((pack_delete(e[0]), pack_exec(e[0], q), pack_cancel(e[0], q)))
            else:
                m = pack_other(ord("S"))
            gm._message(m)
            msgs.append(m)
        frames.append(build_frame(msgs, cfg, seq))
        seq += len(msgs)
    return frames

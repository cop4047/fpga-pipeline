"""Golden model of the way back from the exchange: OUCH 4.2 outbound messages in UFO 1.0 packets, and what they do to position, open shares and exposure.

Written from Nasdaq's documents ("O*U*C*H Version 4.2", section 3, and "UFO (UDP for Orders) Version 1.0", section 2), not from the RTL:
  pack_*       messages and packets as the exchange sends them
  Session      which messages of which packets count: strictly in order, each once (rtl/mdp_ouch_rx.sv)
  Ledger       what has become of each order (rtl/mdp_order_track.sv and the exposure in rtl/mdp_itch_book.sv)
"""
from __future__ import annotations

import struct
from typing import Dict, List, NamedTuple, Optional

ACC, DEAD, EXE, CXL, REJ, BRK, ERR = range(7)
MSG_LEN = {"A": 66, "E": 40, "G": 45, "C": 28, "D": 38, "J": 24, "B": 32}       # the messages that change something
OTHER_LEN = {"S": 10, "U": 80, "P": 23, "I": 23, "T": 36, "M": 28}              # the others
MIN_LEN, MAX_LEN = 10, 1465
FITS = 16                # so many packets with messages that were used speak as loud against a number as a heartbeat
RING = 1024


class Rec(NamedTuple):
    kind: int
    ours: bool
    id: int
    shares: int
    old: bool = False        # token of an earlier run: first four characters of the prefix right, last two not


# ------------------------------------------------------------------------ messages
def token(prefix: bytes, n: int) -> bytes:
    return prefix + b"%08X" % n


def _head(t: bytes, tok: bytes, ts: int) -> bytes:
    assert len(tok) == 14
    return t + struct.pack(">Q", ts) + tok


def accepted(tok, shares, *, state=b"L", side=b"B", stock=b"AAPL    ", px=1_500_000, tif=0, firm=b"FIRM", ref=1, ts=0):
    return _head(b"A", tok, ts) + side + struct.pack(">I", shares) + stock + struct.pack(">II", px, tif) + firm + b"Y" + struct.pack(">Q", ref) + \
        b"PN" + struct.pack(">I", 0) + b"N" + state + b" "


def executed(tok, shares, px=1_500_000, match=1, flag=b"R", ts=0):
    return _head(b"E", tok, ts) + struct.pack(">II", shares, px) + flag + struct.pack(">Q", match)


def executed_ref(tok, shares, px=1_500_000, match=1, flag=b"R", ts=0):
    return _head(b"G", tok, ts) + struct.pack(">II", shares, px) + flag + struct.pack(">QI", match, px) + b"I"


def canceled(tok, shares, reason=b"I", ts=0):
    return _head(b"C", tok, ts) + struct.pack(">I", shares) + reason


def aiq_canceled(tok, shares, prevented=1, px=1_500_000, ts=0):
    return _head(b"D", tok, ts) + struct.pack(">I", shares) + b"Q" + struct.pack(">II", prevented, px) + b"RA"


def rejected(tok, reason=b"H", ts=0):
    return _head(b"J", tok, ts) + reason


def broken(tok, match=1, reason=b"E", ts=0):
    return _head(b"B", tok, ts) + struct.pack(">Q", match) + reason


def other(t: str, fill: int = 0x41) -> bytes:
    return t.encode() + bytes([fill]) * (OTHER_LEN[t] - 1)


# ------------------------------------------------------------------------- packets
def frame(payload: bytes, cfg, *, ethertype=0x0800, ihl=0x45, frag=0x4000, proto=17, src=None, dst=None, sport=None, dport=None) -> bytes:
    """Ethernet + IPv4 + UDP on the way back: from the address our orders go to, to the one they come from."""
    n = len(payload)
    f = bytes(12) + struct.pack(">HBBHHHBBH", ethertype, ihl, 0, 28 + n, 0, frag, 64, proto, 0)
    f += struct.pack(">IIHHHH", cfg.dst_ip if src is None else src, cfg.src_ip if dst is None else dst,
                     cfg.o_dport if sport is None else sport, cfg.sport if dport is None else dport, 8 + n, 0) + payload
    return f + bytes(max(0, 60 - len(f)))


def data(seq: int, msgs: List[bytes], count: Optional[int] = None) -> bytes:
    return b"S" + struct.pack(">IH", seq, len(msgs) if count is None else count) + b"".join(struct.pack(">H", len(m)) + m for m in msgs)


def end_of_session(total: int) -> bytes:
    return b"E" + struct.pack(">I", total)


class Session:
    """The receiver.  `frame` returns the records that become known with this frame."""
    def __init__(self, cfg, first: int = 1, places: int = 64):
        self.cfg, self.next, self.seen, self.places = cfg, first, first, places
        self.pkt = self.ahead = self.bad = self.msg = 0
        self.fits = False        # since `seen` went up a heartbeat has said `next`, or FITS packets have brought messages that were used
        self.used = 0            # packets that have since then

    @property
    def gap(self) -> bool:
        return self.seen > self.next

    def record(self, m: bytes) -> Optional[Rec]:
        t = chr(m[0])
        if t not in MSG_LEN:
            return None
        tok = m[9:23].ljust(14, b"\0")
        number = all(c in b"0123456789ABCDEF" for c in tok[6:])
        ours = tok[:6] == self.cfg.tok_prefix and number
        old = tok[:4] == self.cfg.tok_prefix[:4] and number and not ours
        n = int(tok[6:], 16) if ours else 0
        if len(m) != MSG_LEN[t]:
            return Rec(ERR, ours, n, 0, old)
        at = {"A": 24, "E": 23, "G": 23, "C": 23, "D": 23}.get(t)
        shares = struct.unpack_from(">I", m, at)[0] if at else 0
        kind = {"E": EXE, "G": EXE, "C": CXL, "D": CXL, "J": REJ, "B": BRK}.get(t, DEAD if m[64:65] == b"D" else ACC)
        return Rec(kind, ours, n, shares, old)

    def frame(self, f: bytes, damaged: bool = False) -> List[Rec]:
        c = self.cfg
        if len(f) <= 56 or f[12:15] != b"\x08\x00\x45" or f[23] != 17 or struct.unpack_from(">H", f, 20)[0] & 0x3FFF:
            return []
        if struct.unpack_from(">IIHH", f, 26) != (c.dst_ip, c.src_ip, c.o_dport, c.sport) or f[42:43] not in (b"S", b"E"):
            return []
        num, count = struct.unpack_from(">IH", f, 43)
        if f[42:43] == b"E":
            num, count = num + 1, 0
        msgs, p = [], 49
        for _ in range(count):
            if p + 2 > len(f):
                break
            n = struct.unpack_from(">H", f, p)[0]
            if not MIN_LEN <= n <= MAX_LEN or p + 2 + n > len(f):
                break
            msgs.append(f[p + 2:p + 2 + n])
            p += 2 + n
        new = msgs[max(0, self.next - num):] if num <= self.next else []
        recs = [r for r in map(self.record, new) if r]
        if damaged or len(msgs) != count or len(recs) > self.places:
            self.bad += 1
            return []
        # The highest number that was ever named holds until everything up to there has come, or until it is refuted: by a heartbeat that says `next`, if another one or FITS used packets have said the same.
        # A few used messages do not: they are in front of the gap, and the heartbeat may be from between them and what is missing (docs/AUDIT.md, 26)
        if num + count > self.seen:
            self.seen, self.fits, self.used = num + count, False, 0
        else:
            right = count == 0 and num == self.next
            if right and self.fits:
                self.seen = num
            self.used += bool(new)
            self.fits |= right or self.used >= FITS
        if num > self.next:
            self.ahead += 1
            return []
        self.pkt += 1
        self.msg += len(new)
        self.next += len(new)
        return recs


class Ledger:
    """Position, open shares and what comes back to the exposure.  Orders are numbered 1, 2, 3 ...; only the last `ring` of them are known."""
    def __init__(self, n_sym: int, ring: int = RING):
        self.ring, self.sent = ring, 0
        self.order: Dict[int, list] = {}                    # number -> [stock, epoch, shares that may still be executed]
        self.pos, self.open, self.err = [0] * n_sym, [0] * n_sym, [False] * n_sym
        self.unk = self.rej = self.brk = 0
        self.released: List[tuple] = []                     # (stock, epoch, shares)

    def send(self, sym: int, shares: int, epoch: int = 0) -> int:
        self.sent += 1
        self.order[self.sent] = [sym, epoch, shares]
        self.order.pop(self.sent - self.ring, None)
        self.open[sym] += shares
        return self.sent

    def cut(self, n: int) -> None:
        """Order n will never leave: the kill switch has taken it out of the TX FIFO.  It is not open any more, and stays in the exposure like every order that was killed."""
        sym, _, live = self.order[n]
        self.order[n][2] = 0
        self.open[sym] -= live

    def answer(self, r: Rec) -> None:
        o = self.order.get(r.id) if r.ours else None
        if o is None:
            self.unk += 1
            if (r.ours or r.old) and r.kind in (EXE, BRK, ERR):
                self.err = [True] * len(self.err)            # a position has changed, and nobody can say which one
            return
        sym, epoch, live = o
        gone = {ACC: max(0, live - r.shares), DEAD: live, REJ: live, EXE: min(live, r.shares), CXL: min(live, r.shares)}.get(r.kind, 0)
        o[2] -= gone
        self.open[sym] -= gone
        if r.kind == EXE:
            self.pos[sym] = (self.pos[sym] + r.shares) % 2**32
        elif gone:
            self.released.append((sym, epoch, gone))
        self.rej += r.kind == REJ
        self.brk += r.kind == BRK
        if r.kind in (BRK, ERR) or (r.kind in (EXE, CXL) and r.shares > live):
            self.err[sym] = True

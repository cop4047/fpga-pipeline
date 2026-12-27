"""Unit tests of model/itch_replay.py (make replay-test): file readers, packetiser, window cut, reference book."""
import gzip
import os
import random
import struct
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import itch50 as I  # noqa: E402
import itch_replay as R  # noqa: E402

CFG = I.Cfg()


def burst(n=3000, seed=1, **kw):
    return R.gen_burst(random.Random(seed), CFG, n, **kw)


def as_file(msgs):
    return b"".join(struct.pack(">H", len(m)) + m for m in msgs)


# ------------------------------------------------------------------ readers
@pytest.mark.parametrize("chunk", (1, 7, 64, 1 << 20))
def test_read_itch(tmp_path, chunk):
    msgs = [m for _, m in burst(300)]
    (tmp_path / "a").write_bytes(as_file(msgs))
    (tmp_path / "b").write_bytes(gzip.compress(as_file(msgs)))
    assert list(R.read_itch(str(tmp_path / "a"), chunk)) == msgs
    assert list(R.read_itch(str(tmp_path / "b"), chunk)) == msgs


def test_read_itch_cut_off(tmp_path):
    """A partial download gives a clean prefix of the messages, never a damaged one."""
    msgs = [m for _, m in burst(3000)]
    z = gzip.compress(as_file(msgs))
    for cut in (len(z) // 3, len(z) // 2, len(z) - 5):
        (tmp_path / "c").write_bytes(z[:cut])
        got = list(R.read_itch(str(tmp_path / "c"), 4096))
        assert 0 < len(got) <= len(msgs) and got == msgs[:len(got)]


@pytest.mark.parametrize("order,mul,magic", (("<", 1, 0xA1B23C4D), (">", 1, 0xA1B23C4D), ("<", 1000, 0xA1B2C3D4), (">", 1000, 0xA1B2C3D4)))
def test_read_pcap(tmp_path, order, mul, magic):
    recs = [(5 * 10**9 + 7000 * i, bytes([i]) * (60 + i)) for i in range(5)]
    raw = struct.pack(order + "IHHiIII", magic, 2, 4, 0, 0, 65535, 1)
    raw += b"".join(struct.pack(order + "IIII", t // 10**9, t % 10**9 // mul, len(f), len(f)) + f for t, f in recs)
    (tmp_path / "p").write_bytes(raw)
    assert list(R.read_pcap(str(tmp_path / "p"))) == recs
    (tmp_path / "p").write_bytes(raw[:-3])
    assert list(R.read_pcap(str(tmp_path / "p"))) == recs[:-1]


def test_write_pcap_round_trip(tmp_path):
    recs = [(34_200 * 10**9 + 123 * i, b"x" * (60 + i)) for i in range(9)]
    R.write_pcap(str(tmp_path / "p"), recs)
    assert list(R.read_pcap(str(tmp_path / "p"))) == recs


@pytest.mark.parametrize("e", "<>")
@pytest.mark.parametrize("tsresol,unit", ((None, 1000), (9, 1)))
def test_read_pcapng(tmp_path, e, tsresol, unit):
    def block(t, body):
        body += bytes(-len(body) % 4)
        return struct.pack(e + "II", t, len(body) + 12) + body + struct.pack(e + "I", len(body) + 12)
    recs = [(5 * 10**9 + 7000 * i, bytes([i]) * (60 + i)) for i in range(6)]
    opts = b"" if tsresol is None else struct.pack(e + "HHB3xHH", 9, 1, tsresol, 0, 0)
    raw = block(0x0A0D0D0A, struct.pack(e + "IHHq", 0x1A2B3C4D, 1, 0, -1)) + block(1, struct.pack(e + "HHI", 1, 0, 0) + opts)
    raw += block(5, bytes(8))                                                   # a block type the reader skips
    for t, f in recs:
        raw += block(6, struct.pack(e + "IIIII", 0, t // unit >> 32, t // unit & 0xFFFFFFFF, len(f), len(f)) + f)
    (tmp_path / "n").write_bytes(raw)
    assert list(R.read_pcap(str(tmp_path / "n"))) == recs


def test_pcap_refuses(tmp_path):
    hdr = struct.pack("<IHHiIII", 0xA1B23C4D, 2, 4, 0, 0, 65535, 1)
    for raw in (b"nonsense", hdr[:20] + struct.pack("<I", 113), hdr + struct.pack("<IIII", 0, 0, 4, 90) + b"abcd"):
        (tmp_path / "p").write_bytes(raw)
        with pytest.raises(ValueError):
            list(R.read_pcap(str(tmp_path / "p")))


# --------------------------------------------------------------- packetiser
def test_packetise():
    msgs = burst(5000, burst_gap_ns=8.0)                                        # faster than the wire at times
    frames, starts = R.packetise(msgs, CFG, 77, 1000)
    m = I.Model(CFG)
    for f in frames:
        assert len(f) <= R.MAX_FRAME
        m.process_frame(f)
    assert m.emitted == [x for _, x in msgs] and m.expected == 77 + len(msgs) and (m.st["gaps"], m.st["dups"]) == (1, 0)     # messages 1 to 76 are missing
    assert all(b >= a + R.beats(f) + R.GAP_CYCLES for a, b, f in zip(starts, starts[1:], frames)), "more than 10 Gb/s"
    first = {f: i for i, (f, _) in reversed(list(enumerate(m.emit_pos)))}
    last = {f: i for i, (f, _) in enumerate(m.emit_pos)}
    for k, s in enumerate(starts):                                              # no message is sent before it exists
        assert (s - 1000) * R.CYCLE_PS >= (msgs[last[k]][0] - msgs[0][0]) * 1000
        due = 1000 + -(-(msgs[first[k]][0] - msgs[0][0]) * 1000 // R.CYCLE_PS)
        assert s == max(due, starts[k - 1] + R.beats(frames[k - 1]) + R.GAP_CYCLES if k else 0)
    assert max(last[k] - first[k] for k in range(len(starts))) > 3, "no burst filled a frame"


# --------------------------------------------------- reference book, window cut
def test_full_book_against_model():
    """Where the design's limits do not bite (every order inside the window, no collision), both books agree after every message."""
    m = R.Checked(CFG)
    m.on = True
    for f in I.gen_quotes(random.Random(3), CFG, 600):
        m.process_frame(f)
    assert not m.drops and m.n["bbo_right"] == m.n["watched"] == len(m.tobs) == len(m.tob_msg) > 2500
    msgs = [x for _, x in burst(4000)]
    # and against a plain recount of all live orders
    b = R.FullBook(CFG.watch)
    for x in msgs:
        b.apply(x)
    for s in range(I.N_SYM):
        bids = [o[2] for o in b.orders.values() if o[0] == s and o[1] == 0]
        asks = [o[2] for o in b.orders.values() if o[0] == s and o[1] == 1]
        assert b.best(s) == (int(bool(bids)), max(bids, default=0), int(bool(asks)), min(asks, default=0))


@pytest.mark.parametrize("sets, keys", ((3, 4096), (40, 4096), (40, 3), (2000, 2)))
def test_model_holds_nothing_the_exchange_has_not(sets, keys):
    """What an exchange can send, with everything the design cannot store: prices outside the window and between its ticks, more than four references
    in one set of the order table, references that share their low 24 bits.  Orders may be missing from the design, but each one it holds is on the exchange, with the same stock, side, price and
    shares.  So none of its best prices is better than the real one.  Broken by a replace that is dropped as a whole (docs/AUDIT.md, finding 7)."""
    rng, m, live, n = random.Random(sets * keys), R.Checked(CFG), {}, 0
    for k in range(1, 12001):
        ref = k << 24 | rng.randrange(keys) << 12 | rng.randrange(sets)         # unique, but few different sets or keys
        px = CFG.base_px + rng.randrange(-8, 72) * CFG.tick + (rng.randrange(1, 100) if rng.random() < 0.05 else 0)
        q = rng.randint(1, 500)
        old = rng.choice(list(live)) if live and rng.random() > 0.9 / (1 + len(live) / 30) else None
        if old is None:
            msg, live[ref] = I.pack_add(ref, rng.choice((I.SIDE_B, I.SIDE_S)), q, rng.choice(CFG.watch), px), q
        elif rng.random() < 0.5:
            del live[old]
            msg, live[ref] = I.pack_replace(old, ref, q, px), q
        elif rng.random() < 0.5:
            del live[old]
            msg = I.pack_delete(old)
        else:
            msg = rng.choice((I.pack_exec, I.pack_cancel))(old, min(q, live[old]))
            live[old] -= min(q, live[old])
            if not live[old]:
                del live[old]
        m.emitted.append(msg)
        nt = len(m.tobs)
        m._message(msg)
        n += len(m.tbl)
        for r in [old, ref] + ([rng.choice(list(m.tbl.values()))[0]] if m.tbl else []):          # what it was about, and one more
            e = m._lookup(r) if r else None
            assert e is None or m.full.orders.get(r) == [e[1], e[2], CFG.base_px + e[3] * CFG.tick, e[4]], (k, r)
        for t in m.tobs[nt:]:
            assert (not t.bid_vld or t.bid_px in m.full.lvl[t.sym][0]) and (not t.ask_vld or t.ask_px in m.full.lvl[t.sym][1]), k
    assert set(m.full.orders) == set(live) and all(m.full.orders[r][3] == q for r, q in live.items())
    print(f"{sets} sets, {keys} keys: {len(m.half_msg)} replaces only took the old order out, {n / 12000:.1f} orders stored on average, {len(m.full.orders)} on the exchange")
    assert len(m.half_msg) > 50 and n > 12000 and {I.R_BAD_PRICE, I.R_COLLISION, I.R_UNK_REF} == set(m.drops)


def test_cut_window():
    msgs = burst(6000)
    start = msgs[3000][0]
    cut = next(i for i, (t, _) in enumerate(msgs) if t >= start)
    opening, out, off = R.cut_window((m for _, m in msgs), CFG, start, 1000, True)
    assert [t for t, _ in out] == [t for t, _ in msgs[cut:cut + 1000]] and all(o % CFG.tick == 0 for o in off)
    # replaying the opening book gives the book at the start, shifted
    a, b = R.FullBook(CFG.watch), R.FullBook(CFG.watch)
    for _, m in msgs[:cut]:
        a.apply(m)
    for m in opening:
        b.apply(m)
    for i, (_, m) in enumerate(out):
        for s in range(I.N_SYM):
            x, y = a.best(s), b.best(s)
            assert y == (x[0], x[1] - off[s] * x[0], x[2], x[3] - off[s] * x[2])
        a.apply(msgs[cut + i][1])
        b.apply(m)
    for s in range(I.N_SYM):                                                    # the mid price sits in the middle of the window
        x = R.FullBook(CFG.watch)
        for m in opening:
            x.apply(m)
        bv, bp, av, ap = x.best(s)
        if bv and av:
            assert abs((bp + ap) / 2 - CFG.base_px - 32 * CFG.tick) <= CFG.tick


def test_cut_window_has_no_look_ahead():
    """The opening book and the price shift do not depend on anything from the start of the window on."""
    msgs = burst(4000)
    start = msgs[2000][0]
    a = R.cut_window((m for _, m in msgs), CFG, start, 500, True)
    other = [m for t, m in msgs if t < start] + [I.pack_add(9 * 10**9 + i, I.SIDE_S, 1, CFG.watch[i % 8], CFG.base_px + 100, ts=start) for i in range(500)]
    b = R.cut_window(other, CFG, start, 500, True)
    assert a[0] == b[0] and a[2] == b[2]
    with pytest.raises(ValueError):
        R.cut_window((m for _, m in msgs), CFG, msgs[-1][0] + 1, 500, True)

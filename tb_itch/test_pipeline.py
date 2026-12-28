"""cocotb testbench for mdp_itch_top (framer + ITCH 5.0 book + order transmitter).

The Python model (model/itch50.py) consumes the frames the RTL sees, except the ones that are sent
as damaged (s_tuser): the RTL has to behave as if they had never come.  Six RTL observation points are
scoreboarded against it:
  * top-of-book tap  -> after every message the book applies
  * drop tap         -> every rejected message with its 4-bit reason
  * risk-reject tap  -> every order the pre-trade gate refused, with its reason mask
  * order AXI-Stream -> the exact bytes of every transmitted order frame, 12 beats, legal tkeep / tlast; without a hole as long as the MAC is ready,
    and every beat unchanged until the MAC takes it when it is not (Env.mac)
  * statistics counters (frames, heartbeats, gaps, duplicates, messages, ignored, ...); cnt_fcs is the number of damaged frames
  * hardware timestamps: the latency the RTL measures for every order must equal what the
    testbench derives, from the simulator's own clock, as (launch edge of the order, or the last one before the MAC takes it) minus
    (capture edge of the last byte of the message that triggered it)
Directed tests pin down each rule; constrained-random tests (several seeds, idle
cycles inside and between frames, damaged headers, bad messages) hammer the
interaction between them.
"""
import json
import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer
from cocotb.utils import get_sim_time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "model"))
import itch50 as I  # noqa: E402
import itch_replay as R  # noqa: E402
import test_book  # noqa: E402  (its generator of dependent messages)
import test_hist  # noqa: E402  (the bin edges of the latency histogram)

PERIOD_PS = 6400                       # 156.25 MHz network clock
# Core clock.  ASYNC=1 builds the design with an unrelated core clock and Gray-coded async FIFOs
# (make ASYNC=1 CORE_PERIOD_PS=4000 CORE_PHASE_PS=1370); ASYNC=0 is the single-clock design.
ASYNC = int(os.environ.get("ASYNC", "0"))
CORE_PERIOD_PS = int(os.environ.get("CORE_PERIOD_PS", "4000"))
CORE_PHASE_PS = int(os.environ.get("CORE_PHASE_PS", "1370"))
TS_W = 40
TS_MASK = (1 << TS_W) - 1
RTC_FRAC = 64 - TS_W                   # fractional bits dropped when a timestamp is taken
def now_ps():
    return int(round(get_sim_time("ps")))


RESULTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results_pipeline.json")
TTT = 4                                # tick-to-trade, one clock, idle pipeline, message alone in its packet (cycles)
FRAME_BEATS = 12
WIRE_BURST = 197 + 2 * (I.N_SYM < 8) # orders in the densest burst that a MAC at wire rate loses nothing of (test_mac_at_wire_rate); the first order of a stock needs half the bytes


def _save(key, value):
    d = {}
    if os.path.exists(RESULTS):
        with open(RESULTS) as f:
            d = json.load(f)
    d[key] = value
    with open(RESULTS, "w") as f:
        json.dump(d, f, indent=2, sort_keys=True)


class Env:
    def __init__(self, dut):
        self.dut = dut
        self.cfg = I.Cfg()
        self.model = I.Model(self.cfg)
        self.tobs, self.drops, self.orders, self.rejects = [], [], [], []
        self.order_first_t = []
        self.lats = []                       # per-order hardware latency pulses (RTC units)
        self.frame_beats = []                # per frame: capture-edge time (ps) of each beat
        self.rtc = None                      # (edge time of the set, set value, increment)
        self.t0 = None                       # RTC value to load at start (None: random)
        self.net_ps = PERIOD_PS
        self.core_ps = CORE_PERIOD_PS
        self.core_phase = CORE_PHASE_PS
        self._core_task = None
        self.probe_first, self.probes = {}, {}
        self.noise = random.Random(99)       # for s_tuser where nobody may look at it
        self.n_bad = 0                       # damaged frames sent
        self._mon = []
        self._clk = False
        self._cur = bytearray()
        self.mac = None                      # None: always ready.  Else a function (cycle, inside a frame?) -> is the MAC ready in this cycle?

    def _apply_cfg(self):
        d, c = self.dut, self.cfg
        d.cfg_md_dport.value = c.md_dport
        d.cfg_session.value = int.from_bytes(c.session, "big")
        d.cfg_watch.value = sum(int.from_bytes(w, "big") << (64 * i) for i, w in enumerate(c.watch))
        d.cfg_base_px.value = I.bus(c.base_px)
        d.cfg_buy_px.value = I.bus(c.buy_px)
        d.cfg_x_guard.value = c.x_guard
        d.cfg_qty.value = c.qty
        d.cfg_en.value = c.en
        d.cfg_trading.value = c.trading
        d.risk_exp_clr.value = 0
        self.apply_risk()
        d.cfg_dst_mac.value = c.dst_mac
        d.cfg_src_mac.value = c.src_mac
        d.cfg_src_ip.value = c.src_ip
        d.cfg_dst_ip.value = c.dst_ip
        d.cfg_sport.value = c.sport
        d.cfg_odport.value = c.o_dport
        d.cfg_ip_csum.value = c.ip_csum()
        d.cfg_tok_prefix.value = int.from_bytes(c.tok_prefix, "big")
        d.cfg_tif.value = c.tif
        d.cfg_firm.value = int.from_bytes(c.firm, "big")
        d.cfg_display.value = c.display[0]
        d.cfg_capacity.value = c.capacity[0]
        d.cfg_iso.value = c.iso[0]
        d.cfg_min_qty.value = c.min_qty
        d.cfg_cross.value = c.cross[0]
        d.cfg_customer.value = c.customer[0]
        d.cfg_ptp_inc.value = round(self.net_ps / 1000 * 2**32)
        d.cfg_ptp_trim.value = 0
        d.ptp_set_en.value = 0
        d.ptp_set_time.value = 0
        d.stat_clear.value = 0
        d.hist_rd_en.value = 0
        d.hist_rd_bin.value = 0

    def apply_risk(self):
        """Signal and risk settings: static ones may only change while the pipeline is idle."""
        d, c = self.dut, self.cfg
        d.cfg_en.value = c.en
        d.cfg_sig_en.value = c.sig_en
        d.cfg_sig_edge.value = c.sig_edge
        d.cfg_max_qty.value = c.max_qty
        d.cfg_max_exp.value = c.max_exp
        d.cfg_col_lo.value = I.bus(c.col_lo)
        d.cfg_col_hi.value = I.bus(c.col_hi)
        d.cfg_qty.value = c.qty
        d.risk_kill.value = c.kill

    async def change(self, clear=(), **kw):
        """Drain, change settings (Cfg field names), clear the exposure of the given symbols, let it settle."""
        await self.drain()
        for k, v in kw.items():
            assert hasattr(self.cfg, k), k
            setattr(self.cfg, k, v)
        self.apply_risk()
        self.dut.risk_exp_clr.value = sum(1 << s for s in clear)
        for s in clear:
            self.model.clear_exposure(s)
        walk = test_book.WALK * (self.core_ps if ASYNC else self.net_ps) // self.net_ps + 10
        for _ in range(walk):                        # the collar table walks all levels of all stocks, in the core clock domain
            await RisingEdge(self.dut.clk)
        self.dut.risk_exp_clr.value = 0
        for _ in range(10):
            await RisingEdge(self.dut.clk)

    def rtc_time(self, t_cycle_ps):
        """64-bit RTC value during the network-clock cycle that starts at edge time t_cycle_ps."""
        t_set, v0, inc = self.rtc
        n, rem = divmod(t_cycle_ps - t_set, self.net_ps)
        assert rem == 0 and n >= 0, "time is not on a network clock edge after the RTC set"
        return (v0 + n * inc) & ((1 << 64) - 1)

    def rtc_ts(self, t_cycle_ps):
        return (self.rtc_time(t_cycle_ps) >> RTC_FRAC) & TS_MASK

    async def _core_clock(self, period_ps, phase_ps):
        """Core clock as a plain coroutine (any period, any phase, and cancel() really stops it)."""
        d = self.dut
        hi = period_ps // 2
        d.clk_core.value = 0
        if phase_ps:
            await Timer(phase_ps, unit="ps")
        while True:
            d.clk_core.value = 1
            await Timer(hi, unit="ps")
            d.clk_core.value = 0
            await Timer(period_ps - hi, unit="ps")

    async def set_core_clock(self, period_ps, phase_ps):
        """(Re)start the core clock with a new period and phase (call before start(); ASYNC=1 only)."""
        self.core_ps, self.core_phase = period_ps, phase_ps
        if self._core_task is not None:
            self._core_task.cancel()
        self._core_task = cocotb.start_soon(self._core_clock(period_ps, phase_ps))
        await self.check_core_clock()

    async def check_core_clock(self):
        """Measure the core clock: successive rising edges must be exactly one period apart
        (catches a stale clock process still driving the pin)."""
        d = self.dut
        await Timer(self.core_phase + 2 * self.core_ps, unit="ps")
        edges = []
        for _ in range(6):
            await RisingEdge(d.clk_core)
            edges.append(now_ps())
        diffs = {b - a for a, b in zip(edges, edges[1:])}
        assert diffs == {self.core_ps}, f"core clock not {self.core_ps} ps: edge spacings {sorted(diffs)}"

    async def start(self, cfg=None, probes=None):
        if cfg is not None:
            self.cfg = cfg
        self.model = I.Model(self.cfg)
        self.tobs.clear(); self.drops.clear(); self.orders.clear(); self.rejects.clear()
        self.order_first_t.clear(); self.probe_first.clear()
        self.lats.clear(); self.frame_beats.clear()
        self.n_bad = 0
        self.probes = probes or {}
        d = self.dut
        for m in self._mon:
            m.cancel()
        self._mon = []
        if not self._clk:
            cocotb.start_soon(Clock(d.clk, PERIOD_PS, unit="ps").start())
            self._clk = True
        if self._core_task is None:
            self._core_task = cocotb.start_soon(self._core_clock(self.core_ps, self.core_phase))
        d.rst.value = 1
        d.s_tdata.value = 0
        d.s_tkeep.value = 0
        d.s_tvalid.value = 0
        d.s_tlast.value = 0
        d.s_tuser.value = 0
        d.m_tready.value = 1
        for s in (d.ox_tdata, d.ox_tkeep, d.ox_tvalid, d.ox_tlast, d.ox_tuser, d.cfg_pos_en):     # answers of the exchange: test_exec.py
            s.value = 0
        d.cfg_ox_first.value = 1
        self._apply_cfg()
        for _ in range(4):
            await RisingEdge(d.clk)
        d.rst.value = 0
        await RisingEdge(d.clk)
        self._cur = bytearray()
        self._mon = [cocotb.start_soon(self._monitor_core()), cocotb.start_soon(self._monitor_net())]
        # clearing the order table takes 2^ORD_AW cycles of the core clock
        for _ in range(I.N_SET * (self.core_ps if ASYNC else self.net_ps) // self.net_ps + 3000):
            await RisingEdge(d.clk)
            if int(d.o_ready.value):
                for _ in range(20):                  # let the threshold search settle
                    await RisingEdge(d.clk)
                await self.set_rtc()
                return
        raise AssertionError("o_ready never asserted after reset")

    async def set_rtc(self, value=None):
        """Step the hardware clock to `value` (default: random, sometimes just below the 2^64 wrap)."""
        d = self.dut
        if value is None:
            value = self.t0
        if value is None:
            r = random.Random(now_ps())
            value = r.getrandbits(64) if r.random() < 0.7 else (1 << 64) - r.randrange(1, 4000) * (1 << 32)
        d.ptp_set_time.value = value
        d.ptp_set_en.value = 1
        await RisingEdge(d.clk)                      # the edge that samples set_en
        t_set = now_ps()
        d.ptp_set_en.value = 0
        self.rtc = (t_set, value, int(d.cfg_ptp_inc.value))
        await RisingEdge(d.clk)

    async def _monitor_core(self):
        """Core-domain observation: top-of-book / drop taps and the stage probes."""
        d = self.dut
        clk = d.clk_core if ASYNC else d.clk
        while True:
            await RisingEdge(clk)
            t = now_ps()
            if int(d.tap_tob_valid.value):
                self.tobs.append((int(d.tap_tob_sym.value), int(d.tap_tob_bid_vld.value),
                                  int(d.tap_tob_bid_px.value), int(d.tap_tob_ask_vld.value),
                                  int(d.tap_tob_ask_px.value)))
            if int(d.tap_drop_valid.value):
                self.drops.append(int(d.tap_drop_reason.value))
            if int(d.tap_rej_valid.value):
                self.rejects.append((int(d.tap_rej_sym.value), int(d.tap_rej_reason.value)))
            for name, sig in self.probes.items():
                if int(sig.value):
                    self.probe_first[name] = t          # last time seen (the Add is a frame's last message)

    async def _monitor_net(self):
        """Network-domain observation: the order AXI-Stream and the hardware latency stream."""
        d = self.dut
        ready, waits = True, None                                    # of the cycle that ends with this edge; the beat that has not been taken
        while True:
            await RisingEdge(d.clk)
            t = now_ps()
            if int(d.lat_valid.value):
                self.lats.append(int(d.lat_value.value))
            taken = ready and int(d.m_tvalid.value)
            if waits is not None:
                assert int(d.m_tvalid.value) and waits == (int(d.m_tdata.value), int(d.m_tkeep.value), int(d.m_tlast.value)), "a beat changed before the MAC took it"
            waits = (int(d.m_tdata.value), int(d.m_tkeep.value), int(d.m_tlast.value)) if not ready and int(d.m_tvalid.value) else None
            if taken:
                data = int(d.m_tdata.value).to_bytes(8, "little")
                keep, last = int(d.m_tkeep.value), int(d.m_tlast.value)
                if not self._cur:
                    self.order_first_t.append(t)
                beat = len(self._cur) // 8
                assert last == (beat == FRAME_BEATS - 1), f"tlast={last} in beat {beat}"
                assert keep == (0x07 if last else 0xFF), f"tkeep={keep:02x} in beat {beat}"
                self._cur += bytes(data[i] for i in range(8) if (keep >> i) & 1)
                if int(d.m_tlast.value):
                    self.orders.append(bytes(self._cur))
                    self._cur = bytearray()
            elif ready:
                assert not self._cur, f"gap inside an order frame after {len(self._cur)} bytes"
            if self.mac or not ready:
                ready = bool(self.mac(t // PERIOD_PS, bool(self._cur))) if self.mac else True
                d.m_tready.value = int(ready)

    async def send_frame(self, f, rng=None, gap=0, idle_in_frame=0.0, flow_ctl=True, bad=False):
        """Drive one frame; returns the time (ps) of the edge that captured its last beat.
        bad: the MAC flags the frame as damaged.  The model must not be told about it."""
        d = self.dut
        if not bad:
            self.model.process_frame(f)
        if flow_ctl and ASYNC:
            # for core clocks that are slower than the wire, emulate a traffic-shaped feed: do not start a frame while the
            # message FIFO is well filled (overload is tested separately).  One clock keeps up with everything.
            while int(d.dbg_msgq_count.value) > 64:
                await RisingEdge(d.clk)
        beats = [f[i:i + 8] for i in range(0, len(f), 8)]
        t_last = None
        bt = []
        for i, b in enumerate(beats):
            while idle_in_frame and rng.random() < idle_in_frame:
                d.s_tvalid.value = 0
                d.s_tuser.value = self.noise.getrandbits(1)
                await RisingEdge(d.clk)
            n = len(b)
            d.s_tdata.value = int.from_bytes(b + bytes(8 - n), "little")
            d.s_tkeep.value = (1 << n) - 1
            d.s_tvalid.value = 1
            d.s_tlast.value = int(i == len(beats) - 1)
            d.s_tuser.value = int(bad) if i == len(beats) - 1 else self.noise.getrandbits(1)
            await RisingEdge(d.clk)
            t_last = now_ps()
            bt.append(t_last)
        if bad:
            self.n_bad += 1
        else:
            self.frame_beats.append(bt)
        d.s_tvalid.value = 0
        d.s_tlast.value = self.noise.getrandbits(1)
        d.s_tuser.value = self.noise.getrandbits(1)
        for _ in range(gap):
            await RisingEdge(d.clk)
        return t_last

    async def drain(self, extra=40):
        d = self.dut
        quiet = 0
        for _ in range(400000):
            await RisingEdge(d.clk)
            busy = (int(d.dbg_msgq_count.value) or int(d.dbg_ordq_count.value) or int(d.dbg_txq_count.value)
                    or int(d.u_book.busy.value) or int(d.m_tvalid.value)
                    or int(d.u_frame.bidx.value) != 0 or int(d.u_frame.m_valid.value))
            quiet = 0 if busy else quiet + 1
            if quiet >= extra:
                return
        raise AssertionError("pipeline failed to drain")

    def check(self, allow_ovf=False):
        m, d = self.model, self.dut
        exp_tob = [(t.sym, t.bid_vld, t.bid_px, t.ask_vld, t.ask_px) for t in m.tobs]
        assert len(self.tobs) == len(exp_tob), f"top-of-book count: rtl={len(self.tobs)} model={len(exp_tob)}"
        for i, (a, b) in enumerate(zip(self.tobs, exp_tob)):
            assert a == b, f"top-of-book #{i}: rtl={a} model={b}"
        assert len(self.drops) == len(m.drops), f"drop count: rtl={len(self.drops)} model={len(m.drops)}"
        for i, (a, b) in enumerate(zip(self.drops, m.drops)):
            assert a == b, f"drop #{i}: rtl={I.REASON_NAMES.get(a, a)} model={I.REASON_NAMES.get(b, b)}"
        assert len(self.orders) == len(m.orders_tx), f"order count: rtl={len(self.orders)} model={len(m.orders_tx)}"
        for i, (a, b) in enumerate(zip(self.orders, m.orders_tx)):
            assert a == b, f"order #{i} bytes differ:\n rtl  ={a.hex()}\n model={b.hex()}"
        assert self.rejects == m.rejects, f"risk rejects (sym, mask): rtl={self.rejects} model={m.rejects}"
        assert int(d.tap_trading.value) == test_book.trading_bits(m), f"stocks that trade: rtl={int(d.tap_trading.value):02x} model={m.trading}"
        s = m.st
        want = dict(cnt_rej=len(m.rejects), cnt_kill=0, cnt_frm_good=s["frm_good"], cnt_frm_bad=s["frm_bad"], cnt_hb=s["heartbeats"],
                    cnt_eos=s["eos"], cnt_gap=s["gaps"], cnt_far=s["far"], cnt_dup=s["dups"], cnt_trunc=s["trunc"],
                    cnt_msg=s["msgs"], cnt_ign=s["ignored"], cnt_drop=len(m.drops),
                    cnt_ord=len(m.orders_tx), cnt_fcs=self.n_bad)
        got = {k: int(getattr(d, k).value) for k in want}
        assert got == want, "counters differ:\n" + "\n".join(
            f" {k}: rtl={got[k]} model={want[k]}" for k in want if got[k] != want[k])
        if not allow_ovf:
            assert int(d.cnt_ovf.value) == 0, "unexpected FIFO overflow"
            self.check_latency()

    def accept_edges(self):
        """One clock: the edge at which the book has to take each message.  In the cycle after the last beat of its frame, or right
        behind the message in front of it (a replace takes two cycles)."""
        out, free = [], 0
        for m, (fno, _) in zip(self.model.emitted, self.model.emit_pos):
            out.append(max(self.frame_beats[fno][-1] + PERIOD_PS, free))
            free = out[-1] + PERIOD_PS * (1 + test_book.two_slots(m))
        return out

    def expected_latency(self, i):
        """What the hardware should have measured for order i, from simulator time alone."""
        m = self.model
        fno, off = m.emit_pos[m.order_msg[i]]
        t_cap = self.frame_beats[fno][off // 8]            # edge that captured the beat holding the last byte
        t_launch = self.order_first_t[i] - self.net_ps     # edge that launched beat 0 (seen, and taken by the MAC, one edge later)
        # both timestamps are taken in the cycle BEFORE their edge
        return (self.rtc_ts(t_launch - self.net_ps) - self.rtc_ts(t_cap - self.net_ps)) & TS_MASK

    def check_latency(self):
        d = self.dut
        n = len(self.orders)
        assert len(self.lats) == n, f"latency events: rtl={len(self.lats)} orders={n}"
        assert int(d.lat_cnt.value) == n
        for i, got in enumerate(self.lats):
            exp = self.expected_latency(i)
            assert got == exp, (f"order #{i}: hardware latency {got} (={got / 2**(TS_W - 32):.3f} ns) "
                                f"but the simulator timeline says {exp} (={exp / 2**(TS_W - 32):.3f} ns)")
        if n:
            assert int(d.lat_last.value) == self.lats[-1]
            assert int(d.lat_min.value) == min(self.lats)
            assert int(d.lat_max.value) == max(self.lats)
            assert int(d.lat_sum.value) == sum(self.lats)
        assert self.hist_backdoor() == self.hist_expected(), "latency histogram differs from the per-order latencies"

    def hist_expected(self):
        want = [0] * 64
        for v in self.lats:
            want[test_hist.bin_of(v)] += 1
        return want

    def hist_backdoor(self):
        """The bins straight from the memory (takes no time); test_histogram reads them through the port."""
        h = self.dut.u_hist
        used = int(h.used.value)
        return [int(h.mem[b].value) if used >> b & 1 else 0 for b in range(64)]

    async def hist_port(self):
        """The bins through the host port."""
        d = self.dut
        out = []
        for b in range(64):
            d.hist_rd_en.value = 1
            d.hist_rd_bin.value = b
            await RisingEdge(d.clk)
            d.hist_rd_en.value = 0
            for _ in range(20):
                await RisingEdge(d.clk)
                if int(d.hist_rd_valid.value):
                    break
            else:
                raise AssertionError(f"no answer for bin {b}")
            out.append(int(d.hist_rd_cnt.value))
        return out


# --------------------------------------------------------------- shorthands
def add(ref, side, shs, sym, lvl, cfg, mpid=False):
    return I.pack_add(ref, side, shs, cfg.watch[sym], cfg.px(sym, lvl), mpid=mpid)


def px(cfg, lvl):
    return cfg.base_px + lvl * cfg.tick


def frames_of(msgs_per_frame, cfg, seq=1):
    out = []
    for ms in msgs_per_frame:
        out.append(I.build_frame(ms, cfg, seq))
        seq += len(ms)
    return out


# Enter Order as printed in "O*U*C*H Version 4.2", section 2.1: name, offset, length.  Written from the document and
# deliberately not shared with the model, so that a wrong offset in the model cannot confirm itself.
OUCH_ENTER_ORDER = [("type", 0, 1), ("token", 1, 14), ("side", 15, 1), ("shares", 16, 4), ("stock", 20, 8), ("price", 28, 4),
                    ("tif", 32, 4), ("firm", 36, 4), ("display", 40, 1), ("capacity", 41, 1), ("iso", 42, 1),
                    ("min_qty", 43, 4), ("cross", 47, 1), ("customer", 48, 1)]


def parse_ouch(f):
    """Check the headers of an order frame against its own length and decode the OUCH message by the table above."""
    be = lambda b: int.from_bytes(b, "big")
    assert f[12:14] == b"\x08\x00" and f[14] == 0x45 and f[23] == 17, "not a plain IPv4/UDP frame"
    assert be(f[16:18]) == len(f) - 14, "IPv4 total length"
    s = sum(be(f[i:i + 2]) for i in range(14, 34, 2))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    assert s == 0xFFFF, "IPv4 header checksum"
    assert be(f[38:40]) == len(f) - 34 and be(f[40:42]) == 0, "UDP length / checksum"
    m = f[42:]
    assert len(m) == 49, "Enter Order is 49 bytes"
    d = {n: m[o:o + ln] for n, o, ln in OUCH_ENTER_ORDER}
    for n in ("shares", "price", "tif", "min_qty"):
        d[n] = be(d[n])
    assert d["type"] == b"O" and d["side"] in (b"B", b"S", b"T", b"E")
    assert 0 < d["shares"] < 1_000_000 and d["price"] <= 1_999_999_900
    assert all(c == 32 or chr(c).isascii() and chr(c).isalnum() for c in d["token"]), "token must be alphanumeric"
    return d


# ===================================================================== tests
@cocotb.test()
async def test_reset_state(dut):
    env = Env(dut)
    await env.start()
    for _ in range(20):
        await RisingEdge(dut.clk)
    assert int(dut.m_tvalid.value) == 0
    for n in ("cnt_frm_good", "cnt_frm_bad", "cnt_fcs", "cnt_msg", "cnt_ign", "cnt_drop", "cnt_ord", "cnt_ovf"):
        assert int(getattr(dut, n).value) == 0, n
    assert not env.tobs and not env.drops and not env.orders


@cocotb.test()
async def test_directed_trigger(dut):
    """Fire on the first crossing, stay quiet while armed-off, re-arm, fire again."""
    env = Env(dut)
    await env.start()
    cfg = env.cfg                                       # buy threshold = level 25
    S, B = I.SIDE_S, I.SIDE_B
    steps = [
        [add(1, B, 500, 1, 10, cfg)],                   # bid only: no ask, no order
        [add(2, S, 300, 1, 40, cfg)],                   # ask above threshold: no order
        [add(3, S, 200, 1, 20, cfg)],                   # ask <= threshold: FIRE (cid 1)
        [add(4, S, 100, 1, 18, cfg)],                   # still true, already fired: quiet
        [I.pack_delete(4), I.pack_delete(3)],           # best ask back to level 40: re-arm
        [add(5, S, 50, 1, 25, cfg)],                    # == threshold: FIRE (cid 2)
        [add(6, S, 10, 2, 5, cfg, mpid=True)],          # other symbol fires independently (cid 3)
        [I.pack_exec(5, 20), I.pack_exec(5, 1000)],     # partial then over-execute (clamped) -> re-arm
        [add(7, S, 7, 1, 1, cfg)],                      # FIRE again (cid 4)
    ]
    for ms in steps:
        await env.send_frame(I.build_frame(ms, cfg, 1 + len(env.model.emitted)), gap=3)
    await env.drain()
    env.check()
    assert len(env.orders) == 4, f"expected 4 orders, got {len(env.orders)}"
    o = env.orders[0]
    f = parse_ouch(o)
    assert f["price"] == px(cfg, 20) and f["shares"] == cfg.qty and f["stock"] == cfg.watch[1]   # price = best ask
    assert [parse_ouch(x)["token"] for x in env.orders] == [cfg.tok_prefix + b"0000000%d" % i for i in (1, 2, 3, 4)]


@cocotb.test()
async def test_damaged_trigger(dut):
    """The case of the audit (docs/AUDIT.md, finding 3): a sell order far above the threshold arrives with a price far below it, and with a
    wrong checksum.  No order leaves, the book does not change and no sequence number is used, so the good copy is not a duplicate.  With
    0, 1 and 60 messages behind the trigger: the first version sent the order while the rest of the frame was still arriving."""
    env = Env(dut)
    cfg = env.cfg                                       # buy threshold = level 25
    S, rest = I.SIDE_S, I.pack_other(ord("S"))
    for behind in (0, 1, 60):
        for gap in (0, 1, 40):                          # the good copy comes right behind it, or after everything has settled
            for first in (False, True):                 # is the damaged frame the first one after the reset?
                await env.start(cfg)
                seq = 1
                if not first:
                    await env.send_frame(I.build_frame([rest], cfg, seq))
                    seq += 1
                await env.send_frame(I.build_frame([add(1, S, 100, 0, 0, cfg)] + [rest] * behind, cfg, seq), bad=True, gap=gap)
                await env.send_frame(I.build_frame([add(1, S, 100, 0, 50, cfg)] + [rest] * behind, cfg, seq))
                await env.drain()
                env.check()
                assert not env.orders and len(env.tobs) == 1 and int(dut.cnt_fcs.value) == 1
                await env.send_frame(I.build_frame([I.pack_replace(1, 2, 100, px(cfg, 0))], cfg, seq + 1 + behind))
                await env.drain()
                env.check()
                assert len(env.orders) == 1             # the trigger is still armed, and this time the price is true


@cocotb.test()
async def test_damaged_frames(dut):
    """Damaged frames in front of the good ones, at line rate, in three kinds of traffic: the general one, an uncrossed market with the
    microprice signal and an exposure limit, and full frames in which every second message sends an order.  All results are those of the good
    frames alone."""
    env = Env(dut)
    n = int(os.environ.get("ITCH_FRAMES", "1500")) // 4
    sig = I.Cfg(sig_en=1, sig_edge=9, buy_px=1_500_000 + 40 * 100, max_exp=30_000)
    dense = I.Cfg(sig_en=1, sig_edge=8, max_exp=(1 << 32) - 1, buy_px=1_500_000 + 63 * 100)
    burst = sum(fastest_orders(dense, 180), [])
    for name, cfg, frames in (("general", I.Cfg(), I.gen_traffic(random.Random(71), I.Cfg(), n)),
                              ("signal", sig, I.gen_quotes(random.Random(72), sig, n)),
                              ("dense orders", dense, [I.build_frame(burst[i:i + 38], dense, 1 + i) for i in range(0, len(burst), 38)])):
        await env.start(cfg)
        rng = random.Random(name)
        for i, f in enumerate(frames):
            for _ in range(rng.choice((0, 1, 1, 2))):
                await env.send_frame(I.damaged(rng, frames, i), rng, bad=True, gap=rng.choice((0, 0, 0, 1)), idle_in_frame=0.02)
            await env.send_frame(f, rng, gap=rng.choice((0, 0, 0, 1)), idle_in_frame=0.02)
        await env.drain()
        env.check()
        dut._log.info(f"{name}: {env.n_bad} damaged frames among {len(frames)} good ones; {len(env.tobs)} book updates and {len(env.orders)} orders, as without them")
        assert env.n_bad > 0.5 * len(frames) and len(env.orders) > 20


@cocotb.test()
async def test_full_frames(dut):
    """The largest standard frames (1,514 bytes) without a pause, filled with the shortest blocks (103), Deletes (69) or Replaces (39, two
    cycles each), in every order.  All messages of a frame wait for its end, and none is lost.  In a longer frame only 128 messages
    find a place.  The others are counted, unless the frame is damaged: then there is nothing to lose, and the counter must not move."""
    env = Env(dut)
    await env.start(I.Cfg(en=0))
    cfg, seq, peak = env.cfg, 1, [0]
    fill = lambda m: [m] * ((1514 - I.BLOCKS_OFF) // (len(m) + 2))
    short, dele, repl = (fill(m) for m in (I.pack_other(ord("S")), I.pack_delete(7), I.pack_replace(7, 7, 100, px(cfg, 20))))
    assert (len(short), len(dele), len(repl)) == (103, 69, 39)

    async def watch():
        while True:
            await RisingEdge(dut.clk)
            peak[0] = max(peak[0], int(dut.dbg_msgq_count.value))
    w = cocotb.start_soon(watch())
    for a in (short, dele, repl):
        for b in (short, dele, repl):
            for c in (short, dele, repl):
                for ms in ([add(7, I.SIDE_S, 100, 1, 20, cfg)], a, b, c):
                    await env.send_frame(I.build_frame(ms, cfg, seq), flow_ctl=False)
                    seq += len(ms)
    await env.drain()
    w.cancel()
    env.check()
    dut._log.info(f"largest frames back to back: {len(env.model.emitted)} messages, none lost, peak message-FIFO depth {peak[0]}")
    assert 100 <= peak[0] <= 128
    for n in (127, 128, 129, 200, 1100):
        await env.start(cfg)
        f = I.build_frame([I.pack_other(ord("S"))] * n, cfg, 1)
        await env.send_frame(f, bad=True)
        await env.send_frame(I.build_frame([add(1, I.SIDE_S, 5, 0, 20, cfg)], cfg, 1))
        await env.drain()
        env.check()                                     # also: no overflow counted
        await env.send_frame(I.build_frame([I.pack_other(ord("S"))] * n, cfg, 2))
        await env.send_frame(I.build_frame([I.pack_delete(1)], cfg, 2 + n))
        await env.drain()
        lost = max(n - 128, 0)
        assert int(dut.cnt_ovf.value) == lost and int(dut.cnt_ign.value) == n - lost and int(dut.cnt_msg.value) == n + 2, n
        assert [t[3] for t in env.tobs] == [1, 0] and int(dut.cnt_fcs.value) == 1 and int(dut.cnt_gap.value) == 0


@cocotb.test()
async def test_directed_drops(dut):
    """Every drop reason, and the precedence between them; ignored types; mixed frames."""
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    S, B = I.SIDE_S, I.SIDE_B
    base = cfg.base_px
    good = add(10, B, 100, 0, 5, cfg)
    msgs = [
        good,
        I.pack_other(ord("A"), 35),                                              # BAD_LEN (A too short)
        I.pack_other(ord("D"), 25),                                              # BAD_LEN (D too long)
        I.pack_add(11, 0x58, 10, cfg.watch[0], px(cfg, 3)),                      # BAD_SIDE
        I.pack_add(12, B, 10, b"ZZZZ    ", px(cfg, 3)),                          # NOT_WATCHED
        I.pack_add(13, B, 10, cfg.watch[0], base - cfg.tick),                    # BAD_PRICE below
        I.pack_add(14, B, 10, cfg.watch[0], px(cfg, 64)),                        # BAD_PRICE above
        I.pack_add(15, B, 10, cfg.watch[0], px(cfg, 7) + 1),                     # BAD_PRICE off tick
        I.pack_add(16, B, 0, cfg.watch[0], px(cfg, 3)),                          # BAD_QTY
        I.pack_exec(10, 0),                                                      # BAD_QTY (E)
        I.pack_cancel(10, 0),                                                    # BAD_QTY (X)
        add(10, B, 5, 0, 6, cfg),                                                # DUP_REF
        add(10 + I.N_KEY, B, 5, 0, 6, cfg),                                      # COLLISION
        I.pack_delete(999),                                                      # UNK_REF
        I.pack_exec(998, 5),                                                     # UNK_REF
        I.pack_cancel(10 + I.N_KEY, 5),                                          # UNK_REF (same set and key, another order)
        I.pack_replace(997, 996, 5, px(cfg, 3)),                                 # UNK_REF
        I.pack_replace(10, 20, 5, px(cfg, 64)), good,                            # BAD_PRICE; it takes order 10 away, so that one comes again
        I.pack_replace(10, 20, 0, px(cfg, 3)), good,                             # BAD_QTY
        # precedence
        I.pack_add(17, 0x58, 10, b"ZZZZ    ", px(cfg, 99)),                      # BAD_SIDE beats NOT_WATCHED/BAD_PRICE
        I.pack_add(18, B, 0, b"ZZZZ    ", px(cfg, 99)),                          # NOT_WATCHED beats BAD_PRICE/BAD_QTY
        I.pack_add(19, B, 0, cfg.watch[0], px(cfg, 99)),                         # BAD_PRICE beats BAD_QTY
        I.pack_add(10, B, 0, cfg.watch[0], px(cfg, 3)),                          # BAD_QTY beats DUP_REF
        # ignored types of various lengths
        I.pack_other(ord("S")), I.pack_other(ord("R")), I.pack_other(ord("P")), I.pack_other(ord("I")),
        # still alive
        add(40, S, 9, 0, 3, cfg),
    ]
    seq = 1
    for m in msgs:                                   # one message per frame: every drop path in isolation
        await env.send_frame(I.build_frame([m], cfg, seq), gap=2)
        seq += 1
    await env.drain()
    env.check()
    assert set(env.drops) == set(range(1, 9)), f"reasons seen: {sorted(set(env.drops))}"
    # the same messages again, packed into multi-message frames
    env2 = env
    await env2.start()
    seq = 1
    for i in range(0, len(msgs), 5):
        chunk = msgs[i:i + 5]
        await env2.send_frame(I.build_frame(chunk, cfg, seq), gap=1)
        seq += len(chunk)
    await env2.drain()
    env2.check()


@cocotb.test()
async def test_directed_replace(dut):
    """Replace: price move, same level, same or another set of the order table, onto a reference in use, partial fills first."""
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    S, B = I.SIDE_S, I.SIDE_B
    msgs = [
        add(1, S, 100, 0, 30, cfg), add(2, B, 50, 0, 10, cfg),
        I.pack_replace(1, 3, 80, px(cfg, 20)),                    # ask moves 30 -> 20, new ref, different set
        I.pack_replace(3, 4, 80, px(cfg, 20)),                    # same level (remove then add on one address)
        I.pack_replace(4, 4 + I.N_KEY, 60, px(cfg, 21)),          # same set and key, new ref: allowed, the old one goes
        I.pack_replace(4 + I.N_KEY, 4 + I.N_KEY, 55, px(cfg, 22)),  # same ref
        I.pack_replace(2, 3, 1, px(cfg, 11)),                     # 3 has left: fine
        I.pack_exec(3, 1),                                        # fully executes the replacement
        I.pack_replace(4, 9, 5, px(cfg, 5)),                      # old ref no longer present -> UNK_REF
        add(5, S, 10, 2, 50, cfg),
        I.pack_replace(5, 4 + I.N_KEY, 10, px(cfg, 2)),           # new ref == live order -> DUP_REF; order 5 is gone
        add(5, S, 10, 2, 50, cfg),
        I.pack_replace(5, 6 + I.N_KEY * 2, 10, px(cfg, 2)),       # fine
        add(7, S, 10, 3, 9, cfg),
        I.pack_replace(7, 7 + I.N_KEY, 10, px(cfg, 9)),           # same place AND same level
        I.pack_cancel(7 + I.N_KEY, 4), I.pack_cancel(7 + I.N_KEY, 6),   # drains it
    ]
    seq = 1
    for m in msgs:
        await env.send_frame(I.build_frame([m], cfg, seq), gap=3)
        seq += 1
    await env.drain()
    env.check()
    assert any(r in env.drops for r in (I.R_DUP_REF, I.R_COLLISION)) and I.R_UNK_REF in env.drops


@cocotb.test()
async def test_replace_not_stored(dut):
    """Finding 7 of docs/AUDIT.md over the wire: a replace moves a sell order to a price outside the window.  The design cannot store the new order,
    but the old one is gone from the exchange.  It used to stay in the book for good: it hid every later offer (one order instead of
    three), and with the microprice on it was bought from (an order instead of none).  Taking it out is an update like any other and may fire,
    in the same 4 cycles as a delete.  Prices of the orders by hand, one message per frame and all in one."""
    env = Env(dut)
    S, B = I.SIDE_S, I.SIDE_B
    buy = 1_500_000 + 32 * 100                          # level 32
    price, micro = I.Cfg(buy_px=buy), I.Cfg(buy_px=buy, sig_en=1, sig_edge=8)
    away = lambda ref, shs, c: I.pack_replace(ref, ref + 10, shs, px(c, 70))
    c = price
    hides = [add(1, S, 100, 0, 30, c), add(2, S, 100, 0, 41, c), away(1, 100, c), I.pack_delete(11), I.pack_delete(2),
             add(3, S, 100, 0, 31, c), I.pack_delete(3), add(4, S, 100, 0, 25, c)]
    bought = [add(1, B, 100, 0, 29, c), add(2, S, 1000, 0, 30, c), away(2, 1000, c), add(3, B, 5000, 0, 29, c)]
    fires = [add(1, B, 300, 0, 10, c), add(2, S, 500, 0, 11, c), add(3, S, 200, 0, 11, c), away(2, 500, c)]     # 300 : 700 is no signal, 300 : 200 is one
    for cfg, msgs, want, drops in ((price, hides, [30, 31, 25], [I.R_BAD_PRICE, I.R_UNK_REF]), (micro, bought, [], [I.R_BAD_PRICE]),
                                   (micro, fires, [11], [I.R_BAD_PRICE])):
        for n in (1, len(msgs)):
            await env.start(cfg)
            for i in range(0, len(msgs), n):
                await env.send_frame(I.build_frame(msgs[i:i + n], cfg, 1 + i), gap=3)
            await env.drain()
            env.check()
            assert [parse_ouch(o)["price"] for o in env.orders] == [px(cfg, l) for l in want]
            assert env.drops == drops
    if not ASYNC:                                       # the last one again: the replace is alone in its frame
        await env.start(micro)
        for i, m in enumerate(fires):
            await env.send_frame(I.build_frame([m], micro, 1 + i), gap=20)
        await env.drain()
        env.check()
        assert [round(x / 2 ** (TS_W - 32) / (PERIOD_PS / 1000)) for x in env.lats] == [TTT]


@cocotb.test()
async def test_directed_edges(dut):
    """Width and boundary cases that random traffic with small values would never reach."""
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    S, B = I.SIDE_S, I.SIDE_B
    base, tick = cfg.base_px, cfg.tick
    A0 = cfg.watch[0]
    big = 10**12
    msgs = [
        # stock names that differ from a watchlist entry in exactly one byte (first / last)
        I.pack_add(1, B, 10, b"AAPL   X", base),
        I.pack_add(2, B, 10, b"BAPL    ", base),
        I.pack_add(3, B, 10, b"AAPL    ", base + tick),                  # exact match: accepted
        # window edges
        I.pack_add(4, S, 10, A0, base + 63 * tick),                      # top level: ok
        I.pack_add(5, S, 10, A0, base + 64 * tick),                      # one past: BAD_PRICE
        I.pack_add(6, S, 10, A0, base + 8192 + 3 * tick),                # aliases to level 3 in the low 13 bits
        I.pack_add(7, S, 10, A0, base + (1 << 20) + 5 * tick),           # aliases in the low 20 bits
        I.pack_add(8, S, 10, A0, base + 63 * tick + 1),                  # off tick at the top
        I.pack_add(9, S, 10, A0, base + 1),                              # off tick at the bottom
        # share counts whose low halves are zero / that overflow a level
        I.pack_add(10, B, 65536, A0, base + 2 * tick),
        I.pack_add(11, B, 0x80000000, A0, base + 4 * tick),
        I.pack_add(12, B, 0x80000000, A0, base + 4 * tick),              # level total wraps to 0
        I.pack_add(13, B, 0xFFFFFFFF, A0, base + 5 * tick),
        # a level that already holds exactly the size being added (empty test compares level with +/-size),
        # and totals that wrap to 0 with sizes that are NOT their own negative
        I.pack_add(14, B, 100, A0, base + 10 * tick),
        I.pack_add(15, B, 100, A0, base + 10 * tick),                    # equal size at the same level
        I.pack_add(16, B, 0xC0000000, A0, base + 11 * tick),
        I.pack_add(17, B, 0x40000000, A0, base + 11 * tick),             # total wraps to 0
        # a removal that leaves 65536: level and size agree in their low 16 bits but the level is NOT empty
        I.pack_add(18, B, 65536, A0, base + 12 * tick),
        I.pack_add(19, B, 100, A0, base + 12 * tick),
        I.pack_delete(19), I.pack_delete(18),
        I.pack_exec(10, 65536),
        I.pack_exec(13, 0xFFFFFFFF),
        I.pack_exec(11, 0x80000000), I.pack_exec(12, 1),
        I.pack_cancel(12, 0x10000), I.pack_cancel(12, 0x7FFF0000),
        # 64-bit references: the low 24 bits decide whether two orders can both be stored, all 64 whether they are the same
        I.pack_add(big, B, 5, A0, base + 6 * tick),
        I.pack_add(big ^ (1 << 60), B, 5, A0, base + 6 * tick),          # COLLISION
        I.pack_add(big ^ (1 << 33), B, 5, A0, base + 6 * tick),          # COLLISION
        I.pack_add(big ^ (1 << (I.ORD_AW + I.KEY_W)), B, 5, A0, base + 6 * tick),    # COLLISION (lowest bit above the key)
        I.pack_add(big ^ (1 << I.ORD_AW), B, 5, A0, base + 6 * tick),    # lowest bit of the key: another place of the set
        I.pack_delete(big ^ (1 << I.ORD_AW)),
        I.pack_delete(big ^ (1 << 60)),                                  # UNK_REF (same key, another order)
        I.pack_delete(big ^ (1 << 40)),                                  # UNK_REF
        I.pack_replace(big, big ^ (1 << 50), 5, base + 7 * tick),        # same key, new reference: allowed
        I.pack_add(big + 1, S, 5, A0, base + 9 * tick),
        I.pack_replace(big ^ (1 << 50), (big + 1) ^ (1 << 45), 5, base + 7 * tick),   # key in use in the next set: only the old order goes
        I.pack_add(big ^ (1 << 50), B, 5, A0, base + 7 * tick),
        I.pack_replace(big ^ (1 << 50), (big + 1) ^ (1 << 45) ^ 1, 5, base + 7 * tick),  # free set
        I.pack_delete(big ^ (1 << 50)),                                  # old ref is gone -> UNK_REF
        I.pack_replace(big, big + 5, 5, base + 7 * tick),                # old ref does not match tag -> UNK_REF
    ]
    seq = 1
    for m in msgs:
        await env.send_frame(I.build_frame([m], cfg, seq), gap=2)
        seq += 1
    await env.drain()
    env.check()
    assert {I.R_NOT_WATCHED, I.R_BAD_PRICE, I.R_COLLISION, I.R_UNK_REF} <= set(env.drops)


@cocotb.test()
async def test_base_near_top_of_range(dut):
    """A price below the window must be rejected even when (px - base) wraps into the window."""
    env = Env(dut)
    cfg = I.Cfg()
    cfg.base_px = (1 << 32) - 3000
    cfg.buy_px = cfg.base_px
    cfg.en = 0                                    # prices past 2^32 are not meaningful for orders
    await env.start(cfg)
    S, B = I.SIDE_S, I.SIDE_B
    msgs = [I.pack_add(1, B, 10, cfg.watch[0], 100),                                  # wraps to offset 3100
            I.pack_add(2, B, 10, cfg.watch[0], cfg.base_px - cfg.tick),               # just below
            I.pack_add(3, B, 10, cfg.watch[0], cfg.base_px + 5 * cfg.tick),           # fine
            I.pack_add(4, S, 10, cfg.watch[0], cfg.base_px + 29 * cfg.tick)]          # top level that fits
    seq = 1
    for m in msgs:
        await env.send_frame(I.build_frame([m], cfg, seq), gap=2)
        seq += 1
    await env.drain()
    env.check()
    assert env.drops.count(I.R_BAD_PRICE) == 2


@cocotb.test()
async def test_base_price_sweep(dut):
    """The price -> level table for bases whose low bits do and do not carry into the upper compare:
    every level is hit, and prices one unit or one low-part wrap (2^13) away from a level are refused."""
    env = Env(dut)
    rng = random.Random(77)
    span = 1 << 13                                    # low part of the price compare (N_LVL * TICK < 2^13)
    bases = [0, 1, span - 6300, span - 6299, span - 1, 5 * span + 4000, (1 << 32) - 6301, rng.randrange(1 << 31)]
    for base in bases:
        cfg = I.Cfg()
        cfg.base_px, cfg.buy_px, cfg.en = base, base + 20 * cfg.tick, 1
        await env.start(cfg)
        ref, seq = 1, 1
        for lvl in range(64):
            p = px(cfg, lvl)
            for q in (p, p + 1, p - 1, p + span, p - span):
                if not 0 <= q < 1 << 32:
                    continue
                m = I.pack_add(ref, rng.choice((I.SIDE_B, I.SIDE_S)), 10, cfg.watch[lvl % 4], q)
                await env.send_frame(I.build_frame([m], cfg, seq))
                ref, seq = ref + 1, seq + 1
        await env.drain()
        env.check()
        assert len(env.tobs) == 64, f"base {base}: {len(env.tobs)} of 64 levels accepted"


@cocotb.test()
async def test_book_cycles(dut):
    """Single clock: cycles from accept to the book's result pulse, and from accept to the next accept, per
    message kind.  A replace that moves the ask through the threshold must fire like an Add."""
    if ASYNC:
        return
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    b = dut.u_book
    S = I.SIDE_S
    kinds = [("A", add(1, S, 100, 0, 40, cfg), b.tob_valid, (4, 1)), ("E", I.pack_exec(1, 10), b.tob_valid, (4, 1)),
             ("U", I.pack_replace(1, 2, 50, px(cfg, 10)), b.ord_valid, (5, 2)), ("D", I.pack_delete(2), b.tob_valid, (4, 1)),
             ("drop", I.pack_delete(2), b.drop_valid, (3, 1)), ("ignored", I.pack_other(ord("S")), b.ign_valid, (3, 1))]
    seen = {}
    for i, (name, m, sig, want) in enumerate(kinds):
        t = {}

        async def watch():
            for n in range(200):
                await RisingEdge(dut.clk)
                if int(b.accept.value) and "acc" not in t:
                    t["acc"] = n
                elif "acc" in t and int(b.in_ready.value) and "rdy" not in t:
                    t["rdy"] = n
                if int(sig.value) and "out" not in t:
                    t["out"] = n
        w = cocotb.start_soon(watch())
        await env.send_frame(I.build_frame([m], cfg, 1 + i))
        await w
        seen[name] = (t["out"] - t["acc"], t["rdy"] - t["acc"])
        assert seen[name] == want, f"{name}: (result, next accept) = {seen[name]} cycles, expected {want}"
    await env.drain()
    env.check()
    assert len(env.orders) == 1
    dut._log.info(f"book cycles from accept (result, next accept): {seen}")
    _save("book_cycles", {k: {"result": v[0], "next_accept": v[1]} for k, v in seen.items()})


@cocotb.test()
async def test_threshold_edges(dut):
    """Trigger threshold relative to the window: below it (never fires), at level 0,
    at the top level, one tick above the window, far above (always); two tick sizes
    are not tested here (TICK is a synthesis parameter)."""
    env = Env(dut)
    LEVELS = (0, 1, 31, 62, 63, 0)
    for off in (-5, -1, 0, 1, 25, 62, 63, 64, 65, 1000):
        cfg = I.Cfg()
        cfg.buy_px = cfg.base_px + off * cfg.tick + (cfg.tick - 1 if off % 2 else 0)   # half-tick offsets too
        await env.start(cfg)
        ref, seq = 1, 1
        for lvl in LEVELS:
            for sym in (0, 3):
                m = add(ref, I.SIDE_S, 10, sym, lvl, cfg)
                ref += 1
                await env.send_frame(I.build_frame([m], cfg, seq), gap=4)
                seq += 1
            await env.send_frame(I.build_frame([I.pack_delete(ref - 1), I.pack_delete(ref - 2)], cfg, seq), gap=4)
            seq += 2
        await env.drain()
        env.check()
        n = len(env.orders)
        dut._log.info(f"buy_px = base{off:+d} ticks: {n} orders")
        if off < 0:
            assert n == 0, "threshold below the window must never fire"
        if off >= 63:
            assert n == 2 * len(LEVELS), f"threshold covering the whole window must fire on every add ({n})"


@cocotb.test()
async def test_random(dut):
    """Constrained-random MoldUDP64/ITCH traffic from the model's generator, several seeds."""
    env = Env(dut)
    seeds = [int(s) for s in os.environ.get("ITCH_SEEDS", "1,2,3").split(",")]
    nframes = int(os.environ.get("ITCH_FRAMES", "1500"))
    idle = float(os.environ.get("ITCH_IDLE", "0.03"))
    for seed in seeds:
        rng = random.Random(seed)
        cfg = I.Cfg()
        await env.start(cfg)
        frames = I.gen_traffic(random.Random(seed), cfg, nframes)
        for f in frames:
            await env.send_frame(f, rng, idle_in_frame=idle, gap=rng.choice((0, 0, 1, 3, 10)))
        await env.drain()
        env.check()
        s = env.model.st
        dut._log.info(f"seed {seed}: {len(frames)} frames, {s['msgs']} messages, {len(env.tobs)} book updates, "
                      f"{len(env.drops)} drops, {len(env.orders)} orders, {s}")
        assert set(env.drops) == set(range(1, 9)) or nframes < 400, f"drop reasons seen: {sorted(set(env.drops))}"


@cocotb.test()
async def test_wrong_sequence_number(dut):
    """Finding 8 of docs/AUDIT.md, with the book and the orders behind it: one packet with a good checksum and a number that is far too high is counted
    and not used, and the feed goes on.  Before, every later packet counted as a duplicate until the next reset.  Then random traffic with wrong
    numbers, long outages and second packets that agree, against the golden model."""
    env, rng = Env(dut), random.Random(88)
    cfg = I.Cfg()
    await env.start(cfg)
    ask = lambda ref: add(ref, I.SIDE_S, 100, 0, 21, cfg)
    for f in (I.build_frame([ask(1)], cfg, 1), I.build_frame([ask(2)], cfg, 1 << 40), I.build_frame([ask(3), I.pack_delete(1)], cfg, 2)):
        await env.send_frame(f, rng)
    await env.drain()
    env.check()
    assert int(dut.cnt_far.value) == 1 and int(dut.cnt_dup.value) == 0 and len(env.tobs) == 3
    far = 0
    for seed in (81, 82):
        await env.start(cfg)
        for f in I.gen_traffic(random.Random(seed), cfg, int(os.environ.get("ITCH_FRAMES", "1500")) // 4, jumps=0.2):
            await env.send_frame(f, rng, gap=rng.choice((0, 0, 1, 7)))
        await env.drain()
        env.check()
        far += int(dut.cnt_far.value)
        assert env.orders
    dut._log.info(f"{far} packets far ahead not used")
    assert far > 50


@cocotb.test()
async def test_microprice_boundary(dut):
    """The microprice test is exact: for every edge setting and many spreads and sizes, the smallest bid size that
    satisfies 16*S*ask <= E*(bid+ask) fires and one share less does not.  Also the no-signal rules: spread 0,
    negative and above 31 ticks, bid + ask at and just below 2^24, edge 0, no bid."""
    env = Env(dut)
    cfg = I.Cfg(sig_en=1)
    cfg.buy_px = cfg.base_px + 63 * cfg.tick            # the price condition always holds
    await env.start(cfg)
    rng = random.Random(42)
    lim = 1 << I.SIG_QW
    seq, ref, fired_at, quiet_at = 1, 1, 0, 0
    for edge in range(16):
        await env.change(sig_edge=edge)
        vec = []                                        # (spread, ask size, bid size)
        for k in range(120):
            sp = rng.choice((1, 1, 2, 3, rng.randint(1, 31), 31))
            a = rng.choice((1, rng.randint(1, 50), rng.randint(1, 5000), rng.randint(1, 1 << rng.randint(1, 23))))
            if edge:
                need = max(1, -(-(16 * sp * a - edge * a) // edge))      # smallest bid size that satisfies it
                if need + a >= lim:
                    a = max(1, a >> 12)
                    need = max(1, -(-(16 * sp * a - edge * a) // edge))
                b = max(1, need + rng.choice((-1, 0, 0, -1, 1)))
            else:
                b = rng.randint(1, 10**6)
            vec.append((sp, a, b))
        big = lim - 1 - 5
        vec += [(1, 5, big), (1, 5, big + 1), (1, 5, big - 1), (1, 5, 1 << 31), (1, 5, 1 << 24), (1, 1 << 24, 5),
                # the RTL keeps the total modulo 2^24: sizes whose low bits alone would fire, and sums of two legal sizes that wrap
                (1, 5, (1 << 24) + 4000), (1, 5, (1 << 25) + 4000), (1, (1 << 24) + 5, 4000), (1, (1 << 31) + 5, 4000),
                (1, 5, lim - 1), (1, lim - 1, lim - 1), (1, lim - 1, 1), (1, lim // 2, lim // 2), (1, lim // 2, lim // 2 - 1),
                (32, 1, 4000), (33, 1, 4000), (48, 1, 100000), (62, 1, 100000), (31, 1, 4000),
                (0, 1, 4000), (-1, 1, 4000), (-31, 1, 4000), (-32, 1, 4000), (-33, 1, 4000), (-62, 1, 4000), (1, 3, 0)]
        msgs = []
        for sp, a, b in vec:
            bl = rng.randint(max(0, -sp), min(63, 63 - sp))
            sym = rng.randrange(I.N_SYM)
            adds = [add(ref, I.SIDE_S, a, sym, bl + sp, cfg)] + ([add(ref + 1, I.SIDE_B, b, sym, bl, cfg)] if b else [])
            dels = [I.pack_delete(ref)] + ([I.pack_delete(ref + 1)] if b else [])
            rng.shuffle(adds)
            rng.shuffle(dels)
            msgs += adds + dels
            ref += 2
        n0 = len(env.model.orders_tx)
        for i in range(0, len(msgs), 24):
            ms = msgs[i:i + 24]
            await env.send_frame(I.build_frame(ms, cfg, seq))
            seq += len(ms)
        n = len(env.model.orders_tx) - n0
        fired_at, quiet_at = fired_at + n, quiet_at + len(vec) - n
        assert (n == 0) == (edge == 0), f"edge {edge}: {n} orders"
    await env.drain()
    env.check()
    dut._log.info(f"microprice boundary: {fired_at} vectors fired, {quiet_at} did not")
    assert fired_at > 500 and quiet_at > 500


@cocotb.test()
async def test_microprice_book_moves(dut):
    """The sizes behind the signal follow every way the top of book can change: size added, partly executed, best level
    emptied (next level takes over, on either side), improved, replaced; and the same with the levels far apart."""
    env = Env(dut)
    cfg = I.Cfg(sig_en=1, sig_edge=8)                   # spread 1: fire while bid size >= ask size
    await env.start(cfg)
    S, B = I.SIDE_S, I.SIDE_B
    steps = [add(1, B, 100, 0, 10, cfg), add(2, S, 300, 0, 11, cfg),            # 100 against 300: no
             add(3, B, 199, 0, 10, cfg), add(4, B, 1, 0, 10, cfg),              # 299: no, 300: FIRE
             I.pack_exec(4, 1), I.pack_exec(2, 1),                              # off, 299 / 299: FIRE
             add(5, B, 1000, 0, 9, cfg), I.pack_delete(3), I.pack_delete(1),    # bid falls to level 9: spread 2 -> 1000:299 FIRE
             I.pack_replace(5, 6, 1000, px(cfg, 8)),                            # spread 3: off
             I.pack_replace(6, 7, 1000, px(cfg, 10)),                           # spread 1: FIRE
             add(8, S, 5000, 0, 13, cfg), I.pack_exec(2, 299),                  # ask emptied, next is 5000 at 13: off
             add(9, S, 1, 0, 12, cfg),                                          # better ask, 1 share: FIRE
             I.pack_replace(9, 10, 1001, px(cfg, 11)),                          # 1000 : 1001: off
             I.pack_cancel(10, 1)]                                              # FIRE
    for i, m in enumerate(steps):
        await env.send_frame(I.build_frame([m], cfg, 1 + i), gap=3)
    await env.drain()
    env.check()
    assert len(env.orders) == 6, len(env.orders)
    # back to back, so that the second-best cache is needed as early as it can be
    await env.start(cfg)
    rng = random.Random(3)
    msgs, ref = [], 1
    for _ in range(12):
        n = rng.randint(2, 6)
        lv = [rng.randint(0, 30) for _ in range(n)]
        side = rng.choice((S, B))
        msgs += [add(ref + 100, B + S - side, 50, 1, 31 if side == B else 0, cfg)]
        msgs += [add(ref + i, side, rng.randint(1, 99), 1, l, cfg) for i, l in enumerate(lv)]
        order = sorted(range(n), key=lambda i: lv[i], reverse=(side == B))       # always remove the best one
        msgs += [rng.choice((I.pack_delete(ref + i), I.pack_exec(ref + i, 99))) for i in order]
        msgs += [I.pack_delete(ref + 100)]
        ref += 200
    for i in range(0, len(msgs), 30):
        await env.send_frame(I.build_frame(msgs[i:i + 30], cfg, 1 + i))
    await env.drain()
    env.check()


@cocotb.test()
async def test_risk_gate(dut):
    """Every limit alone, at its exact boundary, and combined; a refused trigger is used up and does not fire when
    the limit is lifted; exposure is per symbol and only counts orders that were sent."""
    env = Env(dut)
    cfg = I.Cfg(qty=100, max_qty=100)
    await env.start(cfg)
    st = {"ref": 1, "seq": 1}

    async def send(m):
        await env.send_frame(I.build_frame([m], cfg, st["seq"]), gap=3)
        st["seq"] += 1

    async def trigger(sym=0, lvl=10, rearm=True):
        r = st["ref"]
        st["ref"] += 1
        n = (len(env.model.orders_tx), len(env.model.rejects))
        await send(add(r, I.SIDE_S, 5, sym, lvl, cfg))
        if rearm:
            await send(I.pack_delete(r))
        sent, refused = len(env.model.orders_tx) - n[0], env.model.rejects[n[1]:]
        assert sent + len(refused) == 1
        return refused[0][1] if refused else 0
    assert await trigger() == 0                                       # size at the limit
    await env.change(max_qty=99)
    assert await trigger() == I.RJ_QTY
    await env.change(max_qty=0xFFFFFFFF, qty=0)
    assert await trigger() == I.RJ_QTY                                # 0 shares
    await env.change(qty=100, col_lo=px(cfg, 5), col_hi=px(cfg, 12))
    for lvl, want in ((4, I.RJ_COLLAR), (5, 0), (12, 0), (13, I.RJ_COLLAR)):
        assert await trigger(lvl=lvl) == want
    await env.change(col_lo=px(cfg, 5) + 1, col_hi=px(cfg, 12) - 1)    # off-tick limits
    for lvl, want in ((5, I.RJ_COLLAR), (6, 0), (11, 0), (12, I.RJ_COLLAR)):
        assert await trigger(lvl=lvl) == want
    await env.change(clear=range(I.N_SYM), col_lo=0, col_hi=0xFFFFFFFF, max_exp=300)
    assert [await trigger(1) for _ in range(5)] == [0, 0, 0, I.RJ_EXPOSURE, I.RJ_EXPOSURE]
    assert await trigger(2) == 0                                      # another symbol has its own budget
    await env.change(clear=[1])
    assert [await trigger(1) for _ in range(4)] == [0, 0, 0, I.RJ_EXPOSURE]
    assert [await trigger(2) for _ in range(3)] == [0, 0, I.RJ_EXPOSURE]
    await env.change(clear=range(I.N_SYM), max_exp=299)                      # one share short of the third order
    assert [await trigger(3) for _ in range(3)] == [0, 0, I.RJ_EXPOSURE]
    await env.change(kill=1)
    assert await trigger(0, rearm=False) == I.RJ_KILL
    await env.change(kill=0)
    n = len(env.model.orders_tx)
    await send(add(5000, I.SIDE_S, 5, 0, 9, cfg))                     # still triggered: must stay quiet
    assert len(env.model.orders_tx) == n
    await env.change(kill=1, max_qty=1, max_exp=1, col_lo=0xFFFFFFFF)
    assert await trigger(1) == I.RJ_KILL | I.RJ_QTY | I.RJ_EXPOSURE | I.RJ_COLLAR
    # strategy switched off: neither an order nor a reject, and switching it on re-evaluates at the next update
    await env.change(clear=range(I.N_SYM), kill=0, col_lo=0, max_qty=0xFFFFFFFF, max_exp=0xFFFFFFFF, en=0)
    n = (len(env.model.orders_tx), len(env.model.rejects))
    await send(add(6000, I.SIDE_S, 5, 2, 9, cfg))
    assert n == (len(env.model.orders_tx), len(env.model.rejects))
    await env.change(en=1)
    await send(add(6001, I.SIDE_S, 5, 2, 9, cfg))
    assert len(env.model.orders_tx) == n[0] + 1
    # a sum past 2^32 must not wrap under the limit (thousands of orders away, so the counter is set directly)
    await env.change(clear=range(I.N_SYM), kill=0, col_lo=0, qty=100, max_qty=0xFFFFFFFF, max_exp=0xFFFFFFFF)
    dut.u_book.exposure[3].value = env.model.exposure[3] = (1 << 32) - 150
    await RisingEdge(dut.clk)
    assert [await trigger(3) for _ in range(2)] == [0, I.RJ_EXPOSURE]
    # OUCH 4.2 takes fewer than 1,000,000 shares, whatever limit the host sets
    await env.change(clear=range(I.N_SYM), qty=999_999)
    assert await trigger(3) == 0
    await env.change(qty=1_000_000)
    assert await trigger(3) == I.RJ_QTY
    await env.change(qty=1_000_000, max_qty=1_000_000)
    assert await trigger(3) == I.RJ_QTY
    await env.drain()
    env.check()


@cocotb.test()
async def test_kill_switch_live(dut):
    """Kill raised while orders are queued behind a frame on the wire: that frame completes, the queued ones are
    discarded and counted, nothing new starts, and after release only new triggers fire."""
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    discarded = 0
    for wait in (*range(1, 32), *range(33, 60, 3)):       # raise it at different points of the burst
        await env.start(cfg)
        cfg.kill = 0
        t_kill = None
        await env.send_frame(I.build_frame([add(i + 1, I.SIDE_S, 10, i, 5, cfg) for i in range(4)], cfg, 1))
        for _ in range(wait):
            await RisingEdge(dut.clk)
        dut.risk_kill.value = 1
        await RisingEdge(dut.clk)
        t_kill = now_ps()                                 # this edge registers it
        for _ in range(120):
            await RisingEdge(dut.clk)
        sent, rej, disc = len(env.orders), int(dut.cnt_rej.value), int(dut.cnt_kill.value)
        assert sent + rej + disc == 4, (sent, rej, disc)
        assert all(r[1] == I.RJ_KILL for r in env.rejects) and rej == len(env.rejects)
        assert all(len(o) == 91 for o in env.orders), "a frame was cut"
        assert env.orders == env.model.orders_tx[:sent]
        # beat 0 launched at the edge that registers the kill is the last one allowed (seen one edge later)
        assert all(t <= t_kill + PERIOD_PS for t in env.order_first_t), "an order started after the kill"
        assert int(dut.lat_cnt.value) == sent
        discarded += disc
        dut.risk_kill.value = 0
        for _ in range(60):
            await RisingEdge(dut.clk)
        assert len(env.orders) == sent, "a stale order left when the kill switch was released"
        await env.send_frame(I.build_frame([I.pack_delete(1), add(9, I.SIDE_S, 10, 0, 5, cfg)], cfg, 5))
        for _ in range(120):
            await RisingEdge(dut.clk)
        assert len(env.orders) == sent + 1, "a new trigger must fire after release"
    assert discarded > 0, "no order was ever queued when the switch was raised"


@cocotb.test()
async def test_ouch_fields(dut):
    """Every byte of the Enter Order, decoded by the table from the specification: all symbols, the lowest and highest
    price and size, constant fields with a different value in every byte, and token digits 0-9 and A-F."""
    env = Env(dut)
    seen = set()
    for base, qty, tif, mq in ((1_500_000, 1, 0, 0), (0x01020304, 0x000A0B0C, 0x11121314, 0x15161718),
                               (I.OUCH_MAX_PX - 6300, 999_999, 99_999, 999_999), (I.OUCH_MAX_PX - 6200, 7, 99_998, 1)):
        cfg = I.Cfg(base_px=base, buy_px=base + 6300, qty=qty, tif=tif, min_qty=mq, tok_prefix=b"aZ09 q", firm=b"WXYZ",
                    display=b"d", capacity=b"c", iso=b"i", cross=b"x", customer=b"u",
                    watch=[b"ABCDEFGH", b"IJKLMNOP", b"QRSTUVWX", b"abcdefgh", b"ijklmnop", b"qrstuvwx", b"01234567", b"89YZyz-+"][:I.N_SYM],
                    dst_mac=0x313233343536, src_mac=0x414243444546, src_ip=0x51525354, dst_ip=0x61626364,
                    sport=0x7172, o_dport=0x8182)
        await env.start(cfg)
        want, ref = [], 1
        for k in range(40):
            sym, lvl = k % I.N_SYM, (0, 63, 31, 62, 1)[k % 5]
            p = px(cfg, lvl)
            await env.send_frame(I.build_frame([add(ref, I.SIDE_S, 5, sym, lvl, cfg), I.pack_delete(ref)], cfg, 2 * k + 1), gap=8)
            ref += 1
            if p <= 1_999_999_900:
                want.append(dict(type=b"O", token=b"aZ09 q%08X" % (len(want) + 1), side=b"B", shares=qty, stock=cfg.watch[sym],
                                 price=p, tif=tif, firm=b"WXYZ", display=b"d", capacity=b"c", iso=b"i", min_qty=mq,
                                 cross=b"x", customer=b"u"))
        await env.drain()
        env.check()
        assert [parse_ouch(o) for o in env.orders] == want
        for o in env.orders:
            assert o[:12] == b"123456ABCDEF" and o[26:38] == bytes.fromhex("515253546162636471728182")
        seen |= {f["price"] for f in want}
        assert all(r == (k, I.RJ_COLLAR) or r[1] == I.RJ_COLLAR for k, r in enumerate(env.rejects))
        assert len(env.rejects) == 40 - len(want)
    assert I.OUCH_MAX_PX in seen and env.rejects, "the price limit was not reached from both sides"


@cocotb.test()
async def test_order_queue(dut):
    """Orders decided while a frame is on the wire: back-to-back frames without an idle beat, and, when one symbol fires
    every 7.4 cycles (an Add and a Delete at line rate), nothing lost in 120 orders; 400 overflow the FIFO, which is counted while every frame
    that leaves is still whole."""
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    for shift in range(14):                               # second burst meets every phase of the first burst's last frame
        await env.start(cfg)
        await env.send_frame(I.build_frame([add(1, I.SIDE_S, 10, 0, 5, cfg)], cfg, 1))
        for _ in range(shift):
            await RisingEdge(dut.clk)
        await env.send_frame(I.build_frame([add(i + 2, I.SIDE_S, 10, i + 1, 5, cfg) for i in range(3)], cfg, 2))
        await env.drain()
        env.check()
        t = [round((b - a) / PERIOD_PS) for a, b in zip(env.order_first_t, env.order_first_t[1:])]
        assert len(t) == 3 and all(x >= FRAME_BEATS for x in t) and t[1:] == [FRAME_BEATS] * 2, t
    for n in (120, 400):                                  # the first lost 35 orders while the FIFO had 8 places
        await env.start(cfg)
        seq = 1
        for k in range(0, n, 20):
            ms = [m for r in range(k + 1, k + 21) for m in (add(r, I.SIDE_S, 10, 0, 5, cfg), I.pack_delete(r))]
            await env.send_frame(I.build_frame(ms, cfg, seq), flow_ctl=False)
            seq += len(ms)
        await env.drain()
        ovf, sent = int(dut.cnt_ovf.value), len(env.orders)
        dut._log.info(f"{n} orders decided at 1 per 7.4 cycles: {sent} sent, {ovf} counted as overflow")
        assert int(dut.cnt_ord.value) == n == sent + ovf and (ovf > 0) == (n > 120)
        assert int(dut.lat_cnt.value) == sent
        assert [parse_ouch(o)["token"][6:] for o in env.orders] == [b"%08X" % (i + 1) for i in range(sent)]
        if not ovf:
            env.check()


def fastest_orders(cfg, n):
    """The shortest traffic that makes orders: (messages that prepare the book, burst in which n orders fire).
    Every symbol has bid size = ask size - 1 at a spread of one tick (signal off at edge 8).  Deleting an ask makes them equal and
    fires, deleting a bid turns the signal off again: 42 bytes per order, and the first order of each symbol costs 21."""
    per = -(-n // I.N_SYM)
    ref, asks, bids = 1, {}, {}
    prep = []
    for side, book, k, lvl in ((I.SIDE_S, asks, per + 1, 21), (I.SIDE_B, bids, per, 20)):      # asks first: nothing fires
        for s in range(I.N_SYM):
            book[s] = list(range(ref, ref + k))
            prep += [add(r, side, 1, s, lvl, cfg) for r in book[s]]
            ref += k
    burst = [I.pack_delete(asks[s].pop()) for s in range(I.N_SYM)]
    for i in range(n - I.N_SYM):
        s = i % I.N_SYM
        burst += [I.pack_delete(bids[s].pop()), I.pack_delete(asks[s].pop())]
    return prep, burst


async def send_all(env, msgs, seq, **kw):
    """Messages packed into full 1,500-byte frames; returns the next sequence number."""
    per = (1500 - 62) // (max(map(len, msgs)) + 2)
    for i in range(0, len(msgs), per):
        await env.send_frame(I.build_frame(msgs[i:i + per], env.cfg, seq + i), **kw)
    return seq + len(msgs)


@cocotb.test()
async def test_order_burst(dut):
    """The densest burst of orders that line rate allows (one per two Deletes): 64 orders and the number the order FIFO is sized for (213,
    with two clocks 212) lose nothing, leave bit-exact and in order, and the frames follow each other without an idle beat.  One order more
    is one too many: the loss is counted, and what leaves is whole."""
    env, limit = Env(dut), 213 - ASYNC
    cfg = I.Cfg(sig_en=1, sig_edge=8, max_exp=(1 << 32) - 1)
    cfg.buy_px = cfg.base_px + 63 * cfg.tick
    peak = [0]

    async def watch():
        # With two clocks the places that are really taken, seen by the writer's clock.  dbg_ordq_count is what the reader knows: it is late, and shows 127 or 128 for a full
        # queue, depending on how the synchronisers resolved, so on how many random numbers the tests in front have used.
        f = dut.g_oq.u_ord_fifo if ASYNC else None
        while True:
            await RisingEdge(dut.clk_core if ASYNC else dut.clk)
            peak[0] = max(peak[0], (int(f.wbin.value) - int(f.rbin.value)) % 256 if ASYNC else int(dut.dbg_ordq_count.value))
    for n in (64, limit, limit + 1, 300):
        await env.start(cfg)
        prep, burst = fastest_orders(cfg, n)
        seq = await send_all(env, prep, 1)
        await env.drain()
        assert int(dut.cnt_ord.value) == 0, "the preparation fired"
        peak[0], first = 0, len(env.frame_beats)
        w = cocotb.start_soon(watch())
        await send_all(env, burst, seq, flow_ctl=False)
        bt = [t for b in env.frame_beats[first:] for t in b]
        await env.drain()
        w.cancel()
        assert bt[-1] - bt[0] == (len(bt) - 1) * PERIOD_PS, "the burst has a gap"
        ovf, sent = int(dut.cnt_ovf.value), len(env.orders)
        gaps = [(b - a) / PERIOD_PS for a, b in zip(env.order_first_t, env.order_first_t[1:])]
        dut._log.info(f"{n} orders in {len(bt)} cycles ({len(bt) / n:.2f} per order): {sent} sent, {ovf} lost, peak queue {peak[0]}, "
                      f"last order waited {max(env.lats) / 2 ** (TS_W - 32):.0f} ns")
        assert int(dut.cnt_ord.value) == n == sent + ovf and len(bt) < 6 * n
        assert gaps[1:] == [FRAME_BEATS] * (sent - 2), "idle beats between queued frames"
        if n <= limit:
            assert ovf == 0
            env.check()
            assert n < limit or peak[0] == 128, "the burst does not use the depth it is meant to prove"
        else:
            assert (ovf == 1 if n == limit + 1 else ovf > 1) and peak[0] == 128 and int(dut.lat_cnt.value) == sent
            assert [parse_ouch(o)["token"][6:] for o in env.orders] == [b"%08X" % (i + 1) for i in range(sent)]


@cocotb.test()
async def test_mac_not_ready(dut):
    """Finding 4 of docs/AUDIT.md: a MAC that stops now and then, anywhere in a frame.  Every order leaves whole and bit-exact, and its latency
    counts until the MAC has taken it.  Before the TX FIFO each beat offered in such a cycle was gone."""
    env, rng = Env(dut), random.Random(77)
    deepest = 0
    for seed, p in ((1, 0.9), (2, 0.6), (3, None), (4, None)):
        cfg = I.Cfg(sig_en=1, sig_edge=12, max_exp=(1 << 32) - 1)
        state = [True]

        def mac(cycle, inside):
            if p:
                return rng.random() < p
            state[0] ^= rng.random() < (0.02 if state[0] else 0.01 if seed == 3 else 0.05)       # stops of 100 or 20 cycles
            return state[0]
        env.mac = mac
        await env.start(cfg)
        for f in I.gen_quotes(random.Random(300 + seed), cfg, int(os.environ.get("ITCH_FRAMES", "800")) // 4):
            await env.send_frame(f, rng, gap=rng.choice((0, 0, 1, 5)))
            deepest = max(deepest, int(dut.dbg_txq_count.value))
        await env.drain()
        env.check()
        dut._log.info(f"seed {seed}: {len(env.orders)} orders, latency up to {max(env.lats) / 2 ** (TS_W - 32):.0f} ns")
        assert len(env.orders) > 20
    env.mac = None
    assert deepest > 20, deepest


@cocotb.test()
async def test_mac_stopped(dut):
    """The MAC takes nothing during a whole burst: five frames wait in the TX FIFO and 128 orders in the order FIFO, so 133 orders are kept.  One more is lost
    and counted.  Then the MAC goes on, and all that were kept leave whole and in order."""
    env = Env(dut)
    cfg = I.Cfg(sig_en=1, sig_edge=8, max_exp=(1 << 32) - 1)
    cfg.buy_px = cfg.base_px + 63 * cfg.tick
    for n in (3, 5, 6, 40, 133, 134):
        go = [False]
        env.mac = lambda cycle, inside: go[0]
        await env.start(cfg)
        prep, burst = fastest_orders(cfg, max(n, I.N_SYM))
        seq = await send_all(env, prep, 1)
        await send_all(env, burst if n > I.N_SYM else burst[:n], seq, flow_ctl=False)      # the first messages fire one order each
        for _ in range(400):
            await RisingEdge(dut.clk)
        waiting, stored, ovf = int(dut.dbg_ordq_count.value), int(dut.dbg_txq_count.value), int(dut.cnt_ovf.value)
        assert not env.orders and int(dut.cnt_ord.value) == n and int(dut.lat_cnt.value) == 0
        assert (stored, waiting, ovf) == (FRAME_BEATS * min(n, 5), min(max(n - 5, 0), 128), max(n - 133, 0)), (n, stored, waiting, ovf)
        go[0] = True
        await env.drain()
        if not ovf:
            env.check()
        assert len(env.orders) == n - ovf == int(dut.lat_cnt.value)
        assert [parse_ouch(o)["token"][6:] for o in env.orders] == [b"%08X" % (i + 1) for i in range(n - ovf)]
    # orders on the price alone, far apart: each finds the transmitter idle, and with one clock it would start on the decision itself
    cfg = I.Cfg(max_exp=(1 << 32) - 1)
    go = [False]
    env.mac = lambda cycle, inside: go[0]
    await env.start(cfg)
    for s in range(I.N_SYM):
        await env.send_frame(I.build_frame([add(s + 1, I.SIDE_S, 100, s, 20, cfg)], cfg, s + 1))
        for _ in range(60):
            await RisingEdge(dut.clk)
    n = min(I.N_SYM, 5)
    assert int(dut.cnt_ord.value) == I.N_SYM and not env.orders
    assert (int(dut.dbg_txq_count.value), int(dut.dbg_ordq_count.value)) == (FRAME_BEATS * n, I.N_SYM - n)
    go[0] = True
    await env.drain()
    env.check()
    env.mac = None


@cocotb.test()
async def test_mac_at_wire_rate(dut):
    """The densest burst of orders into a MAC that keeps to a 10 Gb/s wire: 14.4 cycles per frame, not 12.  It takes one frame after the other without
    a pause, and as the queue empties more slowly, fewer orders fit than with a MAC that buffers."""
    env = Env(dut)
    cfg = I.Cfg(sig_en=1, sig_edge=8, max_exp=(1 << 32) - 1)
    cfg.buy_px = cfg.base_px + 63 * cfg.tick
    for n in (64, WIRE_BURST, WIRE_BURST + 1):
        free, was = [0.0], [False]

        def mac(cycle, inside):                                      # called at an edge, for the cycle behind it: may a beat be taken?
            if inside and not was[0]:                                # beat 0 was taken in the cycle before: the wire is busy for 115 bytes, from where the last frame ended or from there
                free[0] = (free[0] if free[0] > cycle - 2 else cycle - 1) + 115 / 8
            was[0] = inside
            return inside or cycle >= free[0]
        env.mac = mac
        await env.start(cfg)
        prep, burst = fastest_orders(cfg, n)
        seq = await send_all(env, prep, 1)
        await env.drain()
        await send_all(env, burst, seq, flow_ctl=False)
        await env.drain()
        ovf, sent = int(dut.cnt_ovf.value), len(env.orders)
        t = [x // PERIOD_PS for x in env.order_first_t]
        gaps = [b - a for a, b in zip(t, t[1:])]
        dut._log.info(f"wire rate, {n} orders: {sent} sent, {ovf} lost, a frame every {(t[-1] - t[1]) / (sent - 2):.3f} cycles, "
                      f"last order waited {max(env.lats) / 2 ** (TS_W - 32):.0f} ns")
        assert int(dut.cnt_ord.value) == n == sent + ovf == int(dut.lat_cnt.value) + ovf
        assert set(gaps[1:]) <= {14, 15} and abs((t[-1] - t[1]) / (sent - 2) - 115 / 8) < 0.02, "the wire had to wait for an order"
        assert (ovf == 0) == (n <= WIRE_BURST), ovf
        if not ovf:
            env.check()
    env.mac = None


@cocotb.test()
async def test_kill_behind_a_slow_mac(dut):
    """The kill switch while whole frames wait in the TX FIFO: the one that has begun is finished, the others are taken out and counted, and none leaves later.
    A pulse of one cycle is enough, and a new trigger fires afterwards."""
    env = Env(dut)
    cfg = I.Cfg(sig_en=1, sig_edge=8, max_exp=(1 << 32) - 1)
    cfg.buy_px = cfg.base_px + 63 * cfg.tick
    in_fifo = 0
    for n, taken, pulse in [(30, k, 1) for k in range(0, 27, 1 if not ASYNC else 5)] + [(I.N_SYM + 2, k, 30) for k in (0, 5, 11, 12, 13, 30)]:
        room = [0]                                                    # beats that the MAC may still take

        def mac(cycle, inside):
            return room[0] > 0
        env.mac = mac
        await env.start(cfg)
        prep, burst = fastest_orders(cfg, n)
        seq = await send_all(env, prep, 1)
        await env.drain()
        seq = await send_all(env, burst, seq, flow_ctl=False)
        for _ in range(150):
            await RisingEdge(dut.clk)
        for _ in range(taken):
            room[0] = 1
            await RisingEdge(dut.clk)
            await RisingEdge(dut.clk)
            room[0] = 0
            await RisingEdge(dut.clk)
        for _ in range(20):
            await RisingEdge(dut.clk)
        begun = (12 * len(env.orders) + len(env._cur) // 8) // 12 + 1          # the first beat of the next one is on m_axis, taken or not
        stored = int(dut.dbg_txq_count.value)
        in_fifo += stored > 24
        dut.risk_kill.value = 1
        for _ in range(max(pulse, 20 if ASYNC else 1)):
            await RisingEdge(dut.clk)
        dut.risk_kill.value = 0
        for _ in range(200):                                          # the MAC still takes nothing: the kill has to wait for it
            await RisingEdge(dut.clk)
        env.mac = None
        await env.drain()
        sent, disc = len(env.orders), int(dut.cnt_kill.value)
        assert (sent, disc) == (begun, n - begun), (sent, disc, begun, n)
        assert env.orders == env.model.orders_tx[:sent] and int(dut.lat_cnt.value) == sent and int(dut.cnt_ovf.value) == 0
        await env.send_frame(I.build_frame([add(4000, I.SIDE_S, 1000, 0, 21, cfg), add(4001, I.SIDE_B, 2000, 0, 20, cfg)], cfg, seq))   # off, on
        await env.drain()
        assert len(env.orders) == sent + 1, "a new trigger must fire after the kill"
    assert in_fifo > 5


@cocotb.test()
async def test_kill_pulse(dut):
    """A kill much shorter than the queue is long: every waiting order is still discarded and counted, none leaves later as a stale
    order, the book refuses new triggers until the queue is empty, and after that a new trigger fires."""
    env = Env(dut)
    cfg = I.Cfg(sig_en=1, sig_edge=8, max_exp=(1 << 32) - 1)
    cfg.buy_px = cfg.base_px + 63 * cfg.tick
    n = 100
    for wait in range(0, 13, 1 if not ASYNC else 4):                  # at every beat of the frame on the wire
        await env.start(cfg)
        prep, burst = fastest_orders(cfg, n + 1)
        seq = await send_all(env, prep, 1)
        await env.drain()
        seq = await send_all(env, burst[:-2], seq, flow_ctl=False)
        while int(dut.dbg_msgq_count.value):
            await RisingEdge(dut.clk)
        for _ in range(20 + wait):
            await RisingEdge(dut.clk)
        waiting = int(dut.dbg_ordq_count.value)
        assert int(dut.cnt_ord.value) == n and waiting > 40
        dut.risk_kill.value = 1
        for _ in range(20 if ASYNC else 1):
            await RisingEdge(dut.clk)
        dut.risk_kill.value = 0
        t_kill = now_ps()
        await send_all(env, burst[-2:], seq, flow_ctl=False)          # one more trigger while the queue is being discarded
        await env.drain()
        sent, disc = len(env.orders), int(dut.cnt_kill.value)
        assert sent + disc == n and disc >= waiting - 2, (sent, disc, waiting)
        assert env.orders == env.model.orders_tx[:sent] and int(dut.cnt_ovf.value) == 0
        assert all(t <= t_kill + PERIOD_PS for t in env.order_first_t), "a stale order left after the kill pulse"
        assert [r[1] for r in env.rejects] == [I.RJ_KILL], "a trigger got through while the kill was still discarding"
        await env.send_frame(I.build_frame([add(4000, I.SIDE_S, 1000, 0, 21, cfg), add(4001, I.SIDE_B, 2000, 0, 20, cfg)], cfg, seq + 2))   # off, on
        await env.drain()
        assert len(env.orders) == sent + 1, "a new trigger must fire after the kill"


@cocotb.test()
async def test_halt_on_the_wire(dut):
    """Trading Actions through the whole design (docs/AUDIT.md, finding 9), expected results by hand: in the same packet as the order they stop, in a packet
    that arrives damaged, in a late second copy, and before and after a reset."""
    env = Env(dut)
    cfg, S, B = env.cfg, I.SIDE_S, I.SIDE_B             # buy threshold = level 25
    act = lambda state, sym=1: I.pack_trading_action(cfg.watch[sym], state, b"LUDP")

    async def case(what, start, sends, orders, trading):
        """sends: (messages, first sequence number, damaged)"""
        cfg.trading = start
        await env.start(cfg)
        for msgs, seq, bad in sends:
            await env.send_frame(I.build_frame(msgs, cfg, seq), bad=bad)
        await env.drain()
        env.check()
        got = [(cfg.watch.index(o[62:70]), (I.be(o[70:74]) - cfg.base_px) // cfg.tick) for o in env.orders]
        assert got == orders and int(dut.tap_trading.value) >> 1 & 1 == trading, f"{what}: orders {got}, trading {int(dut.tap_trading.value):02x}"

    full, cheap, cheaper, later = I.N_SYM_ALL, add(1, S, 9, 1, 20, cfg), add(2, S, 9, 1, 18, cfg), add(3, B, 9, 1, 2, cfg)
    for stop in (b"H", b"P", b"Q"):
        await case("a halt, all in one packet", full, [([act(stop), cheap, act(b"T"), later], 1, False)], [(1, 20)], 1)
        await case("a halt, one packet each", full, [([act(stop)], 1, False), ([cheap], 2, False), ([cheaper], 3, False), ([act(b"T")], 4, False), ([later], 5, False)], [(1, 18)], 1)
        await case("a halt of another stock", full, [([act(stop, 0), cheap, add(4, S, 9, 0, 19, cfg)], 1, False)], [(1, 20)], 1)
        await case("a halt behind the order", full, [([cheap, act(stop), I.pack_delete(1), cheaper], 1, False)], [(1, 20)], 0)
    await case("a damaged halt changes nothing", full, [([act(b"H")], 1, True), ([cheap], 1, False)], [(1, 20)], 1)
    await case("a damaged end of a halt changes nothing", full, [([act(b"H")], 1, False), ([act(b"T")], 2, True), ([cheap], 2, False)], [], 0)
    await case("a second copy of an old packet does not end a halt", full, [([act(b"T")], 1, False), ([act(b"H")], 2, False), ([act(b"T")], 1, False), ([cheap], 3, False)], [], 0)
    await case("no order before the feed has said that the stock trades", 0, [([cheap, later], 1, False)], [], 0)
    await case("an order after it has", 0, [([act(b"T"), cheap], 1, False)], [(1, 20)], 1)
    await case("one stock trades, the others do not", 2, [([cheap, add(4, S, 9, 0, 19, cfg)], 1, False)], [(1, 20)], 1)


@cocotb.test()
async def test_random_halts(dut):
    """Random traffic with Trading Actions, few and many, among damaged frames; any set of stocks trades at the start.  Everything is compared with the model."""
    env = Env(dut)
    seeds = [int(s) for s in os.environ.get("ITCH_SEEDS", "1,2,3").split(",")]
    n = int(os.environ.get("ITCH_FRAMES", "1500")) // 3
    for seed in seeds:
        for part, (gen, halts) in enumerate(((I.gen_traffic, 0.02), (I.gen_quotes, 0.02), (I.gen_traffic, 0.2), (I.gen_quotes, 0.1))):
            rng = random.Random(seed * 10 + part)
            cfg = I.Cfg(trading=rng.getrandbits(I.N_SYM), sig_en=part % 2, sig_edge=12, buy_px=1_500_000 + (25, 40)[part % 2] * 100)
            await env.start(cfg)
            frames = gen(random.Random(seed * 10 + part), cfg, n, halts=halts)
            for i, f in enumerate(frames):
                if rng.random() < 0.2:
                    await env.send_frame(I.damaged(rng, frames, i), rng, bad=True)
                await env.send_frame(f, rng, idle_in_frame=0.02, gap=rng.choice((0, 0, 1, 3)))
            await env.drain()
            env.check()
            acts = [m for m in env.model.emitted if m[0] == ord("H") and len(m) == 25 and m[11:19] in cfg.watch]
            dut._log.info(f"seed {seed}, part {part}: {len(acts)} Trading Actions for watched stocks, {len(env.tobs)} book updates, {len(env.orders)} orders")
            assert len(acts) > n // 20 and (env.orders or n < 300)


@cocotb.test()
async def test_random_signal(dut):
    """Random traffic with the microprice signal on and the signal and risk settings changing between segments:
    first a realistic uncrossed market, then the general (mostly crossed, full of anomalies) traffic."""
    env = Env(dut)
    seeds = [int(s) for s in os.environ.get("ITCH_SEEDS", "1,2,3").split(",")]
    nframes = int(os.environ.get("ITCH_FRAMES", "1500"))
    for seed in seeds:
        orders, seen, st = 0, 0, {}
        for gen, n in ((I.gen_quotes, nframes * 2 // 3), (I.gen_traffic, nframes // 4)):
            rng = random.Random(1000 + seed)
            cfg = I.Cfg(sig_en=1, sig_edge=rng.randint(6, 15), buy_px=1_500_000 + 40 * 100)
            await env.start(cfg)
            for k, f in enumerate(gen(random.Random(1000 + seed), cfg, n)):
                if k and k % 50 == 0:
                    lo, hi = sorted((rng.randint(0, 40), rng.randint(0, 40)))
                    await env.change(clear=[s for s in range(I.N_SYM) if rng.random() < 0.5],
                                     sig_edge=rng.randint(1, 15), qty=rng.randint(1, 500),
                                     max_qty=rng.choice((250, 10**6)),        # bites in a quarter of the changes, so that every seed sees it
                                     max_exp=rng.choice((1500, 0xFFFFFFFF)), kill=int(rng.random() < 0.25),
                                     col_lo=px(cfg, lo) if rng.random() < 0.3 else 0,
                                     col_hi=px(cfg, hi) if rng.random() < 0.3 else 0xFFFFFFFF)
                await env.send_frame(f, rng, idle_in_frame=0.03, gap=rng.choice((0, 0, 1, 3, 10)))
            await env.drain()
            env.check()
            orders += len(env.orders)
            for _, why in env.rejects:
                seen |= why
            for k, v in env.model.sig_stats.items():
                st[k] = st.get(k, 0) + v
        dut._log.info(f"seed {seed}: {orders} orders, risk reject reasons seen {seen:04b}, signal {st}")
        assert nframes < 1500 or (min(st.values()) > 200 and orders > 100 and seen == 15)


@cocotb.test()
async def test_latency_signal(dut):
    """Tick-to-trade with the microprice signal and all risk limits active is the same as without them, whether the update that fires is
    an ask Add, a bid Add or an Execute of the ask: alone in its packet, and behind another message, in every start lane."""
    if ASYNC:
        return
    env = Env(dut)
    cfg = I.Cfg(sig_en=1, sig_edge=8, max_qty=100, max_exp=100, col_lo=1_500_000, col_hi=1_506_300)
    S, B = I.SIDE_S, I.SIDE_B
    kinds = {"ask add": ([add(1, B, 100, 0, 9, cfg)], add(2, S, 100, 0, 10, cfg)),
             "bid add": ([add(1, S, 100, 0, 10, cfg)], add(2, B, 100, 0, 9, cfg)),
             "ask execute": ([add(1, S, 101, 0, 10, cfg), add(2, B, 100, 0, 9, cfg)], I.pack_exec(1, 1))}
    res = {}
    for name, (pre, m) in kinds.items():
        for padlen in (None, *range(12, 20)):
            await env.start(cfg)
            await env.send_frame(I.build_frame(pre, cfg, 1))
            await env.drain()
            assert not env.orders
            front = [] if padlen is None else [I.pack_other(ord("S"), padlen)]
            t = await env.send_frame(I.build_frame(front + [m], cfg, 1 + len(pre)))
            await env.drain()
            env.check()
            assert len(env.orders) == 1
            res.setdefault(name, {})["alone" if padlen is None else str((64 + padlen) % 8)] = round((env.order_first_t[0] - t) / PERIOD_PS) - 1
    dut._log.info(f"tick-to-trade with signal and risk gate (simulated), alone and behind another message by start lane: {res}")
    assert all(len(v) == 9 and all(c == TTT + (k != "alone") for k, c in v.items()) for v in res.values()), res
    _save("latency_signal", res)


@cocotb.test()
async def test_latency(dut):
    """Tick-to-trade in clock cycles on an idle pipeline (simulated, not a hardware measurement).

    Definition: clock edge that captures the LAST beat of the market-data frame -> clock edge
    at which the FIRST beat of the order frame is launched on the output register.  Measured for a
    message alone in its packet (it always starts in lane 0; a Replace takes one cycle more), and for an
    Add behind another message, in each start lane.  Both messages wait for the verdict on their packet, and
    the book takes them one after the other: one cycle more, in every lane.
    """
    env = Env(dut)
    probes = {
        "frame_m_valid": dut.u_frame.m_valid,
        "book_accept": dut.u_book.accept,
        "tob_tap": dut.tap_tob_valid,
        "order_req": dut.u_book.ord_valid,
        "tx_first_beat": dut.m_tvalid,
    }
    cfg = env.cfg
    m = add(1, I.SIDE_S, 25, 0, 10, cfg)               # ask <= threshold => fires
    cases = [("alone", kind, None) for kind in "AFU"] + [("behind_one", str((62 + 2 + pad) % 8), pad) for pad in range(12, 20)]
    out = {"alone": {}, "behind_one": {}, "stages": {}}
    for group, key, pad in cases:
        await env.start(cfg, probes=probes)
        ms = [m] if pad is None else [I.pack_other(ord("S"), pad), m]
        if key == "F":
            ms = [add(1, I.SIDE_S, 25, 0, 10, cfg, mpid=True)]
        elif key == "U":
            await env.send_frame(I.build_frame([add(1, I.SIDE_S, 25, 0, 40, cfg)], cfg, 1))
            ms = [I.pack_replace(1, 2, 25, px(cfg, 10))]
        for _ in range(20):
            await RisingEdge(dut.clk)
        t_last = await env.send_frame(I.build_frame(ms, cfg, 1 + len(env.model.emitted)))
        await env.drain()
        env.check()
        assert len(env.orders) == 1
        cyc = lambda t: round((t - t_last) / PERIOD_PS) - 1
        out[group][key] = cyc(env.order_first_t[0])
        out["stages"][f"{group} {key}"] = {k: cyc(v) for k, v in env.probe_first.items()}
    dut._log.info(f"tick-to-trade (simulated): alone in the packet {out['alone']}, behind one message by start lane {out['behind_one']}")
    dut._log.info(f"stages last seen: {out['stages']['alone A']} alone, {out['stages']['behind_one 0']} behind one message")
    if not ASYNC:                                     # with two clocks the crossings add phase-dependent cycles
        assert out["alone"] == {"A": TTT, "F": TTT, "U": TTT + 1}, out["alone"]
        assert len(out["behind_one"]) == 8 and set(out["behind_one"].values()) == {TTT + 1}, out["behind_one"]
    _save("latency" if not ASYNC else "latency_async_cycles_of_net_clock", out)


@cocotb.test()
async def test_burst_and_overflow(dut):
    """With one clock the wire cannot overload the book: of 2,000 of the shortest blocks back to back, never more than the messages of one
    frame are in the message FIFO.  With a core clock too slow for that the FIFO fills, and what does not fit is COUNTED, never silently lost."""
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    rng = random.Random(5)
    # 35 Adds in one frame (38 bytes each)
    msgs = [add(r, rng.choice((I.SIDE_B, I.SIDE_S)), rng.randint(1, 900), rng.randrange(I.N_SYM),
                rng.randint(0, 40), cfg) for r in range(1, 36)]
    f = I.build_frame(msgs, cfg, 1)
    assert len(f) <= 1500
    peak = [0]

    async def watch():
        while True:
            await RisingEdge(dut.clk)
            peak[0] = max(peak[0], int(dut.dbg_msgq_count.value))
    w = cocotb.start_soon(watch())
    await env.send_frame(f, gap=0)
    await env.drain()
    w.cancel()
    env.check()
    dut._log.info(f"35-message frame: peak message-FIFO depth {peak[0]}")
    assert len(env.tobs) == 35 and peak[0] <= 35
    # Shortest block = 14 bytes (1.75 beats = 11.2 ns).  A separate core clock is slowed to 50 MHz to overload the
    # book across the clock-domain crossing: the async FIFO must count, not corrupt.
    if ASYNC:
        await env.set_core_clock(20000, 900)
    await env.start(cfg)
    n_sent = 0
    peak[0] = 0
    w = cocotb.start_soon(watch())
    for k in range(20):
        ms = [I.pack_other(ord("S")) for _ in range(100)]
        f = I.build_frame(ms, cfg, 1 + n_sent)
        assert len(f) <= 1500
        await env.send_frame(f, gap=0, flow_ctl=False)
        n_sent += len(ms)
    await env.drain()
    w.cancel()
    ovf, ign, msgs = int(dut.cnt_ovf.value), int(dut.cnt_ign.value), int(dut.cnt_msg.value)
    dut._log.info(f"sustained overload: {n_sent} messages sent, framed {msgs}, ignored by the book {ign}, "
                  f"overflow events counted {ovf}, peak FIFO depth {peak[0]}")
    assert msgs == n_sent
    if ASYNC:
        assert ovf > 0, "expected overflow under sustained overload"
    else:
        assert ovf == 0 and peak[0] <= 100, "the book fell behind the wire"
    assert ign + ovf == msgs, "every message is either processed or counted as overflow"


def pct(v, p):
    """Nearest-rank percentile of a list."""
    v = sorted(v)
    return v[max(0, -(-len(v) * p // 100) - 1)]


def burst_mixes(cfg):
    """name -> (config, messages), at least 1,000 messages each."""
    S, B = I.SIDE_S, I.SIDE_B
    out = {}
    # A plausible market: 60 % Adds, the rest executes, cancels, deletes and replaces, asks above the threshold.  Every
    # 24th message is an ask at the threshold or a replace that moves one there: it fires, and the next message undoes it.
    rng = random.Random(41)
    ms, live, ref, n_fire = [], {}, 0, 0
    while len(ms) < 1200:
        if len(ms) % 24 == 22:
            ref += 1
            sym = n_fire % I.N_SYM
            if n_fire % 3 == 2:                                    # an earlier ask, moved to the threshold
                ms[-1] = add(ref, S, 50, sym, 50, cfg)
                ref += 1
                ms.append(I.pack_replace(ref - 1, ref, 50, px(cfg, 25)))
            else:
                ms.append(add(ref, S, 50, sym, 25, cfg))
            ms.append(I.pack_delete(ref))
            n_fire += 1
            continue
        k = rng.random()
        if k < 0.6 or len(live) < 8:
            ref += 1
            side = rng.choice((S, B))
            live[ref] = side
            ms.append(add(ref, side, rng.randint(1, 900), rng.randrange(I.N_SYM), rng.randint(30, 60) if side == S else rng.randint(0, 24), cfg))
            continue
        r = rng.choice(list(live))
        if k < 0.7:
            ms.append(I.pack_exec(r, rng.randint(1, 300)))
        elif k < 0.75:
            ms.append(I.pack_cancel(r, rng.randint(1, 300)))
        elif k < 0.9:
            ms.append(I.pack_delete(r))
            del live[r]
        else:
            ref += 1
            side = live[ref] = live.pop(r)
            ms.append(I.pack_replace(r, ref, rng.randint(1, 900), px(cfg, rng.randint(30, 60) if side == S else rng.randint(0, 24))))
    out["market mix"] = (cfg, ms)
    quiet = I.Cfg(en=0)                                            # orders off: these mixes would trigger too often to send
    out["same order: add, 3 executes, delete"] = (quiet, [m for _ in range(200) for m in (
        add(7, S, 100, 1, 20, cfg), I.pack_exec(7, 10), I.pack_exec(7, 10), I.pack_exec(7, 10), I.pack_delete(7))])
    out["same order: cancels only"] = (quiet, [add(7, S, 5000, 1, 20, cfg)] + [I.pack_cancel(7, 1) for _ in range(1200)])
    out["dependent random"] = (quiet, test_book.hot_traffic(random.Random(42), quiet, 1500))
    out["replaces only, same order"] = (quiet, [add(7, S, 100, 1, 20, cfg)] + [I.pack_replace(7, 7, 100 + i, px(cfg, i % 64)) for i in range(1000)])
    out["replace, then shortest block"] = (quiet, [add(7, S, 100, 1, 20, cfg)] + [m for i in range(600) for m in (
        I.pack_replace(7, 7, 100 + i, px(cfg, i % 64)), I.pack_other(ord("S")))])
    out["shortest blocks (12 bytes)"] = (quiet, [I.pack_other(ord("S")) for _ in range(2000)])
    out["malformed replaces (12 bytes)"] = (quiet, [I.pack_other(ord("U"), 12) for _ in range(2000)])
    return out


@cocotb.test()
async def test_line_rate_burst(dut):
    """Bursts of 1,000 to 2,000 messages with s_tvalid high in every cycle (no gap between frames, which is more than 10 Gb/s
    Ethernet can deliver).  For every message: cycles it waited in front of the book, and cycles from its last byte to the
    updated top of book.  One clock: the book takes the messages of a frame one after the other, from the cycle after the frame's last
    beat on, or as soon as it is done with the frame in front.  Every frame takes the wire longer than it takes the book, so the backlog
    is never more than the largest frame: the wait does not grow with the length of a burst."""
    env = Env(dut)
    await env.start()
    report = {}
    for name, (cfg, msgs) in burst_mixes(env.cfg).items():
        await env.start(cfg)
        frames, cur, seq = [], [], 1
        for m in msgs + [None]:
            if m is None or 62 + sum(len(x) + 2 for x in cur) + len(m) + 2 > 1500:
                frames.append(I.build_frame(cur, cfg, seq))
                seq += len(cur)
                cur = []
            cur.append(m)
        acc, tob_t, depth = [], [], [0]
        clk = dut.clk_core if ASYNC else dut.clk

        async def watch():
            while True:
                await RisingEdge(clk)
                if int(dut.u_book.accept.value):
                    acc.append(now_ps())
                if int(dut.tap_tob_valid.value):
                    tob_t.append(now_ps())
                depth[0] = max(depth[0], int(dut.dbg_msgq_count.value))
        w = cocotb.start_soon(watch())
        for f in frames:
            await env.send_frame(f, gap=0, flow_ctl=False)
        await env.drain()
        w.cancel()
        env.check()                                               # every result, bit-exact, and no overflow
        bt = env.frame_beats
        flat = [t for b in bt for t in b]
        assert flat[-1] - flat[0] == (len(flat) - 1) * PERIOD_PS, "the burst has a gap"
        n = len(msgs)
        assert len(acc) == n == len(env.model.emitted)
        inside = [[m for m, (f, _) in zip(msgs, env.model.emit_pos) if f == i] for i in range(len(frames))]
        assert depth[0] <= max(map(len, inside)), f"{name}: {depth[0]} messages are waiting, more than the largest frame has"
        assert all(sum(1 + test_book.two_slots(m) for m in ms) <= len(b) for ms, b in zip(inside, bt)), f"{name}: the wire is faster than the book"
        if ASYNC:
            dut._log.info(f"{name}: {n} messages, no overflow, peak FIFO depth {depth[0]}")
            continue
        cap = [bt[f][off // 8] for f, off in env.model.emit_pos]  # edge that captured each message's last byte
        end = [bt[f][-1] for f, _ in env.model.emit_pos]          # edge that captured its frame's last beat
        wait = [(a - c) // PERIOD_PS - 1 for a, c in zip(acc, cap)]
        ref = I.Model(cfg)                                        # which messages update the book
        upd, steps = [], []
        for i, m in enumerate(msgs):
            k, d = len(ref.tobs), len(ref.drops)
            ref.emitted.append(m)
            ref._message(m)
            if len(ref.tobs) > k:
                upd.append(i)
                steps.append(1 + test_book.two_steps(m, len(ref.drops) > d))
        assert len(upd) == len(tob_t)
        lat = [(t - cap[i]) // PERIOD_PS - 1 for i, t in zip(upd, tob_t)]
        ttt = [round(x / 2 ** (TS_W - 32) / (PERIOD_PS / 1000)) for x in env.lats]
        stat = lambda v: dict(min=min(v), p50=pct(v, 50), p99=pct(v, 99), max=max(v)) if v else None
        quarter = n // 4
        behind = [(a - e) // PERIOD_PS - 1 for a, e in zip(acc, end)]             # cycles between the verdict and the book
        report[name] = dict(messages=n, frames=len(frames), beats=len(flat), beats_per_message=round(len(flat) / n, 2),
                            peak_fifo=depth[0], wait=stat(wait), wait_after_verdict=stat(behind), wire_to_book=stat(lat),
                            orders=len(ttt), tick_to_trade=stat(ttt),
                            wait_first_last_quarter=[max(wait[:quarter]), max(wait[-quarter:])])
        dut._log.info(f"{name}: {report[name]}")
        assert acc == env.accept_edges(), f"{name}: the book did not take a message in the cycle in which it could"
        assert all(t == acc[i] + PERIOD_PS * (TTT - 1 + s) for i, s, t in zip(upd, steps, tob_t)), name
        assert name != "market mix" or len(ttt) >= 45, ttt
    if not ASYNC:
        _save("line_rate_burst", report)


@cocotb.test()
async def test_replay_burst(dut):
    """The path of scripts/replay_itch_pcap.py in small: multi-symbol bursts with a real time axis (lone messages, full frames,
    quiet periods), every frame at its start cycle on a 10 Gb/s wire.  Bit-exact, and on one clock every book update comes in the cycle
    that the end of its frame and the messages in front of it leave: 4 cycles (5 for a replace) for a message that is alone in its frame.
    Long idle periods are cut to 100 cycles."""
    env = Env(dut)
    await env.start(I.Cfg(buy_px=1_500_000 + 32 * 100))
    cfg, n = env.cfg, 0
    env.model = R.Checked(cfg)
    frames, starts = R.packetise(R.gen_burst(random.Random(11), cfg, 2500), cfg, 1, 0)
    tob_t = []

    async def watch():
        while True:
            await RisingEdge(dut.clk)
            if int(dut.tap_tob_valid.value):
                tob_t.append(now_ps())
    w = cocotb.start_soon(watch()) if not ASYNC else None
    end = 0
    for f, s in zip(frames, starts):
        for _ in range(min(s - end, 100) if n else 0):
            await RisingEdge(dut.clk)
        await env.send_frame(f, flow_ctl=False)
        end, n = s + R.beats(f), n + 1
    await env.drain()
    env.check()
    m = env.model
    assert len(env.orders) >= 5 and max(map(len, frames)) > 300 and len(m.tobs) == len(m.tob_msg) > 500
    if ASYNC:
        return
    w.cancel()
    lat, alone, acc = [], 0, env.accept_edges()
    size = [sum(f == i for f, _ in m.emit_pos) for i in range(len(frames))]
    for t, i in zip(tob_t, m.tob_msg):
        (fno, off), two = m.emit_pos[i], test_book.two_steps(m.emitted[i], i in m.half_msg)
        assert t == acc[i] + PERIOD_PS * (TTT + two), i
        lat.append((t - env.frame_beats[fno][off // 8]) // PERIOD_PS - 1)
        if size[fno] == 1:
            alone += 1
            assert lat[-1] == TTT + two, (i, lat[-1])
    assert alone > 50
    dut._log.info(f"{len(frames)} frames, {len(lat)} book updates ({alone} alone in their frame), {len(env.orders)} orders; "
                  f"last byte -> book p50 {pct(lat, 50)}, p99 {pct(lat, 99)}, max {max(lat)} cycles")


@cocotb.test()
async def test_random_own(dut):
    """Random traffic with a window, a threshold and a collar per stock and the guard against a locked or crossed book.  Prices of one stock often are
    levels of another one.  Everything is compared with the model."""
    env = Env(dut)
    seeds = [int(s) for s in os.environ.get("ITCH_SEEDS", "1,2,3").split(",")]
    n = int(os.environ.get("ITCH_FRAMES", "1500")) // 3
    for seed in seeds:
        orders = held = 0
        for part, gen in enumerate((I.gen_traffic, I.gen_quotes, I.gen_traffic)):
            rng = random.Random(seed * 10 + part)
            cfg = test_book.own_cfg(rng, turn=((20, 30), (35, 45), (55, 63))[part], x_guard=int(part < 2), sig_en=int(part == 1), sig_edge=12)
            if part == 2:
                cfg.col_lo = [cfg.px(s, rng.randint(0, 20)) % 2**32 for s in range(I.N_SYM)]
                cfg.col_hi = [min(x + rng.randint(5, 40) * 100, 2**32 - 1) for x in cfg.col_lo]
            await env.start(cfg)
            for f in gen(random.Random(seed * 10 + part), cfg, n):
                await env.send_frame(f, rng, idle_in_frame=0.02, gap=rng.choice((0, 0, 1, 3)))
            await env.drain()
            env.check()
            orders += len(env.orders)
            held += sum(bool(cfg.x_guard and t[1] and t[3] and t[2] >= t[4] and t[4] <= cfg.buy_px[t[0]]) for t in env.tobs)
        dut._log.info(f"seed {seed}: {orders} orders, {held} updates with a locked or crossed book at the threshold and the guard on")
        assert n < 300 or (orders > 50 and held > 50)


@cocotb.test()
async def test_own_latency(dut):
    """A window per stock and the guard take no cycle: from the last beat of the frame to the first beat of the order 4 cycles, for every stock, and the price
    in the order is the one of the offer.  In one session a price of $200,000 or more in a stock's window is refused by the collar of its own."""
    env = Env(dut)
    base = [1_500_000 + 1_000_037 * s for s in range(I.N_SYM - 1)] + [1_999_999_900 - 500]
    cfg = I.Cfg(base_px=base, buy_px=[b + 6300 for b in base], x_guard=1)
    await env.start(cfg)
    cycles, seq = [], 1
    for s in range(I.N_SYM):
        await env.send_frame(I.build_frame([add(100 + s, I.SIDE_B, 5, s, 3, cfg)], cfg, seq))
        t = await env.send_frame(I.build_frame([add(200 + s, I.SIDE_S, 5, s, 4 + s % 2, cfg)], cfg, seq + 1), gap=20)
        seq += 2
        await env.drain()
        cycles.append(round((env.order_first_t[-1] - t) / PERIOD_PS) - 1)
    last = I.N_SYM - 1
    await env.send_frame(I.build_frame([I.pack_delete(200 + last), add(300, I.SIDE_S, 5, last, 6, cfg)], cfg, seq))         # $200,000.00
    await env.drain()
    env.check()
    assert [(cfg.watch.index(o["stock"]), o["price"]) for o in map(parse_ouch, env.orders)] == [(s, base[s] + (4 + s % 2) * 100) for s in range(I.N_SYM)]
    assert env.rejects == [(last, I.RJ_COLLAR)]
    assert ASYNC or cycles == [TTT] * I.N_SYM, cycles


@cocotb.test()
async def test_duplicate_watch_entries(dut):
    """Two watchlist slots with the same name: the lowest index wins (model: list.index)."""
    env = Env(dut)
    cfg = I.Cfg()
    cfg.watch = [b"AAPL    ", b"MSFT    ", b"AAPL    ", b"NVDA    "] * (I.N_SYM // 4)
    await env.start(cfg)
    base, tick = cfg.base_px, cfg.tick
    msgs = [I.pack_add(1, I.SIDE_S, 10, b"AAPL    ", base + 40 * tick),
            I.pack_add(2, I.SIDE_B, 10, b"AAPL    ", base + 3 * tick),
            I.pack_add(3, I.SIDE_S, 10, b"MSFT    ", base + 20 * tick)]
    for i, m in enumerate(msgs):
        await env.send_frame(I.build_frame([m], cfg, 1 + i), gap=3)
    await env.drain()
    env.check()
    assert {t[0] for t in env.tobs} == {0, 1}, "AAPL must map to symbol 0, never 2"


@cocotb.test()
async def test_latency_hw(dut):
    """Tick-to-trade as measured BY THE HARDWARE (RTC timestamps -> mdp_lat_stats), idle pipeline.

    env.check() already proves each reading equals the simulator timeline.  Here the numbers are
    recorded, for an Add alone in its packet and behind another message.  Single clock: the result is a
    whole number of 156.25 MHz cycles (and equals what test_latency counts).  Two clocks: it is real time, and
    includes both FIFO crossings; eight start times meet every phase that 156.25 and 250 MHz can have."""
    env = Env(dut)
    cfg = env.cfg
    ns = lambda v: v / 2 ** (TS_W - 32)
    res = {"alone": [], "behind_one": []}
    for group in res:
        for k in range(8):                            # behind another message: the start lane takes all 8 values
            await env.start(cfg)
            for _ in range(10 + k):
                await RisingEdge(dut.clk)
            pre = [I.pack_other(ord("S"), 12 + k)] if group == "behind_one" else []
            m = add(1, I.SIDE_S, 25, 0, 10, cfg)      # ask <= threshold => fires
            await env.send_frame(I.build_frame(pre + [m], cfg, 1), gap=0)
            await env.drain()
            env.check()
            assert len(env.lats) == 1 and len(env.orders) == 1
            res[group].append(ns(env.lats[0]))
            assert int(dut.lat_cnt.value) == 1 and int(dut.lat_last.value) == env.lats[0]
    if not ASYNC:
        for group, want in (("alone", TTT), ("behind_one", TTT + 1)):
            for v in res[group]:
                assert abs(v / (PERIOD_PS / 1000) - want) < 0.005, f"{group}: {v} ns, must be {want} cycles in every case"
    dut._log.info(f"hardware-measured tick-to-trade ({'two clocks' if ASYNC else 'one clock'}), ns: { {k: [round(x, 2) for x in v] for k, v in res.items()} }")
    key = "latency_hw" if not ASYNC else f"latency_hw_async_core{CORE_PERIOD_PS}ps"
    _save(key, {k: {"ns": [round(x, 3) for x in v], "best_ns": round(min(v), 3), "worst_ns": round(max(v), 3)} for k, v in res.items()})


@cocotb.test()
async def test_histogram(dut):
    """The on-chip histogram of a run with queueing orders: read through the port while orders arrive and afterwards, equal
    to the per-order latencies, cleared together with the other statistics, percentiles within one bin."""
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    rng = random.Random(21)
    ref, seq = 1, 1

    async def orders(groups):
        """Bursts of 1 to 8 symbols that trigger together, so that orders wait for the transmitter."""
        nonlocal ref, seq
        for _ in range(groups):
            syms = rng.sample(range(I.N_SYM), rng.choice((1, 1, 1, 2, 3, I.N_SYM)))
            ms = [add(ref + i, I.SIDE_S, 10, s, 5, cfg) for i, s in enumerate(syms)] + [I.pack_delete(ref + i) for i in range(len(syms))]
            ref += len(syms)
            await env.send_frame(I.build_frame(ms, cfg, seq), gap=rng.randint(0, 40) + 10 * len(syms))
            seq += len(ms)
    await orders(60)
    await env.drain()
    env.check()
    assert await env.hist_port() == env.hist_expected()
    # the port in use while orders arrive: counts only grow and end at the right values
    task = cocotb.start_soon(orders(60))
    prev, reads = env.hist_expected(), 0
    while not task.done():
        now = await env.hist_port()
        assert all(a <= b for a, b in zip(prev, now)), "a count went down"
        prev, reads = now, reads + 1
    await env.drain()
    env.check()
    h = await env.hist_port()
    assert h == env.hist_expected() and sum(h) == int(dut.lat_cnt.value) == len(env.orders) and reads > 2
    v, res = sorted(env.lats), {}
    for p in (50, 90, 99, 100):
        k, acc = -(-len(v) * p // 100), 0
        for b in range(64):                               # what software would do with the 64 counts
            acc += h[b]
            if acc >= k:
                break
        lo, hi = test_hist.EDGES[b], test_hist.EDGES[b + 1]
        assert lo <= v[k - 1] < hi, f"p{p}: {v[k - 1]} outside its bin"
        res[f"p{p}"] = dict(exact_ns=round(v[k - 1] / 256, 1), bin_ns=[lo / 256, hi / 256])
    dut._log.info(f"histogram of {len(v)} orders: { {f'{test_hist.edge_ns(b):g} ns': c for b, c in enumerate(h) if c} }, {res}")
    assert sum(c > 0 for c in h) >= I.N_SYM                 # one per place in the queue
    if not ASYNC:
        _save("latency_histogram", {"orders": len(v), "percentiles": res,
                                    "bins_from_ns": {f"{test_hist.edge_ns(b):g}": c for b, c in enumerate(h) if c}})
    # cleared with the other statistics, in the same cycle
    dut.stat_clear.value = 1
    await RisingEdge(dut.clk)
    dut.stat_clear.value = 0
    await RisingEdge(dut.clk)
    assert await env.hist_port() == [0] * 64 and int(dut.lat_cnt.value) == 0
    # a clear at every phase of an order's way through the statistics: both keep or both discard it
    kept = 0
    for phase in range(24):
        env.lats.clear()
        dut.stat_clear.value = 1
        await RisingEdge(dut.clk)
        dut.stat_clear.value = 0
        ms = [add(ref, I.SIDE_S, 10, 0, 5, cfg), I.pack_delete(ref)]
        ref += 1
        await env.send_frame(I.build_frame(ms, cfg, seq))
        seq += 2
        for _ in range(phase):
            await RisingEdge(dut.clk)
        dut.stat_clear.value = 1
        await RisingEdge(dut.clk)
        dut.stat_clear.value = 0
        await env.drain()
        n = int(dut.lat_cnt.value)
        assert sum(env.hist_backdoor()) == n, f"phase {phase}: histogram and count disagree"
        kept += n
    assert 0 < kept < 24


@cocotb.test()
async def test_cdc_clock_sweep(dut):
    """Two clocks only: random traffic through the whole pipeline for core clocks faster, slower
    and (almost) equal to the network clock, with different phases.  Full scoreboards plus the
    hardware latency check on every order; records the latency distribution per clock pair."""
    if not ASYNC:
        dut._log.info("single-clock build: nothing to sweep (run with ASYNC=1)")
        return
    env = Env(dut)
    combos = [(4000, 1370), (4000, 0), (5000, 2900), (6400, 0), (6400, 3200), (6401, 1111),
              (7000, 500), (9000, 4321), (3333, 777)]
    out = {}
    for core_ps, ph in combos:
        await env.set_core_clock(core_ps, ph)
        cfg = I.Cfg()
        await env.start(cfg)
        rng = random.Random(core_ps + ph)
        frames = I.gen_traffic(random.Random(core_ps * 7 + ph), cfg, 300)
        for f in frames:
            await env.send_frame(f, rng, idle_in_frame=0.03, gap=rng.choice((0, 0, 1, 3, 10)))
        await env.drain()
        env.check()
        v = [x / 2 ** (TS_W - 32) for x in env.lats]
        assert v, "no orders in the sweep traffic"
        out[f"{core_ps}ps+{ph}"] = {"orders": len(v), "min_ns": round(min(v), 2),
                                    "mean_ns": round(sum(v) / len(v), 2), "max_ns": round(max(v), 2)}
        dut._log.info(f"core {1e6 / core_ps:7.1f} MHz phase {ph:5d} ps: {len(v)} orders, "
                      f"latency min/mean/max {min(v):.1f}/{sum(v) / len(v):.1f}/{max(v):.1f} ns, "
                      f"{len(env.tobs)} book updates, {len(env.drops)} drops")
    _save("cdc_sweep", out)


@cocotb.test()
async def test_cdc_model_exercised(dut):
    """Two clocks only: the CDC-aware synchroniser model must really have been hit, otherwise
    'passes with metastability modelling' means nothing."""
    if not ASYNC:
        return
    env = Env(dut)
    await env.start()
    rng = random.Random(11)
    for f in I.gen_traffic(random.Random(11), env.cfg, 200):
        await env.send_frame(f, rng, idle_in_frame=0.03, gap=rng.choice((0, 0, 1, 3, 10)))
    await env.drain()
    env.check()
    hits = {"msg w->r": int(dut.g_mq.u_msg_fifo.u_w2r.n_hit.value),
            "msg r->w": int(dut.g_mq.u_msg_fifo.u_r2w.n_hit.value),
            "ord w->r": int(dut.g_oq.u_ord_fifo.u_w2r.n_hit.value),
            "ord r->w": int(dut.g_oq.u_ord_fifo.u_r2w.n_hit.value)}
    dut._log.info(f"bits that resolved at random inside the sampling aperture: {hits}")
    assert all(v > 0 for v in hits.values()), hits

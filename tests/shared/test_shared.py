"""What the RTL, the C++ port and the Python model assume together, one small case each:  make -C tests/shared small

The three are compared bit for bit everywhere else, so what they get wrong together shows nowhere.  Here every case goes through all three, and the result
is held against the specification or against what the exchange's book looks like.  docs/research/SHARED.md explains each of them.

test_bug_*    strict xfail, a finding of docs/AUDIT.md: green while the bug is there, red once it is fixed
test_limit_*  passes: this is what the design does today; the comment says what would be right
"""
import random

import pytest

from trio import I, run

CFG = I.Cfg()                                                        # level 0 = $150.00; buys 100 shares when the best ask is at level 25 or below
AAPL, IBM = I.STOCKS[0], I.OTHER_STOCKS[0]
SYSTEM = I.pack_other(ord("S"))                                      # a message that no book needs
BAD_LEN, NOT_WATCHED, BAD_PRICE, COLLISION, UNK_REF = I.R_BAD_LEN, I.R_NOT_WATCHED, I.R_BAD_PRICE, I.R_COLLISION, I.R_UNK_REF


def px(level):
    return CFG.base_px + level * CFG.tick


def sell(ref, level, shs=100, **kw):
    return I.pack_add(ref, I.SIDE_S, shs, kw.pop("stock", AAPL), px(level), **kw)


def buy(ref, level, shs=100):
    return I.pack_add(ref, I.SIDE_B, shs, AAPL, px(level))


def frame(seq, *msgs, **kw):
    return I.build_frame(list(msgs), CFG, seq, **kw)


def trading_action(state, stock=AAPL, reason=b"LUDP"):
    return I._hdr(ord("H")) + stock + state + b" " + reason


def same(frames, cfg=CFG):
    """The result all three agree on.  A difference is an error of its own, never the expected failure of a test_bug."""
    r = run([(cfg, frames)])[0]
    if not r["rtl"] == r["cpp"] == r["model"]:
        raise RuntimeError(f"RTL, C++ and model differ: {r}")
    return r["rtl"]


def control(ok):
    """The same case without the fault has to pass, or the expected failure proves nothing."""
    if not ok:
        raise RuntimeError("the control fails: this test does not show what it says")


def bug(number, reason):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=f"BUG, docs/AUDIT.md, finding {number}: {reason}")


# ------------------------------------------------------------------ the harness itself
def test_random_traffic_agrees():
    cases = []
    for seed in range(96):
        rng = random.Random(seed)
        halts = (0, 0.02, 0.2)[seed % 3]
        cfg = I.Cfg(sig_en=seed & 1, sig_edge=rng.randint(0, 15), qty=rng.choice((100, 100, 1, 0)), max_exp=rng.choice((0xFFFFFFFF, 1000)),
                    trading=rng.getrandbits(I.N_SYM) if halts else I.N_SYM_ALL)
        cases.append((cfg, (I.gen_quotes if seed % 4 == 3 else I.gen_traffic)(rng, cfg, 150, halts=halts)))
    res = run(cases)
    assert not [i for i, r in enumerate(res) if not r["rtl"] == r["cpp"] == r["model"]]
    assert sum(r["rtl"].n["orders"] for r in res) > 1000


# ------------------------------------------------------------------ packets
@pytest.mark.parametrize("kind", ("data", "heartbeat", "end of session"))
def test_one_wrong_sequence_number(kind):
    """Until 2026-12-27 the five intact packets with the right numbers behind it counted as duplicates, and so did everything else until a reset."""
    second = frame(2, SYSTEM) if kind == "data" else frame(2, count=0 if kind == "heartbeat" else I.EOS_COUNT)
    good = [frame((3 if kind == "data" else 2) + i, sell(10 + i, 20 - i)) for i in range(5)]
    due = lambda r: r.best() == (None, px(16)) and r.n["orders"] == 1 and r.n["dups"] == 0
    assert due(same([frame(1, sell(1, 30)), second] + good))
    for bit in range(64):                                            # one bit of the number is wrong
        wrong = bytearray(second)
        wrong[59 - bit // 8] ^= 1 << bit % 8
        r = same([frame(1, sell(1, 30)), bytes(wrong)] + good)
        if bit >= 7:                                                 # 128 or more ahead: not used, and one message is missing if it had one
            assert due(r) and (r.n["far"], r.n["gaps"]) == (1, kind == "data")


@pytest.mark.parametrize("bit", range(2, 7))
def test_limit_a_slightly_wrong_number_is_believed(bit):
    """Less than 128 ahead looks like a loss.  The packets behind it count as duplicates until the feed has got there, and no longer."""
    wrong = frame(2 + (1 << bit), SYSTEM)
    r = same([frame(1, sell(1, 30)), wrong] + [frame(3 + i, sell(10 + i, 29 - i % 8)) for i in range(140)])
    assert (r.n["far"], r.n["gaps"], r.n["dups"]) == (0, 1, 1 << bit) and r.n["msgs"] == 2 + 140 - (1 << bit)


def test_after_a_long_outage_the_second_packet_counts():
    r = same([frame(1, sell(1, 30)), frame(1000, sell(2, 20)), frame(1001, sell(3, 24)), frame(1002, sell(4, 23))])
    assert (r.n["far"], r.n["gaps"], r.n["msgs"]) == (1, 1, 3) and r.orders() == [(AAPL, 100, px(24))] and r.best() == (None, px(23))
    r = same([frame(1, sell(1, 30)), frame(1000, sell(2, 20)), frame(1001), frame(1001), frame(1001, sell(3, 24))])      # a heartbeat confirms nothing
    assert (r.n["far"], r.n["gaps"], r.n["msgs"]) == (3, 1, 2) and r.orders() == [(AAPL, 100, px(24))]


def test_two_wrong_numbers_that_do_not_agree():
    r = same([frame(1, sell(1, 30)), frame(5000, SYSTEM), frame(90_000, SYSTEM), frame(5001, SYSTEM), frame(2, sell(2, 20))])
    assert (r.n["far"], r.n["gaps"], r.n["msgs"]) == (3, 0, 2) and r.n["orders"] == 1


def test_limit_two_wrong_numbers_that_agree():
    r = same([frame(1, sell(1, 30)), frame(5000, SYSTEM), frame(5001, SYSTEM)] + [frame(2 + i, sell(10 + i, 20)) for i in range(5)])
    assert (r.n["far"], r.n["gaps"], r.n["dups"], r.n["orders"]) == (1, 1, 5, 0)     # nothing in the feed tells this from an outage: silence, as before


def test_limit_packet_that_arrives_late():
    first, delete, last = frame(1, sell(1, 30), sell(2, 40)), frame(3, I.pack_delete(1)), frame(4, SYSTEM)
    assert same([first, delete, last]).best() == (None, px(40))
    r = same([first, last, delete])                                  # the same three packets, or the lost one from the second line a moment later
    assert r.best() == (None, px(30)) and (r.n["gaps"], r.n["dups"]) == (1, 1)      # right: level 40


def test_limit_trades_on_with_messages_missing():
    r = same([frame(1, sell(1, 30)), frame(9, sell(2, 20))])
    assert r.n["gaps"] == 1 and r.n["orders"] == 1                   # seven messages are missing, the book may be anything


def test_limit_start_in_the_middle_of_the_day():
    r = same([frame(5_000_000, sell(1, 20)), frame(5_000_001, sell(2, 24))])
    assert (r.n["far"], r.n["gaps"]) == (1, 1) and r.orders() == [(AAPL, 100, px(24))]      # the first packet is not used.  5,000,000 messages are missing: one gap


def test_limit_new_session_and_end_of_session():
    r = same([frame(1, sell(1, 30)), frame(2, count=I.EOS_COUNT), frame(2, sell(2, 20))])
    assert r.n["eos"] == 1 and r.best() == (None, px(20)) and r.n["orders"] == 1    # the end of the session clears nothing and stops nothing
    r = same([frame(90, sell(1, 30)), frame(1, sell(2, 20), session=b"MDPIPE0002")])
    assert r.n["frm_bad"] == 1 and r.best() == (None, px(30))
    r = same([frame(90, sell(1, 30)), frame(1, sell(2, 20))])       # and after the host has set the new name the numbers start again: only a reset helps
    assert r.n["dups"] == 1 and r.best() == (None, px(30))


def test_limit_short_block_ends_the_packet():
    r = same([frame(1, b"", sell(1, 20)), frame(3, SYSTEM)])         # MoldUDP64 allows a message of length 0
    assert (r.n["trunc"], r.n["gaps"], r.n["msgs"]) == (1, 1, 1) and r.best() == (None, None)       # right: level 20


def test_limit_vlan_tag_and_ip_options():
    f = frame(1, sell(1, 20))
    tagged = f[:12] + b"\x81\x00\x00\x05" + f[12:]
    options = f[:14] + b"\x46" + f[15:34] + bytes(4) + f[34:]
    assert same([tagged, options]).n["frm_bad"] == 2


def test_sequence_number_beyond_64_bits():
    r = same([frame(2**64 - 3, SYSTEM), frame(2**64 - 2, sell(1, 30), SYSTEM), frame(0, sell(2, 28))])
    assert (r.n["far"], r.n["gaps"], r.n["msgs"]) == (1, 1, 3) and r.best() == (None, px(28))


# ------------------------------------------------------------------ messages
@pytest.mark.parametrize("state", (b"H", b"P", b"Q"))
@pytest.mark.parametrize("microprice", (0, 1))
def test_no_order_during_a_halt(microprice, state):
    sent = lambda *halt: same([frame(1, trading_action(b"T"), sell(1, 30), buy(9, 19, shs=5000)), frame(4, *halt), frame(5, sell(2, 20))], I.Cfg(sig_en=microprice)).n["orders"]
    assert sent(SYSTEM) == 1
    assert sent(trading_action(state, reason=b"T1  ")) == 0          # until 2026-12-24 an order left; OUCH 4.2: rejected with reason H
    assert sent(trading_action(state, stock=IBM)) == sent(trading_action(state, stock=I.STOCKS[1])) == 1


def test_first_order_after_a_halt():
    after = lambda m: same([frame(1, trading_action(b"T"), sell(1, 30)), frame(3, trading_action(b"P")), frame(4, m), frame(5, trading_action(b"T")), frame(6, sell(3, 19))]).orders()
    assert after(SYSTEM) == after(sell(2, 20)) == [(AAPL, 100, px(19))]                             # until 2026-12-24 the order sent in the halt had used up the trigger


def test_what_counts_as_a_halt():
    """Whether the stock trades after one message, read from whether the next offer is bought.  From trading and from halted: every state byte, every name that
    differs in one bit, wrong lengths, other types."""
    everyone, cases = I.N_SYM_ALL, []                                # (message, trading before, trading after)
    for t in range(256):
        cases += [(trading_action(bytes([t])), before, t == ord("T")) for before in (0, 1)]
    for before, state in ((0, b"T"), (1, b"H")):
        m = trading_action(state)
        others = [trading_action(state, stock=(I.be(AAPL) ^ 1 << bit).to_bytes(8, "big")) for bit in range(64)] + [m[:n] for n in range(12, 25)] + [m + bytes(n) for n in range(1, 8)]
        cases += [(x, before, before) for x in others + [bytes([t]) + m[1:] for t in range(256) if t != ord("H")]]
    res = run([(I.Cfg(trading=everyone * before), [frame(1, m), frame(2, sell(1, 20))]) for m, before, _ in cases])
    assert not [(m.hex(), before, after) for (m, before, after), r in zip(cases, res) if not (r["rtl"] == r["cpp"] == r["model"] and r["rtl"].n["orders"] == after)]


def test_state_after_a_reset():
    frames = [frame(1, sell(1, 20)), frame(2, buy(9, 3)), frame(3, trading_action(b"T")), frame(4, buy(8, 2))]
    assert same(frames[:2], I.Cfg(trading=0)).n["orders"] == 0       # the feed has not said yet that the stock trades
    assert same(frames, I.Cfg(trading=0)).orders() == same(frames).orders() == [(AAPL, 100, px(20))]


def test_limit_a_lost_halt_is_not_noticed():
    r = same([frame(1, sell(1, 30)), frame(3, sell(2, 20))])         # packet 2 said that trading is halted
    assert r.n["gaps"] == 1 and r.n["orders"] == 1                   # right: no order while a gap is open


def test_limit_no_order_on_the_end_of_a_halt():
    r = same([frame(1, trading_action(b"P"), sell(1, 20), trading_action(b"T"))])
    assert r.n["orders"] == 0 and r.best() == (None, px(20))         # only with the next message about the stock, although the offer is there


def test_limit_longer_message_is_dropped():
    assert same([frame(1, sell(1, 20) + bytes(4))]).drop == [BAD_LEN]


def test_limit_old_message_triggers():
    r = same([frame(1, sell(1, 30, ts=36_000 * 10**9)), frame(2, sell(2, 20, ts=32_400 * 10**9))])
    assert r.n["orders"] == 1                                        # by its timestamp the second message is an hour older than the first


# ------------------------------------------------------------------ book
def test_limit_price_between_two_cents():
    half = I.pack_add(2, I.SIDE_S, 100, AAPL, px(20) + 50)           # $150.2050
    r = same([frame(1, sell(1, 30)), frame(2, half)])
    assert r.drop == [BAD_PRICE] and r.best() == (None, px(30)) and r.n["orders"] == 0             # right: $150.2050, and an order


def test_limit_offer_below_the_window():
    r = same([frame(1, sell(1, 30)), frame(2, sell(2, -1))])
    assert r.drop == [BAD_PRICE] and r.best() == (None, px(30)) and r.n["orders"] == 0             # right: $149.99, and an order


def test_four_orders_in_one_set():
    r = same([frame(1, *[sell(1 + k * I.N_SET, 30 - 2 * k) for k in range(4)])])                    # the same low 12 bits: until 2026-12-24 only the first was stored
    assert r.drop == [] and r.best() == (None, px(24)) and r.orders() == [(AAPL, 100, px(24))]


def test_limit_fifth_order_in_a_set():
    r = same([frame(1, *[sell(1 + k * I.N_SET, 30 - k) for k in range(4)]), frame(5, sell(1 + 4 * I.N_SET, 20))])
    assert r.drop == [COLLISION] and r.best() == (None, px(27)) and r.n["orders"] == 0             # right: level 20, and an order


def test_limit_two_orders_with_the_same_24_bits():
    r = same([frame(1, sell(1, 30)), frame(2, sell(1 + I.N_KEY, 20))])
    assert r.drop == [COLLISION] and r.best() == (None, px(30)) and r.n["orders"] == 0             # right: level 20, and an order


def test_replace_that_does_not_fit_takes_the_old_order():
    r = same([frame(1, sell(1, 30)), frame(2, I.pack_replace(1, 2, 100, px(I.N_LVL)))])
    assert r.drop == [BAD_PRICE] and r.best() == (None, None)        # until 2026-12-24 level 30 stayed for good, a ghost
    r = same([frame(1, sell(1, 30), sell(3, 40)), frame(3, I.pack_replace(1, 3 + I.N_KEY, 100, px(20)))])
    assert r.drop == [COLLISION] and r.best() == (None, px(40))      # the new reference has the low 24 bits of order 3; order 3 stays


def test_limit_drops_do_not_tell_a_loss_from_a_foreign_message():
    lost = same([frame(1, sell(1, 30)), frame(2, sell(1 + I.N_KEY, 20)), frame(3, I.pack_delete(1 + I.N_KEY))])
    foreign = same([frame(1, sell(1, 30)), frame(2, sell(2, 20, stock=IBM)), frame(3, I.pack_delete(2))])
    assert (lost.drop, foreign.drop) == ([COLLISION, UNK_REF], [NOT_WATCHED, UNK_REF])
    left = same([frame(1, sell(1, 30)), frame(2, I.pack_replace(1, 2, 100, px(I.N_LVL)))])          # an order of a watched stock leaves the window
    never = same([frame(1, sell(1, 30)), frame(2, I.pack_replace(77, 2, 100, px(I.N_LVL)))])        # one of a foreign stock was never in it
    assert (left.drop, never.drop) == ([BAD_PRICE], [UNK_REF]) and left.best() != never.best()      # until 2026-12-27 both were BAD_PRICE
    left = same([frame(1, sell(1, 30)), frame(2, I.pack_replace(1, 2, 100, px(I.N_LVL))), frame(3, I.pack_replace(2, 3, 100, px(20)))])        # it comes back: lost
    never = same([frame(1, sell(1, 30)), frame(2, I.pack_replace(77, 2, 100, px(I.N_LVL))), frame(3, I.pack_replace(2, 3, 100, px(20)))])     # never ours
    assert (left.drop[1:], never.drop[1:]) == ([UNK_REF], [UNK_REF]) and left.best() == (None, None) and never.best() == (None, px(30))


def test_limit_buys_on_a_crossed_book():
    frames = [frame(1, buy(1, 22)), frame(2, sell(2, 20))]           # a bid of $150.22 above an offer of $150.20: the exchange would have matched them
    r = same(frames)
    assert r.best() == (px(22), px(20)) and r.n["orders"] == 1
    assert same(frames, I.Cfg(sig_en=1, sig_edge=15)).n["orders"] == 0                              # with the microprice condition nothing leaves


def test_guard_against_a_crossed_book():
    crossed, on = [frame(1, buy(1, 22)), frame(2, sell(2, 20))], I.Cfg(x_guard=1)
    assert same(crossed, on).orders() == [] and same(crossed, on).best() == (px(22), px(20))
    assert same(crossed + [frame(3, I.pack_delete(1))], on).orders() == [(AAPL, 100, px(20))]       # the bid goes, and the offer is one that can exist
    assert same([frame(1, buy(1, 20)), frame(2, sell(2, 20))], on).orders() == []                  # locked
    assert same([frame(1, buy(1, 19)), frame(2, sell(2, 20))], on).orders() == [(AAPL, 100, px(20))]


# ------------------------------------------------------------------ trigger and order
def test_limit_order_larger_than_the_offer():
    assert same([frame(1, sell(1, 20, shs=1))]).orders() == [(AAPL, 100, px(20))]


def test_limit_one_order_per_change():
    r = same([frame(1, sell(1, 20)), frame(2, sell(2, 19)), frame(3, sell(3, 18))])
    assert r.orders() == [(AAPL, 100, px(20))]                       # whether it was filled is not known


def test_order_frame_field_by_field():
    """Offsets from the table in section 2.1 of OUCH 4.2, not from the model."""
    f = same([frame(1, sell(1, 20))]).ord[0]
    o = f[42:]
    assert len(o) == 49 and o[0:1] == b"O" and o[1:15] == b"MDPIPE00000001" and o[15:16] == b"B" and o[16:20] == (100).to_bytes(4, "big")
    assert o[20:28] == AAPL and o[28:32] == px(20).to_bytes(4, "big") and o[32:36] == bytes(4) and o[36:40] == b"    " and o[40:43] == b"YPN"
    assert o[43:47] == bytes(4) and o[47:49] == b"NN"
    s = sum(int.from_bytes(f[i:i + 2], "big") for i in range(14, 34, 2))
    assert s % 0xFFFF == 0 and int.from_bytes(f[16:18], "big") == len(f) - 14 and int.from_bytes(f[38:40], "big") == len(f) - 34

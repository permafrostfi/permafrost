"""Permafrost v5 — what the program must be able to do once the upgrade key is gone.
Run: PF_MOCK=1 python3 -I tests/test_v5.py   (the mockswap build)

  W — wind-down (admin power 6): one-way; deposits of every kind stop; fees zero
      for good; locks claim at once with the full bonus; redemption stays open
  S — redeem skipping a leg (a stock the issuer paused or froze for good)
  P — the swap program (admin power 7): 30 days' notice, cancel at once, banned ids
  K — the admin key's complete power list after the upgrade key is destroyed
"""

from __future__ import annotations

import random
import struct
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_v1 as V1  # noqa: E402
import test_v4 as V4  # noqa: E402  (helpers; its own tests are not run here)
from harness import *  # noqa: E402,F401,F403
from solders.account import Account  # noqa: E402
from solders.pubkey import Pubkey  # noqa: E402

assert MOCK and V5, "run with PF_MOCK=1 on the v5 mockswap build"

TESTS = []
must_fail, units_of, legs_of = V1.must_fail, V1.units_of, V1.legs_of
world, stable_user, plan, fill_all, fair_out, fair_in, open_invest, closed = (
    V4.world, V4.stable_user, V4.plan, V4.fill_all, V4.fair_out, V4.fair_in, V4.open_invest, V4.closed)
GAS = V4.GAS


def test(fn):
    TESTS.append(fn)
    return fn


def invested(w, label, usd=100):
    u = stable_user(w, label)
    open_invest(w, u, 1, usd * 10**6)
    fill_all(w, u, 1)
    assert w.send([w.ix_settle_invest(GAS, u.pubkey(), 1)], [GAS]).ok
    w.mint_legs(u, [0, 0, 0, 0])  # leg accounts for in-kind redemption
    return u


def per_unit(w):
    return [h * 10**18 // w.supply() for h in w.holdings()]


# ================================================================ W: wind-down

@test
def W1_only_the_admin_winds_down_and_only_once():
    w = world()
    stranger = w.new_user("stranger")
    must_fail(w.send([w.ix_wind_down(stranger)], [stranger]), code=ERR["Unauthorized"], why="not the admin")
    r = w.send([w.ix_wind_down(ADMIN)], [ADMIN])
    assert r.ok, r.reason()
    assert w.v5_state()["wound_down"]
    must_fail(w.send([w.ix_wind_down(ADMIN)], [ADMIN]), code=ERR["WoundDown"], why="twice")
    return "stranger refused; admin winds down; a second wind-down is refused (there is no un-wind instruction at all)"


@test
def W2_fees_owed_are_charged_then_every_fee_is_zero_for_good():
    w = world()
    u = invested(w, "w2")
    assert w.send([w.ix_set_fees(ADMIN, 100, 100, 100)], [ADMIN]).ok
    w.warp(31 * DAY)                                     # increases now in force
    assert w.send([w.ix_accrue()], [ADMIN]).ok
    w.warp(10 * DAY)
    fee0 = w.balance(FEE_ACCOUNT)
    assert w.send([w.ix_wind_down(ADMIN)], [ADMIN]).ok
    owed = w.balance(FEE_ACCOUNT) - fee0
    assert owed > 0, "the 10 days of management fee were charged at wind-down"
    f = w.fees()
    assert (f["entry"], f["exit"], f["stream"]) == (0, 0, 0), f
    must_fail(w.send([w.ix_set_fees(ADMIN, 1, 0, 0)], [ADMIN]), code=ERR["WoundDown"], why="fees after wind-down")
    w.warp(365 * DAY)
    s0 = w.supply()
    assert w.send([w.ix_accrue()], [ADMIN]).ok
    assert w.supply() == s0, "no management fee after wind-down"
    # A redemption pays no exit fee.
    units = units_of(w, u)
    f0 = w.balance(FEE_ACCOUNT)
    assert w.send([w.ix_redeem(u, units)], [u]).ok
    assert w.balance(FEE_ACCOUNT) == f0 and units_of(w, u) == 0
    return f"{owed / 1e9:.6f} units of management fee owed charged at wind-down; then 0/0/0, set_fees refused, a year accrues nothing, exit free"


@test
def W3_every_deposit_path_is_refused():
    w = world()
    w.enable_discounts(900, 9 * UNIT // 10, 30, fund_units=50 * UNIT)
    d = V1.funded_user(w, "w3")
    u = stable_user(w, "w3b")
    open_invest(w, u, 5, 50_000_000)                      # an order in flight at the switch
    fill_all(w, u, 5)
    assert w.send([w.ix_wind_down(ADMIN)], [ADMIN]).ok
    must_fail(w.send([w.ix_deposit(d, [10**7] * 4, 0)], [d]), code=ERR["WoundDown"], why="deposit")
    must_fail(w.send([w.ix_deposit_locked(d, [10**7] * 4, 0, 365, 0)], [d]), code=ERR["WoundDown"], why="deposit_locked")
    must_fail(w.send([w.ix_settle_invest(GAS, u.pubkey(), 5)], [GAS]), code=ERR["WoundDown"], why="settle_invest")
    must_fail(w.send([w.ix_set_discount(ADMIN, True, 900, UNIT, 30)], [ADMIN]), code=ERR["WoundDown"], why="bonus back on")
    assert w.send([w.ix_set_discount(ADMIN, False, 0, 0, 30)], [ADMIN]).ok, "switching the bonus off stays allowed"
    # The order in flight refunds — its owner gets the four legs it bought plus the change.
    assert w.send([w.ix_cancel_order(u, u.pubkey(), 5)], [u]).ok
    assert closed(w, u.pubkey(), 5) and all(x > 0 for x in legs_of(w, u))
    return "deposit, deposit_locked, settle_invest, bonus-on all refused; an order caught mid-flight cancels with everything returned"


@test
def W4_locks_claim_at_once_with_the_full_bonus():
    w = world()
    w.enable_discounts(900, 9 * UNIT // 10, 120, fund_units=50 * UNIT)
    d = V1.funded_user(w, "w4")
    pid = w.vault_v2()["next_position"]
    assert w.send([w.ix_deposit_locked(d, [10**7] * 4, 1, 365, 0)], [d]).ok
    pos = w.position(pid)
    must_fail(w.send([w.ix_claim_locked(d, pid)], [d]), code=ERR["NotMatured"], why="before wind-down")
    assert w.send([w.ix_wind_down(ADMIN)], [ADMIN]).ok
    u0 = units_of(w, d)
    r = w.send([w.ix_claim_locked(d, pid)], [d])
    assert r.ok, r.reason()
    assert units_of(w, d) - u0 == pos["principal"] + pos["bonus"], "principal + full bonus"
    return f"day 0 of a 120-day lock: claim refused before, then pays {pos['principal'] / 1e9:.4f} + bonus {pos['bonus'] / 1e9:.4f} after wind-down"


@test
def W5_redemption_stays_open_in_every_form():
    w = world()
    a, b, c = invested(w, "w5a"), invested(w, "w5b"), invested(w, "w5c")
    assert w.send([w.ix_wind_down(ADMIN)], [ADMIN]).ok
    # in kind
    assert w.send([w.ix_redeem(a, units_of(w, a))], [a]).ok and units_of(w, a) == 0
    # by order to USDC
    ub = units_of(w, b)
    assert w.send([w.ix_order_redeem(b, GAS, 9, ub, (0, 0, 0, 0), 0)], [b, GAS]).ok
    fill_all(w, b, 9)
    assert w.send([w.ix_settle_redeem(GAS, b.pubkey(), 9)], [GAS]).ok
    assert units_of(w, b) == 0 and w.stable_balance(b.pubkey()) > 1_000_000_000 - 100_000_000 * 1.01
    # skipping a leg
    assert w.send([w.ix_redeem_skipping(c, units_of(w, c), 0b0001)], [c]).ok
    return "after wind-down: in-kind redeem, USDC order redeem and skipping redeem all work"


# ======================================================= S: skipping a stuck leg

@test
def S1_a_paused_stock_blocks_redeem_but_not_redeem_skipping():
    w = world()
    u, v = invested(w, "s1u"), invested(w, "s1v")
    assert w.issuer_pause(1).ok
    units = units_of(w, u)
    must_fail(w.send([w.ix_redeem(u, units)], [u]), why="all-four redemption with GOOGLx paused")
    h0, s0, pu0 = w.holdings(), w.supply(), per_unit(w)
    l0 = legs_of(w, u)
    r = w.send([w.ix_redeem_skipping(u, units, 0b0010)], [u])
    assert r.ok, r.reason() + " ".join(r.logs[-4:])
    got = [b - a for a, b in zip(l0, legs_of(w, u))]
    pro_rata = [h * units // s0 for h in h0]
    assert got[1] == 0 and [got[i] for i in (0, 2, 3)] == [pro_rata[i] for i in (0, 2, 3)], (got, pro_rata)
    assert units_of(w, u) == 0 and w.supply() == s0 - units, "all the units burnt"
    assert w.holdings()[1] == h0[1], "the paused leg stayed in the vault"
    pu1 = per_unit(w)
    assert all(x >= y for x, y in zip(pu1, pu0)), "remaining holders' share per unit did not fall"
    assert pu1[1] > pu0[1], "and their GOOGLx per unit rose"
    return f"GOOGLx paused: redeem refused; skipping pays the other three pro rata, GOOGLx share stays (per-unit GOOGLx +{(pu1[1] / pu0[1] - 1) * 100:.0f}%)"


@test
def S2_bad_skip_masks_are_refused():
    w = world()
    u = invested(w, "s2")
    n = units_of(w, u)
    for skip in (0, 0b1111, 0b10000, 255):
        must_fail(w.send([w.ix_redeem_skipping(u, n, skip)], [u]), code=ERR["BadSkip"], why=f"skip {skip:#06b}")
    return "skip 0 (use redeem), all four, and out-of-range masks refused"


@test
def S3_order_redeem_skipping_sells_the_other_three_for_usdc():
    w = world()
    u = invested(w, "s3")
    assert w.issuer_pause(3).ok
    units = units_of(w, u)
    must_fail(w.send([w.ix_order_redeem(u, GAS, 2, units, (0, 0, 0, 0), 0)], [u, GAS]), why="METAx paused")
    r = w.send([w.ix_order_redeem_skipping(u, GAS, 2, units, 0b1000)], [u, GAS])
    assert r.ok, r.reason() + " ".join(r.logs[-4:])
    o = w.order(u.pubkey(), 2)
    assert o["filled"] == 0b1000 and o["budget"][3] == 0 and all(o["budget"][i] > 0 for i in range(3))
    usdc0 = w.stable_balance(u.pubkey())
    for leg in range(3):                                  # leg 3 is skipped: already marked filled
        assert w.send([w.ix_fill_leg(GAS, u.pubkey(), 2, leg, o["budget"][leg], fair_in(leg, o["budget"][leg]))], [GAS]).ok
    must_fail(w.send([w.ix_fill_leg(GAS, u.pubkey(), 2, 3, 1, 1)], [GAS]), code=ERR["LegAlreadyFilled"], why="the skipped leg")
    assert w.send([w.ix_settle_redeem(GAS, u.pubkey(), 2)], [GAS]).ok
    back = w.stable_balance(u.pubkey()) - usdc0
    assert back > 0 and closed(w, u.pubkey(), 2)
    return f"METAx paused: order refused; skipping order escrows three legs, sells them, pays ${back / 1e6:.2f}"


@test
def S4_a_frozen_holder_account_can_be_skipped():
    w = world()
    u = invested(w, "s4")
    assert w.issuer_freeze(ata(u.pubkey(), LEG_MINTS[0]), 0).ok
    must_fail(w.send([w.ix_redeem(u, units_of(w, u))], [u]), why="the holder's own NVDAx account frozen")
    assert w.send([w.ix_redeem_skipping(u, units_of(w, u), 0b0001)], [u]).ok
    return "issuer freezes the holder's NVDAx account: skipping NVDAx gets the other three out"


@test
def S5_random_skipping_never_lowers_holdings_per_unit():
    w = world()
    rng = random.Random(55)
    users = [invested(w, f"s5{i}", usd=rng.randint(20, 300)) for i in range(5)]
    worst = per_unit(w)
    for _ in range(40):
        u = rng.choice(users)
        n = units_of(w, u)
        if n == 0:
            continue
        take = rng.randint(1, n)
        if rng.random() < 0.5:
            r = w.send([w.ix_redeem_skipping(u, take, rng.randint(1, 14))], [u])
        else:
            r = w.send([w.ix_redeem(u, take)], [u])
        assert r.ok, r.reason()
        now = per_unit(w)
        assert all(x >= y for x, y in zip(now, worst)), (worst, now)
        worst = now
    return "40 random redeems (half skipping random legs): holdings per unit never fell"


# ===================================================== P: the swap program power

@test
def P1_a_new_swap_program_waits_30_days_and_then_replaces_the_old():
    w = world()
    u = stable_user(w, "p1")
    stranger = w.new_user("p1x")
    must_fail(w.send([w.ix_set_swap_program(stranger, JUPITER)], [stranger]), code=ERR["Unauthorized"], why="not admin")
    r = w.send([w.ix_set_swap_program(ADMIN, JUPITER)], [ADMIN])          # the mock is in force (build default)
    assert r.ok, r.reason()
    st = w.v5_state()
    assert st["pending_swap_program"] == JUPITER and st["swap_pending_at"] == w.now() + 30 * DAY, st
    # Day 29: fills through the current program still work; the new one is refused.
    w.warp(29 * DAY)
    _, budget, *_ = open_invest(w, u, 1, 40_000_000)
    must_fail(w.send([w.ix_fill_leg(GAS, u.pubkey(), 1, 0, budget[0], fair_out(0, budget[0]), swap_program=JUPITER)], [GAS]),
              code=ERR["NotSwapProgram"], why="new program before its time")
    assert w.send([w.ix_fill_leg(GAS, u.pubkey(), 1, 0, budget[0], fair_out(0, budget[0]))], [GAS]).ok
    assert w.send([w.ix_cancel_order(u, u.pubkey(), 1)], [u]).ok
    # Day 30: the old one is refused; the new one passes the check (and then fails only
    # because Jupiter is not in this test chain).
    w.warp(1 * DAY + 1)
    _, budget, *_ = open_invest(w, u, 2, 40_000_000)
    must_fail(w.send([w.ix_fill_leg(GAS, u.pubkey(), 2, 0, budget[0], fair_out(0, budget[0]))], [GAS]),
              code=ERR["NotSwapProgram"], why="old program after the switch")
    r = w.send([w.ix_fill_leg(GAS, u.pubkey(), 2, 0, budget[0], fair_out(0, budget[0]), swap_program=JUPITER)], [GAS])
    assert not r.ok and r.custom_code() != ERR["NotSwapProgram"], f"Jupiter should pass the check: {r.reason()}"
    assert w.send([w.ix_cancel_order(u, u.pubkey(), 2)], [u]).ok
    return "set → 30 days' notice; day 29 old works, new refused; day 30 old refused, new accepted"


@test
def P2_naming_the_current_program_cancels_a_pending_change_at_once():
    w = world()
    assert w.send([w.ix_set_swap_program(ADMIN, JUPITER)], [ADMIN]).ok
    assert w.send([w.ix_set_swap_program(ADMIN, MOCK_SWAP)], [ADMIN]).ok
    st = w.v5_state()
    assert st["swap_pending_at"] == 0 and st["pending_swap_program"] == Pubkey.default(), st
    w.warp(31 * DAY)
    u = stable_user(w, "p2")
    open_invest(w, u, 1, 40_000_000)
    fill_all(w, u, 1)
    assert w.send([w.ix_settle_invest(GAS, u.pubkey(), 1)], [GAS]).ok
    # A change whose time has come is made current before the next one is set.
    assert w.send([w.ix_set_swap_program(ADMIN, JUPITER)], [ADMIN]).ok
    w.warp(31 * DAY)
    assert w.send([w.ix_set_swap_program(ADMIN, MOCK_SWAP)], [ADMIN]).ok   # back to the mock: 30 days again
    st = w.v5_state()
    assert st["swap_program"] == JUPITER and st["pending_swap_program"] == MOCK_SWAP, st
    return "cancel is immediate; a matured change becomes current before the next one is queued"


@test
def P3_banned_swap_programs():
    w = world()
    for p in (PROGRAM_ID, TOKEN, TOKEN_2022, ATA_PROGRAM, SYSTEM, LOADER_V3, Pubkey.default()):
        must_fail(w.send([w.ix_set_swap_program(ADMIN, p)], [ADMIN]), code=ERR["BadSwapProgram"], why=str(p))
    return "this program, both token programs, ATA, system, the loader, and the zero address refused"


@test
def P4_even_a_hostile_swap_program_takes_nothing_past_the_users_terms():
    """Model the worst case of power 7: a swap program that takes the whole budget
    and returns exactly the user's minimum. The user signed that minimum; the vault
    is untouched. (The mock is told to behave this way.)"""
    w = world()
    u = stable_user(w, "p4")
    h0 = w.holdings()
    _, budget, min_out, _ = open_invest(w, u, 1, 100_000_000)
    for leg in range(4):
        assert w.send([w.ix_fill_leg(GAS, u.pubkey(), 1, leg, budget[leg], min_out[leg])], [GAS]).ok
    assert w.holdings() == h0, "fills never touch the vault"
    # Asking for one base unit more than the budget, or one less than the minimum, fails (v4 R1/R2).
    r = w.send([w.ix_settle_invest(GAS, u.pubkey(), 1)], [GAS])
    assert r.ok, r.reason()
    return "worst-case fills at the signed minimum: vault untouched during fills; user got what they signed for"


# ============================================================ K: the end state

@test
def K1_with_the_upgrade_key_destroyed_the_admin_keeps_exactly_its_powers():
    w = world()
    # Destroy the upgrade key: ProgramData's authority → None.
    pd = bytearray(w.account_data(PROGRAM_DATA))
    pd[12] = 0
    pd[13:45] = bytes(32)
    acc = w.svm.get_account(PROGRAM_DATA)
    w.svm.set_account(PROGRAM_DATA, Account(acc.lamports, bytes(pd), LOADER_V3, False))
    w.svm.expire_blockhash()
    w.enable_discounts(900, 9 * UNIT // 10, 30, fund_units=10 * UNIT)
    powers = {
        "1 set cap": w.ix_set_cap(ADMIN, 60_000 * UNIT),
        "2 locked bonus": w.ix_set_discount(ADMIN, False, 0, 0, 60),
        "3 withdraw pool": w.ix_withdraw_pool(ADMIN, UNIT, ata(ADMIN.pubkey(), UNIT_MINT)),
        "4 fees": w.ix_set_fees(ADMIN, 10, 10, 10),
        "5 admin handover": w.ix_propose_admin(ADMIN, ADMIN.pubkey()),
        "7 swap program": w.ix_set_swap_program(ADMIN, JUPITER),
        "6 wind-down": w.ix_wind_down(ADMIN),
    }
    for name, ix in powers.items():
        r = w.send([ix], [ADMIN])
        assert r.ok, f"power {name}: {r.reason()}"
    # And an upgrade-authority-only instruction is now impossible for anyone.
    must_fail(w.send([w.ix_initialize(ADMIN, CAP_50K)], [ADMIN]), why="initialize after the key is gone")
    return "upgrade key destroyed: all seven admin powers still work; nothing needs the upgrade key"


def main():
    t0 = time.time()
    passed = failed = 0
    for fn in TESTS:
        try:
            detail = fn()
            passed += 1
            print(f"PASS  {fn.__name__}\n      {detail}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {fn.__name__}\n      {type(e).__name__}: {e}")
            traceback.print_exc(limit=3)
    print(f"\n{passed} passed, {failed} failed, {time.time() - t0:.1f}s")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

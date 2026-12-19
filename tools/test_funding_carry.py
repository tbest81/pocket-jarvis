"""Funding carry maths on hand-made funding: no network."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import funding_carry as fc  # noqa: E402

D = fc.DAY
H8 = 8 * 3600000


def test_always_collects_every_payment_minus_one_entry():
    fund = [(k * H8, 0.0001) for k in range(30)]               # 10 days of 3 payments
    daily = fc.always(fund)
    assert abs(sum(daily.values()) - (30 * 0.0001 - fc.FEE_ONE_WAY)) < 1e-12
    assert len(daily) == 10


def test_switch_steps_out_of_negative_funding_and_pays_for_each_step():
    rates = [0.001] * 6 + [-0.002] * 6 + [0.001] * 6
    fund = [(k * H8, r) for k, r in enumerate(rates)]
    daily = fc.switch(fund, look=3)
    # enters at payment 3 and gets 3 positives; the lagging average still looks positive for the first negative,
    # so it pays that one and leaves; it comes back once 3 positives have been seen again and gets those 3
    got = sum(daily.values())
    expected = 3 * 0.001 - 0.002 + 3 * 0.001 - 3 * fc.FEE_ONE_WAY
    assert abs(got - expected) < 1e-12


def test_rotate_holds_the_best_payers_and_pays_for_changes():
    w = fc.WEEK
    start = 0
    rich = [(t, 0.001) for t in range(0, 12 * w, H8)]
    poor = [(t, 0.0001) for t in range(0, 12 * w, H8)]
    neg = [(t, -0.001) for t in range(0, 12 * w, H8)]
    daily = fc.rotate({"A": rich, "B": poor, "C": neg}, 1, start, 12 * w)
    # A held from week 4 (a month of history needed), one entry fee; C (negative) never chosen
    weeks_held = len(range(4 * w, 12 * w, w))
    payments = weeks_held * w // H8
    assert abs(sum(daily.values()) - (payments * 0.001 - fc.FEE_ONE_WAY)) < 1e-9


def test_year_table_annualises_on_capital():
    daily = {k * D: 0.001 for k in range(365)}                 # 1970: 365 days of 0.1 %
    t = fc.year_table(daily)[1970]
    assert abs(t[0] - 100 * 0.365 / fc.CAPITAL) < 1e-9 and t[2] == 0
    assert abs(fc.max_drawdown({0: 0.01, D: -0.02, 2 * D: 0.005}) - 100 * 0.02 / fc.CAPITAL) < 1e-9

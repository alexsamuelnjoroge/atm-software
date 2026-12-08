from datetime import datetime, timedelta, timezone

import pytest

from atm_platform.forecasting import build_demand_profile, forecast_cash, hour_of_week, project_cashout

# A Monday at midnight UTC.
MONDAY = datetime(2026, 11, 2, tzinfo=timezone.utc)


def hourly_withdrawals(start: datetime, hours: int, amount_for_hour) -> list[tuple[datetime, int]]:
    return [
        (start + timedelta(hours=h, minutes=30), amount_for_hour(start + timedelta(hours=h)))
        for h in range(hours)
    ]


def test_constant_demand_predicts_exact_cashout():
    now = MONDAY + timedelta(days=14)
    withdrawals = hourly_withdrawals(MONDAY, 14 * 24, lambda t: 1000)

    fc = forecast_cash(
        withdrawals=withdrawals,
        history_start=MONDAY - timedelta(days=30),
        now=now,
        cash_on_hand_cents=24_000,
        capacity_cents=100_000,
    )

    assert fc.history_hours == 14 * 24  # history starts at the first withdrawal, not 30 days back
    assert fc.hours_until_cashout == pytest.approx(24.0)
    assert fc.predicted_cashout_at == now + timedelta(hours=24)
    assert fc.expected_demand_24h_cents == 24_000
    assert fc.confidence == "medium"


def test_weekly_pattern_is_learned():
    # Busy on weekends (5000/h), quiet on weekdays (500/h), for 4 weeks.
    def amount(t):
        return 5000 if t.weekday() >= 5 else 500

    profile, hours = build_demand_profile(
        hourly_withdrawals(MONDAY, 28 * 24, amount), MONDAY, MONDAY + timedelta(days=28)
    )

    assert hours == 28 * 24
    saturday_noon = hour_of_week(MONDAY + timedelta(days=5, hours=12))
    tuesday_noon = hour_of_week(MONDAY + timedelta(days=1, hours=12))
    assert profile[saturday_noon] == pytest.approx(5000)
    assert profile[tuesday_noon] == pytest.approx(500)


def test_sparse_history_blends_towards_hour_of_day_average():
    # One week of data: each hour-of-week has 1 sample, so it gets 1/4 weight.
    def amount(t):
        return 4000 if t.weekday() == 0 else 0

    profile, _ = build_demand_profile(hourly_withdrawals(MONDAY, 7 * 24, amount), MONDAY, MONDAY + timedelta(days=7))

    monday_9 = hour_of_week(MONDAY + timedelta(hours=9))
    hour_of_day_mean = 4000 / 7
    assert profile[monday_9] == pytest.approx(0.25 * 4000 + 0.75 * hour_of_day_mean)


def test_cashout_partway_through_an_hour():
    profile = [1000.0] * 168
    now = MONDAY + timedelta(minutes=30)
    # 500 left in the current half hour, then 1000/h: 1500 cash lasts 1.5 h.
    assert project_cashout(profile, now, 1500, horizon_hours=48) == now + timedelta(hours=1.5)


def test_no_demand_means_no_cashout_and_zero_load():
    fc = forecast_cash(
        withdrawals=[],
        history_start=MONDAY,
        now=MONDAY + timedelta(days=7),
        cash_on_hand_cents=50_000,
        capacity_cents=100_000,
    )
    assert fc.predicted_cashout_at is None
    assert fc.recommended_load_cents == 0


def test_empty_atm_is_out_of_cash_now():
    now = MONDAY + timedelta(days=1)
    fc = forecast_cash(withdrawals=[], history_start=MONDAY, now=now, cash_on_hand_cents=0, capacity_cents=100_000)
    assert fc.predicted_cashout_at == now
    assert fc.hours_until_cashout == 0


def test_recommended_load_is_rounded_and_capped():
    now = MONDAY + timedelta(days=14)
    withdrawals = hourly_withdrawals(MONDAY, 14 * 24, lambda t: 1000)

    fc = forecast_cash(
        withdrawals=withdrawals, history_start=MONDAY, now=now,
        cash_on_hand_cents=0, capacity_cents=10_000_000, cycle_days=7,
    )
    # 168 h * 1000 * 1.2 safety = 201,600 -> rounded up to the next $100.
    assert fc.recommended_load_cents == 210_000

    capped = forecast_cash(
        withdrawals=withdrawals, history_start=MONDAY, now=now,
        cash_on_hand_cents=0, capacity_cents=150_000, cycle_days=7,
    )
    assert capped.recommended_load_cents == 150_000


def test_naive_datetimes_are_rejected():
    with pytest.raises(ValueError):
        hour_of_week(datetime(2026, 1, 1))


def test_projection_ends_at_cashout():
    from atm_platform.forecasting import project_cash_curve

    profile = [1000.0] * 168
    points = project_cash_curve(profile, MONDAY, 2500, hours=48)
    assert [p.cash_cents for p in points] == [2500, 1500, 500, 0]
    assert points[-1].at == MONDAY + timedelta(hours=2.5)


def test_projection_stops_at_horizon_without_cashout():
    from atm_platform.forecasting import project_cash_curve

    points = project_cash_curve([0.0] * 168, MONDAY, 2500, hours=5)
    assert len(points) == 6
    assert all(p.cash_cents == 2500 for p in points)


# ---------- Local time and calendar effects ----------

from zoneinfo import ZoneInfo

from atm_platform.calendars import PAYDAY, DemandCalendar
from atm_platform.forecasting import backtest, fit_demand_model

NAIROBI = ZoneInfo("Africa/Nairobi")
NO_HOLIDAYS = DemandCalendar(country=None)


def test_hour_of_week_uses_local_time():
    # Monday 00:00 UTC is Monday 03:00 in Nairobi.
    assert hour_of_week(MONDAY, NAIROBI) == 3
    # Sunday 22:00 UTC is already Monday 01:00 in Nairobi.
    assert hour_of_week(MONDAY - timedelta(hours=2), NAIROBI) == 1


def payday_demand(t: datetime) -> int:
    local = t.astimezone(NAIROBI)
    return 2000 if NO_HOLIDAYS.day_kind(local.date()) == PAYDAY else 1000


def test_payday_multiplier_is_learned_and_shrunk():
    start = datetime(2026, 9, 1, tzinfo=NAIROBI)
    end = start + timedelta(days=56)
    model, _ = fit_demand_model(hourly_withdrawals(start, 56 * 24, payday_demand), start, end, NAIROBI, NO_HOLIDAYS)

    payday_days = sum(
        1 for d in range(56) if NO_HOLIDAYS.day_kind((start + timedelta(days=d)).date()) == PAYDAY
    )
    # Actual = 2x baseline on each payday; 3 pseudo-days at 1.0 pull it down.
    assert model.factors[PAYDAY] == pytest.approx((2 * payday_days + 3) / (payday_days + 3))
    assert model.profile[50] == pytest.approx(1000)  # profile is learned from normal days only


def test_forecast_expects_more_cash_out_on_salary_days():
    start = datetime(2026, 9, 1, tzinfo=NAIROBI)
    now = datetime(2026, 11, 24, tzinfo=NAIROBI)  # salary days start tomorrow
    fc = forecast_cash(
        withdrawals=hourly_withdrawals(start, (now - start).days * 24, payday_demand),
        history_start=start, now=now, cash_on_hand_cents=10_000_000, capacity_cents=10_000_000,
        tz=NAIROBI, calendar=NO_HOLIDAYS,
    )
    assert fc.expected_demand_24h_cents == pytest.approx(24_000, rel=0.01)  # today is normal
    assert fc.expected_demand_cycle_cents > 7 * 24_000 * 1.5
    assert [d.kind for d in fc.special_days] == ["payday"] * 6  # Nov 25 to Nov 30
    assert fc.special_days[0].factor == pytest.approx(fc.day_factors["payday"])
    assert fc.special_days[0].starts_at == datetime(2026, 11, 25, tzinfo=NAIROBI)
    assert fc.special_days[0].ends_at - fc.special_days[0].starts_at == timedelta(days=1)


def test_backtest_shows_calendar_beats_baseline_on_payday_data():
    start = datetime(2026, 7, 1, tzinfo=NAIROBI)
    end = start + timedelta(days=120)
    withdrawals = hourly_withdrawals(start, 120 * 24, payday_demand)

    day, week = backtest(withdrawals, start, end, tz=NAIROBI, calendar=NO_HOLIDAYS)

    assert day.horizon_hours == 24 and week.horizon_hours == 168
    assert day.origins > 50
    assert week.wape < week.baseline_wape
    assert day.wape < day.baseline_wape
    assert week.wape < 0.1


def test_backtest_on_constant_demand_is_exact():
    start = datetime(2026, 7, 1, tzinfo=NAIROBI)
    end = start + timedelta(days=40)
    results = backtest(hourly_withdrawals(start, 40 * 24, lambda t: 1000), start, end, tz=NAIROBI)
    assert all(r.wape == pytest.approx(0) and r.bias == pytest.approx(0) for r in results)


def test_out_of_cash_hours_are_not_learned_as_zero_demand():
    # 1000/h every hour, but the ATM was empty (no withdrawals) 18:00-06:00 every day.
    def available(t):
        return 6 <= t.hour < 18

    withdrawals = [w for w in hourly_withdrawals(MONDAY, 28 * 24, lambda t: 1000) if available(w[0])]
    empty = [
        (MONDAY + timedelta(days=d, hours=18), MONDAY + timedelta(days=d + 1, hours=6)) for d in range(-1, 28)
    ]
    end = MONDAY + timedelta(days=28)

    naive, _ = build_demand_profile(withdrawals, MONDAY, end)
    assert naive[20] == 0  # without exclusions, empty hours look like no demand

    from atm_platform.forecasting import unavailable_hours
    profile, hours = build_demand_profile(withdrawals, MONDAY, end, unavailable=unavailable_hours(empty))
    assert hours == 28 * 12
    assert profile[20] == pytest.approx(1000)  # never observed: falls back to the overall mean
    assert profile[10] == pytest.approx(1000)

    (day, _) = backtest(withdrawals, MONDAY, end, unavailable=empty, horizons_hours=(24, 48))
    assert day.wape == pytest.approx(0)
    assert day.excluded_hours == day.origins * 12

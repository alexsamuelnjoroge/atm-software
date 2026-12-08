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

"""Cash demand forecasting.

The model is deliberately simple and explainable, because operators need to
trust why an ATM is flagged:

1. Build an hour-of-week demand profile (168 buckets) from withdrawal history.
2. Where an hour-of-week has few samples (a new ATM), blend it towards the
   average for that hour of the day, which has 7x more data.
3. Walk the profile forward from "now" to find when cash runs out, and sum it
   over the replenishment cycle to recommend how much to load.

Everything here is pure (no database), so it can be unit tested and backtested.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

HOURS_PER_WEEK = 168
ONE_HOUR = timedelta(hours=1)
# Samples needed before an hour-of-week bucket is trusted fully.
FULL_WEIGHT_SAMPLES = 4
# Recommended loads are rounded up to this amount ($100).
LOAD_ROUNDING_CENTS = 10_000

Withdrawal = tuple[datetime, int]  # (time, amount in cents)


@dataclass(frozen=True)
class CashForecast:
    generated_at: datetime
    cash_on_hand_cents: int
    capacity_cents: int
    history_hours: int
    expected_demand_24h_cents: int
    expected_demand_cycle_cents: int
    predicted_cashout_at: datetime | None
    hours_until_cashout: float | None
    recommended_load_cents: int
    confidence: str


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValueError("datetimes must be timezone-aware")
    return dt.astimezone(timezone.utc)


def _floor_hour(dt: datetime) -> datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


def hour_of_week(dt: datetime) -> int:
    dt = _utc(dt)
    return dt.weekday() * 24 + dt.hour


def build_demand_profile(
    withdrawals: Iterable[Withdrawal], start: datetime, end: datetime
) -> tuple[list[float], int]:
    """Returns (expected cents per hour for each hour of the week, hours of history).

    Only whole hours in [floor(start), floor(end)) are used.
    """
    start = _floor_hour(_utc(start))
    end = _floor_hour(_utc(end))

    how_total = [0.0] * HOURS_PER_WEEK
    how_count = [0] * HOURS_PER_WEEK
    hod_total = [0.0] * 24
    hod_count = [0] * 24

    hours = 0
    t = start
    while t < end:
        how_count[hour_of_week(t)] += 1
        hod_count[t.hour] += 1
        hours += 1
        t += ONE_HOUR

    for ts, amount in withdrawals:
        ts = _utc(ts)
        if start <= ts < end:
            how_total[hour_of_week(ts)] += amount
            hod_total[ts.hour] += amount

    overall = sum(how_total) / hours if hours else 0.0
    profile = []
    for h in range(HOURS_PER_WEEK):
        hod = h % 24
        hod_mean = hod_total[hod] / hod_count[hod] if hod_count[hod] else overall
        if how_count[h]:
            weight = min(how_count[h], FULL_WEIGHT_SAMPLES) / FULL_WEIGHT_SAMPLES
            profile.append(weight * how_total[h] / how_count[h] + (1 - weight) * hod_mean)
        else:
            profile.append(hod_mean)
    return profile, hours


def _segments(profile: Sequence[float], start: datetime, end: datetime) -> Iterator[tuple[datetime, float, float]]:
    """Yields (segment start, length in hours, cents per hour), split at hour boundaries."""
    t = _utc(start)
    end = _utc(end)
    while t < end:
        nxt = min(_floor_hour(t) + ONE_HOUR, end)
        yield t, (nxt - t).total_seconds() / 3600, profile[hour_of_week(t)]
        t = nxt


def expected_demand(profile: Sequence[float], start: datetime, hours: float) -> float:
    return sum(length * rate for _, length, rate in _segments(profile, start, start + timedelta(hours=hours)))


def project_cashout(
    profile: Sequence[float], now: datetime, cash_cents: int, horizon_hours: float
) -> datetime | None:
    """When cash reaches zero at the expected demand rate, or None beyond the horizon."""
    if cash_cents <= 0:
        return _utc(now)
    remaining = float(cash_cents)
    for t, length, rate in _segments(profile, now, now + timedelta(hours=horizon_hours)):
        need = length * rate
        if need >= remaining:
            return t + timedelta(hours=remaining / rate)
        remaining -= need
    return None


def forecast_cash(
    *,
    withdrawals: Sequence[Withdrawal],
    history_start: datetime,
    now: datetime,
    cash_on_hand_cents: int,
    capacity_cents: int,
    cycle_days: int = 7,
    safety_factor: float = 1.2,
    horizon_days: int = 14,
) -> CashForecast:
    now = _utc(now)
    start = _utc(history_start)
    # Don't count hours before the first recorded withdrawal as zero demand:
    # the ATM may simply not have been reporting yet.
    if withdrawals:
        first = min(_utc(ts) for ts, _ in withdrawals)
        start = max(start, _floor_hour(first))

    profile, history_hours = build_demand_profile(withdrawals, start, now)

    cashout_at = project_cashout(profile, now, cash_on_hand_cents, horizon_days * 24)
    hours_until = None if cashout_at is None else (cashout_at - now).total_seconds() / 3600

    demand_cycle = expected_demand(profile, now, cycle_days * 24)
    load = math.ceil(demand_cycle * safety_factor / LOAD_ROUNDING_CENTS) * LOAD_ROUNDING_CENTS
    if capacity_cents > 0:
        load = min(load, capacity_cents)

    if history_hours < 7 * 24:
        confidence = "low"
    elif history_hours < 28 * 24:
        confidence = "medium"
    else:
        confidence = "high"

    return CashForecast(
        generated_at=now,
        cash_on_hand_cents=cash_on_hand_cents,
        capacity_cents=capacity_cents,
        history_hours=history_hours,
        expected_demand_24h_cents=round(expected_demand(profile, now, 24)),
        expected_demand_cycle_cents=round(demand_cycle),
        predicted_cashout_at=cashout_at,
        hours_until_cashout=hours_until,
        recommended_load_cents=load,
        confidence=confidence,
    )

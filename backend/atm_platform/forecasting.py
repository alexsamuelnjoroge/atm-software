"""Cash demand forecasting.

The model is deliberately simple and explainable, because operators need to
trust why an ATM is flagged:

1. Build an hour-of-week demand profile (168 buckets, in local time) from
   withdrawal history on normal days.
2. Where an hour-of-week has few samples (a new ATM), blend it towards the
   average for that hour of the day, which has 7x more data.
3. Learn a demand multiplier for each kind of special day (salary days,
   public holidays, the day before a holiday) by comparing what those days
   actually saw with what the weekly profile expected. Multipliers are
   shrunk towards 1.0 until several such days have been observed.
4. Walk the model forward from "now" to find when cash runs out, and sum it
   over the replenishment cycle to recommend how much to load.

Hours when the ATM couldn't dispense (out of cash) are left out of both
fitting and backtesting: zero withdrawals then mean "no cash", not "no
demand", and counting them would teach the model to under-forecast exactly
the ATMs that run out most often.

Everything here is pure (no database), so it can be unit tested and backtested.
"""

from __future__ import annotations

import bisect
import math
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone, tzinfo

from .calendars import NORMAL, DemandCalendar

HOURS_PER_WEEK = 168
ONE_HOUR = timedelta(hours=1)
# Samples needed before an hour-of-week bucket is trusted fully.
FULL_WEIGHT_SAMPLES = 4
# Pseudo-days at factor 1.0 added when learning a day-kind multiplier, so one
# unusual holiday doesn't swing the forecast.
FACTOR_PRIOR_DAYS = 3.0
# Default rounding for recommended loads (100.00 in the local currency).
LOAD_ROUNDING_CENTS = 10_000
# How far ahead the projected cash curve goes.
PROJECTION_HOURS = 7 * 24

Withdrawal = tuple[datetime, int]  # (time, amount in cents)
Interval = tuple[datetime, datetime]  # [start, end) when the ATM couldn't dispense


@dataclass(frozen=True)
class CashPoint:
    at: datetime
    cash_cents: int


@dataclass(frozen=True)
class SpecialDay:
    """A local calendar day in the forecast window that isn't a normal day."""

    day: date
    kind: str
    label: str
    factor: float
    starts_at: datetime  # local midnight, in UTC
    ends_at: datetime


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
    projection: list[CashPoint]
    day_factors: dict[str, float] = field(default_factory=dict)
    special_days: list[SpecialDay] = field(default_factory=list)


@dataclass(frozen=True)
class DemandModel:
    """Expected withdrawals (cents per hour) at any moment."""

    profile: Sequence[float]
    tz: tzinfo = timezone.utc
    calendar: DemandCalendar | None = None
    factors: Mapping[str, float] = field(default_factory=dict)

    def factor_for(self, day: date) -> float:
        if self.calendar is None:
            return 1.0
        return self.factors.get(self.calendar.day_kind(day), 1.0)

    def rate(self, t: datetime) -> float:
        local = t.astimezone(self.tz)
        return self.profile[local.weekday() * 24 + local.hour] * self.factor_for(local.date())


# ---------- Time helpers ----------

def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValueError("datetimes must be timezone-aware")
    return dt.astimezone(timezone.utc)


def _floor_hour(dt: datetime, tz: tzinfo = timezone.utc) -> datetime:
    """Start of the local hour containing dt, in UTC."""
    local = _utc(dt).astimezone(tz)
    return local.replace(minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def _hours(start: datetime, end: datetime, tz: tzinfo) -> Iterator[datetime]:
    """UTC starts of whole local hours in [floor(start), floor(end))."""
    t = _floor_hour(start, tz)
    end = _floor_hour(end, tz)
    while t < end:
        yield t
        t += ONE_HOUR


def hour_of_week(dt: datetime, tz: tzinfo = timezone.utc) -> int:
    local = _utc(dt).astimezone(tz)
    return local.weekday() * 24 + local.hour


def _local_date(dt: datetime, tz: tzinfo) -> date:
    return dt.astimezone(tz).date()


def unavailable_hours(intervals: Iterable[Interval], tz: tzinfo = timezone.utc) -> set[datetime]:
    """UTC starts of every local hour that overlaps an unavailable interval."""
    hours: set[datetime] = set()
    for a, b in intervals:
        t, b = _floor_hour(a, tz), _utc(b)
        while t < b:
            hours.add(t)
            t += ONE_HOUR
    return hours


# ---------- Fitting ----------

def build_demand_profile(
    withdrawals: Iterable[Withdrawal],
    start: datetime,
    end: datetime,
    tz: tzinfo = timezone.utc,
    calendar: DemandCalendar | None = None,
    unavailable: Set[datetime] = frozenset(),
) -> tuple[list[float], int]:
    """Returns (expected cents per hour for each local hour of the week, hours used).

    Only whole hours in [floor(start), floor(end)) are used. With a calendar,
    only normal days are used, so salary days and holidays don't inflate or
    deflate the everyday pattern; if there are no normal days, all are used.
    Hours in `unavailable` (see unavailable_hours) are skipped.
    """
    hours = [h for h in _hours(start, end, tz) if h not in unavailable]
    if calendar is not None:
        normal = [h for h in hours if calendar.day_kind(_local_date(h, tz)) == NORMAL]
        if normal:
            hours = normal
    used = set(hours)

    how_total = [0.0] * HOURS_PER_WEEK
    how_count = [0] * HOURS_PER_WEEK
    hod_total = [0.0] * 24
    hod_count = [0] * 24

    for t in hours:
        how = hour_of_week(t, tz)
        how_count[how] += 1
        hod_count[how % 24] += 1

    for ts, amount in withdrawals:
        if _floor_hour(ts, tz) in used:
            how = hour_of_week(ts, tz)
            how_total[how] += amount
            hod_total[how % 24] += amount

    overall = sum(how_total) / len(hours) if hours else 0.0
    profile = []
    for h in range(HOURS_PER_WEEK):
        hod = h % 24
        hod_mean = hod_total[hod] / hod_count[hod] if hod_count[hod] else overall
        if how_count[h]:
            weight = min(how_count[h], FULL_WEIGHT_SAMPLES) / FULL_WEIGHT_SAMPLES
            profile.append(weight * how_total[h] / how_count[h] + (1 - weight) * hod_mean)
        else:
            profile.append(hod_mean)
    return profile, len(hours)


def estimate_day_factors(
    withdrawals: Iterable[Withdrawal],
    start: datetime,
    end: datetime,
    profile: Sequence[float],
    tz: tzinfo,
    calendar: DemandCalendar,
    prior_days: float = FACTOR_PRIOR_DAYS,
    unavailable: Set[datetime] = frozenset(),
) -> dict[str, float]:
    """Demand multiplier per day kind: actual withdrawals on those days divided
    by what the weekly profile expected, shrunk towards 1.0."""
    baseline: dict[date, float] = defaultdict(float)
    hours_in_day: dict[date, int] = defaultdict(int)
    for t in _hours(start, end, tz):
        d = _local_date(t, tz)
        hours_in_day[d] += 1
        if t not in unavailable:  # compare only hours the ATM could dispense
            baseline[d] += profile[hour_of_week(t, tz)]
    complete = {d for d, n in hours_in_day.items() if n >= 23}  # 23 allows for DST days

    actual: dict[date, float] = defaultdict(float)
    for ts, amount in withdrawals:
        d = _local_date(_utc(ts), tz)
        if d in complete and _floor_hour(ts, tz) not in unavailable:
            actual[d] += amount

    totals: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0])  # actual, baseline, days
    for d in complete:
        kind = calendar.day_kind(d)
        if kind == NORMAL or baseline[d] <= 0:
            continue
        acc = totals[kind]
        acc[0] += actual[d]
        acc[1] += baseline[d]
        acc[2] += 1

    factors = {NORMAL: 1.0}
    for kind, (a, b, n) in totals.items():
        if b <= 0:
            continue
        pseudo = prior_days * b / n  # prior_days days at factor 1.0
        factors[kind] = (a + pseudo) / (b + pseudo)
    return factors


def fit_demand_model(
    withdrawals: Sequence[Withdrawal],
    start: datetime,
    end: datetime,
    tz: tzinfo = timezone.utc,
    calendar: DemandCalendar | None = None,
    prior_days: float = FACTOR_PRIOR_DAYS,
    unavailable: Set[datetime] = frozenset(),
) -> tuple[DemandModel, int]:
    """Returns (model, hours of history used for the weekly profile)."""
    profile, hours = build_demand_profile(withdrawals, start, end, tz, calendar, unavailable)
    factors: dict[str, float] = {}
    if calendar is not None:
        factors = estimate_day_factors(withdrawals, start, end, profile, tz, calendar, prior_days, unavailable)
    return DemandModel(profile, tz, calendar, factors), hours


# ---------- Projection ----------

def _as_model(model: DemandModel | Sequence[float]) -> DemandModel:
    return model if isinstance(model, DemandModel) else DemandModel(model)


def _segments(model: DemandModel, start: datetime, end: datetime) -> Iterator[tuple[datetime, float, float]]:
    """Yields (segment start, length in hours, cents per hour), split at local hour boundaries."""
    t = _utc(start)
    end = _utc(end)
    while t < end:
        nxt = min(_floor_hour(t, model.tz) + ONE_HOUR, end)
        yield t, (nxt - t).total_seconds() / 3600, model.rate(t)
        t = nxt


def expected_demand(model: DemandModel | Sequence[float], start: datetime, hours: float) -> float:
    model = _as_model(model)
    return sum(length * rate for _, length, rate in _segments(model, start, start + timedelta(hours=hours)))


def project_cashout(
    model: DemandModel | Sequence[float], now: datetime, cash_cents: int, horizon_hours: float
) -> datetime | None:
    """When cash reaches zero at the expected demand rate, or None beyond the horizon."""
    model = _as_model(model)
    if cash_cents <= 0:
        return _utc(now)
    remaining = float(cash_cents)
    for t, length, rate in _segments(model, now, now + timedelta(hours=horizon_hours)):
        need = length * rate
        if need >= remaining:
            return t + timedelta(hours=remaining / rate)
        remaining -= need
    return None


def project_cash_curve(
    model: DemandModel | Sequence[float], now: datetime, cash_cents: int, hours: float
) -> list[CashPoint]:
    """Expected cash on hand at each hour boundary, ending at the cash-out
    point (cash 0) or after `hours`."""
    model = _as_model(model)
    now = _utc(now)
    points = [CashPoint(now, cash_cents)]
    remaining = float(cash_cents)
    if remaining <= 0:
        return points
    for t, length, rate in _segments(model, now, now + timedelta(hours=hours)):
        need = length * rate
        if need >= remaining:
            points.append(CashPoint(t + timedelta(hours=remaining / rate), 0))
            return points
        remaining -= need
        points.append(CashPoint(t + timedelta(hours=length), round(remaining)))
    return points


def special_days(model: DemandModel, start: datetime, hours: float) -> list[SpecialDay]:
    """Non-normal local days that overlap [start, start + hours)."""
    if model.calendar is None:
        return []
    first = _local_date(_utc(start), model.tz)
    last = _local_date(_utc(start) + timedelta(hours=hours) - timedelta(microseconds=1), model.tz)
    days = []
    d = first
    while d <= last:
        kind = model.calendar.day_kind(d)
        if kind != NORMAL:
            days.append(
                SpecialDay(
                    d,
                    kind,
                    model.calendar.describe(d),
                    model.factors.get(kind, 1.0),
                    datetime.combine(d, time(), model.tz).astimezone(timezone.utc),
                    datetime.combine(d + timedelta(days=1), time(), model.tz).astimezone(timezone.utc),
                )
            )
        d += timedelta(days=1)
    return days


def history_start_for(withdrawals: Sequence[Withdrawal], history_start: datetime, tz: tzinfo) -> datetime:
    # Don't count hours before the first recorded withdrawal as zero demand:
    # the ATM may simply not have been reporting yet.
    start = _utc(history_start)
    if withdrawals:
        first = min(_utc(ts) for ts, _ in withdrawals)
        start = max(start, _floor_hour(first, tz))
    return start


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
    load_rounding_cents: int = LOAD_ROUNDING_CENTS,
    tz: tzinfo = timezone.utc,
    calendar: DemandCalendar | None = None,
    unavailable: Iterable[Interval] = (),
) -> CashForecast:
    """Fits a demand model to the history and forecasts from it."""
    now = _utc(now)
    start = history_start_for(withdrawals, history_start, tz)
    model, history_hours = fit_demand_model(
        withdrawals, start, now, tz, calendar, unavailable=unavailable_hours(unavailable, tz)
    )
    return forecast_from_model(
        model,
        history_hours,
        now=now,
        cash_on_hand_cents=cash_on_hand_cents,
        capacity_cents=capacity_cents,
        cycle_days=cycle_days,
        safety_factor=safety_factor,
        horizon_days=horizon_days,
        load_rounding_cents=load_rounding_cents,
    )


def forecast_from_model(
    model: DemandModel,
    history_hours: int,
    *,
    now: datetime,
    cash_on_hand_cents: int,
    capacity_cents: int,
    cycle_days: int = 7,
    safety_factor: float = 1.2,
    horizon_days: int = 14,
    load_rounding_cents: int = LOAD_ROUNDING_CENTS,
) -> CashForecast:
    """Forecast from an already fitted model. Fitting is the expensive part
    and demand patterns change slowly, so callers may reuse a model for a
    while and only re-project from the latest cash on hand."""
    now = _utc(now)
    cashout_at = project_cashout(model, now, cash_on_hand_cents, horizon_days * 24)
    hours_until = None if cashout_at is None else (cashout_at - now).total_seconds() / 3600

    demand_cycle = expected_demand(model, now, cycle_days * 24)
    load = math.ceil(demand_cycle * safety_factor / load_rounding_cents) * load_rounding_cents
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
        expected_demand_24h_cents=round(expected_demand(model, now, 24)),
        expected_demand_cycle_cents=round(demand_cycle),
        predicted_cashout_at=cashout_at,
        hours_until_cashout=hours_until,
        recommended_load_cents=load,
        confidence=confidence,
        projection=project_cash_curve(model, now, cash_on_hand_cents, PROJECTION_HOURS),
        day_factors=dict(model.factors),
        special_days=special_days(model, now, cycle_days * 24),
    )


# ---------- Backtesting ----------

@dataclass(frozen=True)
class BacktestResult:
    """Forecast error over many past forecast origins for one horizon.

    WAPE is total absolute error divided by total actual withdrawals; bias is
    total (forecast - actual) divided by the same, so +0.1 means the forecast
    expected 10% more cash to leave than did. "baseline" is the same model
    without calendar effects, for comparison. Hours when the ATM couldn't
    dispense are excluded from scoring and counted in `excluded_hours`.
    """

    horizon_hours: int
    origins: int
    actual_cents: int
    excluded_hours: int
    wape: float | None
    bias: float | None
    baseline_wape: float | None
    baseline_bias: float | None


def backtest(
    withdrawals: Sequence[Withdrawal],
    start: datetime,
    end: datetime,
    *,
    tz: tzinfo = timezone.utc,
    calendar: DemandCalendar | None = None,
    unavailable: Iterable[Interval] = (),
    horizons_hours: Sequence[int] = (24, 168),
    history_days: int = 56,
    min_history_days: int = 14,
    step_hours: int = 24,
    window_start: datetime | None = None,
) -> list[BacktestResult]:
    """Replays forecasts made at each local midnight in [start, end) and
    compares expected withdrawals with what actually happened, hour by hour.

    Origins start once `min_history_days` of data exist, and no earlier than
    `window_start` when given. Each horizon is scored on every origin whose
    outcome is known. Only withdrawals (and out-of-cash periods) are needed:
    this measures the demand forecast without the noise of refills.
    """
    data = sorted((_utc(ts), amount) for ts, amount in withdrawals)
    times = [ts for ts, _ in data]
    by_hour: dict[datetime, int] = defaultdict(int)
    for ts, amount in data:
        by_hour[_floor_hour(ts, tz)] += amount
    skip = unavailable_hours(unavailable, tz)

    data_start = history_start_for(data, start, tz)
    end = _utc(end)
    shortest = min(horizons_hours)

    # Forecast origins: local midnights once enough history exists.
    first = data_start + timedelta(days=min_history_days)
    if window_start is not None:
        first = max(first, _utc(window_start))
    first_local = first.astimezone(tz)
    origin = first_local.replace(hour=0, minute=0, second=0, microsecond=0)
    if origin < first_local:
        origin += timedelta(days=1)
    origin = origin.astimezone(timezone.utc)

    acc = {
        h: {"actual": 0, "abs": 0.0, "err": 0.0, "base_abs": 0.0, "base_err": 0.0, "n": 0, "skipped": 0}
        for h in horizons_hours
    }
    while origin + timedelta(hours=shortest) <= end:
        hist_start = max(data_start, origin - timedelta(days=history_days))
        lo, hi = bisect.bisect_left(times, hist_start), bisect.bisect_left(times, origin)
        history = data[lo:hi]
        model, _ = fit_demand_model(history, hist_start, origin, tz, calendar, unavailable=skip)
        baseline = model if calendar is None else DemandModel(
            build_demand_profile(history, hist_start, origin, tz, unavailable=skip)[0], tz
        )
        for h in horizons_hours:
            if origin + timedelta(hours=h) > end:
                continue  # outcome not known yet
            actual = predicted = base = 0.0
            skipped = 0
            for t in _hours(origin, origin + timedelta(hours=h), tz):
                if t in skip:
                    skipped += 1
                    continue
                actual += by_hour.get(t, 0)
                predicted += model.rate(t)
                base += baseline.rate(t)
            a = acc[h]
            a["actual"] += actual
            a["abs"] += abs(predicted - actual)
            a["err"] += predicted - actual
            a["base_abs"] += abs(base - actual)
            a["base_err"] += base - actual
            a["n"] += 1
            a["skipped"] += skipped
        origin += timedelta(hours=step_hours)

    results = []
    for h in horizons_hours:
        a = acc[h]
        denom = a["actual"]
        ratio = (lambda x: x / denom) if denom else (lambda x: None)
        results.append(
            BacktestResult(
                horizon_hours=h,
                origins=a["n"],
                actual_cents=round(a["actual"]),
                excluded_hours=a["skipped"],
                wape=ratio(a["abs"]),
                bias=ratio(a["err"]),
                baseline_wape=ratio(a["base_abs"]),
                baseline_bias=ratio(a["base_err"]),
            )
        )
    return results

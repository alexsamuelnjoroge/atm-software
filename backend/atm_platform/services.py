"""Business logic shared by the API routes and the alert engine."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import weakref
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from .calendars import DemandCalendar, calendar_from_settings
from .config import Settings
from .forecasting import (
    BacktestResult,
    CashForecast,
    DemandModel,
    Interval,
    Withdrawal,
    backtest,
    fit_demand_model,
    history_start_for,
    forecast_from_model,
    unavailable_hours,
)
from .models import Alert, Atm, Cassette, CashMovement
from .schemas import AtmRead, CassetteState, DispenseEvent, HeartbeatEvent, ReplenishEvent


# ---------- ATM credentials ----------

def new_api_key() -> str:
    return "atm_" + secrets.token_urlsafe(32)


def hash_api_key(key: str) -> str:
    # Keys are 256-bit random values, so a fast hash is sufficient here.
    return hashlib.sha256(key.encode()).hexdigest()


def verify_api_key(key: str, key_hash: str) -> bool:
    return hmac.compare_digest(hash_api_key(key), key_hash)


# ---------- State ----------

def is_online(atm: Atm, now: datetime, settings: Settings) -> bool:
    return atm.last_seen_at is not None and now - atm.last_seen_at <= timedelta(
        seconds=settings.offline_after_seconds
    )


def open_alert_counts(session: Session) -> dict[str, int]:
    rows = session.execute(
        select(Alert.atm_id, func.count()).where(Alert.resolved_at.is_(None)).group_by(Alert.atm_id)
    )
    return {atm_id: count for atm_id, count in rows}


def atm_to_read(atm: Atm, now: datetime, settings: Settings, open_alerts: int) -> AtmRead:
    return AtmRead(
        id=atm.id,
        name=atm.name,
        site_type=atm.site_type,
        address=atm.address,
        latitude=atm.latitude,
        longitude=atm.longitude,
        created_at=atm.created_at,
        last_seen_at=atm.last_seen_at,
        online=is_online(atm, now, settings),
        devices=dict(atm.devices or {}),
        cassettes=[CassetteState.model_validate(c) for c in atm.cassettes],
        cash_cents=atm.cash_cents,
        capacity_cents=atm.capacity_cents,
        predicted_cashout_at=atm.predicted_cashout_at,
        open_alerts=open_alerts,
    )


# ---------- Event ingestion ----------

def _is_newer_state(atm: Atm, occurred_at: datetime) -> bool:
    return atm.state_updated_at is None or occurred_at >= atm.state_updated_at


def _apply_cassettes(atm: Atm, states: Sequence[CassetteState]) -> None:
    existing = {c.position: c for c in atm.cassettes}
    reported = set()
    for s in states:
        reported.add(s.position)
        c = existing.get(s.position)
        if c is None:
            atm.cassettes.append(
                Cassette(
                    position=s.position,
                    denomination_cents=s.denomination_cents,
                    count=s.count,
                    capacity=s.capacity,
                )
            )
        else:
            c.denomination_cents = s.denomination_cents
            c.count = s.count
            c.capacity = s.capacity
    for position, c in existing.items():
        if position not in reported:
            atm.cassettes.remove(c)


def ingest_events(
    session: Session, atm: Atm, events: Sequence[HeartbeatEvent | DispenseEvent | ReplenishEvent]
) -> int:
    """Applies a batch of events. Events may arrive late or out of order (for
    example after a network outage); state only moves forward in time, and
    every cash movement is kept for history."""
    for ev in sorted(events, key=lambda e: e.occurred_at):
        if atm.last_seen_at is None or ev.occurred_at > atm.last_seen_at:
            atm.last_seen_at = ev.occurred_at

        if isinstance(ev, HeartbeatEvent):
            if _is_newer_state(atm, ev.occurred_at):
                if ev.devices:
                    atm.devices = dict(ev.devices)  # new dict so the JSON change is tracked
                if ev.cassettes:
                    _apply_cassettes(atm, ev.cassettes)
                atm.state_updated_at = ev.occurred_at

        elif isinstance(ev, DispenseEvent):
            session.add(
                CashMovement(atm_id=atm.id, kind="dispense", occurred_at=ev.occurred_at, amount_cents=ev.amount_cents)
            )

        elif isinstance(ev, ReplenishEvent):
            total = sum(c.denomination_cents * c.count for c in ev.cassettes)
            session.add(CashMovement(atm_id=atm.id, kind="replenish", occurred_at=ev.occurred_at, amount_cents=total))
            if _is_newer_state(atm, ev.occurred_at):
                _apply_cassettes(atm, ev.cassettes)
                atm.state_updated_at = ev.occurred_at

    session.commit()
    return len(events)


# ---------- Forecasting ----------

def demand_calendar(settings: Settings) -> DemandCalendar:
    return _calendar(
        settings.holiday_country, tuple(settings.extra_holidays), settings.payday_start_day, settings.payday_end_day
    )


@lru_cache(maxsize=8)
def _calendar(country: str, extra: tuple, start_day: int, end_day: int) -> DemandCalendar:
    return calendar_from_settings(country, extra, start_day, end_day)


def cash_history(
    session: Session, atm_id: str, start: datetime, end: datetime, out_of_cash_below_cents: int
) -> tuple[list[Withdrawal], list[Interval]]:
    """Withdrawals in [start, end), and the periods when the ATM was out of cash.

    Cash on hand is rebuilt from the records: a replenish event reports the
    full cassette contents after the visit, and each withdrawal lowers it.
    Before the first refill we can see, the level is unknown, so no period
    is marked; we start from the last refill before `start` when there is one.
    """
    last_refill = session.execute(
        select(func.max(CashMovement.occurred_at)).where(
            CashMovement.atm_id == atm_id,
            CashMovement.kind == "replenish",
            CashMovement.occurred_at < start,
        )
    ).scalar()
    rows = session.execute(
        select(CashMovement.occurred_at, CashMovement.kind, CashMovement.amount_cents)
        .where(
            CashMovement.atm_id == atm_id,
            CashMovement.occurred_at >= (last_refill or start),
            CashMovement.occurred_at < end,
        )
        .order_by(CashMovement.occurred_at, CashMovement.id)
    ).all()

    withdrawals: list[Withdrawal] = []
    empty: list[Interval] = []
    level: int | None = None
    empty_since: datetime | None = None
    for ts, kind, amount in rows:
        if kind == "replenish":
            if empty_since is not None:
                empty.append((empty_since, ts))
                empty_since = None
            level = amount
            continue
        if ts >= start:
            withdrawals.append((ts, amount))
        if level is not None:
            level -= amount
            if level < out_of_cash_below_cents and empty_since is None:
                empty_since = ts
    if empty_since is not None:
        empty.append((empty_since, end))
    return withdrawals, empty


@dataclass(frozen=True)
class FittedModel:
    model: DemandModel
    history_hours: int
    fitted_at: datetime


# Fitted models per database and ATM. Weakly keyed by engine, so separate
# apps (and test databases) never share entries. In-process only: with
# several API workers each keeps its own, which is fine for a cache.
_fitted: weakref.WeakKeyDictionary[Engine, dict[str, FittedModel]] = weakref.WeakKeyDictionary()


def fitted_model(session: Session, settings: Settings, atm: Atm, now: datetime) -> FittedModel:
    """The ATM's demand model, refitted at most every forecast_refit_minutes."""
    cache = _fitted.setdefault(session.get_bind(), {})
    hit = cache.get(atm.id)
    max_age = timedelta(minutes=settings.forecast_refit_minutes)
    if hit is not None and timedelta(0) <= now - hit.fitted_at < max_age:
        return hit

    tz = ZoneInfo(settings.timezone)
    since = now - timedelta(days=settings.forecast_history_days)
    withdrawals, empty = cash_history(session, atm.id, since, now, settings.out_of_cash_below_cents)
    model, hours = fit_demand_model(
        withdrawals,
        history_start_for(withdrawals, since, tz),
        now,
        tz,
        demand_calendar(settings),
        unavailable=unavailable_hours(empty, tz),
    )
    fitted = FittedModel(model, hours, now)
    cache[atm.id] = fitted
    return fitted


def compute_forecast(session: Session, settings: Settings, atm: Atm, now: datetime) -> CashForecast:
    fitted = fitted_model(session, settings, atm, now)
    return forecast_from_model(
        fitted.model,
        fitted.history_hours,
        now=now,
        cash_on_hand_cents=atm.cash_cents,
        capacity_cents=atm.capacity_cents,
        cycle_days=settings.replenishment_cycle_days,
        load_rounding_cents=settings.load_rounding_cents,
    )


def compute_backtest(session: Session, settings: Settings, atm: Atm, now: datetime, days: int) -> list[BacktestResult]:
    """Replays daily forecasts over the last `days` days (needs extra history
    before that window to train each forecast)."""
    window_start = now - timedelta(days=days)
    since = window_start - timedelta(days=settings.forecast_history_days)
    withdrawals, empty = cash_history(session, atm.id, since, now, settings.out_of_cash_below_cents)
    return backtest(
        withdrawals,
        since,
        now,
        tz=ZoneInfo(settings.timezone),
        calendar=demand_calendar(settings),
        unavailable=empty,
        history_days=settings.forecast_history_days,
        min_history_days=7,
        window_start=window_start,
    )

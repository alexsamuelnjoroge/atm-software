"""Business logic shared by the API routes and the alert engine."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import Settings
from .forecasting import CashForecast, forecast_cash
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

def compute_forecast(session: Session, settings: Settings, atm: Atm, now: datetime) -> CashForecast:
    since = now - timedelta(days=settings.forecast_history_days)
    rows = session.execute(
        select(CashMovement.occurred_at, CashMovement.amount_cents).where(
            CashMovement.atm_id == atm.id,
            CashMovement.kind == "dispense",
            CashMovement.occurred_at >= since,
            CashMovement.occurred_at < now,
        )
    ).all()
    return forecast_cash(
        withdrawals=[(ts, amount) for ts, amount in rows],
        history_start=since,
        now=now,
        cash_on_hand_cents=atm.cash_cents,
        capacity_cents=atm.capacity_cents,
        cycle_days=settings.replenishment_cycle_days,
        load_rounding_cents=settings.load_rounding_cents,
    )

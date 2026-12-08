"""Alert engine: decides which alerts should be open for each ATM, opens new
ones, updates changed ones and resolves ones whose condition has cleared."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .config import Settings
from .forecasting import CashForecast
from .models import Alert, Atm
from .schemas import AlertEvaluationResult
from .services import compute_forecast, is_online

# Devices without which the ATM cannot dispense cash.
CRITICAL_DEVICES = {"dispenser", "card_reader"}


def _format_duration(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} h {minutes} min"
    return f"{hours // 24} days"


def atm_conditions(
    atm: Atm, forecast: CashForecast | None, settings: Settings, now: datetime
) -> dict[str, tuple[str, str]]:
    """Returns {alert kind: (severity, message)} for every condition currently true."""
    conditions: dict[str, tuple[str, str]] = {}

    if not is_online(atm, now, settings):
        if atm.last_seen_at is None:
            message = "ATM has never reported in."
        else:
            message = f"No contact for {_format_duration((now - atm.last_seen_at).total_seconds())}."
        conditions["offline"] = ("critical", message)

    faults = sorted(name for name, state in (atm.devices or {}).items() if state == "fault")
    if faults:
        severity = "critical" if CRITICAL_DEVICES.intersection(faults) else "warning"
        conditions["device_fault"] = (severity, "Device fault: " + ", ".join(faults) + ".")

    capacity = atm.capacity_cents
    if capacity > 0:  # no cassette data yet means nothing to judge
        cash = atm.cash_cents
        if cash == 0:
            conditions["cashout_risk"] = ("critical", "ATM is out of cash.")
        elif (
            forecast is not None
            and forecast.hours_until_cashout is not None
            and forecast.hours_until_cashout <= settings.cashout_warning_hours
        ):
            hours = forecast.hours_until_cashout
            severity = "critical" if hours <= 6 else "warning"
            when = forecast.predicted_cashout_at.astimezone(ZoneInfo(settings.timezone)).strftime("%a %H:%M %Z")
            conditions["cashout_risk"] = (severity, f"Predicted to run out of cash in {hours:.1f} h ({when}).")

        ratio = cash / capacity
        if ratio < settings.low_cash_ratio:
            conditions["low_cash"] = ("warning", f"Cash at {ratio:.0%} of capacity.")

    return conditions


def evaluate_alerts(session: Session, settings: Settings, now: datetime) -> AlertEvaluationResult:
    atms = session.scalars(select(Atm).options(selectinload(Atm.cassettes))).all()
    open_alerts = {
        (a.atm_id, a.kind): a for a in session.scalars(select(Alert).where(Alert.resolved_at.is_(None)))
    }
    opened = updated = resolved = 0

    for atm in atms:
        forecast = None
        if atm.capacity_cents > 0:
            forecast = compute_forecast(session, settings, atm, now)
            atm.predicted_cashout_at = forecast.predicted_cashout_at
            atm.forecast_updated_at = now

        conditions = atm_conditions(atm, forecast, settings, now)

        for kind, (severity, message) in conditions.items():
            existing = open_alerts.pop((atm.id, kind), None)
            if existing is None:
                session.add(
                    Alert(atm_id=atm.id, kind=kind, severity=severity, message=message, created_at=now, updated_at=now)
                )
                opened += 1
            elif existing.severity != severity or existing.message != message:
                existing.severity = severity
                existing.message = message
                existing.updated_at = now
                updated += 1

    # Anything still in open_alerts no longer has a matching condition.
    for alert in open_alerts.values():
        alert.resolved_at = now
        alert.updated_at = now
        resolved += 1

    session.commit()
    return AlertEvaluationResult(opened=opened, updated=updated, resolved=resolved)

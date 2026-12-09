from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .alerts import evaluate_alerts
from .config import Settings
from .db import utcnow
from .auth import audit
from .deps import authenticate_atm, client_ip, get_session, get_settings, require_admin, require_operator, require_viewer
from .models import Alert, Atm, User
from .schemas import (
    AlertEvaluationResult,
    AlertRead,
    AtmCreate,
    AtmCreated,
    AtmRead,
    BacktestHorizonRead,
    BacktestRead,
    EventBatch,
    EventBatchResult,
    FleetSummary,
    ForecastRead,
    ReplenishmentItem,
    ReplenishmentPlan,
)
from .services import (
    atm_to_read,
    compute_backtest,
    compute_forecast,
    hash_api_key,
    ingest_events,
    is_online,
    new_api_key,
    open_alert_counts,
)

router = APIRouter(prefix="/api/v1")
viewer = [Depends(require_viewer)]

# Events older than this are rejected; nothing legitimate is queued that long.
MAX_EVENT_AGE = timedelta(days=400)


def _get_atm(session: Session, atm_id: str) -> Atm:
    atm = session.get(Atm, atm_id, options=[selectinload(Atm.cassettes)])
    if atm is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ATM not found")
    return atm


# ---------- ATM registry (operators) ----------

@router.post("/atms", status_code=status.HTTP_201_CREATED, response_model=AtmCreated)
def register_atm(
    body: AtmCreate,
    request: Request,
    user: User = Depends(require_admin),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    """Registers an ATM and returns its API key. The key is shown only once."""
    if session.get(Atm, body.id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "An ATM with this ID already exists")
    api_key = new_api_key()
    atm = Atm(**body.model_dump(), api_key_hash=hash_api_key(api_key), devices={})
    session.add(atm)
    audit(session, "atm.registered", actor=user, target=atm.id, detail={"name": atm.name}, ip=client_ip(request))
    session.commit()
    read = atm_to_read(atm, utcnow(), settings, open_alerts=0)
    return AtmCreated(**read.model_dump(), api_key=api_key)


@router.get("/atms", response_model=list[AtmRead], dependencies=viewer)
def list_atms(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    now = utcnow()
    counts = open_alert_counts(session)
    atms = session.scalars(select(Atm).options(selectinload(Atm.cassettes)).order_by(Atm.id))
    return [atm_to_read(a, now, settings, counts.get(a.id, 0)) for a in atms]


@router.get("/atms/{atm_id}", response_model=AtmRead, dependencies=viewer)
def get_atm(atm_id: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    atm = _get_atm(session, atm_id)
    return atm_to_read(atm, utcnow(), settings, open_alert_counts(session).get(atm.id, 0))


@router.get("/atms/{atm_id}/forecast", response_model=ForecastRead, dependencies=viewer)
def get_forecast(atm_id: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    atm = _get_atm(session, atm_id)
    forecast = compute_forecast(session, settings, atm, utcnow())
    return ForecastRead(atm_id=atm.id, replenishment_cycle_days=settings.replenishment_cycle_days, **asdict(forecast))


@router.get("/atms/{atm_id}/forecast/backtest", response_model=BacktestRead, dependencies=viewer)
def get_backtest(
    atm_id: str,
    days: int = Query(28, ge=7, le=180, description="How many past days of daily forecasts to replay."),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    """How accurate this ATM's forecasts have been: replays a forecast at each
    past local midnight and compares it with actual withdrawals."""
    atm = _get_atm(session, atm_id)
    now = utcnow()
    results = compute_backtest(session, settings, atm, now, days)
    return BacktestRead(
        atm_id=atm.id,
        generated_at=now,
        days=days,
        horizons=[BacktestHorizonRead(**asdict(r)) for r in results],
    )


# ---------- Telemetry (ATMs) ----------

@router.post("/atms/{atm_id}/events", response_model=EventBatchResult)
def post_events(
    batch: EventBatch,
    atm: Atm = Depends(authenticate_atm),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    now = utcnow()
    latest_allowed = now + timedelta(seconds=settings.max_clock_skew_seconds)
    for i, ev in enumerate(batch.events):
        if ev.occurred_at > latest_allowed:
            raise HTTPException(
                422, f"events[{i}].occurred_at is in the future; check the ATM clock"
            )
        if ev.occurred_at < now - MAX_EVENT_AGE:
            raise HTTPException(422, f"events[{i}].occurred_at is too old")
    return EventBatchResult(accepted=ingest_events(session, atm, batch.events))


# ---------- Alerts ----------

@router.get("/alerts", response_model=list[AlertRead], dependencies=viewer)
def list_alerts(
    state: Literal["open", "resolved", "all"] = "open",
    atm_id: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    session: Session = Depends(get_session),
):
    query = select(Alert).order_by(Alert.created_at.desc()).limit(limit)
    if state == "open":
        query = query.where(Alert.resolved_at.is_(None))
    elif state == "resolved":
        query = query.where(Alert.resolved_at.is_not(None))
    if atm_id is not None:
        query = query.where(Alert.atm_id == atm_id)
    return session.scalars(query).all()


@router.post("/alerts/evaluate", response_model=AlertEvaluationResult, dependencies=[Depends(require_operator)])
def run_alert_evaluation(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    """Runs the alert engine now instead of waiting for the next scheduled run."""
    return evaluate_alerts(session, settings, utcnow())


# ---------- Fleet ----------

@router.get("/fleet/summary", response_model=FleetSummary, dependencies=viewer)
def fleet_summary(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    now = utcnow()
    atms = session.scalars(select(Atm).options(selectinload(Atm.cassettes))).all()
    online = sum(1 for a in atms if is_online(a, now, settings))
    alerts_by_severity = {"warning": 0, "critical": 0}
    at_risk = set()
    for alert in session.scalars(select(Alert).where(Alert.resolved_at.is_(None))):
        alerts_by_severity[alert.severity] = alerts_by_severity.get(alert.severity, 0) + 1
        if alert.kind == "cashout_risk":
            at_risk.add(alert.atm_id)
    return FleetSummary(
        currency=settings.currency,
        timezone=settings.timezone,
        total_atms=len(atms),
        online=online,
        offline=len(atms) - online,
        with_device_faults=sum(1 for a in atms if "fault" in (a.devices or {}).values()),
        total_cash_cents=sum(a.cash_cents for a in atms),
        total_capacity_cents=sum(a.capacity_cents for a in atms),
        atms_at_cashout_risk=len(at_risk),
        open_alerts=alerts_by_severity,
    )


@router.get("/fleet/replenishment-plan", response_model=ReplenishmentPlan, dependencies=viewer)
def replenishment_plan(
    within_hours: float = Query(default=48, gt=0, le=24 * 14),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    """ATMs that need cash within the window, most urgent first, with how much
    to add so each holds its recommended load for the next cycle."""
    now = utcnow()
    items = []
    for atm in session.scalars(select(Atm).options(selectinload(Atm.cassettes))):
        if atm.capacity_cents == 0:
            continue  # no cassette data yet
        fc = compute_forecast(session, settings, atm, now)
        cash = atm.cash_cents
        if cash == 0:
            reason = "out_of_cash"
        elif fc.hours_until_cashout is not None and fc.hours_until_cashout <= within_hours:
            reason = "cashout_risk"
        elif cash / atm.capacity_cents < settings.low_cash_ratio:
            reason = "low_cash"
        else:
            continue
        to_add = max(0, fc.recommended_load_cents - cash)
        if to_add == 0 and reason != "out_of_cash":
            continue  # low, but already holds enough for its expected demand
        items.append(
            ReplenishmentItem(
                atm_id=atm.id,
                name=atm.name,
                site_type=atm.site_type,
                reason=reason,
                cash_cents=cash,
                capacity_cents=atm.capacity_cents,
                predicted_cashout_at=fc.predicted_cashout_at,
                hours_until_cashout=fc.hours_until_cashout,
                recommended_load_cents=fc.recommended_load_cents,
                amount_to_add_cents=to_add,
            )
        )

    items.sort(key=lambda i: (i.hours_until_cashout is None, i.hours_until_cashout or 0, i.cash_cents))
    return ReplenishmentPlan(
        generated_at=now,
        within_hours=within_hours,
        currency=settings.currency,
        items=items,
        total_to_add_cents=sum(i.amount_to_add_cents for i in items),
    )

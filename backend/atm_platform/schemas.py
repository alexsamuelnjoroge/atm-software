from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal, Union

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

AtmId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")]
DeviceName = Annotated[str, Field(min_length=1, max_length=32)]
DeviceState = Literal["ok", "warning", "fault"]
Severity = Literal["warning", "critical"]


# ---------- ATM registry ----------

class AtmCreate(BaseModel):
    id: AtmId
    name: str = Field(min_length=1, max_length=120)
    site_type: str = Field(default="other", max_length=32)
    address: str = Field(default="", max_length=255)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class CassetteState(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    position: int = Field(ge=1, le=16)
    denomination_cents: int = Field(gt=0)
    count: int = Field(ge=0)
    capacity: int = Field(gt=0)

    @model_validator(mode="after")
    def _count_within_capacity(self) -> CassetteState:
        if self.count > self.capacity:
            raise ValueError("count cannot exceed capacity")
        return self


def _unique_positions(cassettes: list[CassetteState]) -> None:
    positions = [c.position for c in cassettes]
    if len(positions) != len(set(positions)):
        raise ValueError("cassette positions must be unique")


class AtmRead(BaseModel):
    id: str
    name: str
    site_type: str
    address: str
    latitude: float | None
    longitude: float | None
    created_at: datetime
    last_seen_at: datetime | None
    online: bool
    devices: dict[str, str]
    cassettes: list[CassetteState]
    cash_cents: int
    capacity_cents: int
    predicted_cashout_at: datetime | None
    open_alerts: int


class AtmCreated(AtmRead):
    api_key: str = Field(description="Shown only once. The ATM sends it in the X-ATM-Key header.")


# ---------- Telemetry events (sent by ATMs) ----------

class HeartbeatEvent(BaseModel):
    """Periodic snapshot of device status and cassette counts."""

    type: Literal["heartbeat"]
    occurred_at: AwareDatetime
    devices: dict[DeviceName, DeviceState] = Field(default_factory=dict, max_length=32)
    cassettes: list[CassetteState] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def _check(self) -> HeartbeatEvent:
        _unique_positions(self.cassettes)
        return self


class DispenseEvent(BaseModel):
    """Cash handed to a customer."""

    type: Literal["dispense"]
    occurred_at: AwareDatetime
    amount_cents: int = Field(gt=0, le=10_000_000)


class ReplenishEvent(BaseModel):
    """Cassettes refilled; carries the new cassette state."""

    type: Literal["replenish"]
    occurred_at: AwareDatetime
    cassettes: list[CassetteState] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def _check(self) -> ReplenishEvent:
        _unique_positions(self.cassettes)
        return self


Event = Annotated[Union[HeartbeatEvent, DispenseEvent, ReplenishEvent], Field(discriminator="type")]


class EventBatch(BaseModel):
    events: list[Event] = Field(min_length=1, max_length=5000)


class EventBatchResult(BaseModel):
    accepted: int


# ---------- Forecasts, alerts, fleet ----------

class CashPointRead(BaseModel):
    at: datetime
    cash_cents: int


class SpecialDayRead(BaseModel):
    day: date = Field(description="Local calendar date.")
    kind: Literal["holiday", "holiday_eve", "payday"]
    label: str
    factor: float = Field(description="Learned demand multiplier for this kind of day.")
    starts_at: datetime
    ends_at: datetime


class ForecastRead(BaseModel):
    atm_id: str
    generated_at: datetime
    cash_on_hand_cents: int
    capacity_cents: int
    history_hours: int
    expected_demand_24h_cents: int
    expected_demand_cycle_cents: int
    replenishment_cycle_days: int
    predicted_cashout_at: datetime | None
    hours_until_cashout: float | None
    recommended_load_cents: int = Field(description="Total cash the ATM should hold after the next replenishment.")
    confidence: Literal["low", "medium", "high"]
    projection: list[CashPointRead] = Field(
        description="Expected cash on hand, hourly, until cash-out or 7 days ahead."
    )
    day_factors: dict[str, float] = Field(
        description="Learned demand multiplier per kind of day, relative to a normal day."
    )
    special_days: list[SpecialDayRead] = Field(
        description="Salary days and holidays within the replenishment cycle."
    )


class BacktestHorizonRead(BaseModel):
    horizon_hours: int
    origins: int = Field(description="Number of past forecasts compared.")
    actual_cents: int
    excluded_hours: int = Field(description="Hours skipped because the ATM was out of cash.")
    wape: float | None = Field(description="Total absolute error / total actual withdrawals.")
    bias: float | None = Field(description="Total (forecast - actual) / total actual; positive = over-forecast.")
    baseline_wape: float | None = Field(description="WAPE of the same model without calendar effects.")
    baseline_bias: float | None


class BacktestRead(BaseModel):
    atm_id: str
    generated_at: datetime
    days: int
    horizons: list[BacktestHorizonRead]


class ReplenishmentItem(BaseModel):
    atm_id: str
    name: str
    site_type: str
    reason: Literal["out_of_cash", "cashout_risk", "low_cash"]
    cash_cents: int
    capacity_cents: int
    predicted_cashout_at: datetime | None
    hours_until_cashout: float | None
    recommended_load_cents: int
    amount_to_add_cents: int


class ReplenishmentPlan(BaseModel):
    generated_at: datetime
    within_hours: float
    currency: str
    items: list[ReplenishmentItem]
    total_to_add_cents: int


class AlertRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    atm_id: str
    kind: str
    severity: Severity
    message: str
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None


class AlertEvaluationResult(BaseModel):
    opened: int
    updated: int
    resolved: int


class FleetSummary(BaseModel):
    currency: str
    timezone: str
    total_atms: int
    online: int
    offline: int
    with_device_faults: int
    total_cash_cents: int
    total_capacity_cents: int
    atms_at_cashout_risk: int
    open_alerts: dict[str, int]


# ---------- Operators and audit ----------

Role = Literal["viewer", "operator", "admin"]
Email = Annotated[str, Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
# E.164, e.g. +254712345678.
Phone = Annotated[str, Field(pattern=r"^\+[1-9]\d{6,14}$")]
Password = Annotated[str, Field(min_length=1, max_length=256)]
PersonName = Annotated[str, Field(min_length=1, max_length=120)]


class LoginRequest(BaseModel):
    email: Annotated[str, Field(max_length=254)]
    password: Password


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str
    role: Role
    phone: str | None
    disabled: bool
    created_at: datetime
    last_login_at: datetime | None
    locked_until: datetime | None


class LoginResult(BaseModel):
    token: str = Field(description="Send as 'Authorization: Bearer <token>'. Browsers also get an HttpOnly cookie.")
    expires_at: datetime
    user: UserRead


class UserCreate(BaseModel):
    email: Email
    name: PersonName
    role: Role
    phone: Phone | None = None
    password: Password = Field(description="Initial password; at least 12 characters.")


class UserUpdate(BaseModel):
    """Only the fields sent are changed. Send "phone": null to remove a number."""

    name: PersonName | None = None
    role: Role | None = None
    phone: Phone | None = None
    disabled: bool | None = None
    password: Password | None = Field(default=None, description="Reset the password; signs the user out everywhere.")
    unlock: bool | None = Field(default=None, description="Clear a lockout after failed sign-ins.")


class PasswordChange(BaseModel):
    current_password: Password
    new_password: Password


class AuditEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    at: datetime
    actor_email: str
    action: str
    target: str
    detail: dict
    ip: str

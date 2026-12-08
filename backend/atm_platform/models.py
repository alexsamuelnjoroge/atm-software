from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base, UTCDateTime, utcnow


class Atm(Base):
    __tablename__ = "atms"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    site_type: Mapped[str] = mapped_column(String(32), default="other")
    address: Mapped[str] = mapped_column(String(255), default="")
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    api_key_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    # Time of the most recent event of any kind.
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # Time of the event the current device/cassette state came from.
    state_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # Latest device states, e.g. {"dispenser": "ok", "card_reader": "fault"}.
    devices: Mapped[dict] = mapped_column(JSON, default=dict)

    # Cached by the alert engine so listing the fleet stays cheap.
    predicted_cashout_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    forecast_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    cassettes: Mapped[list[Cassette]] = relationship(
        back_populates="atm", cascade="all, delete-orphan", order_by="Cassette.position"
    )

    @property
    def cash_cents(self) -> int:
        return sum(c.denomination_cents * c.count for c in self.cassettes)

    @property
    def capacity_cents(self) -> int:
        return sum(c.denomination_cents * c.capacity for c in self.cassettes)


class Cassette(Base):
    __tablename__ = "cassettes"
    __table_args__ = (UniqueConstraint("atm_id", "position"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    atm_id: Mapped[str] = mapped_column(ForeignKey("atms.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    denomination_cents: Mapped[int] = mapped_column(Integer)
    count: Mapped[int] = mapped_column(Integer)
    capacity: Mapped[int] = mapped_column(Integer)

    atm: Mapped[Atm] = relationship(back_populates="cassettes")


class CashMovement(Base):
    """A cash dispense or replenishment. Dispenses drive demand forecasting."""

    __tablename__ = "cash_movements"
    __table_args__ = (Index("ix_cash_movements_atm_kind_time", "atm_id", "kind", "occurred_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    atm_id: Mapped[str] = mapped_column(ForeignKey("atms.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))  # "dispense" | "replenish"
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime)
    amount_cents: Mapped[int] = mapped_column(Integer)


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (Index("ix_alerts_open", "resolved_at", "atm_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    atm_id: Mapped[str] = mapped_column(ForeignKey("atms.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(16))  # "warning" | "critical"
    message: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

"""Tables.

Two rules shape this schema:
  1. A slot is booked or it is not — enforced by the database, not by hope.
  2. Every status change names a person, because "who confirmed this appointment"
     is the question asked after something goes wrong.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Slot(Base):
    __tablename__ = "slot"
    id: Mapped[str] = mapped_column(String(10), primary_key=True)   # S1..S7
    date: Mapped[str] = mapped_column(String(10))                   # ISO
    time: Mapped[str] = mapped_column(String(5))                    # HH:MM
    clinician: Mapped[str] = mapped_column(String(10))              # GP | Nurse
    is_booked: Mapped[bool] = mapped_column(Boolean, default=False)

    @property
    def label(self) -> str:
        return f"{self.id} · {self.date} {self.time} · {self.clinician}"


class Request(Base):
    __tablename__ = "request"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    raw_message: Mapped[str] = mapped_column(Text)

    patient_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    dob: Mapped[str | None] = mapped_column(String(10), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)

    clinician: Mapped[str | None] = mapped_column(String(10), nullable=True)
    urgency: Mapped[str | None] = mapped_column(String(12), nullable=True, index=True)

    suggested_slot_id: Mapped[str | None] = mapped_column(ForeignKey("slot.id"), nullable=True)
    booked_slot_id: Mapped[str | None] = mapped_column(ForeignKey("slot.id"), nullable=True)

    # Pending | Booked | Rejected | Escalated
    status: Mapped[str] = mapped_column(String(12), default="Pending", index=True)
    staff_instruction: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Why a human must look. Set deterministically, never by the model.
    red_flag: Mapped[str | None] = mapped_column(String(200), nullable=True)
    injection_detected: Mapped[bool] = mapped_column(Boolean, default=False)
    missing_fields: Mapped[str | None] = mapped_column(String(200), nullable=True)
    details_request: Mapped[str | None] = mapped_column(Text, nullable=True)

    ai_provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ai_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_error: Mapped[str | None] = mapped_column(String(300), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditEvent(Base):
    """Who did what, when. Required before anyone trusts this with patients."""
    __tablename__ = "audit_event"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("request.id"), index=True)
    action: Mapped[str] = mapped_column(String(30))          # confirmed | rejected | escalated | triaged
    actor: Mapped[str] = mapped_column(String(80))
    detail: Mapped[str | None] = mapped_column(String(400), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Booking(Base):
    """A slot can be claimed once. The unique constraint is the real guard."""
    __tablename__ = "booking"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slot_id: Mapped[str] = mapped_column(ForeignKey("slot.id"))
    request_id: Mapped[int] = mapped_column(ForeignKey("request.id"))
    confirmed_by: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("slot_id", name="uq_one_booking_per_slot"),)

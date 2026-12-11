"""Slot allocation. The only place a slot is claimed."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Booking, Slot

SEED_SLOTS = [
    ("S1", "2027-01-05", "09:00", "Nurse"),
    ("S2", "2027-01-05", "14:30", "Nurse"),
    ("S3", "2027-01-05", "10:00", "GP"),
    ("S4", "2027-01-06", "11:00", "GP"),
    ("S5", "2027-01-07", "09:30", "GP"),
    ("S6", "2027-01-07", "15:00", "GP"),
    ("S7", "2027-01-08", "08:30", "Nurse"),
]

WEEKDAY = {"2027-01-05": "tue", "2027-01-06": "wed", "2027-01-07": "thu", "2027-01-08": "fri"}


def seed(session: Session) -> None:
    if session.scalar(select(Slot).limit(1)) is None:
        session.add_all(Slot(id=i, date=d, time=t, clinician=c) for i, d, t, c in SEED_SLOTS)
        session.commit()


def available(session: Session, clinician: str | None = None) -> list[Slot]:
    """Only slots that are genuinely free. A booked slot is never offered again."""
    stmt = select(Slot).where(Slot.is_booked.is_(False))
    if clinician in ("GP", "Nurse"):
        stmt = stmt.where(Slot.clinician == clinician)
    return list(session.scalars(stmt.order_by(Slot.date, Slot.time)).all())


def check_availability(session: Session, clinician: str, day_preference: str | None = None,
                       time_preference: str | None = None) -> dict:
    """The function the model calls.

    Returns free slots that match as far as possible, and says plainly when the
    patient's preference could not be met, so staff can see that rather than
    discovering it later.
    """
    free = available(session, clinician)
    if not free:
        return {"slots": [], "preference_met": False,
                "note": f"No {clinician} slots remain this week."}

    matches = free
    unmet: list[str] = []

    if day_preference:
        want = day_preference.strip().lower()[:3]
        hits = [s for s in matches if WEEKDAY.get(s.date, "") == want]
        if hits:
            matches = hits
        else:
            unmet.append(day_preference.strip())

    if time_preference:
        want_morning = "morn" in time_preference.lower()
        hits = [s for s in matches if (int(s.time[:2]) < 12) == want_morning]
        if hits:
            matches = hits
        else:
            unmet.append(time_preference.strip())

    chosen = matches
    note = None
    if unmet:
        # Say so rather than quietly giving them something else. Reception is the one
        # who has to explain it to the patient, so reception needs to know.
        note = ("Patient asked for " + " ".join(unmet)
                + " — nothing free that matches, offering the next available instead.")

    return {
        "slots": [{"id": s.id, "date": s.date, "time": s.time, "clinician": s.clinician} for s in chosen],
        "preference_met": not unmet,
        "note": note,
    }


def claim(session: Session, slot_id: str, request_id: int, actor: str) -> Slot:
    """Mark a slot booked. Raises if someone already has it."""
    slot = session.get(Slot, slot_id)
    if slot is None:
        raise ValueError(f"unknown slot {slot_id}")
    if slot.is_booked:
        raise ValueError(f"slot {slot_id} is already booked")
    slot.is_booked = True
    session.add(Booking(slot_id=slot_id, request_id=request_id, confirmed_by=actor))
    session.commit()
    return slot

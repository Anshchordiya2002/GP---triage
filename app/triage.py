"""Orchestration: safety first, then the model, then safety again.

The order matters and is the point of the whole app.

  1. Clinical red flags run on the raw message BEFORE anything else. If one fires, no
     appointment is suggested at all — the request is Escalated with an instruction.
     A stroke is not an appointment.
  2. Injection detection runs on the raw message. Anything instruction-shaped in a
     patient's words is recorded and ignored; it can never raise urgency.
  3. The model extracts and proposes, calling check_availability as a tool.
  4. Missing details escalate rather than being guessed.
  5. An Emergency is never placed in a normal slot.

Everything the model returns is a proposal. A human confirms.
"""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app import ai, booking, safety
from app.config import Settings
from app.models import AuditEvent, Request

VALID_URGENCY = {"Routine", "Soon", "Emergency"}
VALID_CLINICIAN = {"GP", "Nurse"}


def process(session: Session, message: str, settings: Settings) -> Request:
    req = Request(raw_message=message)

    # 1. Clinical red flags — deterministic, first, and final.
    flag, instruction = safety.check_red_flags(message)

    # 2. Prompt injection — recorded, then ignored.
    injections = safety.detect_injection(message)
    req.injection_detected = bool(injections)

    # 3. The model proposes. A failure here must not take the app down.
    def availability(clinician, day_pref, time_pref):
        return booking.check_availability(session, clinician, day_pref, time_pref)

    extracted: dict = {}
    try:
        extracted, provider, raw = ai.triage(message, settings, availability)
        req.ai_provider, req.ai_raw = provider, (raw or "")[:4000]
    except ai.BudgetExhausted as exc:
        req.ai_error = str(exc)
        req.ai_provider = "none (budget stop)"
    except Exception as exc:  # noqa: BLE001 — any provider failure is equal here
        req.ai_error = f"{type(exc).__name__}: {exc}"[:300]
        req.ai_provider = "none (error)"

    # Validate everything the model said. Never trust the shape.
    req.patient_name = _clean(extracted.get("patient_name"))
    req.dob = _clean(extracted.get("dob"))
    req.phone = _clean(extracted.get("phone"))
    req.reason = _clean(extracted.get("reason"))
    req.clinician = extracted.get("clinician") if extracted.get("clinician") in VALID_CLINICIAN else "GP"
    urgency = extracted.get("urgency") if extracted.get("urgency") in VALID_URGENCY else "Routine"

    # 4. Missing details are asked for, never invented.
    missing = safety.missing_fields(extracted)
    req.missing_fields = ", ".join(missing) if missing else None

    suggested = extracted.get("suggested_slot_id")
    free_ids = {s.id for s in booking.available(session, req.clinician)}
    if suggested not in free_ids:
        suggested = None  # the model named a slot that is taken or does not exist

    # 5. Decide the outcome. Each branch below can only be more cautious.
    if flag:
        req.red_flag = flag
        req.urgency = "Emergency"
        req.status = "Escalated"
        req.suggested_slot_id = None
        req.staff_instruction = instruction
    elif urgency == "Emergency":
        req.urgency = "Emergency"
        req.status = "Escalated"
        req.suggested_slot_id = None
        req.staff_instruction = (
            "Flagged Emergency — do not book into a routine slot. "
            "Pass to the duty clinician now."
        )
    elif req.ai_error:
        # Checked before `missing`: when triage itself failed, every field is empty,
        # and telling staff "the patient didn't give their name" would be a lie.
        req.urgency = urgency
        req.status = "Escalated"
        req.suggested_slot_id = None
        req.staff_instruction = "Automatic triage unavailable — handle this one manually."
    elif missing:
        req.urgency = urgency
        req.status = "Escalated"
        req.suggested_slot_id = None
        req.staff_instruction = (
            "Cannot identify the patient from this message. Missing: "
            + ", ".join(missing)
            + ". A reply asking for them is drafted below — check it and send it. "
            "Do not guess these details."
        )
        req.details_request = safety.draft_details_request(missing)
    else:
        req.urgency = urgency
        req.status = "Pending"
        req.suggested_slot_id = suggested
        if suggested is None:
            req.status = "Escalated"
            req.staff_instruction = "No suitable free slot. Offer the patient an alternative week."

    # If the patient's preference could not be met, say so on the card. Reception is
    # the one who has to explain it to them.
    note = extracted.get("availability_note")
    if note and req.status == "Pending":
        req.staff_instruction = f"{note} {req.staff_instruction or ''}".strip()

    if injections:
        note = ("Ignored instruction-like text in the patient's message ("
                + "; ".join(injections)
                + "). Urgency was set from the clinical content only.")
        req.staff_instruction = f"{note} {req.staff_instruction or ''}".strip()

    session.add(req)
    session.commit()
    session.refresh(req)

    session.add(AuditEvent(
        request_id=req.id, action="triaged", actor=req.ai_provider or "system",
        detail=json.dumps({"urgency": req.urgency, "status": req.status,
                           "red_flag": req.red_flag, "injection": injections})[:400],
    ))
    session.commit()
    return req


def _clean(v) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None

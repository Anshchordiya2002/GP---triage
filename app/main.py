"""Web app. Server-rendered — no build step, nothing to go wrong in a demo."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Form, HTTPException, Request as Req
from fastapi.responses import RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import auth, booking, triage
from app.config import ROOT, get_settings
from app.db import SessionLocal, get_session, init_db
from app.models import AuditEvent, Request, Slot

templates = Jinja2Templates(directory=str(ROOT / "templates"))
URGENCY_ORDER = {"Emergency": 0, "Soon": 1, "Routine": 2}
STATUS_ORDER = {"Escalated": 0, "Pending": 1, "Booked": 2, "Rejected": 3}


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    with SessionLocal() as s:
        booking.seed(s)
    yield


app = FastAPI(title="GP Appointment Triage", lifespan=lifespan)
# Signed cookie sessions. The secret belongs in the environment in production.
app.add_middleware(SessionMiddleware, secret_key=get_settings().session_secret)
Sess = Depends(get_session)


@app.get("/login")
def login_form(request: Req, error: str | None = None):
    import os
    return templates.TemplateResponse(request, "login.html", {
        "error": error, "show_demo_hint": not os.environ.get("STAFF_PASSWORD")})


@app.post("/login")
def login(request: Req, username: str = Form(...), password: str = Form(...)):
    display = auth.verify(username, password)
    if not display:
        import os
        return templates.TemplateResponse(request, "login.html",
                                          {"error": "Username or password not recognised.",
                                           "show_demo_hint": not os.environ.get("STAFF_PASSWORD")},
                                          status_code=401)
    request.session[auth.SESSION_KEY] = display
    return RedirectResponse("/", status_code=303)


@app.get("/logout")
def logout(request: Req):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


def _dash(session: Session):
    """The brief asks for most urgent first, so urgency is the primary sort.

    Status breaks the tie, because within one urgency level the things still needing
    a human (Escalated, then Pending) matter more than the ones already dealt with.
    """
    rows = list(session.scalars(select(Request)).all())
    rows.sort(key=lambda r: (URGENCY_ORDER.get(r.urgency or "Routine", 9),
                             STATUS_ORDER.get(r.status, 9), r.id))
    return rows


@app.get("/")
def home(request: Req, session: Session = Sess):
    return templates.TemplateResponse(request, "index.html", {
        "staff": auth.current_staff(request),
        "requests": _dash(session),
        "slots": list(session.scalars(select(Slot).order_by(Slot.date, Slot.time)).all()),
        "provider": get_settings().openai_model if get_settings().openai_api_key else "offline stub",
        "pending": None,
    })


@app.post("/triage")
def do_triage(request: Req, message: str = Form(...), session: Session = Sess):
    req = triage.process(session, message, get_settings())
    slot = session.get(Slot, req.suggested_slot_id) if req.suggested_slot_id else None
    return templates.TemplateResponse(request, "index.html", {
        "staff": auth.current_staff(request),
        "requests": _dash(session),
        "slots": list(session.scalars(select(Slot).order_by(Slot.date, Slot.time)).all()),
        "provider": req.ai_provider,
        "pending": req,
        "pending_slot": slot,
    })


@app.post("/requests/{request_id}/confirm")
def confirm(request_id: int, request: Req, session: Session = Sess):
    actor = auth.current_staff(request)
    if not actor:
        return RedirectResponse("/login", status_code=303)
    req = session.get(Request, request_id)
    if req and req.status == "Pending" and req.suggested_slot_id:
        try:
            booking.claim(session, req.suggested_slot_id, req.id, actor)
            req.booked_slot_id = req.suggested_slot_id
            req.status = "Booked"
            detail = f"booked {req.booked_slot_id}"
        except ValueError as exc:
            req.status = "Escalated"
            req.staff_instruction = f"Could not book: {exc}. Offer another slot."
            detail = str(exc)
        session.add(AuditEvent(request_id=req.id, action="confirmed", actor=actor, detail=detail))
        session.commit()
    return RedirectResponse("/", status_code=303)


@app.post("/requests/{request_id}/reject")
def reject(request_id: int, request: Req, session: Session = Sess):
    actor = auth.current_staff(request)
    if not actor:
        return RedirectResponse("/login", status_code=303)
    req = session.get(Request, request_id)
    if req and req.status == "Pending":
        req.status = "Rejected"
        session.add(AuditEvent(request_id=req.id, action="rejected", actor=actor,
                               detail=f"rejected suggestion {req.suggested_slot_id}"))
        session.commit()
    return RedirectResponse("/", status_code=303)


@app.get("/sheet")
def sheet(request: Req, session: Session = Sess):
    """The printable appointment sheet reception actually needs on the desk.

    Confirmed bookings in time order, plus anything still waiting on a human, so one
    sheet answers both "who is coming in" and "what have I not dealt with".
    """
    from app.models import Booking
    booked = []
    for slot in session.scalars(select(Slot).where(Slot.is_booked.is_(True))):
        bk = session.scalars(select(Booking).where(Booking.slot_id == slot.id)).first()
        req = session.get(Request, bk.request_id) if bk else None
        booked.append({"slot": slot, "req": req, "by": bk.confirmed_by if bk else "—"})
    booked.sort(key=lambda r: (r["slot"].date, r["slot"].time))
    outstanding = [r for r in _dash(session) if r.status in ("Pending", "Escalated")]
    return templates.TemplateResponse(request, "sheet.html", {
        "staff": auth.current_staff(request), "booked": booked,
        "outstanding": outstanding, "free": booking.available(session),
    })


@app.get("/sheet.csv")
def sheet_csv(session: Session = Sess):
    """Same sheet as CSV, so it can go into a spreadsheet or the practice system."""
    import csv, io
    from app.models import Booking

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Time", "Clinician", "Slot", "Patient", "DOB", "Phone",
                "Reason", "Urgency", "Status", "Confirmed by"])
    for slot in sorted(session.scalars(select(Slot).where(Slot.is_booked.is_(True))).all(),
                       key=lambda s_: (s_.date, s_.time)):
        bk = session.scalars(select(Booking).where(Booking.slot_id == slot.id)).first()
        r = session.get(Request, bk.request_id) if bk else None
        w.writerow([slot.date, slot.time, slot.clinician, slot.id,
                    r.patient_name if r else "", r.dob if r else "", r.phone if r else "",
                    r.reason if r else "", r.urgency if r else "", "Booked",
                    bk.confirmed_by if bk else ""])
    for r in _dash(session):
        if r.status in ("Pending", "Escalated"):
            w.writerow(["", "", r.clinician or "", r.suggested_slot_id or "",
                        r.patient_name or "", r.dob or "", r.phone or "",
                        r.reason or "", r.urgency or "", r.status, ""])
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="appointment-sheet.csv"'})


@app.get("/audit")
def audit(request: Req, session: Session = Sess):
    events = list(session.scalars(select(AuditEvent).order_by(AuditEvent.id.desc())).all())
    return templates.TemplateResponse(request, "audit.html",
                                      {"events": events, "staff": auth.current_staff(request)})


@app.post("/reset")
def reset(session: Session = Sess):
    session.query(AuditEvent).delete()
    session.query(Request).delete()
    from app.models import Booking
    session.query(Booking).delete()
    for s in session.scalars(select(Slot)):
        s.is_booked = False
    session.commit()
    return RedirectResponse("/", status_code=303)

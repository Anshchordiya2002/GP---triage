"""Staff sign-in.

The point of this module is not the login page. It is that the audit trail says who,
and means it. Before this, `actor` was a string someone typed into a form — anyone
could have written "Dr Patel" and the log would have believed them. An audit trail
whose actor is unverified is decoration.

Deliberately small: a signed session cookie and a staff list. No password reset, no
registration, no roles. A real clinic authenticates against NHS smartcards or the
practice's existing directory, and that is an integration, not a feature I should
invent.
"""
from __future__ import annotations

import hashlib
import hmac
import os

from fastapi import Depends, HTTPException, Request

# Demo accounts. In production this is the practice's own directory — never a
# dictionary in source control.
#
# The password comes from the environment so the deployed instance can use a real
# one. It matters because that deployment holds an API key with a hard spending
# limit and no replacement: a guessable password on a public URL is a way for a
# stranger to spend someone else's money.
_PASSWORD = os.environ.get("STAFF_PASSWORD", "clinic123")
_DIGEST = hashlib.sha256(_PASSWORD.encode()).hexdigest()

STAFF: dict[str, tuple[str, str]] = {
    "reception": ("Reception Desk", _DIGEST),
    "ansh": ("Ansh Chordiya", _DIGEST),
}

SESSION_KEY = "staff"


def verify(username: str, password: str) -> str | None:
    """Return the display name, or None. Constant-time compare on the digest."""
    record = STAFF.get(username.strip().lower())
    if record is None:
        return None
    display, expected = record
    given = hashlib.sha256(password.encode()).hexdigest()
    return display if hmac.compare_digest(given, expected) else None


def current_staff(request: Request) -> str | None:
    return request.session.get(SESSION_KEY)


def require_staff(request: Request) -> str:
    """Dependency for anything that changes state."""
    staff = current_staff(request)
    if not staff:
        raise HTTPException(status_code=401, detail="sign in required")
    return staff


StaffDep = Depends(require_staff)

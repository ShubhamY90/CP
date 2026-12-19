"""Role management. A role lives only in the user's Firebase custom claims, set with the Admin SDK.

The browser can write its own users/{uid} profile doc, so the backend never reads a role from it.
After a change the user's next ID token carries the new role (the frontend refreshes the token on load;
a user who is signed in sees the change after the token refresh, at most an hour later, or on next sign-in).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

VALID_ROLES = ("farmer", "insurer", "auditor", "admin")


def set_role(uid: str, role: str, *, by_uid: Optional[str] = None, auth: Any = None, db: Any = None) -> dict[str, Any]:
    """Set a user's role claim, keeping their other claims, and record who changed it."""
    if role not in VALID_ROLES:
        raise ValueError(f"role must be one of {', '.join(VALID_ROLES)}")
    if auth is None:
        from firebase_admin import auth as auth  # noqa: PLW0127
    user = auth.get_user(uid)
    before = (user.custom_claims or {}).get("role", "farmer")
    auth.set_custom_user_claims(uid, {**(user.custom_claims or {}), "role": role})
    entry = {"uid": uid, "email": user.email, "from": before, "to": role, "by": by_uid or "script",
             "at": datetime.now(timezone.utc).isoformat()}
    if db is not None:
        db.collection("role_changes").add(entry)
    return entry

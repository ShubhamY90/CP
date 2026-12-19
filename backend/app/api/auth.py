"""Authentication endpoints - Firebase only."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.schemas.auth import UserOut
from app.core.deps import require_role
from app.core.firebase_auth import get_current_user, FirebaseUser, db as firebase_db
from app.models.user import UserRole
from app.services import roles

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/me", response_model=UserOut)
async def me(current_user: FirebaseUser = Depends(get_current_user)):
    """Get current authenticated user from Firebase token."""
    return UserOut(
        id=current_user.uid,
        email=current_user.email,
        full_name=current_user.full_name,
        role=current_user.role,
        is_active=current_user.is_active,
    )


class RoleIn(BaseModel):
    role: Literal["farmer", "insurer", "auditor", "admin"]


@router.post("/users/{uid}/role")
async def set_user_role(uid: str, body: RoleIn, current_user: FirebaseUser = Depends(require_role(UserRole.admin))):
    """Admin only: change a user's role. Sign-up always makes a farmer; this is the only way up."""
    if uid == current_user.uid and body.role != "admin":
        raise HTTPException(status_code=409, detail="You can't remove your own admin role.")
    from firebase_admin import auth as fb_auth
    try:
        return roles.set_role(uid, body.role, by_uid=current_user.uid, auth=fb_auth, db=firebase_db)
    except fb_auth.UserNotFoundError:
        raise HTTPException(status_code=404, detail="No user with that id")

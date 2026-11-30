"""Auth: signed bearer tokens from local sign-in (interim). AUTH_MODE=dev also trusts X-Dev-User (tests only). Enterprise SSO plugs in here later."""
from .security import read_claims
from typing import Optional
from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session
from .models import AppUser, OpCo, UserOpCoAccess


def get_db(request: Request):
    sf = getattr(request.state, "session_factory", None)  # set by the tenant middleware from the signed organisation claim
    if sf is None:
        raise HTTPException(401, "Sign in required")
    db = sf()
    try:
        yield db
    finally:
        db.close()


def current_user(request: Request, x_dev_user: Optional[str] = Header(None), authorization: Optional[str] = Header(None), db: Session = Depends(get_db)) -> AppUser:
    st, user = request.app.state.settings, None
    if authorization and authorization.lower().startswith("bearer "):
        c = read_claims(st.secret_key, authorization[7:])
        if c and c.get("o") == getattr(request.state, "org", None):
            if c.get("s"):  # support session (writes are already refused in the request middleware); not a stored user
                user = AppUser(id=0, email=c["e"], display_name="Platform support (read-only)", role="Administrator", is_active=True, is_category_manager=False) if request.app.state.registry.platform_admin_get(c["e"]) else None
            else:
                user = db.scalar(select(AppUser).where(AppUser.email == c["e"]))
    elif st.auth_mode == "dev" and x_dev_user:
        user = db.scalar(select(AppUser).where(AppUser.email == x_dev_user))
    elif st.auth_mode == "entra":
        raise HTTPException(501, "Enterprise authentication not implemented yet")
    if not user or not user.is_active:
        raise HTTPException(401, "Sign in required")
    return user


def require_roles(*roles):
    def dep(user: AppUser = Depends(current_user)) -> AppUser:
        if user.role not in roles:
            raise HTTPException(403, f"Your role ({user.role}) is not allowed to do this")
        return user
    return dep


def visible_opco_ids(user: AppUser, db: Session, settings) -> Optional[set]:
    """None = unrestricted; otherwise the set of OpCo ids the user may see."""
    if user.role in settings.all_opco_roles:
        return None
    ids = set(db.scalars(select(UserOpCoAccess.opco_id).where(UserOpCoAccess.user_id == user.id)))
    if ids and "ALL" in {o.code for o in db.scalars(select(OpCo).where(OpCo.id.in_(ids)))}:
        return None  # group-level assignment
    return ids

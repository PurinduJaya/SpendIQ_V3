"""Sign-in and user administration (interim local accounts)."""
import time
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from .audit import audit
from .auth import current_user, get_db, require_roles
from .entitlements import within
from .org_api import valid_opcos
from .models import ROLES, AppUser, OpCo, UserOpCoAccess
from .security import hash_password, make_token, verify_password

router = APIRouter(prefix="/api")
FAILS = {}  # email -> (count, first_ts): five failures in 15 minutes pauses sign-in for that account


class Login(BaseModel):
    email: str
    password: str


class NewUser(BaseModel):
    email: str
    name: str
    role: str
    password: str
    opcos: List[str] = []
    category_manager: bool = False
    cm_l1: List[str] = []


class UserPatch(BaseModel):
    role: Optional[str] = None
    is_active: Optional[bool] = None
    opcos: Optional[List[str]] = None
    password: Optional[str] = None
    category_manager: Optional[bool] = None
    cm_l1: Optional[List[str]] = None


class PwChange(BaseModel):
    current: str
    new: str


def _view(db, u):
    ids = db.scalars(select(UserOpCoAccess.opco_id).where(UserOpCoAccess.user_id == u.id)).all()
    codes = [o.code for o in db.scalars(select(OpCo).where(OpCo.id.in_(ids)))] if ids else []
    return {"id": u.id, "email": u.email, "name": u.display_name, "role": u.role, "is_active": u.is_active, "opcos": sorted(codes), "category_manager": bool(u.is_category_manager), "cm_l1": [x for x in (u.cm_l1 or "").split(",") if x]}


def _set_opcos(db, user, codes):
    codes = {c.strip().upper() for c in codes if c.strip()}
    bad = [c for c in codes if c != "ALL" and c not in valid_opcos(db)]
    if bad:
        raise HTTPException(422, "Unknown OpCo codes: " + ", ".join(bad) + ". Add them under Organisation first, or use ALL.")
    db.execute(delete(UserOpCoAccess).where(UserOpCoAccess.user_id == user.id))
    for c in codes:
        o = db.scalar(select(OpCo).where(OpCo.code == c)) or OpCo(code=c, name=c)
        db.add(o)
        db.flush()
        db.add(UserOpCoAccess(user_id=user.id, opco_id=o.id))


def st_exists(request, email):
    return bool(request.app.state.registry.org_for(email))


def _strong(pw):
    if len(pw) < 10:
        raise HTTPException(422, "Password must be at least 10 characters")


@router.post("/auth/login")
def login(body: Login, request: Request):
    email, now = body.email.strip().lower(), time.time()
    n, t0 = FAILS.get(email, (0, now))
    if n >= 5 and now - t0 < 900:
        raise HTTPException(429, "Too many attempts; try again in a few minutes")
    st = request.app.state
    slug = st.registry.org_for(email)  # which organisation this e-mail belongs to
    t = st.tenants.get(slug) if slug else None
    u = view = None
    if t:
        with t.session_factory() as db:
            u = db.scalar(select(AppUser).where(AppUser.email == email))
            if u and u.is_active and u.password_hash and verify_password(body.password, u.password_hash):
                audit(db, u.email, "login", "app_user", u.id)
                db.commit()
                view = _view(db, u)
            else:
                u = None
    if not u:
        FAILS[email] = (n + 1, t0) if now - t0 < 900 else (1, now)
        raise HTTPException(401, "Invalid email or password")
    FAILS.pop(email, None)
    return {"token": make_token(st.settings.secret_key, email, org=slug), "user": view, "org": {"name": t.org["name"], "kind": t.org["kind"], "plan": t.org["plan"]}}


@router.post("/auth/change-password")
def change_password(body: PwChange, user: AppUser = Depends(current_user), db: Session = Depends(get_db)):
    if not (user.password_hash and verify_password(body.current, user.password_hash)):
        raise HTTPException(401, "Current password is wrong")
    _strong(body.new)
    user.password_hash = hash_password(body.new)
    audit(db, user.email, "change_password", "app_user", user.id)
    db.commit()
    return {"changed": True}


@router.get("/admin/users")
def users(user=Depends(require_roles("Administrator")), db: Session = Depends(get_db)):
    return [_view(db, u) for u in db.scalars(select(AppUser).order_by(AppUser.email))]


@router.post("/admin/users", status_code=201)
def create_user(body: NewUser, request: Request, user=Depends(require_roles("Administrator")), db: Session = Depends(get_db)):
    if not within(request.state.tenant.org["plan"], "users", db.scalar(select(func.count(AppUser.id)))):
        raise HTTPException(402, "Your plan's limit on users has been reached")
    if st_exists(request, body.email):
        raise HTTPException(409, "That e-mail is already registered")
    email = body.email.strip().lower()
    if body.role not in ROLES:
        raise HTTPException(422, "Unknown role")
    _strong(body.password)
    if body.role != "Administrator" and not [c for c in body.opcos if c.strip()]:
        raise HTTPException(422, "Assign at least one OpCo code, or ALL for group-level access")
    if db.scalar(select(AppUser).where(AppUser.email == email)):
        raise HTTPException(409, "User exists")
    u = AppUser(email=email, display_name=body.name.strip() or email, role=body.role, password_hash=hash_password(body.password),
               is_category_manager=body.category_manager, cm_l1=",".join(x.strip() for x in body.cm_l1 if x.strip()))
    request.app.state.registry.add_account(email, request.state.org)  # an e-mail belongs to exactly one organisation
    db.add(u)
    db.flush()
    _set_opcos(db, u, body.opcos)
    audit(db, user.email, "create_user", "app_user", u.id, after={"email": email, "role": body.role, "opcos": body.opcos})
    db.commit()
    return _view(db, u)


@router.put("/admin/users/{uid}")
def update_user(uid: int, body: UserPatch, user=Depends(require_roles("Administrator")), db: Session = Depends(get_db)):
    u = db.get(AppUser, uid)
    if not u:
        raise HTTPException(404, "No such user")
    before = _view(db, u)
    if body.role:
        if body.role not in ROLES:
            raise HTTPException(422, "Unknown role")
        u.role = body.role
    if body.is_active is not None:
        u.is_active = body.is_active
    if body.category_manager is not None:
        u.is_category_manager = body.category_manager
    if body.cm_l1 is not None:
        u.cm_l1 = ",".join(x.strip() for x in body.cm_l1 if x.strip())
    if body.password:
        _strong(body.password)
        u.password_hash = hash_password(body.password)
    if body.opcos is not None:
        _set_opcos(db, u, body.opcos)
    audit(db, user.email, "update_user", "app_user", uid, before=before, after={k: v for k, v in body.model_dump().items() if k != "password" and v is not None})
    db.commit()
    return _view(db, u)

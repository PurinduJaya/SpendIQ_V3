"""Asking for an account, setting the first password from a one-time link, and the organisation's own account page. The platform owner creates every organisation (see platform_api.py)."""
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from . import platform_ops as ops
from .auth import require_roles
from .entitlements import PLANS, features
from .models import AppUser, OrgUnit
from .web import run

router = APIRouter(prefix="/api")


class Signup(BaseModel):
    organisation: str
    kind: str = "company"
    name: str
    email: str
    message: str = ""


class Setup(BaseModel):
    code: str
    password: str


@router.post("/signup", status_code=202)
def signup(body: Signup, request: Request):
    """Records a REQUEST for an account. Nothing is created until the platform owner approves it; the visitor sees the same reply whoever they are."""
    run(ops.submit_request, request.app.state, body.organisation, body.kind, body.name, body.email, body.message, request.client.host if request.client else "?")
    return {"received": True, "message": "Thank you. Your request has been received. Once it is approved you will get a one-time link to choose your password."}


@router.post("/setup")
def setup(body: Setup, request: Request):
    """The first Administrator of an approved organisation chooses a password from the one-time link, and is signed in."""
    return run(ops.complete_setup, request.app.state, body.code, body.password, request.client.host if request.client else "?")


@router.get("/account")
def account(request: Request, user=Depends(require_roles("Administrator"))):
    t = request.state.tenant
    with t.session_factory() as db:
        users = db.scalar(select(func.count(AppUser.id)))
        entities = db.scalar(select(func.count(OrgUnit.id)).where(OrgUnit.level == "opco"))
    p = PLANS.get(t.org["plan"], PLANS["trial"])
    return {"organisation": t.org["name"], "kind": t.org["kind"], "plan": t.org["plan"], "plan_label": p["label"], "features": features(t.org["plan"]),
            "limits": p["limits"], "usage": {"users": users, "entities": entities}}

"""The platform owner's API: customers, sign-up requests, organisation structure, plans, locked-out administrators and audited read-only support access.
Only the owner's own sign-in works here. A customer's token names its own organisation, never the platform, so no customer has any route to this."""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from . import platform_ops as ops
from .security import read_claims
from .web import run

router = APIRouter(prefix="/api/platform")


def _owner(request: Request):
    st = request.app.state
    c = read_claims(st.settings.secret_key, (request.headers.get("authorization") or "")[7:])
    if not c or c.get("o") != "_platform" or c.get("s") or not st.registry.platform_admin_get(c["e"]):
        raise HTTPException(401, "Owner sign-in required")
    return c["e"]


def _ip(request):
    return request.client.host if request.client else "?"


class Login(BaseModel):
    email: str
    password: str
    code: str = ""


class Code(BaseModel):
    code: str


class Entity(BaseModel):
    code: str
    name: str


class EntityPatch(BaseModel):
    name: Optional[str] = None
    active: Optional[bool] = None


class Entities(BaseModel):
    entities: List[Entity]


class Approve(BaseModel):
    plan: str = ""
    organisation: str = ""   # the owner may correct the name when approving
    code: str = ""           # the organisation's own code; made from the name if left empty
    entities: List[Entity] = []
    note: str = ""


class Decline(BaseModel):
    note: str = ""


class NewOrg(BaseModel):
    organisation: str
    code: str = ""
    kind: str = "company"
    name: str
    email: str
    plan: str = "trial"
    entities: List[Entity] = []


class OrgChange(BaseModel):
    plan: str = ""
    status: str = ""


class OrgEdit(BaseModel):
    code: Optional[str] = None
    name: Optional[str] = None


class Reset(BaseModel):
    email: str


class Support(BaseModel):
    reason: str


@router.post("/login")
def login(body: Login, request: Request):
    return run(ops.owner_login, request.app.state, body.email, body.password, body.code, _ip(request))


@router.get("/me")
def me(request: Request, who=Depends(_owner)):
    m = request.app.state.registry.mfa_get(who)
    return {"email": who, "two_step": bool(m and m[1])}


@router.post("/two-step/start")
def two_step_start(request: Request, who=Depends(_owner)):
    return run(ops.two_step_start, request.app.state, who)


@router.post("/two-step/confirm")
def two_step_confirm(body: Code, request: Request, who=Depends(_owner)):
    return run(ops.two_step_confirm, request.app.state, who, body.code)


@router.get("/requests")
def requests(request: Request, status: str = "pending", who=Depends(_owner)):
    return request.app.state.registry.request_list(status or None)


@router.post("/requests/{rid}/approve", status_code=201)
def approve(rid: str, body: Approve, request: Request, who=Depends(_owner)):
    return run(ops.approve_request, request.app.state, who, rid, body.plan, [e.model_dump() for e in body.entities], body.note, str(request.base_url), body.organisation, body.code)


@router.post("/requests/{rid}/decline")
def decline(rid: str, body: Decline, request: Request, who=Depends(_owner)):
    run(ops.decline_request, request.app.state, who, rid, body.note)
    return {"declined": rid}


@router.get("/orgs")
def orgs(request: Request, who=Depends(_owner)):
    """Name, type, plan, status and the number of users and entities. Business data is reachable only through an audited support session."""
    return ops.list_customers(request.app.state)


@router.post("/orgs", status_code=201)
def create_org(body: NewOrg, request: Request, who=Depends(_owner)):
    return run(ops.create_customer, request.app.state, who, body.organisation, body.kind, body.name, body.email, body.plan, [e.model_dump() for e in body.entities], str(request.base_url), body.code)


@router.put("/orgs/{slug}/organisation")
def edit_organisation(slug: str, body: OrgEdit, request: Request, who=Depends(_owner)):
    """The organisation's own code and name (its top row in the structure). Editable at any time by the owner only."""
    return run(ops.edit_organisation, request.app.state, who, slug, body.code, body.name)


@router.put("/orgs/{slug}")
def change_org(slug: str, body: OrgChange, request: Request, who=Depends(_owner)):
    return run(ops.change_customer, request.app.state, who, slug, body.plan, body.status)


@router.delete("/orgs/{slug}")
def delete_org(slug: str, confirm: str, request: Request, who=Depends(_owner)):
    return run(ops.delete_customer, request.app.state, who, slug, confirm)


@router.get("/orgs/{slug}/entities")
def entities(slug: str, request: Request, who=Depends(_owner)):
    return run(ops.customer_entities, request.app.state, slug)


@router.post("/orgs/{slug}/entities", status_code=201)
def add_entity(slug: str, body: Entity, request: Request, who=Depends(_owner)):
    return run(ops.add_entity, request.app.state, who, slug, body.code, body.name)


@router.post("/orgs/{slug}/entities/bulk", status_code=201)
def add_entities(slug: str, body: Entities, request: Request, who=Depends(_owner)):
    return run(ops.add_entities, request.app.state, who, slug, [e.model_dump() for e in body.entities])


@router.put("/orgs/{slug}/entities/{code}")
def edit_entity(slug: str, code: str, body: EntityPatch, request: Request, who=Depends(_owner)):
    return run(ops.edit_entity, request.app.state, who, slug, code, body.name, body.active)


@router.post("/orgs/{slug}/admin-reset")
def admin_reset(slug: str, body: Reset, request: Request, who=Depends(_owner)):
    return run(ops.reset_administrator, request.app.state, who, slug, body.email, str(request.base_url))


@router.post("/orgs/{slug}/support-session")
def support_session(slug: str, body: Support, request: Request, who=Depends(_owner)):
    return run(ops.start_support, request.app.state, who, slug, body.reason)


@router.get("/audit")
def audit_log(request: Request, limit: int = 200, who=Depends(_owner)):
    return request.app.state.registry.platform_audit_list(limit)

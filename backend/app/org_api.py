"""Organisation hierarchy (Ooredoo > operating entities) and ERP connections (for example on-premises Oracle systems pushing data through the API)."""
import hashlib
import json
import re
import secrets
from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from .audit import audit
from .auth import current_user, get_db, require_roles
from .engine.adapters import ADAPTERS, adapt, missing_required
from .engine.ingest import from_json
from .engine.schemas import SCHEMAS
from .entitlements import within
from .models import ErpSource, OrgUnit
from .tenancy import make_api_key

router = APIRouter(prefix="/api")
from .structure import ENTITIES, ROOT, change_entity, create_entity, list_entities, seed_org, valid_opcos  # noqa: F401  (still importable from here)
from .web import run
from .translation_api import after_load


def owner_only(request):
    """When a platform owner hosts many customers, only the owner sets up the organisation structure."""
    if request.app.state.settings.platform:
        raise HTTPException(403, "The organisation structure is set up by the platform owner. Ask them to add or change entities.")


class OrgIn(BaseModel):
    code: str
    name: str


class OrgPatch(BaseModel):
    name: Optional[str] = None
    active: Optional[bool] = None


class ErpIn(BaseModel):
    name: str
    opco_codes: List[str]
    system_type: str = "standard"
    opco_map: dict = {}
    field_map: dict = {}


class Preview(BaseModel):
    system_type: str
    rows: List[dict]
    opco_map: dict = {}
    field_map: dict = {}
    default_opco: Optional[str] = None


class Push(BaseModel):
    period: Optional[str] = None
    rows: List[dict]


@router.get("/org")
def org(user=Depends(current_user), db: Session = Depends(get_db)):
    return list_entities(db)


@router.post("/org", status_code=201)
def add_org(body: OrgIn, request: Request, user=Depends(require_roles("Administrator")), db: Session = Depends(get_db)):
    owner_only(request)
    return {"code": run(create_entity, db, user.email, body.code, body.name, request.state.tenant.org["plan"])}


@router.put("/org/{code}")
def edit_org(code: str, body: OrgPatch, request: Request, user=Depends(require_roles("Administrator")), db: Session = Depends(get_db)):
    owner_only(request)
    return run(change_entity, db, user.email, code, body.name, body.active)


def _erp_view(s):
    return {"id": s.id, "name": s.name, "system_type": ADAPTERS.get(s.system_type, {}).get("label", s.system_type), "opco_map": json.loads(s.opco_map or "{}"), "opco_codes": s.opco_codes.split(","), "active": s.active, "last_load_at": s.last_load_at.isoformat() if s.last_load_at else None}


@router.get("/admin/erp-sources")
def erp_list(user=Depends(require_roles("Administrator")), db: Session = Depends(get_db)):
    return [_erp_view(s) for s in db.scalars(select(ErpSource).order_by(ErpSource.name))]


@router.post("/admin/erp-sources", status_code=201)
def erp_create(body: ErpIn, request: Request, user=Depends(require_roles("Administrator")), db: Session = Depends(get_db)):
    codes = sorted({c.strip().upper() for c in body.opco_codes if c.strip()})
    bad = [c for c in codes if c not in valid_opcos(db)]
    if not codes or bad:
        raise HTTPException(422, "Unknown OpCo codes: " + ", ".join(bad) if bad else "Give at least one OpCo code")
    if body.system_type not in ADAPTERS:
        raise HTTPException(422, "ERP type must be one of: " + ", ".join(ADAPTERS))
    om = {str(k).strip().upper(): str(v).strip().upper() for k, v in body.opco_map.items()}
    if [v for v in om.values() if v not in codes]:
        raise HTTPException(422, "The organisation map may only point to this connection's OpCo codes")
    if db.scalar(select(ErpSource).where(ErpSource.name == body.name.strip())):
        raise HTTPException(409, "A connection with this name exists")
    key = make_api_key(request.state.org)  # the key names its organisation, so the integration endpoint routes to the right store
    s = ErpSource(name=body.name.strip(), system_type=body.system_type, opco_codes=",".join(codes), opco_map=json.dumps(om), field_map=json.dumps(body.field_map), api_key_hash=hashlib.sha256(key.encode()).hexdigest())
    db.add(s)
    db.flush()
    audit(db, user.email, "create_erp_source", "erp_source", s.id, after={"name": s.name, "opcos": codes})
    db.commit()
    return {**_erp_view(s), "api_key": key, "note": "Copy the key now; it is shown only once."}


@router.put("/admin/erp-sources/{sid}")
def erp_toggle(sid: int, active: bool, user=Depends(require_roles("Administrator")), db: Session = Depends(get_db)):
    s = db.get(ErpSource, sid)
    if not s:
        raise HTTPException(404, "No such connection")
    s.active = active
    audit(db, user.email, "erp_source_active", "erp_source", sid, after={"active": active})
    db.commit()
    return _erp_view(s)


@router.post("/integration/load/{table}")
def integration_load(table: str, body: Push, request: Request, x_api_key: Optional[str] = Header(None), db: Session = Depends(get_db)):
    """Push endpoint for ERP integrations. Same fixed schemas, same cumulative monthly rules, limited to the OpCos the connection is registered for."""
    s = db.scalar(select(ErpSource).where(ErpSource.api_key_hash == hashlib.sha256((x_api_key or "").encode()).hexdigest(), ErpSource.active == True)) if x_api_key else None  # noqa: E712
    if not s:
        raise HTTPException(401, "Invalid or inactive API key")
    if table not in SCHEMAS:
        raise HTTPException(404, "Unknown table")
    if body.period and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", body.period):
        raise HTTPException(422, "period must be YYYY-MM")
    codes = s.opco_codes.split(",")
    try:
        rows, issues = adapt(s.system_type, table, body.rows, json.loads(s.opco_map or "{}"), codes[0] if len(codes) == 1 else None, json.loads(s.field_map or "{}"))
    except ValueError as e:
        raise HTTPException(422, str(e))
    if not rows:
        raise HTTPException(422, {"detail": "No usable rows", "issues": issues})
    res, data = from_json(table, rows)
    res["issues"] += issues
    if res["status"] == "validated":
        mine = set(s.opco_codes.split(","))
        if "opco_code" in SCHEMAS[table].cols:
            used = {r["opco_code"].strip().upper() for r in res["rows"]}
            if "" in used or used - mine:
                raise HTTPException(403, "Rows for OpCos this connection may not send: " + ", ".join(sorted(used - mine)) if used - mine else "Every row must name its OpCo")
        else:
            raise HTTPException(403, "Shared reference tables are loaded by an Administrator, not by an ERP connection")
    out = request.state.repo.save_upload(res, data, "erp:" + s.name, body.period)
    after_load(request, table)
    s.last_load_at = datetime.now(timezone.utc)
    db.commit()
    return out


@router.get("/integration/adapters")
def adapters(user=Depends(require_roles("Administrator"))):
    return [{"key": k, "label": v["label"], "tables": v["tables"] if k != "standard" else ["any table"], "note": v["note"]} for k, v in ADAPTERS.items()]


@router.post("/integration/preview/{table}")
def preview(table: str, body: Preview, user=Depends(require_roles("Administrator"))):
    """Dry run: shows what an adapter would produce from sample ERP rows. Nothing is loaded."""
    if table not in SCHEMAS:
        raise HTTPException(404, "Unknown table")
    try:
        rows, issues = adapt(body.system_type, table, body.rows, body.opco_map, (body.default_opco or None), body.field_map)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"mapped_sample": rows[:5], "rows_ok": len(rows), "issues": issues, "required_columns_all_empty": missing_required(table, rows)}

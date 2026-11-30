"""Data endpoints backed by the persistent repository; analytics are scoped to the user's OpCo access."""
import re
from pydantic import BaseModel
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session
from .auth import current_user, get_db, require_roles, visible_opco_ids
from .engine import kpis, matching, quality
from .engine.ingest import ingest
from .engine.schemas import SCHEMAS
from .engine.classify import MODEL, compare, l1_before_after
from .engine.harmonize import build, price_variation
from .engine.opportunities import find as find_opportunities
from .engine.gate import reporting
from .entitlements import allowed as plan_allows, features
from .engine.pipeline import analyze
from .engine.translate import browse, browse_csv, enrich as add_english
from .translation_api import after_load
from .review_sync import sync as review_sync
from .engine.uiview import payload
from .engine.scope import mask_groups, mask_price, scope
from .engine.standardize import FX, standardize
from .models import ConfigEntry, OpCo, OrgUnit
from .org_api import valid_opcos
from .structure import root_row

router = APIRouter(prefix="/api/data")
LOADERS = ("Administrator", "OpCoDataSteward")  # reviewers can do everything else but cannot load


def _codes(request, user, db):
    ids = visible_opco_ids(user, db, request.app.state.settings)
    return None if ids is None else {o.code.upper() for o in db.scalars(select(OpCo).where(OpCo.id.in_(ids)))}


def _mats(request):
    """Material master with English columns, so unified materials are matched and named in English."""
    repo = request.state.repo
    return add_english({"material": repo.rows("material")}, repo)["material"]


def _prepared(request, user, db):
    repo = request.state.repo
    raw = {n: repo.rows(n) for n in SCHEMAS}
    fx, allowed = FX(raw["fx"]), _codes(request, user, db)
    return raw, fx, allowed


@router.get("/rows/{name}")
def rows(name: str, request: Request, q: str = "", limit: int = 100, offset: int = 0, format: str = "json", user=Depends(current_user), db: Session = Depends(get_db)):
    """Browse or download any table with its English columns beside the original text. You see only the entities assigned to you."""
    if name not in SCHEMAS:
        raise HTTPException(404, "Unknown table")
    repo = request.state.repo
    data, allowed = add_english({name: repo.rows(name)}, repo)[name], _codes(request, user, db)
    if allowed is not None and "opco_code" in SCHEMAS[name].cols and name != "opco":
        data = [r for r in data if r["opco_code"].strip().upper() in allowed]
    if format == "csv":
        return Response(browse_csv(data, name, q), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}_with_english.csv"'})
    return browse(data, name, q, min(max(limit, 1), 1000), max(offset, 0))


@router.get("/schemas")
def schemas(user=Depends(current_user)):
    return [{"name": s.name, "label": s.label, "key": s.key, "columns": s.cols, "required": s.required} for s in SCHEMAS.values()]


@router.post("/upload/{name}")
async def upload(name: str, file: UploadFile, request: Request, period: str = Form(None), replace: str = Form(None), user=Depends(require_roles(*LOADERS)), db: Session = Depends(get_db)):
    """Monthly, cumulative load: new keys are added, re-uploaded keys overwrite, nothing is deleted. Stewards load only their own OpCos."""
    if name not in SCHEMAS:
        raise HTTPException(404, "Unknown table")
    if period and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period):
        raise HTTPException(422, "period must be YYYY-MM")
    data = await file.read()
    res, allowed = ingest(name, data, file.filename), _codes(request, user, db)
    if res["status"] == "validated" and "opco_code" in SCHEMAS[name].cols and name != "opco":
        unknown = {r["opco_code"].strip().upper() for r in res["rows"]} - valid_opcos(db) - {""}
        if unknown:
            raise HTTPException(422, "Unknown OpCo codes in the file: " + ", ".join(sorted(unknown)) + ". Add them under Organisation first.")
    if allowed is not None and res["status"] == "validated":
        if "opco_code" not in SCHEMAS[name].cols:
            raise HTTPException(403, "Shared reference tables can only be loaded by an Administrator or a group-level steward")
        used = {r["opco_code"].strip().upper() for r in res["rows"]}
        if "" in used or used - allowed:
            raise HTTPException(403, "This file has rows for OpCos you may not load (or rows with no OpCo): " + ", ".join(sorted(used - allowed)) if used - allowed else "Every row must name its OpCo")
    out = request.state.repo.save_upload(res, data, user.email, period, allow_replace=(user.role == "Administrator" and replace == "true"))
    after_load(request, name)
    return out


@router.get("/status")
def status(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    allowed, repo = _codes(request, user, db), request.state.repo
    bo = repo.by_opco()
    return [{**s, "by_opco": {o: n for o, n in bo.get(s["dataset"], {}).items() if allowed is None or o in allowed}} for s in repo.status()]


@router.get("/versions")
def versions(request: Request, dataset: str = None, user=Depends(current_user)):
    return request.state.repo.versions(dataset)


@router.get("/history/{dataset}/{key}")
def history(dataset: str, key: str, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    """Every value a record has had across loads. Key = OPCO|document|line, e.g. QAT|PO100|1."""
    allowed = _codes(request, user, db)
    if allowed is not None and key.split("|")[0].upper() not in allowed:
        raise HTTPException(403, "That record belongs to another OpCo")
    return request.state.repo.row_history(dataset, key)


@router.get("/quality")
def dq(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    raw, fx, allowed = _prepared(request, user, db)
    tax = {r["l4_code"].strip().upper() for r in raw["taxonomy"]} or None
    out = []
    sup = {(r["opco_code"].strip().upper(), r["supplier_id"].strip().upper()) for r in raw["supplier"]} or None
    items = {(r["opco_code"].strip().upper(), r[f].strip().upper()) for t, f in (("material", "material_id"), ("service", "service_id")) for r in raw[t]} or None
    for n in ("po", "invoice"):
        std = standardize(n, raw[n], fx)
        keep = [(r, s) for r, s in zip(raw[n], std) if allowed is None or s["opco"] in allowed]
        out += quality.run(n, [k[0] for k in keep], [k[1] for k in keep], tax, suppliers=sup, materials=items)
    return out


@router.get("/kpis")
def get_kpis(request: Request, date_from: str = None, date_to: str = None, user=Depends(current_user), db: Session = Depends(get_db)):
    raw, fx, allowed = _prepared(request, user, db)
    if not raw["po"] or not raw["invoice"]:
        raise HTTPException(409, "Load the PO and Invoice reports first")
    inwin = lambda r: (not date_from or (r["date"] or "") >= date_from) and (not date_to or (r["date"] or "9") <= date_to)
    po, inv = ([r for r in scope(standardize(n, raw[n], fx), allowed) if inwin(r)] for n in ("po", "invoice"))
    tax = {r["l4_code"].strip().upper(): {"addressable": True, "non-addressable": False}.get(r["addressability"].strip().lower())
           for r in raw["taxonomy"]}
    return kpis.compute(inv, matching.match(po, inv), tax, fx.base)


@router.get("/audit")
def audit(request: Request, user=Depends(require_roles("Administrator"))):
    return request.state.repo.audit_events()


def _analysis(request):
    """Load layer: everything loaded and AI-enriched. New or changed enrichment is turned into review items and category managers are notified."""
    st, repo = request.state.tenant, request.state.repo
    sig = repo.signature()
    if getattr(st, "_an_sig", None) != sig:
        a = analyze({n: repo.rows(n) for n in SCHEMAS}, decisions=repo.decisions(), frozen=repo.class_frozen(), cache=repo)
        repo.class_store(a["class_stats"], a["class_fresh"], "load", "system", MODEL)  # newly seen or changed lines are classified once and then kept
        with st.session_factory() as db:
            review_sync(st.settings, db, repo, a)
        sm, ks = repo.rv_status_map(), repo.rv_key_status()
        acc = lambda p: {k[len(p):] for k, v in ks.items() if k.startswith(p) and v == "accepted"}
        st._an_val = a
        st._rep_val = reporting(a, {k for k, v in sm.items() if v == "accepted"}, acc("sup|"), acc("mat|"))
        st._an_sig = repo.signature()
    return st._an_val


def _report(request):
    """Reporting layer: only what category managers have accepted. All analysis, AI strategy and root-cause views read this."""
    _analysis(request)
    return request.state.tenant._rep_val


def _shared(db, key):
    c = db.get(ConfigEntry, "policy." + key)
    return True if not c else bool(c.value.get("v"))


@router.get("/analytics/classification")
def classification(request: Request, kind: str = "invoice", user=Depends(current_user), db: Session = Depends(get_db)):
    """AI vs internal classification: coverage, match %, deviations, and L1 spend before vs after AI. Scoped to the user's OpCos."""
    a, allowed = _report(request), _codes(request, user, db)
    if kind not in ("po", "invoice"):
        raise HTTPException(422, "kind must be po or invoice")
    keep = [i for i, x in enumerate(a[kind]) if allowed is None or x["opco"] in allowed]
    lines, res = [a[kind][i] for i in keep], [a["res_" + kind][i] for i in keep]
    return {**compare(lines, res, a["tax"]), "l1_before_after": l1_before_after(lines, res, a["tax"]), "model": "rules-v1"}


@router.get("/analytics/harmonization")
def harmonization(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    a, allowed, raw_m = _report(request), _codes(request, user, db), None
    if allowed is not None and not _shared(db, "share_harmonization"):
        L = [("po", x) for x in a["po"] if x["opco"] in allowed] + [("invoice", x) for x in a["invoice"] if x["opco"] in allowed]
        return build(L, _mats(request))
    return mask_groups(a["groups"], allowed)


@router.get("/analytics/price")
def price(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    a, allowed = _report(request), _codes(request, user, db)
    if allowed is not None and not _shared(db, "share_price"):
        po = [x for x in a["po"] if x["opco"] in allowed]
        g = build([("po", x) for x in po], _mats(request))
        return price_variation(g, {("po", x["key"]): x for x in po})
    return mask_price(a["price"], allowed)


def _pending(repo, allowed):
    it = [i for i in repo.rv_items("pending", opco_in=allowed) if i["kind"].endswith("classification")]
    return {"items": len(it), "lines": sum(i["lines"] for i in it), "spend": sum(i["spend"] for i in it)}


def _groups(request, a, allowed, db):
    if allowed is None:
        return a["groups"]
    if _shared(db, "share_harmonization"):
        return mask_groups(a["groups"], allowed)
    L = [("po", x) for x in a["po"] if x["opco"] in allowed] + [("invoice", x) for x in a["invoice"] if x["opco"] in allowed]
    return build(L, _mats(request))


@router.get("/analytics/lines")
def ui_lines(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    """Everything the dashboards need, already scoped and masked for this user."""
    a, allowed, repo = _report(request), _codes(request, user, db), request.state.repo
    if not (_analysis(request)["po"] or _analysis(request)["invoice"]):
        return {"loaded": False}
    p = payload(a, allowed, _groups(request, a, allowed, db), allowed is None or _shared(db, "share_price"))
    om = {o.code: o.name for o in db.scalars(select(OrgUnit))}
    top = root_row(db)  # the organisation's own code and name, set by the platform owner
    for o in p["opcos"]:
        o["name"] = om.get(o["code"], o["name"])
    if not plan_allows(request.state.tenant.org["plan"], "price_compliance"):  # data a plan does not include is not sent at all
        p["pb_multi"] = []
        for x in p["po"]:
            x["pb"] = None
    return {**p, "org": [{"code": c, "name": n} for c, n in om.items()], "org_root": {"code": top.code, "name": top.name} if top else None, "class_runs": repo.class_runs(5), "loaded": True, "me": {"name": user.display_name, "role": user.role, "email": user.email, "category_manager": bool(user.is_category_manager) or user.role == "Administrator",
                   "org": {"name": request.state.tenant.org["name"], "kind": request.state.tenant.org["kind"], "plan": request.state.tenant.org["plan"]}, "features": features(request.state.tenant.org["plan"])},
            "review": _pending(repo, allowed), "base": a["fx"].base,
            "allowed": None if allowed is None else sorted(allowed), "policy": {"harm": _shared(db, "share_harmonization"), "price": _shared(db, "share_price")},
            "status": repo.status(), "demo": any(v["is_demo"] for v in repo.versions() if v["dataset"] in ("po", "invoice"))}


class Decision(BaseModel):
    member_key: str
    anchor: str = ""
    decision: str
    note: str = ""


@router.post("/harmonization/decision")
def decide(body: Decision, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    """Accept / Reject a proposed match. Persisted, audited, and re-applied on every later monthly load."""
    if body.decision not in ("Accepted", "Rejected", "MoveTo", "Reopen"):
        raise HTTPException(422, "decision must be Accepted, Rejected, MoveTo (anchor = target part number) or Reopen")
    allowed = _codes(request, user, db)
    if allowed is not None and body.member_key.split("|")[0].upper() not in allowed:
        raise HTTPException(403, "You can only review records from your own OpCos")
    request.state.repo.decide(body.member_key, body.anchor, body.decision, user.email, body.note)
    return {"recorded": body.decision}


@router.get("/analytics/opportunities")
def opportunities(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    return find_opportunities(_report(request), _codes(request, user, db))


class RiskIn(BaseModel):
    supplier_id: str
    signal_type: str
    source: str
    published: str
    evidence: str
    impact: str
    interpretation: str = ""
    due_diligence: str


@router.post("/risk", status_code=201)
def add_risk(body: RiskIn, request: Request, user=Depends(current_user)):
    try:
        return {"id": request.state.repo.add_risk(body.model_dump(), user.email)}
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.post("/risk/{rid}/close")
def close_risk(rid: int, request: Request, user=Depends(current_user)):
    if not request.state.repo.close_risk(rid, user.email):
        raise HTTPException(404, "No such signal")
    return {"closed": rid}


@router.get("/risk")
def risk(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    """Open signals with descriptive spend exposure (scoped to the user's OpCos). Exposure is context, not a risk score."""
    a, allowed = _report(request), _codes(request, user, db)
    exp = {}
    for x in a["invoice"]:
        if (allowed is None or x["opco"] in allowed) and x["amount_base"] is not None:
            e = exp.setdefault(x.get("sup_u", x["supplier"]), {"spend": 0.0, "opcos": set(), "lines": 0})
            e["spend"] += x["amount_base"]
            e["opcos"].add(x["opco"])
            e["lines"] += 1
    none = {"spend": 0.0, "opcos": [], "lines": 0}
    return [{**s, "exposure": {**exp[s["supplier_id"]], "opcos": sorted(exp[s["supplier_id"]]["opcos"])} if s["supplier_id"] in exp else none}
            for s in request.state.repo.risks() if s["supplier_id"] in exp or allowed is None]


@router.get("/classification/runs")
def class_runs(request: Request, user=Depends(current_user)):
    """Each refresh records how many already-classified lines kept the same classification (target: 95% or more)."""
    return request.state.repo.class_runs()


@router.post("/classification/reclassify")
def reclassify(request: Request, user=Depends(require_roles("Administrator"))):
    """Deliberate full re-run by an Administrator. Changes are recorded with a stability figure; earlier results stay in the ledger."""
    st, repo = request.state.tenant, request.state.repo
    frozen = repo.class_frozen()
    a = analyze({n: repo.rows(n) for n in SCHEMAS}, decisions=repo.decisions(), frozen=frozen, force=True, cache=repo)
    changed = [(i, r) for i, r in a["class_fresh"] if i not in frozen or frozen[i]["data"]["codes"] != r["codes"] or frozen[i]["data"]["level"] != r["level"]]
    run = repo.class_store(a["class_stats"], changed, "reclassify", user.email, MODEL)
    st._an_sig = None
    return {"run": run, **a["class_stats"], "target_pct": 95}

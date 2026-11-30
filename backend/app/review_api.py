"""Review queue (load layer -> reporting layer) and notifications."""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from .auth import current_user, get_db
from .data_api import _analysis, _codes
from .engine.review import KINDS, can_decide, other_groups
from .engine.review_actions import accept_item, reclassify_item
from .models import OrgUnit
from .notify import send_email
from .review_sync import user_dict, user_dicts

router = APIRouter(prefix="/api")


class Reclass(BaseModel):
    l4_code: str
    note: str = ""


class Bulk(BaseModel):
    kind: Optional[str] = None
    opco: Optional[str] = None


def _item_or_404(repo, iid):
    it = repo.rv_get(iid)
    if not it:
        raise HTTPException(404, "No such review item")
    return it


def _check(request, db, user, it):
    me = user_dict(db, request.app.state.settings, user)
    if not can_decide(me, it["opco"], it["l1"]):
        raise HTTPException(403, "Only the category managers for this OpCo and category (or an Administrator) can decide on this item")
    return me


@router.get("/review/items")
def items(request: Request, status: str = "", kind: str = "", user=Depends(current_user), db: Session = Depends(get_db)):
    allowed = _codes(request, user, db)
    rows = request.state.repo.rv_items(status or None, kind or None, None if allowed is None else allowed | {"ALL"})
    me = user_dict(db, request.app.state.settings, user)
    return [{**r, "kind_label": KINDS.get(r["kind"], r["kind"]), "can_decide": can_decide(me, r["opco"], r["l1"])} for r in rows]


@router.get("/review/items/{iid}")
def item(iid: int, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    repo, a = request.state.repo, _analysis(request)
    it = _item_or_404(repo, iid)
    allowed = _codes(request, user, db)
    if allowed is not None and it["opco"] != "ALL" and it["opco"] not in allowed:
        raise HTTPException(403, "That item belongs to another OpCo")
    sample = []
    if it["kind"].endswith("classification"):
        n, tax = len(a["po"]), a["tax"]
        pos = {k: i for i, k in enumerate(a["ids"])}
        for rk in repo.rv_lines(iid)[:60]:
            i = pos.get(rk)
            if i is None:
                continue
            x, r = (a["po"][i], a["res_po"][i]) if i < n else (a["invoice"][i - n], a["res_invoice"][i - n])
            sample.append({"line": rk, "description": x["desc"], "amount": x["amount_base"], "internal": tax.l4[x["l4"]]["names"][3] if x["l4"] in tax.l4 else "Unclassified",
                           "ai": next((d["names"][3] for c, d in tax.l4.items() if c == r["codes"][3]), "Higher level only" if r["level"] else "Unclassified"), "confidence": r["confidence"], "evidence": "; ".join(r["evidence"])[:200]})
    else:
        g = {x["item_key"]: x for x in other_groups(a)}.get(it["item_key"])
        sample = [{"detail": d} for d in ((g or {}).get("meta", {}).get("members") or [(g or {}).get("meta", {}).get("mfr", "")])]
    return {**it, "kind_label": KINDS.get(it["kind"], it["kind"]), "sample": sample}


def _decide(request, db, user, it, decision):
    a, repo = _analysis(request), request.state.repo
    if it["status"] != "pending":
        raise HTTPException(409, "This item has already been decided")
    _check(request, db, user, it)
    accept_item(repo, a, it, user.email, decision)
    request.state.tenant._an_sig = None
    return {"status": decision.lower()}


@router.post("/review/items/{iid}/accept")
def accept(iid: int, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    return _decide(request, db, user, _item_or_404(request.state.repo, iid), "Accepted")


@router.post("/review/items/{iid}/reject")
def reject(iid: int, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    it = _item_or_404(request.state.repo, iid)
    if it["kind"].endswith("classification"):
        raise HTTPException(422, "A classification is rejected by re-classifying it under the right category")
    return _decide(request, db, user, it, "Rejected")


@router.post("/review/items/{iid}/reclassify")
def reclassify(iid: int, body: Reclass, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    """Reject the proposed classification and move the spend to another category; that category's managers are asked to accept it."""
    repo, a = request.state.repo, _analysis(request)
    it = _item_or_404(repo, iid)
    if not it["kind"].endswith("classification") or it["status"] != "pending":
        raise HTTPException(409, "Only a pending classification item can be re-classified")
    code = body.l4_code.strip().upper()
    if code not in a["tax"].l4:
        raise HTTPException(422, "Unknown taxonomy L4 code")
    _check(request, db, user, it)
    names = {o.code: o.name for o in db.scalars(select(OrgUnit))}
    new_id, new_l1 = reclassify_item(repo, a, it, code, user.email, body.note, user_dicts(db, request.app.state.settings), names, send_email)
    request.state.tenant._an_sig = None
    return {"new_item": new_id, "l1": new_l1}


@router.post("/review/accept-all")
def accept_all(body: Bulk, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    """Accept every pending item this user is responsible for (after reviewing the exceptions)."""
    repo, a = request.state.repo, _analysis(request)
    me, n = user_dict(db, request.app.state.settings, user), 0
    for it in repo.rv_items("pending", body.kind):
        if (not body.opco or it["opco"] == body.opco) and can_decide(me, it["opco"], it["l1"]):
            accept_item(repo, a, it, user.email)
            n += 1
    request.state.tenant._an_sig = None
    return {"accepted": n}


@router.get("/notifications")
def notifications(request: Request, user=Depends(current_user)):
    return request.state.repo.notifications(user.email)


class Read(BaseModel):
    ids: Optional[List[int]] = None


@router.post("/notifications/read")
def read(body: Read, request: Request, user=Depends(current_user)):
    request.state.repo.notify_read(user.email, body.ids)
    return {"ok": True}

"""Writes the UI payload for demo data as the server would send it: the REPORTING layer (accepted data) plus the review queue.
usage: python -m tests.dump_payload out.json [OPCO ...]  (no OpCo = Group view)"""
import json, sys
from app import demo_data as dd
from app.engine.gate import reporting
from app.engine.ingest import ingest
from app.engine.opportunities import find
from app.engine.pipeline import analyze
from app.engine.repo import Repo
from app.engine.review import KINDS
from app.engine.review_actions import accept_item, sync_core
from app.engine.scope import mask_groups
from app.engine.uiview import payload

USERS = [{"email": "demo@x", "role": "Administrator", "cm": True, "opcos": None, "l1": []}]
r = Repo(":memory:")
for k, v in dd.masters().items():
    r.save_upload(ingest(k, v, k + ".csv"), v, "t", "2026-01", True)
for p in ("2026-01", "2026-02", "2026-03"):
    po, inv = dd.month(p)
    for n, rows in (("po", po), ("invoice", inv)):
        d = dd.to_csv(n, rows)
        r.save_upload(ingest(n, d, n + ".csv"), d, "t", p, True)
T = ("po", "invoice", "fx", "material", "service", "taxonomy", "contract", "contract_item", "opco", "supplier", "manufacturer")
a = analyze({n: r.rows(n) for n in T}, decisions=r.decisions(), frozen=r.class_frozen())
r.class_store(a["class_stats"], a["class_fresh"], "load", "system", "rules-v1")
sync_core(r, a, USERS)
for i, it in enumerate(r.rv_items("pending")):
    if i % 5:  # leave every fifth item waiting so the review queue and the banner have something to show
        accept_item(r, a, it, "demo@x")
sm, ks = r.rv_status_map(), r.rv_key_status()
acc = lambda p: {k[len(p):] for k, v in ks.items() if k.startswith(p) and v == "accepted"}
ar = reporting(a, {k for k, v in sm.items() if v == "accepted"}, acc("sup|"), acc("mat|"))
allowed = set(sys.argv[2:]) or None
pend = [i for i in r.rv_items("pending") if i["kind"].endswith("classification") and (allowed is None or i["opco"] in allowed)]
out = {**payload(ar, allowed, mask_groups(ar["groups"], allowed)), "loaded": True, "me": {"name": "Test", "role": "Administrator" if not allowed else "OpCoDataSteward", "category_manager": True}, "base": "QAR",
       "allowed": sorted(allowed) if allowed else None, "policy": {"harm": True, "price": True}, "status": r.status(), "demo": True, "opp": find(ar, allowed), "risk": [],
       "review": {"items": len(pend), "lines": sum(i["lines"] for i in pend), "spend": sum(i["spend"] for i in pend)},
       "rv_items": [{**i, "kind_label": KINDS[i["kind"]], "can_decide": True} for i in r.rv_items(None, None, None if allowed is None else allowed | {"ALL"})], "notifs": r.notifications("demo@x")}
json.dump(out, open(sys.argv[1], "w"), default=str)
print({k: len(v) for k, v in out.items() if isinstance(v, list)}, "pending lines:", out["review"]["lines"])

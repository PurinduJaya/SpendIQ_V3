"""Review actions that need no web framework (so they can be tested on their own)."""
from .review import classification_groups, eligible, load_message, other_groups, reclass_message


def sync_core(repo, a, users, email=None):
    if a.get("_synced"):  # this analysis has already been turned into review items
        return []
    known = repo.rv_known_lines()
    fresh = {i for i, _ in a["class_fresh"]}
    todo = {i for i in a["ids"] if i not in known} | {i for i in fresh if i in known}  # new lines, and lines whose own details changed
    batch = (repo.class_runs(1) or [{"id": 0}])[0]["id"]
    new = []
    for g in classification_groups(a, todo):
        new.append({**g, "id": repo.rv_add(g["kind"], g["opco"], g["l1"], "", batch, len(g["rkeys"]), g["spend"], g["flagged"], g["rkeys"])})
    have = repo.rv_key_status()
    for g in other_groups(a):
        if g["item_key"] not in have:
            new.append({**g, "id": repo.rv_add(g["kind"], g["opco"], g["l1"], g["item_key"], batch, g["lines"], g["spend"], 0)})
    per = {}
    for it in new:
        for e in eligible(users, it["opco"], it["l1"]):
            per.setdefault(e, []).append(it)
    for e, its in per.items():
        title, body = load_message(its)
        repo.notify_add(e, title, body, "review_requested")
        if email:
            email(e, title, body)
    a["_synced"] = True
    return new


def accept_item(repo, a, item, actor, decision="Accepted"):
    """Accept (or reject) a review item. Manufacturer items also record the per-line decisions the engine reads."""
    if item["kind"] == "manufacturer":
        g = {x["item_key"]: x for x in other_groups(a)}.get(item["item_key"])
        for k in (g["meta"]["keys"] if g else []):
            repo.decide(k, g["meta"]["mfr"] if decision == "Accepted" else "", decision, actor)
    repo.rv_decide(item["id"], decision.lower(), actor)


def reclassify_item(repo, a, item, l4, actor, note, users, opco_names=None, email=None):
    """Reject the proposed classification and move the item's spend to another category. The new category's managers must accept it."""
    tax = a["tax"]
    chain, new_l1 = tax.l4[l4]["codes"], tax.l4[l4]["names"][0]
    frozen, fresh = repo.class_frozen(), []
    for rk in repo.rv_lines(item["id"]):
        f = frozen.get(rk)
        if f:
            ev = f"re-classified by {actor} from {item['l1']} to {new_l1}" + (f": {note}" if note else "")
            fresh.append((rk, {**f["data"], "codes": chain, "level": "L4", "confidence": "Reviewed", "score": 1.0, "evidence": [ev], "rationale": ev, "rules": ["reviewer-reclassification"], "hash": f["hash"]}))
    n = len(fresh)
    repo.class_store({"lines": n, "new_lines": 0, "reused": 0, "changed": n, "overlap": n, "unchanged": 0, "stability": None}, fresh, "review", actor, "reviewer")
    repo.rv_decide(item["id"], "reclassified", actor, note)
    new_id = repo.rv_add(item["kind"], item["opco"], new_l1, "", item["batch"], n, item["spend"], 0, [k for k, _ in fresh], from_l1=item["l1"], note=note)
    title, body = reclass_message(n, item["spend"], (opco_names or {}).get(item["opco"], item["opco"]), item["l1"], new_l1, actor)
    for e in eligible(users, item["opco"], new_l1):
        repo.notify_add(e, title, body, "reclassified", new_id)
        if email:
            email(e, title, body)
    return new_id, new_l1

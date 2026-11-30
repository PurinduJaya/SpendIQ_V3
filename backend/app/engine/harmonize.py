"""Proposed Unified Material & Service Master. A VIEW over the data: source records are never changed.
Statuses: Confirmed (same manufacturer part number) / Probable / Possible / Unmatched. Unrelated items are never forced together."""
import re
from statistics import median
from .classify import toks


def _pn(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def _nums(t):
    return {x for x in t if any(c.isdigit() for c in x)}


def anchor(g):
    return g["part_number"] or "M:" + (g["members"][0]["key"] if g["members"] else "")


def build(lines, materials, decisions=None, accepted=None):
    """lines: [(kind, std_line)]"""
    mat = {(m["opco_code"].strip().upper(), m["material_id"].strip().upper()): m for m in materials}
    known = {_pn(m["manufacturer_part_number"]): m["manufacturer_part_number"].strip() for m in materials if len(_pn(m["manufacturer_part_number"])) >= 5}
    recs = {}
    for kind, x in lines:
        m = mat.get((x["opco"], x["item"]), {})
        text = (x["desc"] or m.get("material_description", "")).strip()
        text_en = ((x.get("desc_en") if x["desc"] else m.get("material_description_en")) or text).strip()
        mfr = (m.get("manufacturer_name") or "").strip().upper() or None
        mpn = _pn(m.get("manufacturer_part_number")) or next((k for k in known if k in _pn(text)), None)
        r = recs.setdefault((x["opco"], text.lower(), x["item"]), {"opco": x["opco"], "text": text, "item": x["item"], "mfr": mfr, "mpn": mpn, "text_en": text_en,
                                                                   "t": toks(text) | toks(text_en) | toks(mfr), "keys": [], "spend": 0.0, "suppliers": set()})
        r["keys"].append((kind, x["key"]))
        r["spend"] += x["amount_base"] or 0
        r["suppliers"].add(x.get("sup_u", x["supplier"]))
    G, order = {}, []

    def member(r, st, sim, ev):
        return {"key": r["opco"] + "|" + r["text"].lower(), "opco": r["opco"], "text": r["text"], "text_en": r.get("text_en") or r["text"], "item": r["item"], "status": st, "similarity": round(sim, 2), "evidence": ev,
                "line_count": len(r["keys"]), "lines": r["keys"], "spend": r["spend"], "suppliers": sorted(r["suppliers"])}

    for r in recs.values():
        if r["mpn"]:
            g = G.setdefault(r["mpn"], {"mpn": known.get(r["mpn"], r["mpn"]), "mfr": r["mfr"], "u": set(), "members": [], "name": None})
            g["mfr"] = g["mfr"] or r["mfr"]
            g["u"] |= r["t"]
            g["members"].append(member(r, "Confirmed", 1.0, "same manufacturer part number " + g["mpn"]))
            m = mat.get((r["opco"], r["item"]))
            g["name"] = g["name"] or (m or {}).get("material_description_en") or (m or {}).get("material_description")
    order = list(G.values())
    for r in (r for r in recs.values() if not r["mpn"]):
        best, sim = None, 0.0
        for g in order:
            s = len(r["t"] & g["u"]) / len(r["t"] | g["u"]) if r["t"] | g["u"] else 0
            if s > sim:
                best, sim = g, s
        if best and sim >= .5:
            ok = sim >= .8 and _nums(r["t"]) == _nums(best["u"]) and (r["mfr"] is None or best["mfr"] is None or r["mfr"] == best["mfr"])
            st = "Probable" if ok else "Possible"
            if len(best["members"]) == 1 and best["members"][0]["status"] == "Unmatched":
                best["members"][0].update(status=st, similarity=round(sim, 2), evidence="similar to another description")
            best["members"].append(member(r, st, sim, f"description similarity {sim:.0%}" + (", same model numbers" if ok else ", model/manufacturer not confirmed: review")))
            if ok:
                best["u"] |= r["t"]
        else:
            order.append({"mpn": None, "mfr": r["mfr"], "u": set(r["t"]), "name": None, "members": [member(r, "Unmatched", sim, "no reliable common identity")]})
    out = _apply(sorted(order, key=lambda g: -len(g["members"])), decisions or {})
    groups = [{"id": f"H-{i + 1:04d}", "name": g["name"] or g["members"][0].get("text_en") or g["members"][0]["text"], "manufacturer": g["mfr"], "part_number": g["mpn"],
             "opcos": sorted({m["opco"] for m in g["members"]}), "members": g["members"]} for i, g in enumerate(out)]
    if accepted is None:
        return groups
    split = []  # reporting layer: a proposed group is merged only after a category manager accepted it
    for g in groups:
        if len(g["members"]) <= 1 or anchor(g) in accepted:
            split.append(g)
        else:
            split += [{**g, "name": m.get("text_en") or m["text"], "manufacturer": None, "part_number": None, "opcos": [m["opco"]], "members": [m]} for m in g["members"]]
    return [{**g, "id": f"H-{i + 1:04d}"} for i, g in enumerate(split)]


def _apply(groups, dec):
    """Reviewer decisions overlay the engine's proposal. Rejected: the record is separated. Accepted: confirmed while it stays in the same group."""
    if not dec:
        return groups
    out, extra, moved = [], [], []
    have = {(g["mpn"] or "").upper() for g in groups if g["mpn"]}
    for g in groups:
        keep = []
        for m in g["members"]:
            d = dec.get(m["key"])
            if d and d["decision"] == "MoveTo" and d["anchor"].upper() in have and (g["mpn"] or "").upper() != d["anchor"].upper():
                moved.append((d["anchor"].upper(), {**m, "engine_status": m["status"], "status": "Accepted", "evidence": f"moved to {d['anchor']} by {d['actor']}"}))
                continue
            if d and d["decision"] == "Rejected" and len(g["members"]) > 1:
                extra.append({"mpn": None, "mfr": None, "name": m.get("text_en") or m["text"], "u": set(), "members": [{**m, "engine_status": m["status"], "status": "Unmatched",
                              "evidence": f"separated by reviewer {d['actor']}" + (": " + d["note"] if d["note"] else "")}]})
                continue
            if d and d["decision"] == "Accepted" and (g["mpn"] or "") == d["anchor"]:
                m = {**m, "engine_status": m["status"], "status": "Accepted", "evidence": f"accepted by {d['actor']}; " + m["evidence"]}
            keep.append(m)
        if len(keep) == 1 and keep[0]["status"] in ("Probable", "Possible"):  # a lone record has no partner left
            keep = [{**keep[0], "engine_status": keep[0]["status"], "status": "Unmatched", "evidence": "no remaining partner after review"}]
        if keep:
            out.append({**g, "members": keep})
    for anchor, m in moved:
        next(g for g in out if (g["mpn"] or "").upper() == anchor)["members"].append(m)
    return sorted(out + extra, key=lambda g: -len(g["members"]))


def price_variation(groups, index):
    """Price Variation Signals only; uncontrolled for quantity, spec, contract and terms. Never labelled savings."""
    rows = []
    for g in groups:
        obs = {}
        for m in g["members"]:
            for kind, key in m["lines"] or []:
                x = index.get((kind, key))
                if kind == "po" and x and x["price"] is not None and x["fx"]:
                    obs.setdefault(x["uom"], []).append({"opco": x["opco"], "supplier": x.get("sup_u", x["supplier"]), "qty": x["qty"], "date": x["date"],
                                                         "price_base": x["price"] * x["fx"], "member_status": m["status"]})
        for uom, o in obs.items():
            sup, ops = {a["supplier"] for a in o}, {a["opco"] for a in o}
            if len(o) < 2 or (len(sup) < 2 and len(ops) < 2):
                continue
            p = [a["price_base"] for a in o]
            rows.append({"group": g["id"], "name": g["name"], "uom": uom, "signal": "Price Variation Signal", "observations": len(o),
                         "min": min(p), "max": max(p), "median": median(p), "average": sum(p) / len(p), "range_pct": 100 * (max(p) / min(p) - 1) if min(p) else None,
                         "suppliers": len(sup), "opcos": len(ops), "comparison_level": 3 if len(sup) > 1 and len(ops) > 1 else 2 if len(sup) > 1 else 1,
                         "confidence": "Medium" if all(a["member_status"] == "Confirmed" for a in o) else "Low",
                         "basis": "base-currency unit price (FX table); quantity, specification, contract and terms not controlled", "observations_detail": o})
    return sorted(rows, key=lambda r: -(r["range_pct"] or 0))

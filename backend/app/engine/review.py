"""Review layer. Loaded data is enriched automatically (classification, manufacturer, supplier and material matching) but those enrichments are only PROPOSALS
in the load layer. Category managers accept them; reports, AI strategy and root-cause analysis use accepted data only (the reporting layer)."""
from .harmonize import anchor

KINDS = {"po_classification": "PO classification", "invoice_classification": "Invoice classification", "manufacturer": "Manufacturer",
         "supplier": "Supplier", "material_master": "Unified material/service master"}


def classification_groups(a, rkeys):
    """Lines to review, grouped by (kind, OpCo, proposed L1): the unit a category manager accepts."""
    tax, n = a["tax"], len(a["po"])
    l1n = {d["codes"][0]: d["names"][0] for d in tax.l4.values()}
    look = {a["ids"][i]: ("po_classification", x, a["res_po"][i]) for i, x in enumerate(a["po"])}
    look.update({a["ids"][n + i]: ("invoice_classification", x, a["res_invoice"][i]) for i, x in enumerate(a["invoice"])})
    g = {}
    for rk in sorted(rkeys):
        if rk not in look:
            continue
        kind, x, r = look[rk]
        l1 = l1n.get(r["codes"][0], "Unclassified") if r["codes"][0] else "Unclassified"
        flagged = r["level"] is None or r["confidence"] == "Low" or (x["l4"] in tax.l4 and x["l4"] != r["codes"][3])  # unclassified, low confidence or differs from internal
        e = g.setdefault((kind, x["opco"], l1), {"kind": kind, "opco": x["opco"], "l1": l1, "rkeys": [], "spend": 0.0, "flagged": 0})
        e["rkeys"].append(rk)
        e["spend"] += x["amount_base"] or 0
        e["flagged"] += bool(flagged)
    return list(g.values())


def other_groups(a):
    out, m = [], {}
    for lines, mfr in ((a["po"], a["mfr_po"]), (a["invoice"], a["mfr_invoice"])):
        for x, f in zip(lines, mfr):
            if f["source"] == "Proposed":
                e = m.setdefault((x["opco"], f["mfr"]), {"keys": set(), "lines": 0, "spend": 0.0})
                e["keys"].add(f["key"])
                e["lines"] += 1
                e["spend"] += x["amount_base"] or 0
    for (opco, mfr), e in m.items():
        out.append({"kind": "manufacturer", "opco": opco, "l1": "", "item_key": f"mfr|{opco}|{mfr}", "lines": e["lines"], "spend": e["spend"], "meta": {"mfr": mfr, "keys": sorted(e["keys"])}})
    cnt, sp = {}, {}
    for x in a["po"] + a["invoice"]:
        cnt[x["sup_u"]] = cnt.get(x["sup_u"], 0) + 1
        sp[x["sup_u"]] = sp.get(x["sup_u"], 0) + (x["amount_base"] or 0)
    for u, mem in a["sup_members"].items():
        if len({o for o, _ in mem}) > 1:  # a supplier proposed as the same company in several OpCos
            out.append({"kind": "supplier", "opco": "ALL", "l1": "", "item_key": "sup|" + u, "lines": cnt.get(u, 0), "spend": sp.get(u, 0), "meta": {"name": a["sup_names"].get(u, u), "members": sorted(f"{o}:{i}" for o, i in mem)}})
    for g in a["groups"]:
        if len(g["members"]) > 1:
            out.append({"kind": "material_master", "opco": "ALL", "l1": "", "item_key": "mat|" + anchor(g), "lines": sum(m["line_count"] for m in g["members"]),
                        "spend": sum(m["spend"] or 0 for m in g["members"]), "meta": {"name": g["name"], "members": [f"{m['opco']}: {m['text']}" for m in g["members"]]}})
    return out


def eligible(users, opco, l1=""):
    """Category managers responsible for an item: those whose OpCo scope covers it (ALL = Group category manager) and whose L1 list (blank = all) includes it.
    Items spanning OpCos go to group-level managers only."""
    out = []
    for u in users:
        if not u["cm"]:
            continue
        if opco == "ALL":
            if u["opcos"] is not None:
                continue
        elif u["opcos"] is not None and opco not in u["opcos"]:
            continue
        if l1 and u["l1"] and l1 not in u["l1"]:
            continue
        out.append(u["email"])
    return out


def can_decide(user, opco, l1=""):
    if user["role"] == "Administrator":
        return True
    return user["email"] in eligible([user], opco, l1)


def load_message(items):
    n, spend = sum(len(i["rkeys"]) if "rkeys" in i else i["lines"] for i in items), sum(i["spend"] for i in items)
    kinds = {}
    for i in items:
        kinds[KINDS[i["kind"]]] = kinds.get(KINDS[i["kind"]], 0) + 1
    opcos = sorted({i["opco"] for i in items if i["opco"] != "ALL"})
    return ("Review requested: new data loaded and enriched",
            f"{len(items)} review items ({', '.join(f'{k}: {v}' for k, v in sorted(kinds.items()))}) covering {n:,} lines and {spend:,.0f} of spend"
            + (f" in {', '.join(opcos)}" if opcos else "") + ". Reports show this data only after you accept it.")


def reclass_message(lines, spend, opco_name, old_l1, new_l1, actor):
    return (f"Spend re-classified under {new_l1}",
            f"{lines:,} lines ({spend:,.0f}) from {opco_name} were re-classified from {old_l1} to {new_l1} by {actor}. Please review and accept; it is not in reports until you do.")

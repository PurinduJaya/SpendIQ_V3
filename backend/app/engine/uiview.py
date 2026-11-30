"""Shapes analysed data for the web UI. Applies OpCo scoping and masking; never changes source data."""
from datetime import date

from .pricebook import led_norm

UNCL = {"code": "UNCL", "l1": "Unclassified", "l2": "", "l3": "", "l4": "Unclassified", "addr": None, "led": "n/a"}


def _pb(p):
    if p["status"] is None:
        return None
    return {"s": p["status"], "c": p["contract"], "cp": p["contract_price"], "cc": p["contract_cur"], "dp": None if p["dev_pct"] is None else p["dev_pct"] * 100, "dv": p["dev_value"],
            "m": p["matched_by"], "e": "; ".join(p["evidence"] + p["flags"])[:200]}


def _mf(mf, vis):
    return {"mfr": mf["mfr"] or "Unknown", "mfrSrc": mf["source"], "mfrConf": mf["confidence"] or "—", "mfrEv": "; ".join(mf["evidence"])[:200] if vis else "", "mfrKey": (mf["key"] or "") if vis else ""}


def payload(a, allowed, groups, share_price=True):
    tax, fx, today = a["tax"], a["fx"], date.today().isoformat()
    l1n = {d["codes"][0]: d["names"][0] for d in tax.l4.values()}
    gmap, gid, items, pk = {g["id"]: g for g in a["groups"]}, {}, {}, {x["key"]: x for x in a.get("po_all", a["po"])}
    for g in a["groups"]:
        for m in g["members"]:
            for k in m["lines"]:
                gid[tuple(k)] = g["id"]

    def eff(x, r):
        il, al = (x["l4"] if x["l4"] in tax.l4 else ""), (r["codes"][3] or "")
        return il, al, il or al or "UNCL"

    def item(kind, x, c):
        g = gmap[gid[(kind, x["key"])]]
        u = x["uom"]
        iid = g["id"] + ("|" + u if u else "")  # prices are only compared within one unit of measure
        items.setdefault(iid, {"id": iid, "name": g["name"] + (f" ({u})" if u else ""), "l4": c, "mfr": g["manufacturer"] or "—", "pn": g["part_number"] or "—", "kind": "Service" if x.get("svc") else "Material"})
        return iid

    def unit(x):
        return x["price"] * x["fx"] if x["price"] is not None and x["fx"] else None

    po_ui, price_po, inv_ui, skipped = [], [], [], 0
    for x, r, mf, pb in zip(a["po"], a["res_po"], a["mfr_po"], a["pb_po"]):
        if x["amount_base"] is None or unit(x) is None:
            skipped += 1
            continue
        il, al, c = eff(x, r)
        vis = allowed is None or x["opco"] in allowed
        if not vis and not share_price:
            continue
        (po_ui if vis else price_po).append({
            "id": x["key"][1] if vis else "(masked)", "ln": x["key"][2], "opco": x["opco"], "item": item("po", x, c), "sup": x["sup_u"] if vis else "—",
            "site": x["site"], "date": x["date"] or "", "ad": x["appr"] or "", "qty": (x["qty"] or 0) if vis else 0, "p": unit(x), "contract": x["contract"] if vis else "",
            "iL4": il, "aL4": al, "conf": r["confidence"] or "Low", "val": x["amount_base"] if vis else 0, "desc": x["desc"] if vis else "", "descEn": x["desc_en"] if vis and x["desc_en"] != x["desc"] else "", "lang": x["src_lang"] if vis else "",
            "lvl": r["level"] or "Unclassified", "aL1": l1n.get(r["codes"][0], "Unclassified"), "ev": "; ".join(r["evidence"])[:240] if vis else "", **_mf(mf, vis), "pb": _pb(pb) if vis else None})
    cl4, rows = set(), []
    for x, r, m, mf in zip(a["invoice"], a["res_invoice"], a["matches"], a["mfr_invoice"]):
        if x["amount_base"] is None:
            skipped += 1
            continue
        il, al, c = eff(x, r)
        if x["contract"]:
            cl4.add(c)
        rows.append((x, r, m, il, al, c, mf))
    for x, r, m, il, al, c, mf in rows:
        if allowed is not None and x["opco"] not in allowed:
            continue
        p, d = (pk.get(m["po"]) if m["po"] else None), tax.l4.get(c)
        no_po, after = m["status"] == "no_po", "invoice_before_po" in m["flags"]
        mt = "No PO" if no_po else "Retroactive PO" if after else "Off-contract" if m["status"] == "matched" and not x["contract"] and c in cl4 else ""
        inv_ui.append({"id": x["key"][1], "po": x["po"][0] or None, "opco": x["opco"], "item": item("invoice", x, c), "sup": x["sup_u"], "date": x["date"] or "", "cd": x["created"] or "", "pd": x["post"] or "",
                       "qty": x["qty"] or 0, "p": unit(x) or (x["amount_base"] / x["qty"] if x["qty"] else 0), "amt": x["amount_base"], "l4": c, "contract": x["contract"],
                       "iL4": il, "aL4": al, "conf": r["confidence"] or "Low", "desc": x["desc"], "descEn": x["desc_en"] if x["desc_en"] != x["desc"] else "", "lang": x["src_lang"], "noPO": no_po, "after": after, "pmis": "price_differs" in m["flags"],
                       "addr": None if d is None or d["addr"] is None else int(d["addr"]), "mt": mt, "lvl": r["level"] or "Unclassified", "aL1": l1n.get(r["codes"][0], "Unclassified"), "ev": "; ".join(r["evidence"])[:240], **_mf(mf, True),
                       "poRec": {"date": p["date"] or "", "ad": p["appr"] or "", "p": unit(p) or 0} if p else None})
    om = {r["opco_code"].strip().upper(): r for r in a["opcos"]}
    opcos = []
    for c in sorted({x["opco"] for x in a["po"] + a["invoice"]}):
        r = om.get(c, {})
        cur = (r.get("local_currency") or "").strip().upper()
        rate = fx.rate(cur, today) if cur else None
        opcos.append({"code": c, "name": (r.get("opco_name") or c).strip(), "region": (r.get("region") or "").strip(), "cur": cur if rate else (fx.base or "BASE"), "fx": rate or 1.0})
    rs = {(r["opco_code"].strip().upper(), r["supplier_id"].strip().upper()): (r.get("supplier_name") or r.get("legal_name") or "").strip() for r in a["raw_suppliers"]}

    def orig(u):  # the supplier's name as loaded, when it differs from the English name shown
        mem = a["sup_members"].get(u) or ({tuple(u.split(":", 1))} if ":" in u else ())
        names = sorted({rs.get(k, "") for k in mem if rs.get(k)})
        return "" if names == [a["sup_names"].get(u, u)] else " / ".join(names)[:200]
    sups = [{"id": s, "name": a["sup_names"].get(s, s), "orig": orig(s), "country": a["sup_country"].get(s, "")} for s in sorted({x["sup_u"] for x in a["po"] + a["invoice"]})]
    tx = [{"code": c, "l1": d["names"][0], "l2": d["names"][1], "l3": d["names"][2], "l4": d["names"][3], "addr": None if d["addr"] is None else int(d["addr"]), "led": led_norm(d["led"])}
          for c, d in tax.l4.items()] + [UNCL]
    gr = [{"id": g["id"], "pn": g["part_number"] or "—", "it": {"name": g["name"], "mfr": g["manufacturer"] or "—"},
           "m": [{"key": m["key"], "opco": m["opco"], "desc": m["text"], "descEn": m.get("text_en") if m.get("text_en") != m["text"] else "", "lines": m["line_count"], "spend": m["spend"] or 0, "st": m["status"],
                  "sim": m["similarity"], "ev": m["evidence"]} for m in g["members"]]} for g in groups]
    return {"opcos": opcos, "tax": tx, "items": list(items.values()), "suppliers": sups, "po": po_ui, "invoice": inv_ui, "price_po": price_po, "groups": gr,
            "excluded_missing_fx": skipped, "pb_multi": [m for m in a["pb_multi"] if allowed is None or m["opco"] in allowed]}

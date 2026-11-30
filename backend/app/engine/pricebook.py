"""Group price compliance. Group Led categories must follow the contract price book of the line's OWN OpCo (rates are signed per OpCo).
Per PO line: is a contract referenced? known for that OpCo? is the item on its price book? is the unit price equal? Observations only: nothing here estimates savings."""
import re
from collections import Counter

from .classify import toks
from .standardize import to_date, to_num


def led_norm(s):
    u = re.sub(r"[^A-Z]", "", (s or "").upper())
    for k, v in (("GROUP", "Group Led"), ("HYBRID", "Hybrid"), ("OPCO", "OpCo Led")):
        if k in u:
            return v
    return "Unknown"


def _sim(a, b):
    ta, tb = toks(a), toks(b)
    return len(ta & tb) / len(ta | tb) if ta | tb else 0.0


def index_items(rows):
    """Price book lines -> {(opco, contract): [line]}"""
    out = {}
    for r in rows:
        k = (r["opco_code"].strip().upper(), r["contract_number"].strip().upper())
        out.setdefault(k, []).append({"line": r["contract_line_no"].strip(), "item": (r["material_id"].strip() or r["service_id"].strip()).upper(), "desc": r["item_description"].strip(),
                                      "price": to_num(r["unit_price"]), "cur": r["currency"].strip().upper(), "uom": r["uom"].strip().upper(),
                                      "from": to_date(r["valid_from"]) or "", "to": to_date(r["valid_to"]) or ""})
    return out


def check(po, cats, tax, contracts, items, fx, tol=1e-4):
    """One result per PO line. cats = effective L4 code per line (internal if valid, else AI)."""
    ix = index_items(items)
    known = {(c["opco_code"].strip().upper(), c["contract_number"].strip().upper()) for c in contracts} | set(ix)
    out = []
    for x, c in zip(po, cats):
        led = led_norm(tax.l4[c]["led"]) if c in tax.l4 else "Unknown"
        r = {"scope": led, "status": None, "contract": x["contract"], "contract_price": None, "contract_cur": None, "dev_pct": None, "dev_value": None, "matched_by": None, "evidence": [], "flags": []}
        out.append(r)
        if led not in ("Group Led", "Hybrid"):
            continue
        if not x["contract"]:
            if led == "Group Led":  # a Hybrid category without a contract is not flagged
                r.update(status="no_contract", evidence=["Group Led category purchased without a contract reference"])
            continue
        k = (x["opco"], x["contract"])
        if k not in known:
            r.update(status="unknown_contract", evidence=[f"Contract {x['contract']} is not known for {x['opco']}"])
            continue
        lines = ix.get(k)
        if not lines:
            r.update(status="no_price_book", evidence=["The contract has no price book lines loaded: price cannot be verified"])
            continue
        cand, by = [l for l in lines if l["item"] and l["item"] == x["item"]], "item"
        if not cand:
            cand, by = [l for l in lines if _sim(l["desc"], x["desc"]) >= .8], "description"
        if not cand:
            r.update(status="item_not_on_contract", evidence=["Item is not on the contract price book"])
            continue
        d = x["date"] or ""
        live = [l for l in cand if (not l["from"] or l["from"] <= d) and (not l["to"] or d <= l["to"])]
        pick = max(live or cand, key=lambda l: l["from"])
        if not live:
            r["flags"].append("outside_validity")
        if pick["uom"] and x["uom"] and pick["uom"] != x["uom"]:
            r.update(status="uom_mismatch", contract_price=pick["price"], contract_cur=pick["cur"], matched_by=by, evidence=[f"Unit of measure differs: PO {x['uom']}, contract {pick['uom']}"])
            continue
        pp, cp = x["price"], pick["price"]
        if pp is None or cp is None:
            r.update(status="cannot_compare", evidence=["Unit price missing"])
            continue
        if pick["cur"] and x["currency"] and pick["cur"] != x["currency"]:
            a, b = x["fx"], fx.rate(pick["cur"], x["date"])
            if not a or not b:
                r.update(status="cannot_compare", evidence=["Currencies differ and no exchange rate is available"])
                continue
            pp, cp = pp * a, cp * b
            r["flags"].append("compared_after_currency_conversion")
        dev = (pp - cp) / cp if cp else None
        if by == "item" and pick["desc"] and x["desc"] and _sim(pick["desc"], x["desc"]) < .5:
            r["flags"].append("description_differs")
        st = "cannot_compare" if dev is None else "at_contract_price" if abs(dev) <= tol else "above_contract" if dev > 0 else "below_contract"
        r.update(status=st, contract_price=pick["price"], contract_cur=pick["cur"], matched_by=by, dev_pct=dev, dev_value=(pp - cp) * (x["qty"] or 0) * (1 if "compared_after_currency_conversion" in r["flags"] else (x["fx"] or 0)) or None,
                 evidence=[f"PO unit price {pp:.4f} vs contract {cp:.4f}" + (f" ({dev:+.2%})" if dev is not None else "")])
    return out


def multi_contract(ix, po):
    """Ad-hoc mapping: the same item under more than one contract of the same OpCo (High), or identical descriptions under different item numbers (Medium). Proposals need review."""
    by, used = {}, Counter((x["opco"], x["item"], x["contract"]) for x in po if x["contract"])
    for (opco, c), lines in ix.items():
        for l in lines:
            if l["item"]:
                by.setdefault((opco, l["item"]), {}).setdefault(c, []).append(l)
    rows = []
    for (opco, item), cs in by.items():
        if len(cs) > 1:
            pr = [l["price"] for ls in cs.values() for l in ls if l["price"] is not None]
            use = {c: used.get((opco, item, c), 0) for c in cs}
            prop = max(cs, key=lambda c: (use[c], max(l["from"] for l in cs[c])))
            rows.append({"opco": opco, "item": item, "desc": next(iter(cs.values()))[0]["desc"], "contracts": sorted(cs), "usage": use, "price_min": min(pr) if pr else None, "price_max": max(pr) if pr else None,
                         "proposed_contract": prop, "confidence": "High", "basis": "Same item number listed under several contracts"})
    desc = {}
    for (opco, item), cs in by.items():
        t = frozenset(toks(next(iter(cs.values()))[0]["desc"]))
        if len(t) >= 2:
            desc.setdefault((opco, t), []).append((item, cs))
    for (opco, _), grp in desc.items():
        if len({i for i, _ in grp}) > 1 and len({c for _, cs in grp for c in cs}) > 1:
            cons = sorted({c for _, cs in grp for c in cs})
            rows.append({"opco": opco, "item": " / ".join(sorted({i for i, _ in grp})), "desc": next(iter(grp[0][1].values()))[0]["desc"], "contracts": cons, "usage": {}, "price_min": None, "price_max": None,
                         "proposed_contract": None, "confidence": "Medium", "basis": "Identical description under different item numbers: possibly the same item"})
    return rows

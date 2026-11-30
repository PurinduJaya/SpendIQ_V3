"""PO <-> invoice matching on line-level reports."""


def _score(i, p, window):
    s = (i["supplier"] == p["supplier"]) + (bool(i["item"]) and i["item"] == p["item"]) + (i["qty"] == p["qty"])
    if i["amount"] is not None and p["amount"] and abs(i["amount"] - p["amount"]) <= .01 * abs(p["amount"]):
        s += 1
    if i["date"] and p["date"] and abs((_d(i["date"]) - _d(p["date"]))) <= window:
        s += 1
    return s


def _d(x):
    from datetime import date
    return date.fromisoformat(x).toordinal()


def match(po, inv, window_days=90):
    by_key, by_doc = {p["key"]: p for p in po}, {}
    for p in po:
        by_doc.setdefault(p["key"][:2], []).append(p)
    cum, res, pos_of = {}, [], {}
    for i in inv:
        m = {"invoice": i["key"], "status": "matched", "method": None, "confidence": None, "po": None, "evidence": [], "flags": []}
        no, ln = i["po"]
        p = None
        if not no:
            m["status"] = "no_po"
        elif ln is not None and (i["opco"], no, ln) in by_key:
            p, m["method"], m["confidence"] = by_key[(i["opco"], no, ln)], "po_number+line", "High"
            m["evidence"].append("PO number and line number agree")
        elif (i["opco"], no) in by_doc:
            c = sorted(((_score(i, x, window_days), x) for x in by_doc[(i["opco"], no)]), key=lambda t: t[0], reverse=True)
            if len(c) == 1 or c[0][0] > c[1][0]:
                p, m["method"] = c[0][1], "po_number+attributes"
                m["confidence"] = "Medium" if c[0][0] >= 3 else "Low"
                m["evidence"].append(f"attribute score {c[0][0]}/5 (supplier, item, qty, value, date)")
            else:
                m["status"] = "ambiguous"
        else:
            m["status"] = "po_not_found"
        if p:
            m["po"] = p["key"]
            pos_of.setdefault(i["key"][:2], set()).add(p["key"])
            c = cum.setdefault(p["key"], {"q": 0.0, "v": 0.0, "n": 0})
            c["q"] += i["qty"] or 0
            c["n"] += 1
            same = i["currency"] == p["currency"]
            if same:
                c["v"] += i["amount"] or 0
            if p["qty"] is not None and c["q"] > p["qty"] + 1e-9:
                m["flags"].append("qty_exceeds_po")
            if same and p["amount"] is not None and c["v"] > p["amount"] * (1 + 1e-6):
                m["flags"].append("value_exceeds_po")
            if same and p["price"] and i["price"] is not None and abs(i["price"] - p["price"]) / p["price"] > .001:
                m["flags"].append("price_differs")
            if i["date"] and p["date"] and i["date"] < p["date"]:
                m["flags"].append("invoice_before_po")
        res.append(m)
    for m in res:
        if m["po"] and cum[m["po"]]["n"] > 1:
            m["flags"].append("multiple_invoices_on_po_line")
        if len(pos_of.get(m["invoice"][:2], ())) > 1:
            m["flags"].append("multiple_pos_on_invoice")
    return res

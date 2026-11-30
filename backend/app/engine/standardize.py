"""STANDARDIZED layer: typed copies of raw rows. Raw rows are never modified; every record keeps raw_row."""
from datetime import datetime

_FMT = ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y")


def to_date(s):
    s = (s or "").strip()[:10]
    for f in _FMT:
        try:
            return datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    return None


def to_num(s):
    try:
        return float(str(s).strip().replace(",", ""))
    except ValueError:
        return None


class FX:
    """Rates to a stated base currency. No rate -> None (never silently converted)."""

    def __init__(self, rows=()):
        self.t, self.base = {}, None
        for r in rows:
            d, v = to_date(r["effective_date"]), to_num(r["rate_to_base"])
            if d and v:
                self.t.setdefault(r["currency"].strip().upper(), []).append((d, v))
            self.base = self.base or (r["base_currency"].strip().upper() or None)
        for v in self.t.values():
            v.sort()

    def rate(self, cur, d):
        if cur and cur == self.base:
            return 1.0
        l = self.t.get(cur)
        if not l:
            return None
        ok = [v for dd, v in l if d and dd <= d]
        return (ok[-1] if ok else l[0][1])


def _u(x):
    return (x or "").strip().upper()


def standardize(kind: str, rows, fx: FX):
    out = []
    for r in rows:
        po = kind == "po"
        d = to_date(r["po_created_date" if po else "invoice_date"])
        q, p = to_num(r["quantity"]), to_num(r["unit_price"])
        amt = q * p if po and q is not None and p is not None else to_num(r.get("invoice_amount", ""))
        if amt is None and q is not None and p is not None:
            amt = q * p
        cur = _u(r["currency"])
        rate = fx.rate(cur, d)
        ln = to_num(r["po_line_no" if po else "invoice_line_no"])
        pl = to_num(r.get("po_line_no", "")) if not po else None
        out.append({
            "raw_row": r["_row"], "date": d,
            "key": (_u(r["opco_code"]), _u(r["po_number" if po else "invoice_number"]), int(ln) if ln is not None else None),
            "po": (None if po else (_u(r["po_number"]), int(pl) if pl is not None else None)),
            "appr": to_date(r.get("po_approval_date", "")) if po else None, "created": d if po else (to_date(r.get("invoice_created_date", "")) or d), "post": None if po else (to_date(r.get("posting_date", "")) or d),
            "opco": _u(r["opco_code"]), "supplier": _u(r["supplier_id"]), "site": _u(r["supplier_site_id"]),
            "item": _u(r["material_id"]) or _u(r["service_id"]), "qty": q, "uom": _u(r["uom"]), "price": p,
            "amount": amt, "currency": cur, "fx": rate, "amount_base": amt * rate if amt is not None and rate else None,
            "svc": bool(_u(r["service_id"]) and not _u(r["material_id"])), "desc": (r["line_description"] or "").strip(), "desc_en": (r.get("line_description_en") or "").strip(), "src_lang": r.get("source_language", "en"), "gl": _u(r["gl_code"]), "l4": _u(r["internal_l4"]), "contract": _u(r["contract_number"]),
        })
    return out

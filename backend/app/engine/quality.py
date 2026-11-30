"""DATA QUALITY: flags issues only; never edits data."""
from .schemas import SCHEMAS
from .standardize import to_date, to_num


def run(name, raw, std, taxonomy=None, sites=None, suppliers=None, materials=None):
    sc, out, seen = SCHEMAS[name], [], {}
    dfield = "po_created_date" if name == "po" else "invoice_date"

    def add(r, rule, sev, detail=""):
        out.append({"dataset": name, "row": r["_row"], "rule": rule, "severity": sev, "detail": detail})

    for r, s in zip(raw, std):
        for c in sc.required:
            if not (r[c] or "").strip():
                add(r, "missing_mandatory", "error", c)
        if s["key"] in seen:
            add(r, "duplicate_line", "error", f"first at row {seen[s['key']]}")
        seen.setdefault(s["key"], r["_row"])
        if r[dfield].strip() and s["date"] is None:
            add(r, "invalid_date", "error", r[dfield])
        if (r["quantity"].strip() and s["qty"] is None) or s["qty"] == 0:
            add(r, "invalid_quantity", "error", r["quantity"])
        elif s["qty"] is not None and s["qty"] < 0:
            add(r, "credit_transaction", "info", "negative quantity")
        if r["unit_price"].strip() and (s["price"] is None or s["price"] < 0):
            add(r, "invalid_unit_price", "error", r["unit_price"])
        if s["amount"] is not None and s["amount_base"] is None:
            add(r, "missing_fx_rate", "warning", s["currency"])
        if not s["l4"]:
            add(r, "missing_classification", "info")
        elif taxonomy is not None and s["l4"] not in taxonomy:
            add(r, "invalid_taxonomy_code", "error", s["l4"])
        if not s["contract"]:
            add(r, "missing_contract", "info")
        if name == "invoice" and not s["po"][0]:
            add(r, "missing_po", "warning")
        if suppliers is not None and s["supplier"] and (s["opco"], s["supplier"]) not in suppliers:
            add(r, "supplier_not_in_opco_master", "warning", s["supplier"])
        if materials is not None and s["item"] and (s["opco"], s["item"]) not in materials:
            add(r, "item_not_in_opco_master", "warning", s["item"])
        if sites is not None and s["site"] and sites.get(s["site"]) != s["supplier"]:
            add(r, "supplier_site_mismatch", "warning", f"{s['site']} / {s['supplier']}")
    return out

"""Supplier identity across ERP instances. Each OpCo's supplier record stays separate (IDs are never assumed to match).
Across OpCos, suppliers are grouped only on a strong match (same tax registration number, or identical normalised name), and in the REPORTING layer only
when a category manager has accepted that group (accepted=set of unified keys). accepted=None means the load layer: every proposed match is applied."""
import re
from .manufacturer import canon


def resolve(suppliers, lines, accepted=None):
    info = {}
    for s in suppliers:
        k = (s["opco_code"].strip().upper(), s["supplier_id"].strip().upper())
        nm = s["supplier_name"].strip() or s["legal_name"].strip()
        en = ((s.get("supplier_name_en") if s["supplier_name"].strip() else s.get("legal_name_en")) or "").strip()
        info[k] = (en or nm, re.sub(r"[^A-Z0-9]", "", s.get("tax_registration_no", "").upper()), s.get("supplier_country", "").strip())
    uni, disp, ctry, members = {}, {}, {}, {}
    for x in lines:
        k = (x["opco"], x["supplier"])
        if k not in uni:
            name, tax, country = info.get(k, ("", "", ""))
            c = canon(name)
            u = "TAX:" + tax if len(tax) >= 5 else c if len(c) >= 3 else None
            key = u if u and (accepted is None or u in accepted) else f"{k[0]}:{k[1]}"
            uni[k] = key
            disp.setdefault(key, name or f"{k[1]} ({k[0]})")
            if country:
                ctry.setdefault(key, country)
            if u:
                members.setdefault(u, set()).add(k)
        x["sup_u"] = uni[k]
    return disp, ctry, members

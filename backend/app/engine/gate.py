"""Reporting layer: the load-layer analysis restricted to what category managers have accepted."""
from . import harmonize as H
from .suppliers import resolve


def reporting(a, accepted_lines, sup_ok, mat_ok):
    n = len(a["po"])
    ip = [i for i in range(n) if a["ids"][i] in accepted_lines]
    ii = [i for i in range(len(a["invoice"])) if a["ids"][n + i] in accepted_lines]
    po, inv = [dict(a["po"][i]) for i in ip], [dict(a["invoice"][i]) for i in ii]
    disp, ctry, _ = resolve(a["raw_suppliers"], po + inv, sup_ok)  # suppliers merge across OpCos only when accepted

    def mask(f):  # an unaccepted manufacturer proposal is not reporting data
        return {**f, "mfr": None, "source": "Unknown", "confidence": None, "evidence": ["proposal pending category manager acceptance"]} if f["source"] == "Proposed" else f

    groups = H.build([("po", x) for x in po] + [("invoice", x) for x in inv], a["raw_materials"], a["decisions"], mat_ok)
    return {**a, "po_all": a["po"], "po": po, "invoice": inv, "res_po": [a["res_po"][i] for i in ip], "res_invoice": [a["res_invoice"][i] for i in ii],
            "mfr_po": [mask(a["mfr_po"][i]) for i in ip], "mfr_invoice": [mask(a["mfr_invoice"][i]) for i in ii], "pb_po": [a["pb_po"][i] for i in ip],
            "matches": [a["matches"][i] for i in ii], "groups": groups, "price": H.price_variation(groups, {("po", x["key"]): x for x in po}), "sup_names": disp, "sup_country": ctry}

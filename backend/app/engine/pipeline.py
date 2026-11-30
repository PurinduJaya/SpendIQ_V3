from . import classify as C, harmonize as H, manufacturer as MF, matching, pricebook as PB
from .standardize import FX, standardize
from .suppliers import resolve as resolve_suppliers
from .translate import enrich as add_english


def analyze(raw, now=None, decisions=None, frozen=None, force=False, cache=None):
    """RAW (current rows) -> standardized -> matched -> classified -> harmonized -> price signals."""
    raw = {**{k: [] for k in ("fx", "material", "service", "taxonomy", "contract", "opco", "supplier", "manufacturer", "contract_item")}, **raw}  # optional tables may be empty
    raw = add_english(raw, cache)  # English columns for French and Arabic text; raw values are untouched
    fx = FX(raw["fx"])
    po, inv = standardize("po", raw["po"], fx), standardize("invoice", raw["invoice"], fx)
    ok = lambda r, f: (r["opco_code"].strip().upper(), r[f].strip().upper())  # master data is per OpCo: the same ID in two ERPs is two different records
    mats = {ok(m, "material_id"): m for m in raw["material"]}
    svcs = {ok(s, "service_id"): s for s in raw["service"]}
    tax = C.Tax(raw["taxonomy"])
    ctr = {ok(c, "contract_number"): c["l4_code"].strip().upper() for c in raw["contract"] if c["l4_code"].strip()}
    lines = po + inv
    sup_names, sup_country, sup_members = resolve_suppliers(raw["supplier"], lines)
    ids = ["po|" + "|".join(map(str, x["key"])) for x in po] + ["invoice|" + "|".join(map(str, x["key"])) for x in inv]
    res = C.classify(lines, tax, mats, svcs, ctr, now, ids, None if force else frozen)
    cstats = C.stability(ids, res, frozen)
    mf = MF.enrich(lines, raw["material"], raw["manufacturer"], decisions)
    cats = [x["l4"] if x["l4"] in tax.l4 else (r["codes"][3] or "") for x, r in zip(po, res[:len(po)])]
    pb = PB.check(po, cats, tax, raw["contract"], raw["contract_item"], fx)
    multi = PB.multi_contract(PB.index_items(raw["contract_item"]), po)
    groups = H.build([("po", x) for x in po] + [("invoice", x) for x in inv], raw["material"], decisions)
    return {"ids": ids, "sup_members": sup_members, "raw_suppliers": raw["supplier"], "raw_materials": raw["material"], "decisions": decisions or {}, "pb_po": pb, "pb_multi": multi, "sup_names": sup_names, "sup_country": sup_country, "class_stats": cstats, "class_fresh": [(i, r) for i, r in zip(ids, res) if r["fresh"]], "opcos": raw["opco"], "suppliers": raw["supplier"], "fx": fx, "po": po, "invoice": inv, "tax": tax, "matches": matching.match(po, inv), "res_po": res[:len(po)], "res_invoice": res[len(po):], "mfr_po": mf[:len(po)], "mfr_invoice": mf[len(po):],
            "groups": groups, "price": H.price_variation(groups, {("po", x["key"]): x for x in po})}

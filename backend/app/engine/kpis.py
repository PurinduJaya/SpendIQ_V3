"""KPI engine: every KPI returns value, numerator, denominator, definition and source."""


def _k(name, num, den, definition, source):
    return {"kpi": name, "value": (100 * num / den if den else None), "numerator": num, "denominator": den,
            "definition": definition, "source": source, "note": None if den else "Insufficient data"}


def _s(rows):
    return sum(r["amount_base"] for r in rows if r["amount_base"] is not None)


def concentration(rows, key="supplier"):
    t = {}
    for r in rows:
        if r["amount_base"] is not None and r["amount_base"] > 0:
            t[r[key]] = t.get(r[key], 0) + r["amount_base"]
    v, tot = sorted(t.values(), reverse=True), sum(t.values())
    if not tot:
        return None
    return {"total": tot, "count": len(v), "top1": v[0] / tot, "top5": sum(v[:5]) / tot,
            "top10": sum(v[:10]) / tot, "hhi": sum((x / tot * 100) ** 2 for x in v)}


def compute(inv, matches, taxonomy, base_currency=None):
    """taxonomy: {l4_code: addressable True/False/None}; addressability is never assumed."""
    mm = {m["invoice"]: m for m in matches}
    known = [i for i in inv if taxonomy.get(i["l4"]) is not None and i["amount_base"] is not None]
    addr = [i for i in known if taxonomy[i["l4"]]]
    contract_l4 = {i["l4"] for i in inv if i["contract"]}

    def mtype(i):
        m = mm[i["key"]]
        if m["status"] == "no_po":
            return "no_po"
        if "invoice_before_po" in m["flags"]:
            return "retroactive_po"
        if m["status"] == "matched" and not i["contract"] and i["l4"] in contract_l4:
            return "off_contract"
        return None

    typed = [(i, mtype(i)) for i in addr]
    src = "invoice report + taxonomy master + PO matching"
    out = [_k("total_spend_base", _s(inv), _s(inv), f"Sum of invoice amounts in {base_currency or 'base currency (not set)'}; lines without an FX rate excluded", "invoice report"),
           _k("addressable_spend_pct", _s(addr), _s(known), "Addressable spend / spend with known addressability (taxonomy master)", src),
           _k("invoice_without_po_pct", _s([i for i in inv if mm[i["key"]]["status"] == "no_po"]), _s(inv), "Invoice spend with no PO reference / total invoice spend", "invoice report"),
           _k("maverick_rate_pct", _s([i for i, t in typed if t]), _s(addr), "No-PO, retroactive-PO and off-contract addressable spend / addressable spend", src)]
    out += [_k(f"maverick_{t}_pct", _s([i for i, x in typed if x == t]), _s(addr), f"Addressable spend of type {t} / addressable spend", src)
            for t in ("no_po", "retroactive_po", "off_contract")]
    out.append({"kpi": "excluded_missing_fx_lines", "value": sum(1 for i in inv if i["amount"] is not None and i["amount_base"] is None)})
    return out

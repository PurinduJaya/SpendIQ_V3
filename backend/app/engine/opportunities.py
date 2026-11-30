"""Opportunity engine. Reports Potential Opportunity Spend (spend associated with a signal). It never estimates savings."""
from collections import defaultdict

LABEL = "Potential Opportunity Spend: spend associated with an analytical signal, not an estimated saving"
TXT = {
    "non_po_reduction": ("invoiced with no PO", "Purchases are committed without a requisition or PO", "Review the top suppliers, then consider no-PO-no-pay or a catalogue/blanket PO"),
    "procurement_compliance": ("invoiced before the PO was created", "POs raised after the commitment (slow approval or late requisitioning)", "Review requisition-to-PO lead times and approval steps"),
    "contract_leakage": ("PO-backed without a contract reference in a category that has contract-linked spend", "An available contract is not being used or is not visible to buyers", "Check whether a contract covers these purchases and route them to it"),
}


def find(a, allowed=None, min_range=15.0):
    tax, out = a["tax"], []
    nm = lambda k: a.get("sup_names", {}).get(k, k)
    ok = lambda o: allowed is None or o in allowed
    rows = [(x, r, m) for x, r, m in zip(a["invoice"], a["res_invoice"], a["matches"]) if x["amount_base"] is not None]

    def cat(x, r):
        c = x["l4"] if x["l4"] in tax.l4 else (r["codes"][3] or "")
        return c, (tax.l4[c]["names"][3] if c else "Unclassified"), (tax.l4[c]["addr"] if c else None)

    def add(kind, opco, category, supplier, material, spend, evidence, driver, conf, step):
        out.append({"type": kind, "opco": opco, "category": category, "supplier": supplier, "material": material, "spend": spend, "evidence": evidence,
                    "driver": driver, "confidence": conf, "next_step": step, "label": LABEL})

    cl4 = {cat(x, r)[0] for x, r, m in rows if x["contract"]}
    b, cats = defaultdict(list), defaultdict(list)
    for x, r, m in rows:
        c, name, addr = cat(x, r)
        if not ok(x["opco"]) or not addr:  # addressability comes from the taxonomy and is never assumed
            continue
        cats[name].append(x)
        t = ("non_po_reduction" if m["status"] == "no_po" else "procurement_compliance" if "invoice_before_po" in m["flags"]
             else "contract_leakage" if m["status"] == "matched" and not x["contract"] and c in cl4 else None)
        if t:
            b[(t, x["opco"], name)].append(x)
    for (t, o, name), xs in b.items():
        by = defaultdict(float)
        for x in xs:
            by[x.get("sup_u", x["supplier"])] += x["amount_base"]
        top = max(by, key=by.get)
        add(t, o, name, nm(top), None, sum(by.values()), f"{len(xs)} addressable invoice lines {TXT[t][0]}; largest supplier {nm(top)} ({by[top] / sum(by.values()):.0%})", TXT[t][1], "Medium", TXT[t][2])
    for p in a["price"]:
        own = [o for o in p["observations_detail"] if ok(o["opco"])]
        if own and (p["range_pct"] or 0) >= min_range:
            add("price_harmonization", ", ".join(sorted({o["opco"] for o in own})), "", None, p["name"], sum((o["qty"] or 0) * o["price_base"] for o in own),
                f"{p['suppliers']} suppliers, {p['opcos']} OpCos, unit price spread {p['range_pct']:.0f}% (max vs min, base currency)",
                "Not controlled for quantity, specification, contract or terms", p["confidence"], "Check comparability first, then compare supplier terms across OpCos")
    for name, xs in cats.items():
        sp, by = defaultdict(float), set()
        for x in xs:
            sp[x.get("sup_u", x["supplier"])] += x["amount_base"]
            by.add(x["opco"])
        tot = sum(sp.values())
        if len(sp) >= 4 and len(by) >= 2 and max(sp.values()) / tot < .3:
            add("supplier_rationalization", ", ".join(sorted(by)), name, None, None, tot, f"{len(sp)} suppliers across {len(by)} OpCos; largest holds {max(sp.values()) / tot:.0%}",
                "OpCos may be sourcing independently", "Low", "Assess demand aggregation; check supply risk before consolidating")
    for g in a["groups"]:
        ms = [m for m in g["members"] if ok(m["opco"])]
        sp = sum(m["spend"] or 0 for m in ms)
        if len(g["opcos"]) >= 3 and len(g["members"]) >= 3 and sp:
            add("material_harmonization", ", ".join(sorted({m["opco"] for m in ms})), "", None, g["name"], sp, f"{len(g['members'])} descriptions across {len(g['opcos'])} OpCos",
                "Same item described differently by each OpCo", "Medium", "Review the proposed unified record and agree one standard description")
    return sorted(out, key=lambda o: -o["spend"])

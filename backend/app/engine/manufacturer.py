"""Manufacturer analysis and enrichment.
Stated manufacturers come from the Material Master and are never changed. Where one is missing, a manufacturer is PROPOSED (never written back)
from your own data: part numbers, descriptions, the supplier, and the optional Manufacturer Reference table.
Searching public online sources is not connected; a lookup provider can be added behind propose()."""
import re
from collections import Counter, defaultdict

SUFFIX = re.compile(r"\b(LTD|LIMITED|INC|LLC|CORP|CORPORATION|GMBH|CO|COMPANY|PLC|SA|AG|BV)\b")
PN_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-/.]{3,}")


def canon(s):
    return " ".join(SUFFIX.sub(" ", re.sub(r"[^A-Z0-9 ]", " ", (s or "").upper())).split())


def pn_norm(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def _split(s):
    return [a for a in re.split(r"[;|]", s or "") if a.strip()]


class Known:
    def __init__(self, materials, ref):
        self.names, self.alias, self.prefix, self.pn_owner = {}, {}, [], {}
        for m in materials:
            c = canon(m["manufacturer_name"])
            if c:
                self.names.setdefault(c, m["manufacturer_name"].strip())
                p = pn_norm(m["manufacturer_part_number"])
                if len(p) >= 4:
                    self.pn_owner.setdefault(p, c)
        for r in ref:
            c = canon(r["manufacturer_name"])
            if not c:
                continue
            self.names.setdefault(c, r["manufacturer_name"].strip())
            self.alias.update({canon(a): c for a in _split(r["aliases"]) if len(canon(a)) >= 3})
            self.prefix += [(pn_norm(p), c) for p in _split(r["part_number_prefixes"]) if len(pn_norm(p)) >= 3]
        for c in self.names:
            if len(c) >= 3:
                self.alias.setdefault(c, c)


def propose(x, m, kn, sup):
    """Returns (display name, confidence, evidence, alternatives) or None."""
    score, ev = defaultdict(float), defaultdict(list)
    text = " ".join([x["desc"], x.get("desc_en", ""), m.get("material_description", ""), m.get("material_description_en", "")])
    mp = pn_norm(m.get("manufacturer_part_number"))
    for t in {pn_norm(t) for t in PN_TOKEN.findall(text)} | ({mp} if mp else set()):
        if t in kn.pn_owner:
            c = kn.pn_owner[t]
            score[c] += .9
            ev[c].append(f"part number {t} is listed under {kn.names[c]} in the Material Master")
        for p, c in kn.prefix:
            if t.startswith(p) and not any("prefix" in e for e in ev[c]):
                score[c] += .6
                ev[c].append(f"part number prefix {p} belongs to {kn.names[c]} (Manufacturer Reference)")
    ct = " " + canon(text) + " "
    for a, c in kn.alias.items():
        if f" {a} " in ct and not any("appears" in e for e in ev[c]):
            score[c] += .7
            ev[c].append(f"'{a.title()}' appears in the description")
    h = sup.get((x["opco"], x["supplier"]))
    if h and sum(h.values()) >= 5:
        c, n = h.most_common(1)[0]
        if n / sum(h.values()) >= .8:
            score[c] += .3 * n / sum(h.values())
            ev[c].append(f"supplier {x['supplier']} mostly supplies {kn.names[c]} items ({n / sum(h.values()):.0%})")
    if not score:
        return None
    ranked = sorted(score.items(), key=lambda t: -t[1])
    top, ts = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0
    conf = "Low" if second and ts - second < .2 else "High" if ts >= 1.0 else "Medium" if ts >= .6 else "Low" if ts >= .3 else None
    if not conf:
        return None
    return kn.names[top], conf, ev[top], [kn.names[c] for c, s in ranked[1:3]]


def _r(mfr, source, conf, evidence, key, alts=()):
    return {"mfr": mfr, "source": source, "confidence": conf, "evidence": list(evidence), "key": key, "alternatives": list(alts)}


def enrich(lines, materials, ref, decisions=None):
    """One result per line: Stated (Material Master) / Accepted (reviewer) / Proposed (with evidence) / Unknown."""
    kn, decisions = Known(materials, ref), decisions or {}
    mat = {(m["opco_code"].strip().upper(), m["material_id"].strip().upper()): m for m in materials}
    sup = defaultdict(Counter)
    for x in lines:
        c = canon(mat.get((x["opco"], x["item"]), {}).get("manufacturer_name"))
        if c:
            sup[(x["opco"], x["supplier"])][c] += 1
    memo, out = {}, []
    for x in lines:
        m = mat.get((x["opco"], x["item"]), {})
        stated = (m.get("manufacturer_name") or "").strip()
        if stated:
            out.append(_r(stated, "Stated", "Stated", ["Material Master"], None))
            continue
        key = f"{x['opco']}|MFR|{x['item']}|{x['desc'].strip().lower()}"
        d = decisions.get(key)
        if d and d["decision"] == "Accepted":
            out.append(_r(d["anchor"], "Accepted", "Reviewed", [f"accepted by {d['actor']}"], key))
            continue
        mk = (x["opco"], x["item"], x["desc"], x["supplier"])
        if mk not in memo:
            memo[mk] = propose(x, m, kn, sup)
        p = memo[mk]
        if d and d["decision"] == "Rejected":
            out.append(_r(None, "Unknown", None, ["proposal rejected by reviewer"], key))
        elif p:
            out.append(_r(p[0], "Proposed", p[1], p[2], key, p[3]))
        else:
            out.append(_r(None, "Unknown", None, ["no evidence found in descriptions, part numbers or supplier"], key))
    return out

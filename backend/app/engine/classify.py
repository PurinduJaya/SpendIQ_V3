"""Rule-based classification against the authoritative taxonomy (provider-agnostic; an LLM can be added behind the same output shape).
Never overwrites the internal class, never invents a category: L4 -> L3 -> L2 -> L1 -> Unclassified."""
import hashlib
import math
import re
from .textnorm import ar_light_stem, words as _words
from collections import Counter, defaultdict
from datetime import datetime, timezone

MODEL = "rules-v1"
STOP = {"and", "the", "of", "for", "with", "to", "in", "per", "pcs", "unit", "units", "model", "type", "demo",
        "de", "du", "des", "la", "le", "les", "un", "une", "et", "ou", "pour", "avec", "sans", "en", "sur", "par", "au", "aux", "dans",  # French
        "في", "من", "على", "الي", "عن", "مع", "و", "او"}  # Arabic


def stem(t):
    if t.endswith("ies") and len(t) > 4:
        return t[:-3] + "y"
    if re.search(r"(s|x|z|ch|sh)es$", t) and len(t) > 4:
        return t[:-2]
    return t[:-1] if t.endswith("s") and not t.endswith("ss") and len(t) > 3 else t


def toks(s):
    """Words of a text in English, French or Arabic (accents and Arabic letter variants folded; Arabic article and prefixes removed)."""
    return {(ar_light_stem(t) if "\u0621" <= t[0] <= "\u064a" else stem(t)) for t in _words(s) if t not in STOP and (len(t) > 1 or t.isdigit())}


def _t2(d, key):
    """Tokens of a field and of its English translation (`<key>_en`), when there is one."""
    return toks((d.get(key) or "") + " " + (d.get(key + "_en") or ""))


class Tax:
    def __init__(self, rows):
        self.l4, names = {}, {}
        for r in rows:
            c = r["l4_code"].strip().upper()
            if not c:
                continue
            codes = [r[f"l{i}_code"].strip().upper() for i in (1, 2, 3)] + [c]
            nm = [r[f"l{i}_description"].strip() for i in (1, 2, 3, 4)]
            ne = [(r.get(f"l{i}_description_en") or "").strip() for i in (1, 2, 3, 4)]  # the customer's taxonomy may itself be in French or Arabic
            self.l4[c] = {"codes": codes, "names": nm, "names_en": ne, "nt": toks(nm[3] + " " + ne[3]), "dt": toks(r["l4_definition"] + " " + (r.get("l4_definition_en") or "")),
                          "led": r["led_category"].strip(), "addr": {"addressable": True, "non-addressable": False}.get(r["addressability"].strip().lower())}
            for i in range(3):
                names[(i + 1, codes[i])] = nm[i] + " " + ne[i]
        n, df = len(self.l4), Counter(t for d in self.l4.values() for t in d["nt"])
        self.w = {t: math.log((1 + n) / (1 + k)) + 1 for t, k in df.items()}
        for d in self.l4.values():
            d["ws"] = sum(self.w[t] for t in d["nt"])
        self.nodes = {lv: {c: toks(nm) for (l, c), nm in names.items() if l == lv} for lv in (1, 2, 3)}

    def chain(self, lv, code):
        return next(d["codes"][:lv] for d in self.l4.values() if d["codes"][lv - 1] == code)


def _hist(lines, field):
    h = defaultdict(Counter)
    for x in lines:
        if x["l4"]:
            h[(x["opco"], x[field])][x["l4"]] += 1
    return h


def line_hash(x, m, s, contract_l4):
    """Fingerprint of everything about a line that the classification is allowed to depend on."""
    parts = [x["desc"].strip().lower(), m.get("material_description", ""), m.get("material_group", ""), m.get("existing_category", "") or s.get("existing_category", ""),
             s.get("service_description", ""), x["supplier"], x["gl"], x["contract"], contract_l4.get((x["opco"], x["contract"]), ""), x["item"]]
    return hashlib.sha1("\x1f".join(str(p) for p in parts).encode()).hexdigest()[:16]


def classify(lines, tax: Tax, mats=None, svcs=None, contract_l4=None, now=None, ids=None, frozen=None):
    """frozen: {line id: {"hash", "data"}}. A line whose details are unchanged keeps its earlier classification (stability across loads)."""
    mats, svcs, contract_l4 = mats or {}, svcs or {}, contract_l4 or {}
    now = now or datetime.now(timezone.utc).isoformat(timespec="seconds")
    sup, gl = _hist(lines, "supplier"), _hist(lines, "gl")
    out, hs, fr = [], [], []
    for i, x in enumerate(lines):
        m, s = mats.get((x["opco"], x["item"]), {}), svcs.get((x["opco"], x["item"]), {})
        h = line_hash(x, m, s, contract_l4)
        hs.append(h)
        f = frozen.get(ids[i]) if frozen and ids else None
        if f and f["hash"] == h:
            out.append({**f["data"], "key": x["key"], "opco": x["opco"]})
            fr.append(False)
            continue
        fr.append(True)
        src = {"line description": toks(x["desc"] + " " + x.get("desc_en", "")), "material description": _t2(m, "material_description"), "material group": _t2(m, "material_group"),
               "existing category": _t2(m, "existing_category") | _t2(s, "existing_category"), "service description": _t2(s, "service_description")}
        text = set().union(*src.values())
        cands = []
        for c, d in tax.l4.items():
            hit = d["nt"] & text
            cov = sum(tax.w[t] for t in hit) / d["ws"] if d["nt"] else 0
            dh = len((d["dt"] - d["nt"]) & text)
            tx = cov + .3 * min(1, dh / 3)
            h = 0.0
            for H, f in ((sup[(x["opco"], x["supplier"])], 1), (gl[(x["opco"], x["gl"])], 1)):  # historical evidence, leave-one-out so a line never supports itself
                n = sum(H.values()) - (1 if x["l4"] else 0)
                if n >= 5:
                    h += .4 * (H[c] - (1 if c == x["l4"] else 0)) / n
            k = 1.0 if contract_l4.get((x["opco"], x["contract"])) == c else 0.0
            cands.append((tx + h + k, tx, h, k, c, hit | ((d["dt"] - d["nt"]) & text)))
        cands.sort(key=lambda t: (-t[0], t[4]))
        if not cands:
            out.append({"opco": x["opco"], "key": x["key"], "codes": [None] * 4, "level": None, "confidence": None, "score": 0, "evidence": ["no taxonomy loaded"],
                        "rationale": "Unable to determine: taxonomy master not loaded", "alternatives": [], "rules": [], "model": MODEL, "classified_at": now})
            continue
        tot, tx, h, k, c, hit = cands[0]
        margin = tot - (cands[1][0] if len(cands) > 1 else 0)
        ev, rules = [], []
        conf = "High" if (tx >= .99 and margin >= .2) or (k and tx >= .5) else "Medium" if (tx >= .5 or tot >= 1.0) else "Low" if tot >= .4 else None
        if conf:
            codes, level = tax.l4[c]["codes"], "L4"
            if tx:
                ev.append("matched words " + ", ".join(sorted(hit)) + " in " + ", ".join(n for n, t in src.items() if hit & t)); rules.append("taxonomy-text-match")
            if k:
                ev.append(f"contract {x['contract']} is mapped to this L4"); rules.append("contract-l4")
            if h:
                ev.append(f"historical supplier/GL classification supports it (+{h:.2f})"); rules.append("history")
        else:  # fall back to the deepest higher level the text names unambiguously
            codes, level, conf = [None] * 4, None, None
            for lv in (3, 2, 1):
                hits = [cd for cd, nt in tax.nodes[lv].items() if nt and nt <= text]
                if len(hits) == 1:
                    ch = tax.chain(lv, hits[0])
                    codes, level, conf = ch + [None] * (4 - lv), f"L{lv}", "Medium"
                    ev.append(f"text names the L{lv} category only; no reliable L4"); rules.append(f"fallback-l{lv}")
                    break
        out.append({"opco": x["opco"], "key": x["key"], "codes": codes, "level": level, "confidence": conf or ("Low" if level else None),
                    "score": round(tot, 2), "evidence": ev or ["insufficient evidence"],
                    "rationale": ("Classified to " + level + " on: " + "; ".join(ev)) if level else "Unable to determine: evidence below threshold",
                    "alternatives": [{"l4": t[4], "score": round(t[0], 2)} for t in cands[1:3] if t[0] > .2], "rules": rules, "model": MODEL, "classified_at": now})
    for r, h, fz in zip(out, hs, fr):
        r["hash"], r["fresh"] = h, fz
    return out


def stability(ids, res, frozen):
    """How many already-classified lines kept the same classification at this refresh."""
    reused = changed = same = new = 0
    for i, r in zip(ids, res):
        f = (frozen or {}).get(i)
        if not r["fresh"]:
            reused += 1
        elif f:
            changed += 1
            same += f["data"]["codes"] == r["codes"] and f["data"]["level"] == r["level"]
        else:
            new += 1
    overlap = reused + changed
    return {"lines": len(res), "new_lines": new, "reused": reused, "changed": changed, "overlap": overlap, "unchanged": reused + same,
            "stability": round(100 * (reused + same) / overlap, 1) if overlap else None}


def compare(lines, res, tax: Tax):
    cov, agree, dev, unclass = Counter(), {lv: [0, 0] for lv in (1, 2, 3, 4)}, [], 0
    for x, r in zip(lines, res):
        d = int(r["level"][1]) if r["level"] else 0
        for lv in range(1, d + 1):
            cov[lv] += 1
        c = x["l4"]
        if not c:
            unclass += 1
            continue
        if c not in tax.l4:
            continue  # invalid internal code: reported by data quality
        diff = None
        for lv in range(1, d + 1):
            agree[lv][1] += 1
            if tax.l4[c]["codes"][lv - 1] == r["codes"][lv - 1]:
                agree[lv][0] += 1
            elif diff is None:
                diff = lv
        if diff:
            dev.append({"key": x["key"], "opco": x["opco"], "internal_l4": c, "ai_level": r["level"], "ai_code": r["codes"][d - 1],
                        "first_difference_level": diff, "confidence": r["confidence"], "amount": x["amount_base"], "evidence": r["evidence"]})
    n, pc = len(lines), lambda a, b: round(100 * a / b, 1) if b else None
    return {"summary": {"lines": n, "internal_unclassified": unclass, "ai_unclassified": n - cov[1],
                        **{f"ai_coverage_l{lv}_pct": pc(cov[lv], n) for lv in (4, 3, 2)},
                        **{f"match_l{lv}_pct": pc(*agree[lv]) for lv in (1, 2, 3, 4)},
                        "deviations": len(dev), "high_confidence_deviations": sum(1 for d in dev if d["confidence"] == "High")}, "deviations": dev}


def l1_before_after(lines, res, tax: Tax):
    """Spend by L1 using the internal class (before AI) vs the AI class (after AI), base currency."""
    name = {}
    for d in tax.l4.values():
        name[d["codes"][0]] = d["names"][0]
    b, a = Counter(), Counter()
    for x, r in zip(lines, res):
        v = x["amount_base"]
        if v is None:
            continue
        b[name.get(tax.l4[x["l4"]]["codes"][0]) if x["l4"] in tax.l4 else "Unclassified"] += v
        a[name.get(r["codes"][0]) if r["codes"][0] else "Unclassified"] += v
    return [{"l1": k, "before_ai": b[k], "after_ai": a[k], "change": a[k] - b[k]} for k in sorted(set(b) | set(a))]

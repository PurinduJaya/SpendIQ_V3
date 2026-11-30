"""Automatic English columns for French and Arabic text.
Every text field of every master and transaction table gets an English counterpart (`<column>_en`), plus `source_language` and `translation_confidence` on the row.
The raw values are never changed. Translation is done by a provider: the built-in procurement glossary (offline, always available, a literal gloss) or,
only when the platform owner has configured it AND the customer has allowed it, a language model that returns fluent English."""
import csv
import io
import json
import re
import urllib.request
from functools import lru_cache
from . import glossary_data as G
from . import textnorm
from .schemas import SCHEMAS
from .textnorm import ar_light_stem, detect, fold

TRANSLATE_COLS = {
    "po": ("line_description",), "invoice": ("line_description",),
    "supplier": ("supplier_name", "legal_name", "supplier_country", "supplier_type"), "site": ("site_name", "site_country"),
    "material": ("material_description", "material_group", "manufacturer_name", "existing_category"), "service": ("service_description", "service_type", "existing_category"),
    "taxonomy": ("l1_description", "l2_description", "l3_description", "l4_description", "l4_definition"), "gl": ("gl_description", "gl_group"),
    "cost_centre": ("cost_centre_description",), "opco": ("opco_name", "country"), "contract_item": ("item_description", "price_note"),
    "buyer": ("buyer_name",), "manufacturer": ("manufacturer_name",)}
NAME_COLS = {"supplier_name", "legal_name", "site_name", "buyer_name", "manufacturer_name", "opco_name"}
_TOKEN = re.compile(r"[A-Za-z\u00c0-\u017f0-9]+(?:[-./][A-Za-z\u00c0-\u017f0-9]+)*|[\u0621-\u064a\u064b-\u0652\u0640]+")
_ARB = re.compile("[\u0621-\u064a]")


def _load(txt):
    d, ph = {}, {}
    for e in re.split(r"[;\n]", txt):
        if "=" in e:
            k, v = e.split("=", 1)
            t = tuple(fold(k).replace("'", " ").split())
            if t:
                (ph if len(t) > 1 else d)[t if len(t) > 1 else t[0]] = v.strip()
    return d, ph


FR_D, FR_P = _load(G.FR)
AR_D, AR_P = _load(G.AR)
# French words that are also ordinary English words are left out, so that English text is never mistaken for French
FR_AMBIGUOUS = {"location", "assistance", "tour", "pose", "licence", "formation", "bureau"}
textnorm.FR_VOCAB.update(k for k, v in FR_D.items() if v.lower().replace(" ", "") != k and k not in FR_AMBIGUOUS)


def _lookup_fr(f):
    for c in (f, f[:-1] if f.endswith(("s", "x")) else None, f[:-3] + "al" if f.endswith("aux") else None, f[:-1] if f.endswith("e") else None, f[:-2] if f.endswith("es") else None):
        if c and c in FR_D:
            return FR_D[c]
    return None


def _lookup_ar(f):
    """Returns (english, connector) where connector is a word implied by an attached prefix ('for', 'with', 'and')."""
    for pre, link in (("", ""), ("لل", "for"), ("وال", "and"), ("بال", "with"), ("ال", ""), ("ل", "for"), ("وب", "with"), ("ب", "with"), ("و", "and")):
        if pre and not f.startswith(pre):
            continue
        rest = f[len(pre):]
        if len(rest) < 2:
            continue
        for c in (rest, ar_light_stem(rest) if pre else None, rest[:-2] + "ه" if rest.endswith("ات") else None, rest[:-2] if rest.endswith(("ون", "ين")) else None, rest[:-1] if rest.endswith(("ي", "ه")) else None):
            if c and c in AR_D:
                return AR_D[c], link
    return None, ""


def _units(text, lang, name):
    """Split into ('w', english, known) words, ('n', token) numbers/codes, ('l', english) connectors and ('b',) run breaks."""
    toks = [m for m in _TOKEN.findall(text or "")]
    f = [fold(t) for t in toks]
    P, D, out, i = (AR_P, AR_D) if lang in ("ar", "mixed") else (FR_P, FR_D), None, [], 0
    while i < len(toks):
        t, ft = toks[i], f[i]
        if any(c.isdigit() for c in t):
            out.append(("n", t))
            i += 1
            continue
        hit = None
        for n in (4, 3, 2):  # longest phrase first
            key = tuple(f[i:i + n])
            if len(key) == n:
                p = (AR_P.get(key) if _ARB.search(t) else None) or (FR_P.get(key) if not _ARB.search(t) else None)
                if p:
                    hit = (n, p)
                    break
        if hit:
            out.append(("w", hit[1], True))
            i += hit[0]
            continue
        if _ARB.search(t):
            if ft in G.AR_LINK or fold(G.AR_LINK.get(ft, "")) and ft in G.AR_LINK:
                out.append(("l", G.AR_LINK[ft]))
            else:
                en, link = _lookup_ar(ft)
                if link:
                    out.append(("l", link))
                out.append(("w", en, True) if en else ("w", t, False))
        else:
            if ft in G.FR_DROP:
                out.append(("b",)) if False else None
            elif ft in G.FR_LINK and lang == "fr":
                out.append(("l", G.FR_LINK[ft]))
            else:
                en = _lookup_fr(ft) if lang in ("fr",) else (_lookup_fr(ft) if ft in FR_D and lang == "mixed" else None)
                if en:
                    out.append(("w", en, True))
                elif t[:1].isupper() or lang in ("mixed", "en") or len(t) <= 2 or ft in EN_COMMON:
                    out.append(("n", t))  # brands, models and codes stay exactly where they are
                else:
                    out.append(("w", t, False))  # a lower-case word the glossary does not know: kept, and it lowers the confidence
        i += 1
    return out


EN_COMMON = set("lan wan sim ip lte gsm sms usb ups hdmi sap erp bts rru bbu gps vat kva kw w v mm cm m km kg g gb tb mb mbps gbps ghz mhz khz pcs pc ft l ml a ah db dbm ac dc hz".split())


@lru_cache(maxsize=300000)
def translate_text(text, kind="text"):
    """-> (english, confidence 0..1, source). A literal gloss from the built-in glossary: good for matching and for reading, not a fluent translation."""
    text = (text or "").strip()
    lang = detect(text)
    if lang in ("", "en"):
        return text, 1.0, "original"
    name = kind == "name"
    us = _units(text, lang, name)
    runs, cur, lead = [], [], None
    for u in us:
        if u[0] == "w":
            cur.append(u)
        else:
            if cur:
                runs.append(("run", cur))
                cur = []
            runs.append(("x", u))
    if cur:
        runs.append(("run", cur))
    if name:  # a leading 'Société / شركة' becomes the trailing 'Company'
        words = [r for r in runs if r[0] == "run"]
        first = fold(text.split()[0]) if text.split() else ""
        if words and first in {fold(c) for c in (G.FR_COMPANY | G.AR_COMPANY)} and words[0][1][0][1].lower() in ("company", "establishment", "group", "enterprise", "establishments", "llc"):
            lead = words[0][1].pop(0)
            if not words[0][1]:
                runs.remove(words[0])
    parts, known, total = [], 0, 0
    for kind_, v in runs:
        if kind_ == "run":
            ws = list(v)
            total += len(ws)
            known += sum(1 for w in ws if w[2])
            if lang in ("ar", "mixed") or (lang == "fr" and not name):
                ws = ws[::-1]
            parts.extend(w[1] for w in ws)
        elif v[0] == "n":
            parts.append(v[1])
        elif v[0] == "l":
            parts.append(v[1])
    if lead:
        parts.append(lead[1])
        total += 1
        known += 1 if lead[2] else 0
    en = " ".join(p for p in parts if p).strip()
    en = (en[:1].upper() + en[1:]) if en else text
    conf = round(known / total, 2) if total else 1.0
    if name:
        conf = min(conf, 0.6)
    return en, conf, "glossary"


class GlossaryProvider:
    name = "glossary"

    def translate(self, items):
        return [(*translate_text(t, k), detect(t)) for t, k in items]


class LLMProvider:
    """Fluent translation by an outside language model. Used only when configured by the platform owner and allowed by the customer; on any failure the glossary result is used."""
    name = "llm"

    def __init__(self, api_key, model="claude-haiku-5-5", post=None, batch=40):
        self.key, self.model, self.batch = api_key, model, batch
        self.post = post or self._post
        self.fallback = GlossaryProvider()

    def _post(self, body):
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(), method="POST",
                                     headers={"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())

    def _batch(self, items):
        texts = [{"text": t, "kind": "proper name" if k == "name" else "description"} for t, k in items]
        body = {"model": self.model, "max_tokens": 4000, "system": (
            "You translate procurement master data (item descriptions, supplier names, categories) from Arabic or French into concise English. "
            "Keep part numbers, model codes, brand names and numbers unchanged. For proper names give the usual English form or a plain transliteration. "
            "Reply with ONLY a JSON array of strings, the same length and order as the input, with no other text."),
            "messages": [{"role": "user", "content": json.dumps(texts, ensure_ascii=False)}]}
        res = self.post(body)
        txt = "".join(b.get("text", "") for b in res.get("content", []) if b.get("type") == "text").strip()
        txt = re.sub(r"^```(?:json)?|```$", "", txt).strip()
        out = json.loads(txt)
        if not isinstance(out, list) or len(out) != len(items) or not all(isinstance(x, str) and x.strip() for x in out):
            raise ValueError("unexpected reply")
        return out

    def translate(self, items):
        res = []
        for i in range(0, len(items), self.batch):
            chunk = items[i:i + self.batch]
            try:
                res.extend((en.strip(), 0.9, "llm", detect(t)) for en, (t, k) in zip(self._batch(chunk), chunk))
            except Exception:  # never block a load: fall back to the glossary for this batch
                res.extend(self.fallback.translate(chunk))
        return res


def make_provider(provider="glossary", allowed=False, api_key="", model="claude-haiku-5-5"):
    """The language model is used only when it is configured (provider 'llm' and a key) AND the organisation has allowed it."""
    if provider == "llm" and api_key and allowed:
        return LLMProvider(api_key, model)
    return GlossaryProvider()


def _need(raw):
    """{(text, kind): language} for every non-English text in the data."""
    need = {}
    for ds, cols in TRANSLATE_COLS.items():
        for r in raw.get(ds, ()):
            for c in cols:
                v = (r.get(c) or "").strip()
                if v and (v, "name" if c in NAME_COLS else "text") not in need:
                    need[(v, "name" if c in NAME_COLS else "text")] = detect(v)
    return {k: l for k, l in need.items() if l not in ("", "en")}


def enrich(raw, cache=None):
    """Returns a copy of `raw` in which each row of a translated table also carries `<col>_en`, `source_language` and `translation_confidence`.
    `cache` (optional) is anything with tr_get(texts) -> {text: (english, confidence, source)}, for translations stored earlier (for example from a language model)."""
    need = _need(raw)
    got = cache.tr_get(sorted({t for t, _ in need})) if cache and need else {}
    tr = {}
    for (t, k), lang in need.items():
        en, conf, src = got.get(t) or translate_text(t, k)
        tr[(t, k)] = (en, conf, lang)
    out = dict(raw)
    for ds, cols in TRANSLATE_COLS.items():
        rows = []
        for r in raw.get(ds, ()):
            n, langs, conf = dict(r), set(), 1.0
            for c in cols:
                v = (r.get(c) or "").strip()
                hit = tr.get((v, "name" if c in NAME_COLS else "text")) if v else None
                n[c + "_en"] = hit[0] if hit else v
                if hit:
                    langs.add(hit[2])
                    conf = min(conf, hit[1])
            n["source_language"] = "+".join(sorted(langs)) if langs else "en"
            n["translation_confidence"] = conf if langs else ""
            rows.append(n)
        if ds in raw:
            out[ds] = rows
    return out


def translate_pending(repo, provider, limit=None):
    """Translate and STORE every non-English text not yet stored (used with a language model; the glossary needs no storage)."""
    raw = {ds: repo.rows(ds) for ds in TRANSLATE_COLS}
    need = _need(raw)
    have = repo.tr_get(sorted({t for t, _ in need}))
    todo = [(t, k) for (t, k) in need if t not in have]
    batch = todo[:limit] if limit else todo
    res = provider.translate(batch) if batch else []
    repo.tr_put([(t, lang, en, src, conf) for (t, k), (en, conf, src, lang) in zip(batch, res)])
    return {"provider": provider.name, "non_english_texts": len(need), "already_stored": len(have), "translated_now": len(batch), "remaining": len(todo) - len(batch)}


def language_summary(enriched):
    """Rows by source language for each table, for the console."""
    out = {}
    for ds in TRANSLATE_COLS:
        rows = enriched.get(ds) or []
        if rows:
            c = {}
            for r in rows:
                c[r["source_language"]] = c.get(r["source_language"], 0) + 1
            out[ds] = c
    return out


def browse(rows, ds, q="", limit=100, offset=0):
    """Rows of one table with each text column followed by its English column. `rows` must already carry the English columns (see enrich)."""
    tc, cols = TRANSLATE_COLS.get(ds, ()), []
    for c in SCHEMAS[ds].cols:
        cols.append(c)
        if c in tc:
            cols.append(c + "_en")
    if tc:
        cols += ["source_language", "translation_confidence"]
    if q:
        f = fold(q)
        rows = [r for r in rows if f in fold(" ".join(str(r.get(c, "")) for c in cols))]
    return {"table": ds, "label": SCHEMAS[ds].label, "columns": cols, "total": len(rows), "rows": [{c: r.get(c, "") for c in cols} for r in rows[offset:offset + limit]]}


def browse_csv(rows, ds, q=""):
    """The same view as a CSV that opens correctly in Excel with Arabic and French (UTF-8 with a byte-order mark)."""
    b = browse(rows, ds, q, limit=10 ** 9)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(b["columns"])
    for r in b["rows"]:
        w.writerow([r[c] for c in b["columns"]])
    return ("\ufeff" + out.getvalue()).encode("utf-8")

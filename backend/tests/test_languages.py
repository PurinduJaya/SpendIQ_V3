"""French and Arabic data: reading, English columns, classification, unified material master, supplier matching, price signals, stored translations, consent."""
import copy
import csv
import io
import json
import unittest
from app.engine import translate as TR
from app.engine.ingest import decode_text, ingest
from app.engine.pipeline import analyze
from app.engine.repo import Repo
from app.engine.schemas import SCHEMAS
from app.engine.textnorm import detect, fold, words


def row(ds, **kw):
    r = {c: "" for c in SCHEMAS[ds].cols}
    r.update(kw)
    r["_row"] = 1
    return r


def csv_bytes(ds, rows, enc="utf-8"):
    b = io.StringIO()
    w = csv.writer(b)
    w.writerow(SCHEMAS[ds].cols)
    for r in rows:
        w.writerow([r.get(c, "") for c in SCHEMAS[ds].cols])
    return b.getvalue().encode(enc)


SW = {"QAT": "Network switch 48 port", "TUN": "Commutateur réseau 48 ports", "KWT": "مفتاح شبكة 48 منفذ"}
MT = {"QAT": "Preventive maintenance service", "TUN": "Prestation de maintenance préventive", "KWT": "خدمة صيانة دورية للمعدات"}
PRICE = {"QAT": "250", "TUN": "270", "KWT": "300"}


def dataset():
    tax = [row("taxonomy", l1_code="IT", l1_description="Information Technology", l2_code="NET", l2_description="Network", l3_code="SWI", l3_description="Switching",
               l4_code="SW01", l4_description="Network switches", l4_definition="Ethernet switch 48 port", addressability="Addressable", led_category="Group Led"),
           row("taxonomy", l1_code="FAC", l1_description="Facilities", l2_code="MNT", l2_description="Maintenance", l3_code="PM", l3_description="Planned maintenance",
               l4_code="MT01", l4_description="Maintenance services", l4_definition="preventive maintenance of equipment", addressability="Addressable", led_category="OpCo Led")]
    sup = [row("supplier", opco_code="QAT", supplier_id="S1", supplier_name="Qatari Telecommunications Company"),
           row("supplier", opco_code="KWT", supplier_id="S9", supplier_name="شركة الاتصالات القطرية"),
           row("supplier", opco_code="TUN", supplier_id="S5", supplier_name="Société Tunisienne de Maintenance Industrielle")]
    po, n = [], 0
    for desc in (SW, MT):
        for oc, d in desc.items():
            n += 1
            po.append(row("po", opco_code=oc, po_number=f"P{n}", po_line_no="1", po_created_date="2026-02-01", supplier_id={"QAT": "S1", "KWT": "S9", "TUN": "S5"}[oc],
                          line_description=d, quantity="10", unit_price=PRICE[oc] if desc is SW else "40", currency="USD", uom="EA"))
    fx = [row("fx", currency="USD", rate_to_base="1", effective_date="2026-01-01", base_currency="USD")]
    return {"taxonomy": tax, "supplier": sup, "po": po, "invoice": [], "fx": fx}


class Reading(unittest.TestCase):
    def test_fold_detect_words(self):
        self.assertEqual(fold("Câble Réseau"), "cable reseau")
        self.assertEqual(words("سعر ٤٥٠ ريال"), ["سعر", "450", "ريال"])  # Arabic digits become 0-9
        self.assertEqual(fold("أَحْمَد إبراهيم"), "احمد ابراهيم")  # diacritics and alef variants unified
        self.assertEqual([detect(s) for s in ("Network switch 48 port", "Prestation de maintenance", "خدمة صيانة", "Cisco 2960X مفتاح", "1234")], ["en", "fr", "ar", "mixed", ""])

    def test_files_saved_by_excel_in_arabic_or_french_code_pages(self):
        ar, fr = "شركة الاتصالات القطرية", "Société Générale"
        for name, enc in ((ar, "cp1256"), (ar, "utf-8"), (ar, "utf-16"), (fr, "cp1252"), (fr, "utf-8")):
            data = csv_bytes("supplier", [row("supplier", opco_code="QAT", supplier_id="S1", supplier_name=name)], enc)
            res = ingest("supplier", data, "s.csv")
            self.assertEqual((res["status"], res["rows"][0]["supplier_name"]), ("validated", name), enc)
        warn = ingest("supplier", csv_bytes("supplier", [row("supplier", opco_code="QAT", supplier_id="S1", supplier_name=ar)], "cp1256"), "s.csv")["issues"]
        self.assertIn("encoding_converted", [i["rule"] for i in warn])


class Translating(unittest.TestCase):
    def test_glossary_translates_common_procurement_text(self):
        T = lambda s, k="text": TR.translate_text(s, k)[0]
        self.assertEqual(T("مفتاح شبكة 48 منفذ"), "Network switch 48 port")
        self.assertEqual(T("Commutateur réseau 48 ports"), "Network switch 48 ports")
        self.assertEqual(T("Prestation de maintenance préventive"), "Preventive maintenance service")
        self.assertEqual(T("خدمة صيانة دورية للمعدات"), "Periodic maintenance service for equipment")
        self.assertEqual(T("Groupe électrogène 100 kVA"), "Generator 100 kVA")
        self.assertEqual(T("Cisco 2960X مفتاح"), "Cisco 2960X switch")  # brand and model kept
        self.assertEqual(T("DEMO Mfr 1 Commutateur réseau 10 DM-010"), "DEMO Mfr 1 network switch 10 DM-010")  # brands are not reordered with the words around them
        self.assertEqual(T("Serveur Dell R740"), "Server Dell R740")
        self.assertEqual(T("شركة الاتصالات القطرية", "name"), "Qatari telecommunications company")
        self.assertEqual(TR.translate_text("Network switch 48 port"), ("Network switch 48 port", 1.0, "original"))

    def test_unknown_words_lower_the_confidence_and_are_kept(self):
        en, conf, src = TR.translate_text("Commutateur zorglub 48 ports")
        self.assertIn("zorglub", en.lower())
        self.assertLess(conf, 0.8)

    def test_enrich_adds_english_columns_and_never_changes_the_raw_values(self):
        raw = dataset()
        before = copy.deepcopy(raw)
        out = TR.enrich(raw)
        self.assertEqual(raw, before)
        kw = next(r for r in out["po"] if r["opco_code"] == "KWT" and "مفتاح" in r["line_description"])
        self.assertEqual((kw["line_description_en"], kw["source_language"]), ("Network switch 48 port", "ar"))
        qa = next(r for r in out["po"] if r["opco_code"] == "QAT")
        self.assertEqual((qa["line_description_en"], qa["source_language"], qa["translation_confidence"]), (qa["line_description"], "en", ""))
        self.assertEqual(next(r for r in out["supplier"] if r["supplier_id"] == "S9")["supplier_name_en"], "Qatari telecommunications company")

    def test_every_table_gets_english_columns(self):
        for ds in TR.TRANSLATE_COLS:
            self.assertTrue(all(c in SCHEMAS[ds].cols for c in TR.TRANSLATE_COLS[ds]), ds)


class Enrichment(unittest.TestCase):
    def setUp(self):
        self.a = analyze(dataset())

    def test_french_and_arabic_lines_are_classified_like_the_english_one(self):
        res = {x["key"][0] + x["key"][1]: r for x, r in zip(self.a["po"], self.a["res_po"])}
        for oc in ("QAT", "TUN", "KWT"):
            n = {"QAT": 1, "TUN": 2, "KWT": 3}[oc]
            self.assertEqual(res[oc + f"P{n}"]["codes"][3], "SW01", oc)
            self.assertEqual(res[oc + f"P{n + 3}"]["codes"][3], "MT01", oc)

    def test_unified_material_master_groups_all_three_languages_and_is_named_in_english(self):
        g = next(g for g in self.a["groups"] if {m["opco"] for m in g["members"]} == {"QAT", "TUN", "KWT"} and "switch" in g["name"].lower())
        self.assertTrue(g["name"].isascii())
        self.assertEqual(sorted(m["desc"] if "desc" in m else m["text"] for m in g["members"]), sorted(SW.values()))
        self.assertEqual({m["text_en"].lower().rstrip("s") for m in g["members"]}, {"network switch 48 port"})

    def test_price_variation_now_compares_across_languages(self):
        rows = [p for p in self.a["price"] if "switch" in p["name"].lower()]
        self.assertEqual((len(rows), rows[0]["opcos"], rows[0]["observations"]), (1, 3, 3))
        self.assertEqual((round(rows[0]["min"]), round(rows[0]["max"])), (250, 300))

    def test_suppliers_with_the_same_name_in_two_languages_are_proposed_as_one(self):
        self.assertTrue(any(len(v) == 2 for v in self.a["sup_members"].values()))
        self.assertTrue(all(n.isascii() for n in self.a["sup_names"].values()))  # shown in English; the original name stays in the data

    def test_the_taxonomy_itself_may_be_in_french(self):
        raw = dataset()
        raw["taxonomy"][0].update(l4_description="Commutateurs réseau", l4_definition="Commutateur Ethernet 48 ports", l3_description="Commutation", l2_description="Réseau", l1_description="Informatique")
        res = analyze(raw)["res_po"]
        self.assertEqual(res[0]["codes"][3], "SW01")  # an English description finds a French category
        self.assertEqual(res[2]["codes"][3], "SW01")


class Browsing(unittest.TestCase):
    def test_every_table_can_be_browsed_with_english_columns_and_downloaded_for_excel(self):
        e = TR.enrich(dataset())
        b = TR.browse(e["po"], "po", "", 10, 0)
        i = b["columns"].index("line_description")
        self.assertEqual(b["columns"][i + 1], "line_description_en")  # the English column sits right beside the original
        self.assertEqual((b["total"], b["columns"][-2:]), (6, ["source_language", "translation_confidence"]))
        hit = TR.browse(e["po"], "po", "مفتاح")  # search works in the original script and, after folding, ignores accents and diacritics
        self.assertEqual(hit["total"], 1)
        self.assertEqual(TR.browse(e["po"], "po", "maintenance")["total"], 3)  # and in English
        raw = TR.browse_csv(e["supplier"], "supplier")
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))  # byte-order mark so Excel reads Arabic correctly
        self.assertIn("شركة الاتصالات القطرية", raw.decode("utf-8"))
        self.assertIn("Qatari telecommunications company", raw.decode("utf-8"))
        self.assertEqual(TR.browse(e["fx"] if "fx" in e else [], "fx")["columns"][-1], "base_currency")  # tables with no text carry no extra columns


class Providers(unittest.TestCase):
    def fake(self, reply):
        return lambda body: {"content": [{"type": "text", "text": reply}]}

    def test_language_model_provider_and_its_safe_fallback(self):
        ok = TR.LLMProvider("k", post=self.fake(json.dumps(["Network switch 48 port"])))
        self.assertEqual(ok.translate([("مفتاح شبكة 48 منفذ", "text")]), [("Network switch 48 port", 0.9, "llm", "ar")])
        bad = TR.LLMProvider("k", post=self.fake("sorry, no"))  # an unusable reply never blocks a load: the glossary is used
        en, conf, src, lang = bad.translate([("مفتاح شبكة 48 منفذ", "text")])[0]
        self.assertEqual((en, src), ("Network switch 48 port", "glossary"))
        down = TR.LLMProvider("k", post=lambda b: (_ for _ in ()).throw(OSError("offline")))
        self.assertEqual(down.translate([("Commutateur réseau 48 ports", "text")])[0][2], "glossary")

    def test_outside_model_needs_configuration_a_key_and_the_customers_permission(self):
        self.assertEqual(TR.make_provider("glossary", True, "k").name, "glossary")
        self.assertEqual(TR.make_provider("llm", False, "k").name, "glossary")  # not allowed by the customer
        self.assertEqual(TR.make_provider("llm", True, "").name, "glossary")  # no key
        self.assertEqual(TR.make_provider("llm", True, "k").name, "llm")

    def test_stored_translations_are_kept_and_preferred(self):
        r = Repo(":memory:")
        data = csv_bytes("supplier", [row("supplier", opco_code="KWT", supplier_id="S9", supplier_name="شركة الاتصالات القطرية"), row("supplier", opco_code="QAT", supplier_id="S1", supplier_name="Acme Ltd")])
        r.save_upload(ingest("supplier", data, "s.csv"), data, "t", "2026-01")
        llm = TR.LLMProvider("k", post=self.fake(json.dumps(["Qatar Telecom Company"])))
        out = TR.translate_pending(r, llm)
        self.assertEqual((out["non_english_texts"], out["translated_now"], out["remaining"]), (1, 1, 0))
        self.assertEqual(TR.translate_pending(r, llm)["translated_now"], 0)  # nothing is translated twice
        e = TR.enrich({"supplier": r.rows("supplier")}, r)["supplier"]
        self.assertEqual(next(x for x in e if x["supplier_id"] == "S9")["supplier_name_en"], "Qatar Telecom Company")
        r.tr_clear()
        self.assertEqual(r.tr_count(), 0)

    def test_settings_are_kept_per_organisation_and_audited(self):
        r = Repo(":memory:")
        self.assertEqual(r.get_setting("translation.allow_external", "0"), "0")
        r.set_setting("translation.allow_external", "1", "admin@x.com")
        self.assertEqual(r.get_setting("translation.allow_external"), "1")
        self.assertEqual(r.audit_events()[0]["action"], "setting")


if __name__ == "__main__":
    unittest.main()

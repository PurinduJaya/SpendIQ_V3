import unittest
from app import demo_data as dd
from app.engine import classify as C, harmonize as H
from app.engine.ingest import ingest
from app.engine.pipeline import analyze
from app.engine.repo import Repo
from app.engine.scope import mask_groups, mask_price
from app.engine.standardize import FX


def T(code, l1, l2, l3, l4, d="", a="Addressable"):
    return {"l1_code": l1[:2].upper(), "l1_description": l1, "l2_code": l2[:3].upper(), "l2_description": l2, "l3_code": l3[:4].upper(), "l3_description": l3,
            "l4_code": code, "l4_description": l4, "l4_definition": d, "addressability": a, "led_category": ""}


TAX = C.Tax([T("NET.SW", "Network", "Active", "Switching", "Campus switches", "ethernet access layer"), T("NET.RT", "Network", "Active", "Routing", "Edge routers"),
             T("FAC.MN", "Facilities", "Services", "Maintenance", "Cleaning services")])


def L(desc="", l4="", sup="S1", gl="G1", contract="", item="", opco="QAT", key=("X", 1), amt=100.0):
    return {"desc": desc, "l4": l4, "supplier": sup, "gl": gl, "contract": contract, "item": item, "opco": opco, "key": key, "amount_base": amt}


class Classification(unittest.TestCase):
    def one(self, line, **kw):
        return C.classify([line], TAX, **kw)[0]

    def test_l4_with_stemming_and_evidence(self):
        r = self.one(L("Cisco 48 port campus switches"))
        self.assertEqual((r["level"], r["codes"][3], r["confidence"]), ("L4", "NET.SW", "High"))
        self.assertIn("taxonomy-text-match", r["rules"])

    def test_fallback_to_l3_never_invents_l4(self):
        r = self.one(L("monthly maintenance visit"))
        self.assertEqual((r["level"], r["codes"][3], r["codes"][2]), ("L3", None, "MAIN"))

    def test_unclassified_when_no_evidence(self):
        r = self.one(L("miscellaneous items"))
        self.assertEqual((r["level"], r["confidence"], r["codes"]), (None, None, [None] * 4))

    def test_contract_evidence_and_internal_never_overwritten(self):
        line = L("router", l4="NET.SW", contract="C1")
        r = self.one(line, contract_l4={("QAT", "C1"): "NET.RT"})
        self.assertEqual(r["codes"][3], "NET.RT")
        self.assertEqual(line["l4"], "NET.SW")

    def test_compare_deviation_and_unclassified(self):
        lines = [L("campus switch", l4="NET.RT", key=("A", 1)), L("campus switch", l4="NET.SW", key=("B", 1)), L("campus switch", key=("C", 1))]
        out = C.compare(lines, C.classify(lines, TAX), TAX)
        s = out["summary"]
        self.assertEqual((s["deviations"], s["high_confidence_deviations"], s["internal_unclassified"], s["match_l4_pct"], s["match_l1_pct"]), (1, 1, 1, 50.0, 100.0))
        ba = C.l1_before_after(lines, C.classify(lines, TAX), TAX)
        self.assertAlmostEqual(sum(r["before_ai"] for r in ba), sum(r["after_ai"] for r in ba))
        self.assertEqual({r["l1"] for r in ba}, {"Network", "Unclassified"})


def S(opco, text, item, price=100, sup="S1", uom="EA", fx=1.0, key=None):
    return {"opco": opco, "desc": text, "item": item, "supplier": sup, "amount_base": price, "price": price, "fx": fx, "uom": uom, "qty": 1, "date": "2026-01-01", "key": key or (text, 1)}


class Harmonization(unittest.TestCase):
    MAT = [{"opco_code": "QAT", "material_id": "A1", "material_description": "Switch X", "manufacturer_name": "Cisco", "manufacturer_part_number": "WS-C4500"},
           {"opco_code": "KWT", "material_id": "B1", "material_description": "X switch", "manufacturer_name": "Cisco", "manufacturer_part_number": "WS C4500"}]

    def grp(self, rows):
        return H.build([("po", r) for r in rows], self.MAT)

    def test_same_part_number_confirmed_across_opcos(self):
        g = self.grp([S("QAT", "Cisco switch", "A1"), S("KWT", "something quite different", "B1")])
        self.assertEqual((len(g), {m["status"] for m in g[0]["members"]}), (1, {"Confirmed"}))

    def test_same_product_different_wording_probable(self):
        g = self.grp([S("QAT", "CISCO Catalyst 4", ""), S("KWT", "catalyst 4 - CISCO", "")])
        self.assertEqual((len(g), sorted(m["status"] for m in g[0]["members"])), (1, ["Probable", "Probable"]))

    def test_different_model_number_never_probable(self):
        g = self.grp([S("QAT", "CISCO Catalyst 4", ""), S("KWT", "CISCO Catalyst 9", "")])
        self.assertTrue(all(m["status"] != "Probable" for x in g for m in x["members"]))

    def test_unrelated_items_stay_separate(self):
        g = self.grp([S("QAT", "CISCO Catalyst 4", ""), S("KWT", "office chair leather", "")])
        self.assertEqual((len(g), {m["status"] for x in g for m in x["members"]}), (2, {"Unmatched"}))

    def test_price_signal_and_masking(self):
        rows = [S("QAT", "Cisco switch", "A1", price=100, sup="S1", key=("a", 1)), S("KWT", "Cisco switch", "B1", price=130, fx=1.0, sup="S2", key=("b", 1))]
        g = self.grp(rows)
        p = H.price_variation(g, {("po", r["key"]): r for r in rows})
        self.assertEqual((p[0]["signal"], round(p[0]["range_pct"]), p[0]["comparison_level"], p[0]["suppliers"]), ("Price Variation Signal", 30, 3, 2))
        mg = mask_groups(g, {"QAT"})[0]["members"]
        self.assertEqual({m["opco"]: m["spend"] is None for m in mg}, {"QAT": False, "KWT": True})
        self.assertIsNone([o for o in mask_price(p, {"QAT"})[0]["observations_detail"] if o["opco"] == "KWT"][0]["supplier"])


class EndToEnd(unittest.TestCase):
    def test_demo_months_flow_through_the_whole_pipeline(self):
        r = Repo(":memory:")
        for k, v in dd.masters().items():
            r.save_upload(ingest(k, v, k + ".csv"), v, "t", "2026-01", True)
        for p in ("2026-01", "2026-02"):
            po, inv = dd.month(p)
            for n, rows in (("po", po), ("invoice", inv)):
                d = dd.to_csv(n, rows)
                r.save_upload(ingest(n, d, n + ".csv"), d, "t", p, True)
        a = analyze({n: r.rows(n) for n in ("po", "invoice", "fx", "material", "service", "taxonomy", "contract")})
        cmp = C.compare(a["invoice"], a["res_invoice"], a["tax"])["summary"]
        self.assertGreater(cmp["ai_coverage_l4_pct"], 80)
        self.assertGreater(cmp["match_l4_pct"], 80)
        multi = [g for g in a["groups"] if len(g["opcos"]) >= 3]
        self.assertGreater(len(multi), 0)  # same item written four different ways across OpCos is harmonized
        self.assertTrue(any(m["status"] == "Confirmed" for g in multi for m in g["members"]))
        self.assertGreater(len(a["price"]), 0)
        self.assertTrue(all(x["signal"] == "Price Variation Signal" for x in a["price"]))


if __name__ == "__main__":
    unittest.main()

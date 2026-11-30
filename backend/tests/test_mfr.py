import unittest
from app import demo_data as dd
from app.engine import manufacturer as MF
from app.engine.ingest import ingest
from app.engine.pipeline import analyze
from app.engine.repo import Repo

MAT = [{"opco_code": "QAT", "material_id": "A1", "material_description": "Switch", "manufacturer_name": "Cisco Systems Inc", "manufacturer_part_number": "WS-C4500"},
       {"opco_code": "QAT", "material_id": "B1", "material_description": "Core switch", "manufacturer_name": "", "manufacturer_part_number": "WS-C4500"},
       {"opco_code": "QAT", "material_id": "C1", "material_description": "Radio unit", "manufacturer_name": "", "manufacturer_part_number": ""},
       {"opco_code": "QAT", "material_id": "D1", "material_description": "Cable", "manufacturer_name": "Nokia", "manufacturer_part_number": "AB-123"}]
REF = [{"manufacturer_name": "Huawei Technologies Co Ltd", "aliases": "Huawei;HW", "part_number_prefixes": "RRU-;BBU", "website": "", "country": "", "source": "test"}]


def L(item="", desc="", sup="S1", opco="QAT"):
    return {"item": item, "desc": desc, "supplier": sup, "opco": opco}


def run(lines, dec=None):
    return MF.enrich(lines, MAT, REF, dec)


class Manufacturer(unittest.TestCase):
    def test_stated_is_never_overridden(self):
        r = run([L("A1", "juniper router brand")])[0]
        self.assertEqual((r["mfr"], r["source"]), ("Cisco Systems Inc", "Stated"))

    def test_proposed_from_same_part_number_elsewhere_in_master(self):
        r = run([L("B1", "core switch")])[0]
        self.assertEqual((r["mfr"], r["source"], r["confidence"]), ("Cisco Systems Inc", "Proposed", "Medium"))
        self.assertIn("part number", r["evidence"][0])

    def test_alias_in_description_plus_prefix_is_high(self):
        r = run([L("C1", "Huawei RRU-5909 radio unit")])[0]
        self.assertEqual((r["mfr"], r["confidence"]), ("Huawei Technologies Co Ltd", "High"))
        self.assertEqual(run([L("C1", "Huawei antenna")])[0]["confidence"], "Medium")

    def test_conflicting_evidence_is_low_with_alternatives(self):
        r = run([L("C1", "Huawei and Nokia combined kit")])[0]
        self.assertEqual((r["source"], r["confidence"]), ("Proposed", "Low"))
        self.assertTrue(r["alternatives"])

    def test_supplier_history_alone_is_only_low(self):
        lines = [L("D1", "", "S9") for _ in range(6)] + [L("C1", "", "S9")]
        r = run(lines)[-1]
        self.assertEqual((r["mfr"], r["confidence"]), ("Nokia", "Low"))

    def test_nothing_found_is_unknown_not_guessed(self):
        self.assertEqual(run([L("C1", "mystery part")])[0]["source"], "Unknown")

    def test_reviewer_decisions(self):
        l = L("C1", "Huawei antenna")
        key = run([l])[0]["key"]
        acc = run([l], {key: {"decision": "Accepted", "anchor": "Huawei", "actor": "gp"}})[0]
        rej = run([l], {key: {"decision": "Rejected", "anchor": "", "actor": "gp"}})[0]
        self.assertEqual((acc["source"], acc["mfr"], rej["source"]), ("Accepted", "Huawei", "Unknown"))


class DemoAccuracy(unittest.TestCase):
    def test_proposals_on_demo_data_are_correct(self):
        r = Repo(":memory:")
        dd.load_demo(r)
        a = analyze({n: r.rows(n) for n in ("po", "invoice", "fx", "material", "service", "taxonomy", "contract", "opco", "supplier", "manufacturer")})
        got = [(x, m) for x, m in zip(a["invoice"], a["mfr_invoice"]) if m["source"] == "Proposed"]
        self.assertGreater(len(got), 20)
        ok = sum(m["mfr"] == f"DEMO Mfr {int(x['item'][1:]) % 3}" for x, m in got)
        self.assertGreaterEqual(ok / len(got), .95)
        self.assertEqual({m["source"] for m in a["mfr_invoice"]} - {"Stated", "Proposed", "Unknown"}, set())


if __name__ == "__main__":
    unittest.main()

import unittest
from app import demo_data as dd
from app.engine import classify as C, manufacturer as MF, quality
from app.engine.adapters import adapt
from app.engine.ingest import from_json, ingest
from app.engine.repo import Repo
from app.engine.suppliers import resolve
from tests.test_engine import po, prep
from tests.test_intel import TAX, L


class PerOpCoMaster(unittest.TestCase):
    def test_same_material_id_in_two_erps_is_two_records(self):
        mats = {("QAT", "M1"): {"material_description": "Campus switches"}, ("KWT", "M1"): {"material_description": "Edge routers"}}
        a, b = C.classify([L("", item="M1", opco="QAT"), L("", item="M1", opco="KWT")], TAX, mats=mats)
        self.assertEqual((a["codes"][3], b["codes"][3]), ("NET.SW", "NET.RT"))

    def test_manufacturer_is_never_borrowed_from_another_opcos_record(self):
        mats = [{"opco_code": "QAT", "material_id": "M1", "material_description": "x", "manufacturer_name": "Cisco", "manufacturer_part_number": "AB-123"},
                {"opco_code": "KWT", "material_id": "M1", "material_description": "x", "manufacturer_name": "", "manufacturer_part_number": ""}]
        q, k = MF.enrich([{"item": "M1", "desc": "", "supplier": "S1", "opco": "QAT"}, {"item": "M1", "desc": "", "supplier": "S1", "opco": "KWT"}], mats, [])
        self.assertEqual((q["source"], k["source"]), ("Stated", "Unknown"))

    def test_supplier_identity_across_erps(self):
        sup = [{"opco_code": "QAT", "supplier_id": "S1", "supplier_name": "Acme Trading Co", "legal_name": "", "tax_registration_no": ""},
               {"opco_code": "KWT", "supplier_id": "K9", "supplier_name": "ACME Trading Ltd", "legal_name": "", "tax_registration_no": ""},
               {"opco_code": "QAT", "supplier_id": "S2", "supplier_name": "Other Supplies", "legal_name": "", "tax_registration_no": ""},
               {"opco_code": "KWT", "supplier_id": "S2", "supplier_name": "Different Services", "legal_name": "", "tax_registration_no": ""},
               {"opco_code": "OMN", "supplier_id": "T1", "supplier_name": "Alpha", "legal_name": "", "tax_registration_no": "123-4567"},
               {"opco_code": "QAT", "supplier_id": "T2", "supplier_name": "Beta Group", "legal_name": "", "tax_registration_no": "1234567"}]
        lines = [{"opco": o, "supplier": s} for o, s in [("QAT", "S1"), ("KWT", "K9"), ("QAT", "S2"), ("KWT", "S2"), ("OMN", "T1"), ("QAT", "T2"), ("DZA", "X7")]]
        resolve(sup, lines)
        u = [x["sup_u"] for x in lines]
        self.assertEqual(u[0], u[1])            # identical normalised name: same supplier
        self.assertNotEqual(u[2], u[3])         # same ID, different supplier: kept apart
        self.assertEqual(u[4], u[5])            # same tax registration number
        self.assertEqual(u[6], "DZA:X7")        # unknown supplier: never guessed

    def test_supplier_country_comes_from_the_master(self):
        sup = [{"opco_code": "QAT", "supplier_id": "S1", "supplier_name": "Acme Co", "legal_name": "", "tax_registration_no": "", "supplier_country": "India"},
               {"opco_code": "KWT", "supplier_id": "K1", "supplier_name": "Acme Ltd", "legal_name": "", "tax_registration_no": "", "supplier_country": ""}]
        lines = [{"opco": "QAT", "supplier": "S1"}, {"opco": "KWT", "supplier": "K1"}, {"opco": "KWT", "supplier": "ZZ"}]
        _, ctry, _ = resolve(sup, lines)
        self.assertEqual(ctry, {"ACME": "India"})  # one unified supplier; the unknown one has no country and is not guessed

    def test_data_quality_flags_ids_missing_from_that_opcos_master(self):
        p, _, ps, _ = prep([po("P1", 1, supplier_id="S9", material_id="M9")], [])
        rules = {x["rule"] for x in quality.run("po", p, ps, suppliers={("QAT", "S1")}, materials={("QAT", "M1")})}
        self.assertTrue({"supplier_not_in_opco_master", "item_not_in_opco_master"} <= rules)


class MasterStorageAndAdapters(unittest.TestCase):
    def test_masters_are_stored_separately_per_opco_and_overwrite_only_their_own(self):
        r = Repo(":memory:")
        for k in ("supplier",):
            d = dd.masters()[k]
            r.save_upload(ingest(k, d, "s.csv"), d, "t")
        self.assertEqual(r.by_opco()["supplier"], {o[0]: 8 for o in dd.OPCOS})
        rows = [dd.row("supplier", opco_code="KWT", supplier_id="S01", supplier_name="Changed in Kuwait")]
        res, data = from_json("supplier", rows)
        st = r.save_upload(res, data, "erp:Kuwait", "2026-11")["stats"]
        self.assertEqual((st["overwritten"], st["added"]), (1, 0))
        names = {(x["opco_code"], x["supplier_name"]) for x in r.rows("supplier") if x["supplier_id"] == "S01"}
        self.assertIn(("QAT", "DEMO Supplier 1"), names)
        self.assertIn(("KWT", "Changed in Kuwait"), names)

    def test_s4hana_and_oracle_master_mappings(self):
        s, iss = adapt("sap_s4hana", "supplier", [{"Supplier": "0000100234", "SupplierName": "Acme", "TaxNumber1": "123456", "Country": "QA", "CompanyCode": "1000"}], {"1000": "QAT"})
        self.assertEqual((iss, s[0]["opco_code"], s[0]["supplier_id"], s[0]["tax_registration_no"]), ([], "QAT", "0000100234", "123456"))
        m, _ = adapt("sap_s4hana", "material", [{"Product": "MAT-1", "ProductDescription": "Switch", "ManufacturerPartNmbr": "WS-C4500", "CompanyCode": "1000"}], {"1000": "QAT"})
        self.assertEqual((m[0]["material_id"], m[0]["manufacturer_part_number"]), ("MAT-1", "WS-C4500"))
        site, _ = adapt("oracle_ebs", "site", [{"VENDOR_SITE_ID": 9, "VENDOR_ID": 3001, "VENDOR_SITE_CODE": "DOHA", "ORG_ID": 204}], {}, default_opco="KWT")
        self.assertEqual((site[0]["opco_code"], site[0]["supplier_site_id"], site[0]["site_name"]), ("KWT", 9, "DOHA"))
        b, _ = adapt("oracle_ebs", "buyer", [{"AGENT_ID": 7, "FULL_NAME": "A. Buyer"}], {}, default_opco="KWT")
        self.assertEqual(b[0]["buyer_name"], "A. Buyer")
        res, _ = from_json("supplier", s)
        self.assertEqual(res["status"], "validated")


if __name__ == "__main__":
    unittest.main()

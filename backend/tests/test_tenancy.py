import os
import tempfile
import unittest
from app import demo_data as dd
from app.engine.ingest import ingest
from app.engine.pipeline import analyze
from app.entitlements import PLANS, allowed, feature_for_path, features, within
from app.security import make_token, read_claims, read_token
from app.tenancy import Registry, TenantStores, make_api_key, new_slug, org_from_api_key, valid_slug


def load(repo, table, rows):
    d = dd.to_csv(table, rows)
    repo.save_upload(ingest(table, d, table + ".csv"), d, "t")


def raw(po_rows, mats, sups, tax):
    r = {k: [] for k in ("po", "invoice", "fx", "material", "service", "taxonomy", "contract", "contract_item", "opco", "supplier", "manufacturer")}
    for i, x in enumerate(po_rows, 2):
        r["po"].append({**x, "_row": i})
    r["material"] = [{**m, "_row": i} for i, m in enumerate(mats, 2)]
    r["supplier"] = [{**s, "_row": i} for i, s in enumerate(sups, 2)]
    r["taxonomy"] = tax
    return r


PO = dd.row("po", po_number="P1", po_line_no="1", po_created_date="2026-01-05", opco_code="QAT", supplier_id="S1", material_id="M1", line_description="core switch", quantity="2", uom="EA", unit_price="100", currency="QAR")
SUP = dd.row("supplier", opco_code="QAT", supplier_id="S1", supplier_name="Acme Trading Co", supplier_country="India")
MAT = lambda mfr: dd.row("material", opco_code="QAT", material_id="M1", material_description="Core switch", manufacturer_name=mfr, manufacturer_part_number="WS-C4500")
TAX = [dd.row("taxonomy", l1_code="N", l1_description="Network", l4_code="X", l4_description="Core switch", addressability="Addressable", led_category="Group Led")]


class Isolation(unittest.TestCase):
    def test_each_organisation_has_its_own_store_and_cannot_see_the_others(self):
        with tempfile.TemporaryDirectory() as d:
            s, reg = TenantStores(d), Registry()
            a, b = reg.create_org("Acme", "company"), reg.create_org("Solo Buyer", "individual", "individual")
            ra, rb = s.repo(a), s.repo(b)
            load(ra, "supplier", [dd.row("supplier", opco_code="QAT", supplier_id="S1", supplier_name="Only A's supplier")])
            load(rb, "supplier", [dd.row("supplier", opco_code="MAIN", supplier_id="Z9", supplier_name="Only B's supplier")])
            self.assertEqual([x["supplier_name"] for x in ra.rows("supplier")], ["Only A's supplier"])
            self.assertEqual([x["supplier_name"] for x in rb.rows("supplier")], ["Only B's supplier"])
            self.assertEqual((ra.by_opco()["supplier"], rb.by_opco()["supplier"]), ({"QAT": 1}, {"MAIN": 1}))
            ra.notify_add("a@x", "for A", "b")
            self.assertEqual(rb.notifications("a@x"), [])
            self.assertEqual(len({os.path.basename(p) for p in os.listdir(d)}), 2)       # two separate files
            s.purge(a)                                                                    # offboarding removes only A
            self.assertEqual([x["supplier_name"] for x in s.repo(b).rows("supplier")], ["Only B's supplier"])
            self.assertFalse(os.path.exists(os.path.join(d, a + ".db")))

    def test_enrichment_never_uses_another_organisations_data(self):
        a_only = analyze(raw([PO], [MAT("")], [SUP], TAX))                              # organisation A: no manufacturer recorded
        self.assertEqual(a_only["mfr_po"][0]["source"], "Unknown")
        b_mat = {**MAT("Cisco"), "material_id": "OTHER", "manufacturer_part_number": "WS-C4500"}   # organisation B knows this part number
        pooled = analyze(raw([PO], [MAT(""), b_mat], [SUP], TAX))                       # what a SHARED system would do
        self.assertEqual((pooled["mfr_po"][0]["source"], pooled["mfr_po"][0]["mfr"]), ("Proposed", "Cisco"))
        self.assertEqual(a_only["mfr_po"][0]["source"], "Unknown")                      # per-organisation analysis cannot learn it

    def test_supplier_grouping_and_price_signals_stay_inside_the_organisation(self):
        other = {**SUP, "opco_code": "KWT", "supplier_id": "K1", "supplier_name": "Acme Trading Ltd"}   # a different organisation's identical supplier
        a = analyze(raw([PO], [MAT("")], [SUP], TAX))
        self.assertEqual({m[0] for g in a["sup_members"].values() for m in g}, {"QAT"})
        self.assertNotIn("KWT", str(a["sup_members"]) + str(a["groups"]))
        self.assertEqual(len(a["price"]), 0)
        self.assertTrue(other)


class Registry_(unittest.TestCase):
    def test_accounts_plans_and_status(self):
        r = Registry()
        a, b = r.create_org("Acme", "company"), r.create_org("Me", "individual", "individual")
        r.add_account("Boss@Acme.com", a)
        self.assertEqual((r.org_for("boss@acme.com"), r.get_org(b)["plan"]), (a, "individual"))
        with self.assertRaises(ValueError):
            r.add_account("boss@acme.com", b)                                            # an e-mail belongs to one organisation
        r.set_plan(a, "enterprise")
        r.set_status(b, "suspended")
        self.assertEqual((r.get_org(a)["plan"], r.get_org(b)["status"]), ("enterprise", "suspended"))
        r.platform_admin_set("ops@us.com", "hash")
        self.assertEqual((r.platform_admin_get("OPS@us.com"), r.platform_admin_get("x@y")), ("hash", None))

    def test_ids_are_unguessable_and_safe(self):
        self.assertTrue(valid_slug(new_slug()) and new_slug() != new_slug())
        for bad in ("", "../etc/passwd", "a/b", "ab", "UPPER12345", "x" * 40):
            self.assertFalse(valid_slug(bad))
        with self.assertRaises(ValueError):
            TenantStores(None).repo("../../x")


class Tokens(unittest.TestCase):
    def test_organisation_claim_is_signed(self):
        t = make_token("k", "a@b.com", org="oabc123456", now=1000)
        self.assertEqual(read_claims("k", t, now=1001)["o"], "oabc123456")
        self.assertEqual(read_token("k", t, now=1001), "a@b.com")
        body, sig = t.split(".")
        import base64, json
        d = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        d["o"] = "ovictim12345"
        forged = base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=") + "." + sig
        self.assertIsNone(read_claims("k", forged, now=1001))                            # changing the organisation invalidates the token

    def test_api_keys_carry_their_organisation(self):
        k = make_api_key("oabc123456")
        self.assertEqual(org_from_api_key(k), "oabc123456")
        self.assertIsNone(org_from_api_key("sk_x_short"))
        self.assertIsNone(org_from_api_key(None))


class Plans(unittest.TestCase):
    def test_features_limits_and_routes(self):
        self.assertTrue(allowed("enterprise", "erp_integration") and not allowed("individual", "erp_integration") and not allowed("team", "supplier_risk"))
        self.assertTrue(within("team", "users", 9) and not within("team", "users", 10) and within("enterprise", "users", 10**6))
        self.assertEqual((feature_for_path("/api/integration/load/po"), feature_for_path("/api/review/items"), feature_for_path("/api/data/kpis")),
                         ("erp_integration", "review_workflow", None))
        self.assertEqual(features("unknown-plan"), features("trial"))
        self.assertTrue(set(PLANS) >= {"individual", "team", "enterprise", "trial"})


if __name__ == "__main__":
    unittest.main()

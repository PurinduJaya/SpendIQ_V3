import unittest
from app import demo_data as dd
from app.engine import classify as C
from app.engine.ingest import ingest
from app.engine.pipeline import analyze
from app.engine.pricebook import check, index_items, led_norm, multi_contract
from app.engine.repo import Repo
from app.engine.standardize import FX


def tax_rows():
    def t(code, led):
        return {"l1_code": "N", "l1_description": "Network", "l2_code": "A", "l2_description": "Active", "l3_code": "S", "l3_description": "Switching", "l4_code": code,
                "l4_description": code, "l4_definition": "", "addressability": "Addressable", "led_category": led}
    return [t("G1", "Group Led"), t("H1", "Hybrid"), t("O1", "OpCo Led")]


TAX = C.Tax(tax_rows())
FXR = FX([{"currency": "USD", "rate_to_base": "3.64", "effective_date": "2026-01-01", "rate_source": "t", "base_currency": "QAR"},
          {"currency": "QAR", "rate_to_base": "1", "effective_date": "2026-01-01", "rate_source": "t", "base_currency": "QAR"}])


def X(**k):
    d = dict(opco="QAT", item="M1", desc="Campus switch 48 port", qty=10, uom="EA", price=100.0, currency="QAR", fx=1.0, contract="GC1", date="2026-03-01", key=("QAT", "P1", 1))
    return {**d, **k}


def CI(contract="GC1", line=1, item="M1", price=100, cur="QAR", uom="EA", desc="Campus switch 48 port", opco="QAT", frm="2026-01-01", to="2026-12-31"):
    return dd.row("contract_item", opco_code=opco, contract_number=contract, contract_line_no=str(line), material_id=item, item_description=desc, unit_price=str(price), currency=cur, uom=uom, valid_from=frm, valid_to=to)


CT = [{"opco_code": "QAT", "contract_number": "GC1"}, {"opco_code": "QAT", "contract_number": "EMPTY"}, {"opco_code": "KWT", "contract_number": "GC1"}]


def run(x, items, cat="G1", contracts=CT):
    return check([x], [cat], TAX, contracts, items, FXR)[0]


class PriceCheck(unittest.TestCase):
    def test_scope_rules(self):
        self.assertEqual(run(X(contract=""), [CI()])["status"], "no_contract")
        self.assertIsNone(run(X(contract=""), [CI()], cat="H1")["status"])      # Hybrid without contract is not flagged
        self.assertIsNone(run(X(contract=""), [CI()], cat="O1")["status"])      # OpCo Led is not tracked
        self.assertIsNone(run(X(contract=""), [CI()], cat="")["status"])        # unclassified: not tracked

    def test_contract_and_item_checks(self):
        self.assertEqual(run(X(contract="ZZ"), [CI()])["status"], "unknown_contract")
        self.assertEqual(run(X(contract="EMPTY"), [CI()])["status"], "no_price_book")
        self.assertEqual(run(X(item="OTHER", desc="Totally different"), [CI()])["status"], "item_not_on_contract")

    def test_price_equal_above_below_with_deviation_value(self):
        eq, up, dn = (run(X(price=p), [CI()]) for p in (100.0, 110.0, 90.0))
        self.assertEqual((eq["status"], up["status"], dn["status"]), ("at_contract_price", "above_contract", "below_contract"))
        self.assertAlmostEqual(up["dev_pct"], .10)
        self.assertAlmostEqual(up["dev_value"], 100.0)   # (110-100) x 10 units x fx 1
        self.assertAlmostEqual(dn["dev_value"], -100.0)

    def test_unit_of_measure_validity_description_and_currency(self):
        self.assertEqual(run(X(uom="BOX"), [CI()])["status"], "uom_mismatch")
        self.assertIn("outside_validity", run(X(date="2027-05-01"), [CI()])["flags"])
        by_desc = run(X(item="", desc="campus switch 48 port"), [CI()])
        self.assertEqual((by_desc["status"], by_desc["matched_by"]), ("at_contract_price", "description"))
        usd = run(X(price=27.5, currency="USD", fx=3.64), [CI(price=100, cur="QAR")])   # 27.5 USD x 3.64 = 100.1 QAR
        self.assertIn("compared_after_currency_conversion", usd["flags"])
        self.assertEqual(usd["status"], "above_contract")
        self.assertEqual(run(X(price=100.0, currency="EUR", fx=None), [CI()])["status"], "cannot_compare")

    def test_each_opco_is_checked_against_its_own_price_book(self):
        items = [CI(price=100), CI(price=80, opco="KWT")]
        q = run(X(opco="QAT", price=100.0), items)
        k = run(X(opco="KWT", price=100.0), items)
        self.assertEqual((q["status"], k["status"]), ("at_contract_price", "above_contract"))
        self.assertEqual(run(X(opco="OMN"), items)["status"], "unknown_contract")   # Oman has no such contract

    def test_picks_the_line_valid_on_the_po_date(self):
        items = [CI(line=1, price=100, frm="2026-01-01", to="2026-06-30"), CI(line=2, price=120, frm="2026-07-01", to="2026-12-31")]
        self.assertEqual(run(X(date="2026-08-01", price=120.0), items)["status"], "at_contract_price")
        self.assertEqual(run(X(date="2026-02-01", price=100.0), items)["status"], "at_contract_price")


class MultiContract(unittest.TestCase):
    def test_same_item_under_two_contracts_and_description_duplicates(self):
        items = [CI(contract="GC1", item="M1", price=100), CI(contract="GC2", item="M1", price=108, frm="2026-06-01"),
                 CI(contract="GC3", item="X9", desc="Optical patch cord 3m", price=5), CI(contract="GC4", item="Y8", desc="Optical patch cord 3m", price=5.2)]
        po = [X(contract="GC2", item="M1")] * 3 + [X(contract="GC1", item="M1")]
        rows = multi_contract(index_items(items), po)
        hi = [r for r in rows if r["confidence"] == "High"][0]
        self.assertEqual((hi["item"], hi["contracts"], hi["proposed_contract"], hi["usage"]["GC2"]), ("M1", ["GC1", "GC2"], "GC2", 3))
        md = [r for r in rows if r["confidence"] == "Medium"][0]
        self.assertEqual((sorted(md["item"].split(" / ")), md["proposed_contract"]), (["X9", "Y8"], None))


class Taxonomy(unittest.TestCase):
    def test_led_values_and_upload_warnings(self):
        self.assertEqual([led_norm(x) for x in ("Group Led", "group-led", "OpCo Led", "OPCO", "Hybrid", "", "Regional")], ["Group Led", "Group Led", "OpCo Led", "OpCo Led", "Hybrid", "Unknown", "Unknown"])
        row = dd.row("taxonomy", l1_code="N", l1_description="N", l4_code="X", l4_description="x", addressability="Maybe", led_category="Regional")
        res = ingest("taxonomy", dd.to_csv("taxonomy", [row]), "t.csv")
        self.assertEqual(res["status"], "validated")
        self.assertTrue({"led_category_not_recognised", "addressability_not_recognised"} <= {i["rule"] for i in res["issues"]})


class EndToEnd(unittest.TestCase):
    def test_demo_data_shows_every_kind_of_finding_only_for_group_led_lines(self):
        r = Repo(":memory:")
        dd.load_demo(r)
        a = analyze({n: r.rows(n) for n in ("po", "invoice", "fx", "material", "service", "taxonomy", "contract", "contract_item", "opco", "supplier", "manufacturer")})
        st = [p["status"] for p in a["pb_po"] if p["status"]]
        for s in ("at_contract_price", "above_contract", "no_contract", "unknown_contract"):
            self.assertIn(s, st)
        self.assertTrue(all(p["scope"] in ("Group Led", "Hybrid") for p in a["pb_po"] if p["status"]))
        self.assertGreater(max(p["dev_pct"] for p in a["pb_po"] if p["dev_pct"] is not None), .04)
        self.assertTrue(any(m["item"] == "M007" and m["confidence"] == "High" for m in a["pb_multi"]))
        self.assertTrue(all("pb" in x for x in __import__("app.engine.uiview", fromlist=["payload"]).payload(a, None, a["groups"])["po"]))


if __name__ == "__main__":
    unittest.main()

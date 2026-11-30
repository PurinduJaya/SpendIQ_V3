import unittest
from app.engine import kpis, matching, quality
from app.engine.ingest import ingest
from app.engine.schemas import SCHEMAS
from app.engine.standardize import FX, standardize, to_date


def csv_for(name, rows, drop=()):
    cols = [c for c in SCHEMAS[name].cols if c not in drop]
    lines = [",".join(cols)] + [",".join(str(r.get(c, "")) for c in cols) for r in rows]
    return "\n".join(lines).encode()


def po(n, ln, **k):
    d = dict(po_number=n, po_line_no=ln, po_created_date="2026-01-10", opco_code="QAT", supplier_id="S1", supplier_site_id="S1-1",
             material_id="M1", quantity=10, unit_price=100, currency="QAR", internal_l4="IT.HW.01", contract_number="C1")
    return {**d, **k}


def inv(n, ln, pon, pol, amt, **k):
    d = dict(invoice_number=n, invoice_line_no=ln, invoice_date="2026-02-01", po_number=pon, po_line_no=pol, opco_code="QAT",
             supplier_id="S1", supplier_site_id="S1-1", material_id="M1", quantity=10, unit_price=100, invoice_amount=amt,
             currency="QAR", internal_l4="IT.HW.01", contract_number="C1")
    return {**d, **k}


def prep(po_rows, inv_rows, fx_rows=()):
    fx = FX([{"currency": "USD", "rate_to_base": "3.64", "effective_date": "2026-01-01", "rate_source": "t", "base_currency": "QAR"}, *fx_rows])
    p, i = ingest("po", csv_for("po", po_rows), "p.csv")["rows"], ingest("invoice", csv_for("invoice", inv_rows), "i.csv")["rows"]
    return p, i, standardize("po", p, fx), standardize("invoice", i, fx)


class Ingest(unittest.TestCase):
    def test_rejects_missing_columns_without_mapping(self):
        r = ingest("po", csv_for("po", [po("P1", 1)], drop=("currency",)), "p.csv")
        self.assertEqual(r["status"], "rejected")
        self.assertIn("currency", r["issues"][0]["detail"])

    def test_raw_values_kept_exactly_and_duplicates_flagged(self):
        r = ingest("po", csv_for("po", [po(" p1 ", 1, supplier_id=" s1 "), po("P1", 1)]), "p.csv")
        self.assertEqual(r["rows"][0]["po_number"], " p1 ")
        self.assertEqual([i["rule"] for i in r["issues"]], ["duplicate_key"])

    def test_unknown_columns_ignored_with_warning(self):
        d = csv_for("po", [po("P1", 1)]).decode().replace("\n", ",extra\n", 1)
        self.assertIn("unknown_columns_ignored", [i["rule"] for i in ingest("po", d.encode(), "p.csv")["issues"]])


class Standardize(unittest.TestCase):
    def test_dates_and_fx(self):
        self.assertEqual(to_date("05/03/2026"), "2026-03-05")
        self.assertIsNone(to_date("31/02/2026"))
        _, _, ps, _ = prep([po("P1", 1, currency="USD"), po("P2", 1, currency="EUR")], [])
        self.assertAlmostEqual(ps[0]["amount_base"], 3640.0)
        self.assertIsNone(ps[1]["amount_base"])  # no rate: never silently converted


class Quality(unittest.TestCase):
    def test_rules(self):
        p, _, ps, _ = prep([po("P1", 1), po("P1", 1), po("P2", 1, po_created_date="bad", internal_l4="ZZ", quantity=-5)], [])
        rules = {x["rule"] for x in quality.run("po", p, ps, taxonomy={"IT.HW.01"})}
        self.assertTrue({"duplicate_line", "invalid_date", "invalid_taxonomy_code", "credit_transaction"} <= rules)


class Matching(unittest.TestCase):
    def run_match(self, pos, invs):
        _, _, ps, iv = prep(pos, invs)
        return matching.match(ps, iv)

    def test_primary_and_flags(self):
        m = self.run_match([po("P1", 1)], [inv("I1", 1, "P1", 1, 1000), inv("I2", 1, "P1", 1, 1100, unit_price=110, quantity=1)])
        self.assertEqual((m[0]["method"], m[0]["confidence"]), ("po_number+line", "High"))
        self.assertTrue({"qty_exceeds_po", "value_exceeds_po", "price_differs", "multiple_invoices_on_po_line"} <= set(m[1]["flags"]))

    def test_fallback_without_line_number(self):
        m = self.run_match([po("P1", 1), po("P1", 2, material_id="M2", quantity=3)], [inv("I1", 1, "P1", "", 1000)])
        self.assertEqual((m[0]["method"], m[0]["po"]), ("po_number+attributes", ("QAT", "P1", 1)))

    def test_statuses_and_before_po(self):
        m = self.run_match([po("P1", 1)], [inv("I1", 1, "", "", 5), inv("I2", 1, "PX", 1, 5), inv("I3", 1, "P1", 1, 1000, invoice_date="2026-01-01")])
        self.assertEqual([x["status"] for x in m], ["no_po", "po_not_found", "matched"])
        self.assertIn("invoice_before_po", m[2]["flags"])


class KPIs(unittest.TestCase):
    def setUp(self):
        pos = [po("P1", 1), po("P2", 1, contract_number="")]
        invs = [inv("I1", 1, "P1", 1, 1000), inv("I2", 1, "", "", 500), inv("I3", 1, "P2", 1, 200, contract_number=""),
                inv("I4", 1, "P1", 1, 300, internal_l4="UNK")]
        _, _, self.ps, self.iv = prep(pos, invs)
        self.k = {x["kpi"]: x for x in kpis.compute(self.iv, matching.match(self.ps, self.iv), {"IT.HW.01": True}, "QAR")}

    def test_traceable_kpis_and_unknown_addressability_excluded(self):
        a = self.k["addressable_spend_pct"]
        self.assertEqual((a["numerator"], a["denominator"], a["value"]), (1700, 1700, 100.0))  # I4 unknown, excluded
        self.assertEqual(self.k["invoice_without_po_pct"]["numerator"], 500)

    def test_maverick_types(self):
        self.assertEqual(self.k["maverick_no_po_pct"]["numerator"], 500)
        self.assertEqual(self.k["maverick_off_contract_pct"]["numerator"], 200)
        self.assertAlmostEqual(self.k["maverick_rate_pct"]["value"], 700 / 1700 * 100)

    def test_concentration(self):
        c = kpis.concentration([{"supplier": s, "amount_base": a} for s, a in [("A", 50), ("B", 30), ("C", 20)]])
        self.assertEqual((c["top1"], c["top5"]), (.5, 1.0))
        self.assertAlmostEqual(c["hhi"], 3800)

    def test_insufficient_data(self):
        self.assertIsNone(kpis.compute([], [], {})[1]["value"])


if __name__ == "__main__":
    unittest.main()

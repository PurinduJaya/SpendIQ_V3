import unittest
from app import demo_data as dd
from app.engine import matching
from app.engine.ingest import ingest
from app.engine.repo import Repo
from tests.test_engine import csv_for, inv, po, prep


def up(r, name, rows, period="2026-01"):
    d = csv_for(name, rows)
    return r.save_upload(ingest(name, d, "f.csv"), d, "t", period)


class Isolation(unittest.TestCase):
    def test_same_po_number_in_two_opcos_never_overwrites(self):
        r = Repo(":memory:")
        up(r, "po", [po("P1", 1, opco_code="QAT", unit_price=100)])
        s = up(r, "po", [po("P1", 1, opco_code="KWT", unit_price=500)], "2026-02")["stats"]
        self.assertEqual((s["added"], s["overwritten"]), (1, 0))
        self.assertEqual({(x["opco_code"], x["unit_price"]) for x in r.rows("po")}, {("QAT", "100"), ("KWT", "500")})
        s = up(r, "po", [po("P1", 1, opco_code="QAT", unit_price=120)], "2026-03")["stats"]
        self.assertEqual(s["overwritten"], 1)
        self.assertEqual(len(r.row_history("po", "KWT|P1|1")), 1)  # Kuwait's record untouched

    def test_invoices_match_only_within_their_own_opco(self):
        _, _, ps, iv = prep([po("P1", 1, opco_code="QAT")], [inv("I1", 1, "P1", 1, 1000, opco_code="KWT")])
        self.assertEqual(matching.match(ps, iv)[0]["status"], "po_not_found")

    def test_demo_loader_flags_everything_as_demo(self):
        r = Repo(":memory:")
        dd.load_demo(r)
        self.assertTrue(r.versions() and all(v["is_demo"] for v in r.versions()))
        self.assertEqual(len(r.rows("po")), 600)


if __name__ == "__main__":
    unittest.main()

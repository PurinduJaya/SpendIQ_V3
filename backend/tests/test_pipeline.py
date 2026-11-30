import unittest
from app import demo_data as dd
from app.engine import kpis, matching, quality
from app.engine.ingest import ingest
from app.engine.repo import Repo
from app.engine.standardize import FX, standardize


def load(repo, name, data, period):
    return repo.save_upload(ingest(name, data, f"DEMO_{name}.csv"), data, "tester", period, is_demo=True)


class Pipeline(unittest.TestCase):
    def test_three_monthly_loads_end_to_end(self):
        r = Repo(":memory:")
        for k, v in dd.masters().items():
            self.assertEqual(load(r, k, v, "2026-01")["status"], "validated", k)
        sizes = {}
        for p in ("2026-01", "2026-02", "2026-03"):
            po, inv = dd.month(p)
            load(r, "po", dd.to_csv("po", po), p)
            load(r, "invoice", dd.to_csv("invoice", inv), p)
            sizes[p] = (len(po), len(inv))
        self.assertEqual(len(r.rows("po")), 600)  # months accumulate
        # re-upload January with a corrected price: overwrites, nothing is lost
        po, inv = dd.month("2026-01")
        po[0]["unit_price"] = "999"
        s = load(r, "po", dd.to_csv("po", po), "2026-01")["stats"]
        self.assertEqual((s["overwritten"], s["added"]), (1, 0))
        self.assertEqual(len(r.rows("po")), 600)
        self.assertEqual(len(r.row_history("po", po[0]["opco_code"] + "|" + po[0]["po_number"] + "|1")), 2)
        fx = FX(r.rows("fx"))
        P, I = standardize("po", r.rows("po"), fx), standardize("invoice", r.rows("invoice"), fx)
        tax = {x["l4_code"]: {"addressable": True, "non-addressable": False}[x["addressability"].lower()] for x in r.rows("taxonomy")}
        issues = quality.run("po", r.rows("po"), P, set(tax))
        self.assertNotIn("invalid_taxonomy_code", {x["rule"] for x in issues})
        self.assertEqual(sum(x["rule"] == "missing_fx_rate" for x in issues), 0)
        m = matching.match(P, I)
        self.assertGreater(sum(x["status"] == "matched" for x in m), 0.8 * len(I) * 0.8)
        self.assertGreater(sum(x["status"] == "no_po" for x in m), 0)
        k = {x["kpi"]: x for x in kpis.compute(I, m, tax, fx.base)}
        self.assertTrue(0 < k["addressable_spend_pct"]["value"] < 100)
        self.assertGreater(k["maverick_no_po_pct"]["value"], 0)


if __name__ == "__main__":
    unittest.main()

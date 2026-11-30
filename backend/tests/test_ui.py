import json, subprocess, sys, unittest
from app import demo_data as dd
from app.engine.ingest import ingest
from app.engine.pipeline import analyze
from app.engine.repo import Repo
from app.engine.scope import mask_groups
from app.engine.uiview import payload


def analysed():
    r = Repo(":memory:")
    for k, v in dd.masters().items():
        r.save_upload(ingest(k, v, k + ".csv"), v, "t", "2026-01", True)
    po, inv = dd.month("2026-01")
    for n, rows in (("po", po), ("invoice", inv)):
        d = dd.to_csv(n, rows)
        r.save_upload(ingest(n, d, n + ".csv"), d, "t", "2026-01", True)
    return analyze({n: r.rows(n) for n in ("po", "invoice", "fx", "material", "service", "taxonomy", "contract", "opco", "supplier")})


class UI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = analysed()

    def test_group_view_is_complete_and_consistent(self):
        p = payload(self.a, None, self.a["groups"])
        ids = {i["id"] for i in p["items"]}
        self.assertTrue(all(x["item"] in ids for x in p["po"] + p["invoice"]))
        self.assertIn("UNCL", {t["code"] for t in p["tax"]})
        self.assertTrue({x["mt"] for x in p["invoice"]} >= {"", "No PO"})
        self.assertEqual(p["price_po"], [])

    def test_opco_user_sees_only_own_detail_but_masked_price_rows(self):
        p = payload(self.a, {"QAT"}, mask_groups(self.a["groups"], {"QAT"}))
        self.assertEqual({x["opco"] for x in p["po"] + p["invoice"]}, {"QAT"})
        self.assertTrue(p["price_po"] and all(x["id"] == "(masked)" and x["sup"] == "—" and x["opco"] != "QAT" for x in p["price_po"]))
        self.assertTrue(all(m["spend"] == 0 for g in p["groups"] for m in g["m"] if m["opco"] != "QAT"))

    def test_price_rows_hidden_when_sharing_is_off(self):
        self.assertEqual(payload(self.a, {"QAT"}, [], share_price=False)["price_po"], [])


if __name__ == "__main__":
    unittest.main()

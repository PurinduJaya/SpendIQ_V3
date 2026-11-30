import unittest
from app.engine import harmonize as H
from app.engine.repo import RISK_TYPES, Repo
from tests.test_intel import S

OK = dict(supplier_id="s01", signal_type=RISK_TYPES[2], source="Public notice, 2026-09-30", published="2026-09-30", evidence="Listed in a public restriction notice",
          impact="High", due_diligence="Confirm status with compliance before new orders")


class Risk(unittest.TestCase):
    def setUp(self):
        self.r = Repo(":memory:")

    def test_requires_source_date_evidence_and_valid_values(self):
        for k in ("source", "published", "evidence", "due_diligence"):
            with self.assertRaises(ValueError):
                self.r.add_risk({**OK, k: ""}, "a")
        for bad in ({"published": "30/09/2026"}, {"impact": "Severe"}, {"signal_type": "Country is risky"}):
            with self.assertRaises(ValueError):
                self.r.add_risk({**OK, **bad}, "a")

    def test_saved_normalized_audited_and_closed_not_deleted(self):
        rid = self.r.add_risk(OK, "analyst")
        s = self.r.risks()[0]
        self.assertEqual((s["supplier_id"], s["interpretation"]), ("S01", "Analyst-entered; no AI interpretation"))
        self.assertTrue(self.r.close_risk(rid, "gp"))
        self.assertEqual((self.r.risks(), len(self.r.risks("closed"))), ([], 1))
        self.assertEqual(self.r.audit_events()[-1]["action"], "risk_signal_added")


class MoveTo(unittest.TestCase):
    MAT = [{"opco_code": "QAT", "material_id": "A1", "material_description": "Switch", "manufacturer_name": "Cisco", "manufacturer_part_number": "WS-C4500"}]

    def rows(self):
        return [("po", S("QAT", "Cisco switch", "A1", key=("a", 1))), ("po", S("KWT", "totally different words here", "", key=("b", 1)))]

    def test_move_into_a_group_and_missing_target_is_ignored(self):
        g = H.build(self.rows(), self.MAT)
        self.assertEqual(len(g), 2)
        k = next(m["key"] for x in g for m in x["members"] if m["opco"] == "KWT")
        d = H.build(self.rows(), self.MAT, {k: {"decision": "MoveTo", "anchor": "ws-c4500", "actor": "gp", "note": ""}})
        self.assertEqual((len(d), sorted(m["opco"] for m in d[0]["members"])), (1, ["KWT", "QAT"]))
        self.assertIn("Accepted", {m["status"] for m in d[0]["members"]})
        d = H.build(self.rows(), self.MAT, {k: {"decision": "MoveTo", "anchor": "NOPE", "actor": "gp", "note": ""}})
        self.assertEqual(len(d), 2)


if __name__ == "__main__":
    unittest.main()

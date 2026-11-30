import unittest
from app.engine import harmonize as H
from app.engine.opportunities import LABEL, find
from tests.test_harm_helpers import S  # noqa
from tests.test_ui import analysed


class Opps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = analysed()

    def test_types_label_and_no_savings_claim(self):
        o = find(self.a)
        self.assertTrue({"non_po_reduction", "contract_leakage", "price_harmonization", "material_harmonization"} <= {x["type"] for x in o})
        self.assertTrue(all(x["label"] == LABEL and x["spend"] > 0 and "saving" not in x["evidence"].lower() for x in o))
        self.assertEqual(o, sorted(o, key=lambda x: -x["spend"]))

    def test_scoped_user_only_sees_own_opco_detail(self):
        o = find(self.a, {"QAT"})
        self.assertTrue(all(x["opco"] == "QAT" for x in o if x["type"] in ("non_po_reduction", "contract_leakage", "procurement_compliance")))
        self.assertTrue(sum(x["spend"] for x in o) < sum(x["spend"] for x in find(self.a)))

    def test_non_addressable_spend_is_never_an_opportunity(self):
        tax = self.a["tax"]
        non = {c for c, d in tax.l4.items() if d["addr"] is False}
        names = {tax.l4[c]["names"][3] for c in non}
        self.assertFalse(names & {x["category"] for x in find(self.a)})


class Decisions(unittest.TestCase):
    MAT = [{"opco_code": "QAT", "material_id": "A1", "material_description": "Switch", "manufacturer_name": "Cisco", "manufacturer_part_number": "WS-C4500"}]

    def rows(self):
        return [("po", S("QAT", "CISCO Catalyst 4", "", key=("a", 1))), ("po", S("KWT", "catalyst 4 - CISCO", "", key=("b", 1)))]

    def test_reject_separates_and_accept_marks(self):
        g = H.build(self.rows(), self.MAT)
        self.assertEqual(len(g), 1)
        k = g[0]["members"][1]["key"]
        d = H.build(self.rows(), self.MAT, {k: {"decision": "Rejected", "anchor": "", "actor": "gp", "note": "different product"}})
        self.assertEqual((len(d), {m["status"] for x in d for m in x["members"]}), (2, {"Unmatched"}))
        d = H.build(self.rows(), self.MAT, {k: {"decision": "Accepted", "anchor": "", "actor": "gp", "note": ""}})
        self.assertIn("Accepted", {m["status"] for m in d[0]["members"]})

    def test_decisions_survive_a_later_load_and_reopen_clears(self):
        from app.engine.repo import Repo
        r = Repo(":memory:")
        r.decide("QAT|x", "", "Rejected", "gp")
        r.decide("KWT|y", "", "Accepted", "gp")
        r.decide("KWT|y", "", "Reopen", "gp")
        self.assertEqual(set(r.decisions()), {"QAT|x"})
        self.assertNotEqual(r.signature(), (0, 0))


if __name__ == "__main__":
    unittest.main()

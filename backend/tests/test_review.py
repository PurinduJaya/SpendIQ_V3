import unittest
from app import demo_data as dd
from app.engine.gate import reporting
from app.engine.pipeline import analyze
from app.engine.repo import Repo
from app.engine.review import can_decide, eligible
from app.engine.review_actions import accept_item, reclassify_item, sync_core

TABLES = ("po", "invoice", "fx", "material", "service", "taxonomy", "contract", "contract_item", "opco", "supplier", "manufacturer")
USERS = [{"email": "admin@x", "role": "Administrator", "cm": False, "opcos": None, "l1": []},
         {"email": "group@x", "role": "OpCoDataReviewer", "cm": True, "opcos": None, "l1": []},
         {"email": "qat-net@x", "role": "OpCoDataSteward", "cm": True, "opcos": {"QAT"}, "l1": ["Network"]},
         {"email": "kwt@x", "role": "OpCoDataSteward", "cm": True, "opcos": {"KWT"}, "l1": []},
         {"email": "steward@x", "role": "OpCoDataSteward", "cm": False, "opcos": {"QAT"}, "l1": []}]


def world():
    r = Repo(":memory:")
    dd.load_demo(r, periods=("2026-01",))
    return r


def run(r):
    a = analyze({n: r.rows(n) for n in TABLES}, decisions=r.decisions(), frozen=r.class_frozen())
    r.class_store(a["class_stats"], a["class_fresh"], "load", "system", "rules-v1")
    return a


def gate(r, a):
    sm, ks = r.rv_status_map(), r.rv_key_status()
    return reporting(a, {k for k, v in sm.items() if v == "accepted"}, {k[4:] for k, v in ks.items() if k.startswith("sup|") and v == "accepted"},
                     {k[4:] for k, v in ks.items() if k.startswith("mat|") and v == "accepted"})


class Routing(unittest.TestCase):
    def test_who_is_responsible(self):
        self.assertEqual(sorted(eligible(USERS, "QAT", "Network")), ["group@x", "qat-net@x"])
        self.assertEqual(sorted(eligible(USERS, "QAT", "IT")), ["group@x"])          # the Qatar manager only covers Network
        self.assertEqual(sorted(eligible(USERS, "KWT", "IT")), ["group@x", "kwt@x"])
        self.assertEqual(eligible(USERS, "ALL"), ["group@x"])                        # cross-OpCo items: group level only
        self.assertTrue(can_decide(USERS[0], "KWT", "IT") and not can_decide(USERS[4], "QAT", "Network") and not can_decide(USERS[2], "KWT", "Network"))


class Layers(unittest.TestCase):
    def test_nothing_reaches_reporting_until_accepted_then_everything_does(self):
        r = world()
        a = run(r)
        items = sync_core(r, a, USERS)
        self.assertTrue(items)
        self.assertEqual((len(gate(r, a)["po"]), len(gate(r, a)["invoice"])), (0, 0))      # load layer only
        self.assertEqual(sync_core(r, a, USERS), [])                                        # idempotent
        for it in r.rv_items("pending"):
            if it["kind"].endswith("classification"):
                accept_item(r, a, it, "group@x")
        rep = gate(r, a)
        self.assertEqual((len(rep["po"]), len(rep["invoice"])), (len(a["po"]), len(a["invoice"])))

    def test_notifications_go_to_the_right_category_managers_only(self):
        r = world()
        sync_core(r, run(r), USERS)
        g, q, k, s = (r.notifications(e) for e in ("group@x", "qat-net@x", "kwt@x", "steward@x"))
        self.assertTrue(g and q and k)
        self.assertEqual(s, [])                                                              # not a category manager
        self.assertIn("Review requested", g[0]["title"])
        self.assertIn("QAT", q[0]["body"])
        self.assertNotIn("KWT", q[0]["body"])

    def test_pending_manufacturer_proposals_and_unaccepted_merges_stay_out_of_reporting(self):
        r = world()
        a = run(r)
        sync_core(r, a, USERS)
        for it in r.rv_items("pending"):
            if it["kind"].endswith("classification"):
                accept_item(r, a, it, "group@x")
        rep = gate(r, a)
        self.assertEqual({m["source"] for m in rep["mfr_invoice"]} & {"Proposed"}, set())
        self.assertTrue(any(m["source"] == "Proposed" for m in a["mfr_invoice"]))
        self.assertTrue(all(x["sup_u"].count(":") == 1 for x in rep["invoice"]))              # suppliers not merged across OpCos yet
        merged = len({x["sup_u"] for x in a["invoice"]})
        self.assertLess(merged, len({x["sup_u"] for x in rep["invoice"]}))
        self.assertTrue(all(len(g["members"]) == 1 for g in rep["groups"]))                  # material groups not merged yet
        for it in r.rv_items("pending"):
            accept_item(r, a, it, "group@x")                                                 # supplier, material and manufacturer items too
        a2 = run(r)
        rep2 = gate(r, a2)
        self.assertEqual(len({x["sup_u"] for x in rep2["invoice"]}), merged)
        self.assertTrue(any(len(g["members"]) > 1 for g in rep2["groups"]))
        self.assertIn("Accepted", {m["source"] for m in rep2["mfr_invoice"]})


class Reclassification(unittest.TestCase):
    def test_rejecting_moves_spend_to_another_l1_and_notifies_that_categorys_managers(self):
        r = world()
        a = run(r)
        sync_core(r, a, USERS)
        for it in r.rv_items("pending"):
            if it["kind"].endswith("classification"):
                accept_item(r, a, it, "group@x")
        victim = next(i for i in r.rv_items("accepted") if i["kind"] == "invoice_classification" and i["opco"] == "QAT" and i["l1"] == "Network")
        r.rv_decide(victim["id"], "pending", "t")                                            # simulate it still awaiting review
        victim = r.rv_get(victim["id"])
        total = len(a["invoice"])
        new_l4 = next(c for c, d in a["tax"].l4.items() if d["names"][0] == "IT")
        new_id, new_l1 = reclassify_item(r, a, victim, new_l4, "qat-net@x", "wrong category", USERS, {"QAT": "Ooredoo Qatar"})
        self.assertEqual((new_l1, r.rv_get(victim["id"])["status"], r.rv_get(new_id)["status"], r.rv_get(new_id)["from_l1"]), ("IT", "reclassified", "pending", "Network"))
        self.assertTrue(set(r.rv_lines(new_id)) and not r.rv_lines(victim["id"]))
        n = [x for x in r.notifications("group@x") if x["kind"] == "reclassified"]
        self.assertTrue(n and "re-classified under IT" in n[0]["title"].replace("Spend re-classified under", "re-classified under") and "Ooredoo Qatar" in n[0]["body"])
        self.assertEqual([x for x in r.notifications("qat-net@x") if x["kind"] == "reclassified"], [])   # Qatar's manager covers Network only, not IT
        self.assertEqual(len(gate(r, a)["invoice"]), total - len(r.rv_lines(new_id)))         # out of reporting until the IT manager accepts
        a2 = run(r)                                                                          # the override is stable across refreshes
        self.assertEqual({x["codes"][3] for x, i in zip(a2["res_invoice"], a2["ids"][len(a2["po"]):]) if i in set(r.rv_lines(new_id))}, {new_l4})
        self.assertEqual(sync_core(r, a2, USERS), [])
        accept_item(r, a2, r.rv_get(new_id), "group@x")
        self.assertEqual(len(gate(r, a2)["invoice"]), total)


if __name__ == "__main__":
    unittest.main()


class EmptyReportingLayer(unittest.TestCase):
    def test_a_payload_with_nothing_accepted_yet_is_valid(self):
        from app.engine.uiview import payload
        r = world()
        a = run(r)
        sync_core(r, a, USERS)
        ar = gate(r, a)
        p = payload(ar, None, ar["groups"])
        self.assertEqual((p["po"], p["invoice"], p["price_po"], p["groups"]), ([], [], [], []))
        self.assertTrue(p["tax"] and p["opcos"] == [])  # taxonomy stays available so filters and screens can still draw

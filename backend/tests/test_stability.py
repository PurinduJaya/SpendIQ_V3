import unittest
from app.engine import classify as C
from app.engine.repo import Repo
from tests.test_intel import TAX, L


def ids(lines):
    return ["x|" + str(x["key"]) for x in lines]


class Stability(unittest.TestCase):
    def history(self):  # many prior lines make supplier S9 look like routers
        return [L("router", l4="NET.RT", sup="S9", key=("h", i)) for i in range(8)]

    def test_unchanged_lines_keep_their_classification_when_data_grows(self):
        ambiguous = L("equipment", sup="S9", key=("a", 1))
        first = C.classify([ambiguous], TAX, ids=ids([ambiguous]))
        frozen = {i: {"hash": r["hash"], "data": {k: v for k, v in r.items() if k not in ("key", "fresh", "hash", "opco")}} for i, r in zip(ids([ambiguous]), first)}
        grown = [ambiguous] + self.history()
        again = C.classify(grown, TAX, ids=ids(grown), frozen=frozen)
        self.assertEqual((again[0]["codes"], again[0]["fresh"]), (first[0]["codes"], False))
        fresh_view = C.classify(grown, TAX, ids=ids(grown))  # without freezing, new history may move it
        self.assertTrue(fresh_view[0]["fresh"])
        st = C.stability(ids(grown), again, frozen)
        self.assertEqual((st["reused"], st["stability"], st["new_lines"]), (1, 100.0, 8))

    def test_changed_details_reclassify_and_are_counted(self):
        a = L("campus switch", key=("a", 1))
        r = C.classify([a], TAX, ids=ids([a]))
        frozen = {ids([a])[0]: {"hash": r[0]["hash"], "data": {k: v for k, v in r[0].items() if k not in ("key", "fresh", "hash", "opco")}}}
        b = L("edge router", key=("a", 1))
        out = C.classify([b], TAX, ids=ids([b]), frozen=frozen)
        st = C.stability(ids([b]), out, frozen)
        self.assertEqual((out[0]["fresh"], out[0]["codes"][3], st["changed"], st["stability"]), (True, "NET.RT", 1, 0.0))

    def test_deterministic_and_order_independent(self):
        ls = [L("equipment", key=("a", i), sup=f"S{i}") for i in range(5)]
        a = [r["codes"] for r in C.classify(ls, TAX)]
        b = [r["codes"] for r in reversed(C.classify(list(reversed(ls)), TAX))]
        self.assertEqual(a, b)


class Ledger(unittest.TestCase):
    def test_store_reload_and_never_delete(self):
        r = Repo(":memory:")
        l = L("campus switch", key=("a", 1))
        res = C.classify([l], TAX, ids=["po|a"])
        st = C.stability(["po|a"], res, {})
        run = r.class_store(st, [("po|a", res[0])], "load", "t", "rules-v1")
        fz = r.class_frozen()
        self.assertEqual(fz["po|a"]["data"]["codes"][3], "NET.SW")
        self.assertIsNone(r.class_store(st, [], "load", "t", "rules-v1"))  # nothing new: no run recorded
        res2 = C.classify([L("edge router", key=("a", 1))], TAX, ids=["po|a"])
        r.class_store(C.stability(["po|a"], res2, fz), [("po|a", res2[0])], "load", "t", "rules-v1")
        self.assertEqual(r.class_frozen()["po|a"]["data"]["codes"][3], "NET.RT")
        self.assertEqual(len(r.class_runs()), 2)

    def test_taxonomy_is_locked_after_first_load(self):
        from app import demo_data as dd
        from app.engine.ingest import ingest
        r = Repo(":memory:")
        d = dd.masters()["taxonomy"]
        self.assertEqual(r.save_upload(ingest("taxonomy", d, "t.csv"), d, "a")["status"], "validated")
        changed = d + b"X,X,X,X,X,X,X,NEW.CODE,New,,Addressable,\n"
        self.assertEqual(r.save_upload(ingest("taxonomy", changed, "t2.csv"), changed, "a")["status"], "locked")
        self.assertEqual(len(r.rows("taxonomy")), 5)
        self.assertEqual(r.save_upload(ingest("taxonomy", changed, "t2.csv"), changed, "admin", allow_replace=True)["status"], "validated")


if __name__ == "__main__":
    unittest.main()


class EndToEndStability(unittest.TestCase):
    TABLES = ("po", "invoice", "fx", "material", "service", "taxonomy", "contract", "opco", "supplier", "manufacturer")

    def load(self, r, periods):
        from app import demo_data as dd
        from app.engine.ingest import ingest
        for k, v in dd.masters().items():
            r.save_upload(ingest(k, v, k + ".csv"), v, "t", periods[0], True)
        for p in periods:
            po, inv = dd.month(p)
            for n, rows in (("po", po), ("invoice", inv)):
                d = dd.to_csv(n, rows)
                r.save_upload(ingest(n, d, f"{n}{p}.csv"), d, "t", p, True)

    def run_pipeline(self, r):
        from app.engine.pipeline import analyze
        a = analyze({n: r.rows(n) for n in self.TABLES}, frozen=r.class_frozen())
        r.class_store(a["class_stats"], a["class_fresh"], "load", "system", C.MODEL)
        return a

    def test_monthly_refreshes_keep_at_least_95_percent_of_classifications(self):
        r = Repo(":memory:")
        self.load(r, ["2026-01"])
        first = self.run_pipeline(r)
        before = {"invoice|" + "|".join(map(str, x["key"])): rr["codes"] for x, rr in zip(first["invoice"], first["res_invoice"])}
        self.load(r, ["2026-01", "2026-02", "2026-03"])
        second = self.run_pipeline(r)
        self.assertGreaterEqual(second["class_stats"]["stability"], 95)
        after = {"invoice|" + "|".join(map(str, x["key"])): rr["codes"] for x, rr in zip(second["invoice"], second["res_invoice"])}
        kept = sum(after[k] == v for k, v in before.items())
        self.assertGreaterEqual(100 * kept / len(before), 95)
        self.assertGreater(second["class_stats"]["new_lines"], 0)
        again = self.run_pipeline(r)  # a plain refresh with no new data changes nothing and records no run
        self.assertEqual((again["class_stats"]["new_lines"], again["class_stats"]["stability"]), (0, 100.0))
        self.assertEqual(len(r.class_runs()), 2)

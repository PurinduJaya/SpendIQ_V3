import unittest
from app.engine.ingest import ingest
from app.engine.repo import Repo
from app.engine.scope import scope
from tests.test_engine import csv_for, po


def up(repo, rows, name="po", drop=(), period="2026-01"):
    data = csv_for(name, rows, drop)
    return repo.save_upload(ingest(name, data, "f.csv"), data, "tester", period)


class Cumulative(unittest.TestCase):
    def setUp(self):
        self.r = Repo(":memory:")

    def test_add_overwrite_unchanged_and_never_delete(self):
        up(self.r, [po("P1", 1), po("P2", 1)])
        s = up(self.r, [po("P2", 1, unit_price=250), po("P3", 1)], period="2026-02")["stats"]
        self.assertEqual((s["added"], s["overwritten"], s["unchanged"]), (1, 1, 0))
        cur = {x["po_number"]: x["unit_price"] for x in self.r.rows("po")}
        self.assertEqual(cur, {"P1": "100", "P2": "250", "P3": "100"})  # P1 kept though absent from the new file
        self.assertEqual(up(self.r, [po("P1", 1), po("P3", 1)], period="2026-03")["stats"]["unchanged"], 2)

    def test_superseded_values_are_retained(self):
        up(self.r, [po("P1", 1)])
        up(self.r, [po("P1", 1, unit_price=120)], period="2026-02")
        h = self.r.row_history("po", "qat|p1|1")
        self.assertEqual([(x["version"], x["data"]["unit_price"]) for x in h], [(1, "100"), (2, "120")])
        self.assertFalse(hasattr(Repo, "delete_version"))

    def test_raw_preserved_exactly(self):
        up(self.r, [po(" P1 ", 1, supplier_id=" s1 ")])
        self.assertEqual(self.r.rows("po")[0]["supplier_id"], " s1 ")

    def test_identical_file_is_not_reloaded(self):
        up(self.r, [po("P1", 1)])
        self.assertEqual(up(self.r, [po("P1", 1)])["status"], "duplicate")
        self.assertEqual(len(self.r.versions("po")), 1)

    def test_rejected_upload_recorded_but_changes_nothing(self):
        up(self.r, [po("P1", 1)])
        self.assertEqual(up(self.r, [po("P9", 1)], drop=("currency",))["status"], "rejected")
        self.assertEqual(len(self.r.rows("po")), 1)
        self.assertEqual(len(self.r.versions("po")), 2)

    def test_blank_key_skipped_and_duplicate_in_file_last_wins(self):
        s = up(self.r, [po("", 1), po("P1", 1, unit_price=1), po("P1", 1, unit_price=2)])["stats"]
        self.assertEqual((s["skipped_blank_key"], s["added"]), (1, 1))
        self.assertEqual(self.r.rows("po")[0]["unit_price"], "2")

    def test_status_lists_periods_and_datasets_are_independent(self):
        up(self.r, [po("P1", 1)])
        up(self.r, [po("P2", 1)], period="2026-02")
        st = {x["dataset"]: x for x in self.r.status()}
        self.assertEqual((st["po"]["current_rows"], st["po"]["periods"], st["invoice"]["current_rows"]), (2, ["2026-01", "2026-02"], 0))

    def test_opco_scope(self):
        rows = [{"opco": "QAT"}, {"opco": "KWT"}]
        self.assertEqual(scope(rows, {"QAT"}), [{"opco": "QAT"}])
        self.assertEqual((scope(rows, None), scope(rows, set())), (rows, []))


if __name__ == "__main__":
    unittest.main()

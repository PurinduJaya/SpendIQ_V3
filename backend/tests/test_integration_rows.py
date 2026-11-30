import unittest
from app.engine.ingest import from_json


class JsonRows(unittest.TestCase):
    def test_json_rows_are_validated_like_a_file(self):
        rows = [{"opco_code": "QAT", "opco_name": "Ooredoo Qatar", "country": "Qatar", "region": "", "local_currency": "QAR", "extra": 1}]
        res, data = from_json("opco", rows)
        self.assertEqual((res["status"], len(res["rows"])), ("validated", 1))
        self.assertIn("unknown_fields_ignored", [i["rule"] for i in res["issues"]])
        self.assertTrue(data.startswith(b"opco_code"))


if __name__ == "__main__":
    unittest.main()

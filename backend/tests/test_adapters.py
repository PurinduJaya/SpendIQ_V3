import unittest
from app.engine.adapters import ADAPTERS, adapt, missing_required, norm_date
from app.engine.ingest import from_json
from app.engine.repo import Repo

S4_PO = {"PurchaseOrder": "4500001234", "PurchaseOrderItem": "00010", "CompanyCode": "1000", "CreationDate": "/Date(1759622400000)/", "Supplier": "0000100234",
         "Material": "MAT-77", "PurchaseOrderItemText": "Campus switch 48 port", "OrderQuantity": "10.000", "PurchaseOrderQuantityUnit": "EA", "NetPriceAmount": "2500.00",
         "NetPriceQuantity": "10", "DocumentCurrency": "QAR", "GLAccount": "6100100", "CostCenter": "CC1", "PurchaseContract": "4600000001"}
S4_INV = {"SupplierInvoice": "5100009999", "FiscalYear": "2026", "SupplierInvoiceItem": "000001", "CompanyCode": "1000", "DocumentDate": "2026-10-09", "PostingDate": "2026-10-10",
          "InvoicingParty": "0000100234", "PurchaseOrder": "4500001234", "PurchaseOrderItem": "00010", "QuantityInPurchaseOrderUnit": "10", "SupplierInvoiceItemAmount": "2500",
          "DocumentCurrency": "QAR", "SupplierInvoiceItemText": "Campus switch"}
EBS_PO = {"SEGMENT1": "20001", "LINE_NUM": 1, "ORG_ID": 204, "CREATION_DATE": "05-OCT-26", "VENDOR_ID": 3001, "VENDOR_SITE_ID": 9, "ITEM_DESCRIPTION": "Router", "QUANTITY": 4,
          "UNIT_MEAS_LOOKUP_CODE": "EA", "UNIT_PRICE": 1200.5, "CURRENCY_CODE": "KWD", "APPROVED_DATE": "06-OCT-2026"}
FUS_INV = {"InvoiceNumber": "INV-7", "LineNumber": 1, "BusinessUnit": "Kuwait BU", "InvoiceDate": "2026-10-02T00:00:00+00:00", "PurchaseOrderNumber": "P9", "PurchaseOrderLineNumber": 2,
           "SupplierNumber": "S5", "Quantity": 2, "UnitPrice": 10, "LineAmount": 20, "InvoiceCurrency": "KWD", "Description": "Cable"}


class Adapters(unittest.TestCase):
    def test_dates(self):
        self.assertEqual([norm_date(x) for x in ("/Date(1759622400000)/", "2026-10-05T00:00:00Z", "00000000", "05-OCT-26", "6-oct-2026", "05/10/2026", "garbage")],
                         ["2025-10-05", "2026-10-05", "", "2026-10-05", "2026-10-06", "2026-10-05", "garbage"])

    def test_s4hana_po_and_invoice(self):
        po, iss = adapt("sap_s4hana", "po", [S4_PO], {"1000": "QAT"})
        self.assertEqual((iss, po[0]["opco_code"], po[0]["po_number"], po[0]["unit_price"], po[0]["po_created_date"], po[0]["contract_number"]), ([], "QAT", "4500001234", 250.0, "2025-10-05", "4600000001"))
        inv, _ = adapt("sap_s4hana", "invoice", [S4_INV], {"1000": "QAT"})
        self.assertEqual((inv[0]["invoice_number"], inv[0]["po_line_no"], inv[0]["unit_price"], inv[0]["invoice_amount"]), ("5100009999/2026", "00010", 250.0, "2500"))

    def test_oracle_ebs_uppercase_columns_and_single_opco_default(self):
        po, iss = adapt("oracle_ebs", "po", [EBS_PO], {}, default_opco="KWT")
        self.assertEqual((iss, po[0]["opco_code"], po[0]["po_number"], po[0]["po_created_date"], po[0]["po_approval_date"], po[0]["supplier_site_id"], po[0]["unit_price"]),
                         ([], "KWT", "20001", "2026-10-05", "2026-10-06", 9, 1200.5))

    def test_oracle_fusion_invoice(self):
        inv, iss = adapt("oracle_fusion", "invoice", [FUS_INV], {"Kuwait BU": "KWT"})
        self.assertEqual((iss, inv[0]["opco_code"], inv[0]["invoice_date"], inv[0]["po_line_no"], inv[0]["currency"]), ([], "KWT", "2026-10-02", 2, "KWD"))

    def test_unmapped_organisation_is_skipped_and_reported_never_guessed(self):
        rows, iss = adapt("sap_s4hana", "po", [S4_PO, {**S4_PO, "CompanyCode": "9999"}], {"1000": "QAT"})
        self.assertEqual((len(rows), iss[0]["rule"], iss[0]["row"]), (1, "unmapped_organisation", 2))

    def test_field_override_without_code_changes(self):
        row = {**S4_PO, "LIFNR": "555"}
        po, _ = adapt("sap_s4hana", "po", [row], {"1000": "QAT"}, field_map={"supplier_id": "LIFNR"})
        self.assertEqual(po[0]["supplier_id"], "555")

    def test_unsupported_table_and_unknown_system(self):
        with self.assertRaises(ValueError):
            adapt("sap_s4hana", "taxonomy", [{}], default_opco="QAT")
        with self.assertRaises(ValueError):
            adapt("nope", "po", [], default_opco="QAT")

    def test_missing_required_columns_are_reported(self):
        po, _ = adapt("oracle_ebs", "po", [{k: v for k, v in EBS_PO.items() if k != "CURRENCY_CODE"}], default_opco="KWT")
        self.assertIn("currency", missing_required("po", po))

    def test_end_to_end_through_validation_and_cumulative_load(self):
        r = Repo(":memory:")
        po, _ = adapt("sap_s4hana", "po", [S4_PO], {"1000": "QAT"})
        res, data = from_json("po", po)
        self.assertEqual(res["status"], "validated")
        first = r.save_upload(res, data, "erp:Qatar S4", "2026-10")
        self.assertEqual(first["stats"]["added"], 1)
        again = r.save_upload(res, data, "erp:Qatar S4", "2026-10")
        self.assertEqual(again["status"], "duplicate")  # re-sending the same extract changes nothing
        po2, _ = adapt("sap_s4hana", "po", [{**S4_PO, "NetPriceAmount": "3000"}], {"1000": "QAT"})
        res2, data2 = from_json("po", po2)
        self.assertEqual(r.save_upload(res2, data2, "erp:Qatar S4", "2026-10")["stats"]["overwritten"], 1)

    def test_adapter_catalogue(self):
        self.assertEqual(set(ADAPTERS), {"standard", "sap_s4hana", "oracle_ebs", "oracle_fusion"})


if __name__ == "__main__":
    unittest.main()

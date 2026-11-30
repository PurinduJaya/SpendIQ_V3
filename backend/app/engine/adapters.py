"""ERP source adapters: translate a native ERP extract (SAP S/4HANA, Oracle EBS, Oracle Fusion Cloud) into SpendIQ's standard tables.
The mappings below are STARTING DEFAULTS built from each system's standard field names. Every connection can override any field and the
company/organisation-to-OpCo map, so IT can adjust to the real extract without code changes. Use the preview endpoint to check a sample first."""
import re
from datetime import datetime, timezone

from .schemas import SCHEMAS


def _g(row, names):
    low = {str(k).lower(): v for k, v in row.items()}
    for n in names:
        v = low.get(n.lower())
        if v not in (None, ""):
            return v
    return ""


def _num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def _ratio(amount, qty, default_qty=None):
    def f(g):
        a, q = _num(g(amount)), _num(g(qty)) if qty else default_qty
        return "" if a is None or not q else a / q
    return f


def _s4_price(g):  # S/4HANA net price is per "price unit"
    a, q = _num(g(["NetPriceAmount"])), _num(g(["NetPriceQuantity"])) or 1.0
    return "" if a is None else a / q


def _s4_invoice_no(g):
    n, fy = g(["SupplierInvoice"]), g(["FiscalYear"])
    return f"{n}/{fy}" if n and fy else n  # invoice numbers repeat across fiscal years


_MON = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def norm_date(v):
    """Accepts OData V2 '/Date(ms)/', ISO dates/datetimes, SAP '00000000', Oracle '05-OCT-26' and dd/mm/yyyy. Anything else is passed through so data quality can flag it."""
    s = str(v or "").strip()
    if not s or set(s) <= {"0", "-"}:
        return ""
    m = re.match(r"/Date\((-?\d+)", s)
    if m:
        return datetime.fromtimestamp(int(m.group(1)) / 1000, tz=timezone.utc).date().isoformat()
    if re.match(r"\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    m = re.match(r"(\d{1,2})-([A-Za-z]{3})-(\d{2,4})", s)
    if m and m.group(2).upper() in _MON:
        y = int(m.group(3))
        y += 2000 if y < 100 else 0
        return f"{y:04d}-{_MON[m.group(2).upper()]:02d}-{int(m.group(1)):02d}"
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}" if m else s


S4 = {"label": "SAP S/4HANA", "org": ["CompanyCode"], "note": "Flattened extract of purchase order header+item (+account assignment) and supplier invoice header+PO-reference item.",
      "tables": {
          "po": {"po_number": ["PurchaseOrder"], "po_line_no": ["PurchaseOrderItem"], "po_created_date": ["CreationDate", "PurchaseOrderDate"], "po_type": ["PurchaseOrderType"],
                 "pr_number": ["PurchaseRequisition"], "buyer_id": ["CreatedByUser"], "purchasing_org": ["PurchasingOrganization"], "supplier_id": ["Supplier"],
                 "material_id": ["Material", "Product"], "line_description": ["PurchaseOrderItemText"], "quantity": ["OrderQuantity"], "uom": ["PurchaseOrderQuantityUnit"],
                 "unit_price": _s4_price, "currency": ["DocumentCurrency"], "gl_code": ["GLAccount"], "cost_centre": ["CostCenter"], "contract_number": ["PurchaseContract"]},
          "invoice": {"invoice_number": _s4_invoice_no, "invoice_line_no": ["SupplierInvoiceItem"], "invoice_date": ["DocumentDate"], "posting_date": ["PostingDate"], "invoice_created_date": ["CreationDate"],
                      "invoice_status": ["SupplierInvoiceStatus"], "po_number": ["PurchaseOrder"], "po_line_no": ["PurchaseOrderItem"], "supplier_id": ["InvoicingParty", "Supplier"],
                      "material_id": ["Material", "Product"], "line_description": ["SupplierInvoiceItemText"], "quantity": ["QuantityInPurchaseOrderUnit"],
                      "uom": ["PurchaseOrderQuantityUnit"], "unit_price": _ratio(["SupplierInvoiceItemAmount"], ["QuantityInPurchaseOrderUnit"]),
                      "invoice_amount": ["SupplierInvoiceItemAmount"], "currency": ["DocumentCurrency"], "gl_code": ["GLAccount"], "cost_centre": ["CostCenter"], "contract_number": ["PurchaseContract"]}}}

EBS = {"label": "Oracle E-Business Suite (on-premises)", "org": ["ORG_ID"], "note": "Flattened extract joining PO_HEADERS_ALL + PO_LINES_ALL (+ distribution account) and AP_INVOICES_ALL + AP_INVOICE_LINES_ALL (with the PO number and line number joined in).",
       "tables": {
           "po": {"po_number": ["SEGMENT1", "PO_NUMBER"], "po_line_no": ["LINE_NUM"], "po_created_date": ["CREATION_DATE"], "po_approval_date": ["APPROVED_DATE"], "po_status": ["AUTHORIZATION_STATUS"],
                  "po_type": ["TYPE_LOOKUP_CODE"], "pr_number": ["REQUISITION_NUMBER"], "buyer_id": ["AGENT_ID"], "supplier_id": ["VENDOR_ID", "VENDOR_NUMBER"], "supplier_site_id": ["VENDOR_SITE_ID"],
                  "material_id": ["ITEM_NUMBER", "ITEM_ID"], "line_description": ["ITEM_DESCRIPTION"], "quantity": ["QUANTITY"], "uom": ["UNIT_MEAS_LOOKUP_CODE"], "unit_price": ["UNIT_PRICE"],
                  "currency": ["CURRENCY_CODE"], "gl_code": ["CONCATENATED_SEGMENTS", "CHARGE_ACCOUNT", "GL_ACCOUNT"], "cost_centre": ["COST_CENTER", "COST_CENTRE"], "contract_number": ["CONTRACT_NUM"]},
           "invoice": {"invoice_number": ["INVOICE_NUM"], "invoice_line_no": ["LINE_NUMBER"], "invoice_date": ["INVOICE_DATE"], "posting_date": ["GL_DATE"], "invoice_created_date": ["CREATION_DATE"], "invoice_status": ["APPROVAL_STATUS", "PAYMENT_STATUS_FLAG"],
                       "po_number": ["PO_NUMBER", "PO_SEGMENT1"], "po_line_no": ["PO_LINE_NUM", "PO_LINE_NUMBER"], "supplier_id": ["VENDOR_ID", "VENDOR_NUMBER"], "supplier_site_id": ["VENDOR_SITE_ID"],
                       "material_id": ["ITEM_NUMBER", "ITEM_ID"], "line_description": ["DESCRIPTION"], "quantity": ["QUANTITY_INVOICED"], "uom": ["UNIT_MEAS_LOOKUP_CODE"], "unit_price": ["UNIT_PRICE"],
                       "invoice_amount": ["AMOUNT"], "currency": ["INVOICE_CURRENCY_CODE"], "gl_code": ["CONCATENATED_SEGMENTS", "CHARGE_ACCOUNT", "GL_ACCOUNT"], "cost_centre": ["COST_CENTER", "COST_CENTRE"], "contract_number": ["CONTRACT_NUM"]}}}

FUSION = {"label": "Oracle Fusion Cloud (REST)", "org": ["ProcurementBU", "BusinessUnit", "ProcurementBUId", "BusinessUnitId"],
          "note": "Starting mapping from the purchaseOrders (with lines) and invoices (with lines) REST resources. Confirm the attribute names against your Fusion release and override where they differ.",
          "tables": {
              "po": {"po_number": ["OrderNumber"], "po_line_no": ["LineNumber"], "po_created_date": ["CreationDate"], "po_status": ["Status", "StatusCode"], "buyer_id": ["Buyer", "BuyerId"],
                     "supplier_id": ["SupplierNumber", "SupplierId", "Supplier"], "supplier_site_id": ["SupplierSiteId", "SupplierSite"], "material_id": ["ItemNumber", "Item"],
                     "line_description": ["ItemDescription", "Description"], "quantity": ["Quantity"], "uom": ["UOM", "UnitOfMeasure"], "unit_price": ["Price", "UnitPrice"],
                     "currency": ["CurrencyCode", "Currency"], "contract_number": ["AgreementNumber", "ContractNumber"]},
              "invoice": {"invoice_number": ["InvoiceNumber"], "invoice_line_no": ["LineNumber"], "invoice_date": ["InvoiceDate"], "posting_date": ["AccountingDate", "GLDate"], "invoice_created_date": ["CreationDate"], "invoice_status": ["InvoiceStatus", "Status"],
                          "po_number": ["PurchaseOrderNumber", "PONumber"], "po_line_no": ["PurchaseOrderLineNumber", "POLineNumber"], "supplier_id": ["SupplierNumber", "SupplierId", "Supplier"],
                          "supplier_site_id": ["SupplierSiteId", "SupplierSite"], "line_description": ["Description"], "quantity": ["Quantity"], "uom": ["UnitOfMeasure", "UOM"], "unit_price": ["UnitPrice"],
                          "invoice_amount": ["LineAmount", "Amount"], "currency": ["InvoiceCurrency", "CurrencyCode"], "contract_number": ["AgreementNumber", "ContractNumber"]}}}

MASTERS = {
    "sap_s4hana": {
        "supplier": {"supplier_id": ["Supplier"], "supplier_name": ["SupplierName", "BusinessPartnerName"], "legal_name": ["SupplierFullName", "OrganizationBPName1"], "tax_registration_no": ["TaxNumber1", "VATRegistration"], "supplier_country": ["Country"], "supplier_type": ["SupplierAccountGroup"], "supplier_status": ["PostingIsBlocked", "IsBlocked"]},
        "material": {"material_id": ["Product", "Material"], "material_description": ["ProductDescription"], "material_group": ["ProductGroup"], "manufacturer_name": ["ManufacturerName"], "manufacturer_part_number": ["ManufacturerPartNmbr", "ManufacturerPartNumber"], "uom": ["BaseUnit"], "material_type": ["ProductType"]},
        "contract": {"contract_number": ["PurchaseContract"], "supplier_id": ["Supplier"], "start_date": ["ValidityStartDate"], "end_date": ["ValidityEndDate"]},
        "buyer": {"buyer_id": ["PurchasingGroup"], "buyer_name": ["PurchasingGroupName", "PurchasingGroupDescription"]}},
    "oracle_ebs": {
        "supplier": {"supplier_id": ["VENDOR_ID", "VENDOR_NUMBER"], "supplier_name": ["VENDOR_NAME"], "legal_name": ["VENDOR_NAME_ALT"], "tax_registration_no": ["VAT_REGISTRATION_NUM", "NUM_1099"], "supplier_country": ["COUNTRY"], "supplier_type": ["VENDOR_TYPE_LOOKUP_CODE"], "supplier_status": ["ENABLED_FLAG", "END_DATE_ACTIVE"]},
        "site": {"supplier_site_id": ["VENDOR_SITE_ID"], "supplier_id": ["VENDOR_ID"], "site_name": ["VENDOR_SITE_CODE"], "site_country": ["COUNTRY"], "site_status": ["INACTIVE_DATE"]},
        "material": {"material_id": ["SEGMENT1", "ITEM_NUMBER"], "material_description": ["DESCRIPTION"], "material_group": ["CATEGORY_NAME", "ITEM_CATEGORY"], "manufacturer_name": ["MANUFACTURER_NAME"], "manufacturer_part_number": ["MFG_PART_NUM"], "uom": ["PRIMARY_UOM_CODE"], "material_type": ["ITEM_TYPE"]},
        "contract": {"contract_number": ["SEGMENT1", "CONTRACT_NUM"], "supplier_id": ["VENDOR_ID"], "start_date": ["START_DATE", "START_DATE_ACTIVE"], "end_date": ["END_DATE"], "status": ["AUTHORIZATION_STATUS"]},
        "buyer": {"buyer_id": ["AGENT_ID"], "buyer_name": ["FULL_NAME", "AGENT_NAME"]}},
    "oracle_fusion": {
        "supplier": {"supplier_id": ["SupplierNumber", "SupplierId"], "supplier_name": ["Supplier", "SupplierName"], "legal_name": ["LegalName", "TaxOrganizationName"], "tax_registration_no": ["TaxRegistrationNumber", "TaxpayerId"], "supplier_country": ["Country"], "supplier_type": ["SupplierType"], "supplier_status": ["Status"]},
        "site": {"supplier_site_id": ["SupplierSiteId", "SupplierSite"], "supplier_id": ["SupplierNumber", "SupplierId"], "site_name": ["SupplierSite"], "site_country": ["Country"], "site_status": ["Status"]},
        "material": {"material_id": ["ItemNumber"], "material_description": ["Description", "ItemDescription"], "material_group": ["ItemCategory", "CategoryName"], "manufacturer_name": ["ManufacturerName"], "manufacturer_part_number": ["ManufacturerPartNumber"], "uom": ["PrimaryUOM", "UOM"]},
        "contract": {"contract_number": ["AgreementNumber", "ContractNumber"], "supplier_id": ["SupplierNumber", "SupplierId"], "start_date": ["StartDate"], "end_date": ["EndDate"], "status": ["Status"]},
        "buyer": {"buyer_id": ["BuyerId", "Buyer"], "buyer_name": ["BuyerName", "DisplayName"]}}}
for _k, _v in MASTERS.items():
    {"sap_s4hana": S4, "oracle_ebs": EBS, "oracle_fusion": FUSION}[_k]["tables"].update(_v)

_CI = {"sap_s4hana": {"contract_number": ["PurchaseContract"], "contract_line_no": ["PurchaseContractItem"], "material_id": ["Material"], "item_description": ["PurchaseContractItemText", "PurchasingDocumentItemText"],
                      "unit_price": _s4_price, "currency": ["DocumentCurrency"], "uom": ["OrderQuantityUnit", "PurchaseContractQuantityUnit"], "valid_from": ["ValidityStartDate"], "valid_to": ["ValidityEndDate"]},
       "oracle_ebs": {"contract_number": ["SEGMENT1"], "contract_line_no": ["LINE_NUM"], "material_id": ["ITEM_NUMBER", "ITEM_ID"], "item_description": ["ITEM_DESCRIPTION"], "unit_price": ["UNIT_PRICE"],
                      "currency": ["CURRENCY_CODE"], "uom": ["UNIT_MEAS_LOOKUP_CODE"], "valid_from": ["START_DATE", "EFFECTIVE_DATE"], "valid_to": ["EXPIRATION_DATE", "END_DATE"]},
       "oracle_fusion": {"contract_number": ["AgreementNumber", "OrderNumber"], "contract_line_no": ["LineNumber"], "material_id": ["ItemNumber", "Item"], "item_description": ["ItemDescription", "Description"],
                         "unit_price": ["Price", "UnitPrice"], "currency": ["CurrencyCode", "Currency"], "uom": ["UOM"], "valid_from": ["EffectiveStartDate"], "valid_to": ["EffectiveEndDate"]}}
for _k, _v in _CI.items():
    {"sap_s4hana": S4, "oracle_ebs": EBS, "oracle_fusion": FUSION}[_k]["tables"]["contract_item"] = _v

ADAPTERS = {"standard": {"label": "SpendIQ standard format", "tables": list(SCHEMAS), "note": "Rows already use SpendIQ's column names."},
            "sap_s4hana": S4, "oracle_ebs": EBS, "oracle_fusion": FUSION}


def adapt(system, table, rows, opco_map=None, default_opco=None, field_map=None):
    """Returns (standard rows, issues). Rows whose organisation cannot be mapped to an OpCo are skipped and reported, never guessed."""
    if system not in ADAPTERS:
        raise ValueError("Unknown ERP type: " + str(system))
    if system == "standard":
        return rows, []
    spec = ADAPTERS[system]
    if table not in spec["tables"]:
        raise ValueError(f"{spec['label']} sends purchase orders, invoices and the supplier, site, material, contract and buyer master tables through this adapter; other tables are loaded as files or in the standard format.")
    om = {str(k).strip().upper(): str(v).strip().upper() for k, v in (opco_map or {}).items()}
    fm = {k: ([v] if isinstance(v, str) else list(v)) for k, v in (field_map or {}).items()}
    out, issues = [], []
    for i, r in enumerate(rows, 1):
        g = lambda names, r=r: _g(r, names)
        code = om.get(str(g(fm.get("opco_code", spec["org"]))).strip().upper()) or default_opco
        if not code:
            issues.append({"row": i, "rule": "unmapped_organisation", "severity": "error", "detail": f"'{g(spec['org'])}' is not mapped to an OpCo"})
            continue
        row = {"opco_code": code}
        for col, sp in spec["tables"][table].items():
            v = g(fm[col]) if col in fm else (sp(g) if callable(sp) else g(sp))
            row[col] = norm_date(v) if col.endswith("_date") else v
        out.append(row)
    return out, issues


def missing_required(table, rows):
    return [c for c in SCHEMAS[table].required if rows and all(str(r.get(c, "")).strip() == "" for r in rows)]

"""Fixed, built-in table schemas. Users load tables; they never map columns."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Schema:
    name: str
    label: str
    key: tuple
    cols: tuple
    required: tuple


def _s(name, label, key, cols, req=""):
    k, c = tuple(key.split(",")), tuple(cols.split(","))
    return Schema(name, label, k, c, tuple(dict.fromkeys(k + tuple(x for x in req.split(",") if x))))


_T = "line_description,quantity,uom,unit_price,currency,gl_code,cost_centre,internal_l1,internal_l2,internal_l3,internal_l4,contract_number"
_ID = "opco_code,supplier_id,supplier_site_id,material_id,service_id"
def key_cols(ds):
    """Business key. For OpCo-owned tables it starts with opco_code, so one OpCo can never overwrite another's records."""
    sc = SCHEMAS[ds]
    return (("opco_code",) if "opco_code" in sc.cols and ds != "opco" else ()) + sc.key


SCHEMAS = {s.name: s for s in [
    _s("po", "PO Transaction Report", "po_number,po_line_no",
       "po_number,po_line_no,po_created_date,po_approval_date,po_status,po_type,pr_number,buyer_id,purchasing_org," + _ID + "," + _T,
       "po_created_date,opco_code,supplier_id,quantity,unit_price,currency"),
    _s("invoice", "Invoice Transaction Report", "invoice_number,invoice_line_no",
       "invoice_number,invoice_line_no,invoice_date,posting_date,invoice_created_date,invoice_status,po_number,po_line_no,invoice_amount," + _ID + "," + _T,
       "invoice_date,opco_code,supplier_id,invoice_amount,currency"),
    _s("supplier", "Supplier Master", "supplier_id", "opco_code,supplier_id,supplier_name,legal_name,tax_registration_no,supplier_country,supplier_type,supplier_status,parent_supplier_id"),
    _s("site", "Supplier Site Master", "supplier_site_id", "opco_code,supplier_site_id,supplier_id,site_name,site_country,site_status"),
    _s("material", "Material Master", "material_id", "opco_code,material_id,material_description,material_group,manufacturer_name,manufacturer_part_number,standard_price,standard_price_currency,uom,material_type,existing_category"),
    _s("service", "Service Master", "service_id", "opco_code,service_id,service_description,service_type,existing_category"),
    _s("taxonomy", "Taxonomy Master", "l4_code", "l1_code,l1_description,l2_code,l2_description,l3_code,l3_description,l4_code,l4_description,l4_definition,addressability,led_category"),
    _s("gl", "GL Master", "gl_code", "opco_code,gl_code,gl_description,gl_group"),
    _s("cost_centre", "Cost Centre Master", "cost_centre", "cost_centre,cost_centre_description,opco_code"),
    _s("opco", "OpCo Master", "opco_code", "opco_code,opco_name,country,region,local_currency"),
    _s("contract", "Contract Master", "contract_number", "contract_number,supplier_id,opco_code,start_date,end_date,l4_code,status"),
    _s("contract_item", "Contract Price Book (item lines)", "contract_number,contract_line_no", "opco_code,contract_number,contract_line_no,material_id,service_id,item_description,unit_price,currency,uom,valid_from,valid_to,price_note", "unit_price,currency"),
    _s("buyer", "Buyer Master", "buyer_id", "buyer_id,buyer_name,opco_code"),
    _s("manufacturer", "Manufacturer Reference (optional)", "manufacturer_name", "manufacturer_name,aliases,part_number_prefixes,website,country,source"),
    _s("fx", "Exchange Rate Master", "currency,effective_date", "currency,rate_to_base,effective_date,rate_source,base_currency"),
]}

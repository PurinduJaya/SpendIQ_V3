# SpendIQ integration guide (for the IT / integration team)

> **Short reference.** The full, current *ERP Integration Guide and API Reference* (step-by-step per ERP, field mappings, every API call and error) is the online document listed in `3-GUIDES/00-LINKS-TO-THE-GUIDES.md` of the package. This page is kept as a quick summary.

SpendIQ receives data in two ways that use the **same fixed tables and the same rules**: file upload in `/console`, and the integration API below.
SpendIQ does not reach into your network. Your on-premises Oracle systems (or the integration layer in front of them) **push** data to SpendIQ over HTTPS.

## 1. Organisation first
Entities (operating companies) come first, because every row must carry the entity code (for example `QAT`) in `opco_code`, and data with an unknown code is rejected.
- On a **hosted platform** (`DEPLOYMENT_MODE=platform`) the platform owner sets the organisation's code and name and its entities when creating the customer in `/owner`, and changes them later under **Structure** (an entity code cannot be reused for the organisation itself, and cannot be changed once data is loaded; rename or deactivate instead). Customers cannot.
- In a **single-organisation installation** an administrator does it in `/console` > Organisation.
Entities are deactivated, never deleted, so history stays intact.

## 2. One connection per ERP
In `/console` > ERP connections create a connection (for example "Qatar Oracle EBS"), list the OpCo codes it may send, and copy the **API key** (shown once).
A connection can only send rows for its own OpCos. Shared reference tables (taxonomy, supplier master, material master and so on) are loaded by an administrator, not by an ERP connection.

## 2b. Which ERP? Adapters
Each connection has an **ERP type**, so SpendIQ can accept the ERP's own field names. Pick one when creating the connection:

| ERP type | What your team sends | Notes |
|---|---|---|
| **SAP S/4HANA** | A flattened extract (JSON) of purchase order header+item (plus account assignment) and supplier invoice header + PO-reference item, using the standard OData field names (`PurchaseOrder`, `PurchaseOrderItem`, `NetPriceAmount`, `SupplierInvoice`, ...). | `CompanyCode` is mapped to an OpCo. Net price is divided by the price unit. Invoice numbers get the fiscal year appended. |
| **Oracle E-Business Suite (on-premises)** | A flattened extract (JSON) joining `PO_HEADERS_ALL` + `PO_LINES_ALL` (+ distribution account) and `AP_INVOICES_ALL` + `AP_INVOICE_LINES_ALL`, with the PO number and PO line number joined onto the invoice line. | `ORG_ID` is mapped to an OpCo. Oracle date formats such as `05-OCT-26` are understood. |
| **Oracle Fusion Cloud (REST)** | Rows from the `purchaseOrders` (with lines) and `invoices` (with lines) REST resources. | `ProcurementBU` / `BusinessUnit` is mapped to an OpCo. This mapping is a starting point: confirm the attribute names against your release. |
| **SpendIQ standard format** | Rows that already use SpendIQ's column names (any table). | Used for ERPs without a ready adapter, or for middleware that does its own mapping. |

Adapters handle **purchase orders and invoices**. Master data (suppliers, materials, taxonomy, contracts and so on) is loaded as files or in the standard format.

**The mappings are starting defaults built from each system's standard field names.** They will not fit every customised system, so:
1. Create the connection and set the **organisation map** (ERP company code / org id to OpCo code, for example `1000=QAT`). A connection for a single OpCo needs no map.
2. Paste a few real rows into **Test mapping** (or call `POST /api/integration/preview/{table}`). It shows the standard rows it would produce, any rows it had to skip, and any required column that came out empty. Nothing is loaded.
3. Where a field name differs, give the connection a **field override** (for example `supplier_id` = `LIFNR`); no code change is needed.
4. A row whose organisation cannot be mapped to an OpCo is skipped and reported, never guessed.

## 2c. Master data: one set per ERP instance, kept separate under each OpCo
Your ERPs do not share master data, and SpendIQ does not assume they do. The supplier, supplier site, material, service, GL, cost centre, contract and buyer tables are **per OpCo**:
- Every record carries `opco_code`, and a record is identified by `opco_code` + its own ID. The same supplier or material ID in two ERPs is two different records; one OpCo's load can never overwrite another's.
- Each ERP connection can send **purchase orders, invoices and the supplier, site, material, contract, contract price book (item lines) and buyer masters** for its own OpCos (all adapters: S/4HANA, Oracle EBS, Oracle Fusion, standard). The mapping, test-mapping and override steps are the same as for transactions.
- The **contract price book** (one row per contract item: item, unit price, currency, unit of measure, validity) drives group price compliance. For S/4HANA it comes from outline-agreement items, for Oracle EBS and Fusion from blanket-agreement lines. Item numbers must be the ones the OpCo's ERP uses on its purchase orders.
- Only the **taxonomy**, **manufacturer reference** and **exchange rates** are shared across the group; an administrator loads those.
- Every lookup SpendIQ makes (material description, manufacturer, contract, supplier) uses the master data of the line's own OpCo. Data quality flags a supplier or item that is missing from its own OpCo's master.
- **Suppliers across OpCos:** records stay separate. For group-level analysis SpendIQ treats two suppliers as the same only on a strong match: the same tax registration number, or an identical normalised name. Everything else stays separate, never guessed. Send `tax_registration_no` where the ERP has it: it is the most reliable match.
- `/console` shows, for each table, how many records each OpCo has loaded.

## 3. Push data (standard format shown; ERP-native rows work the same way once the connection has an ERP type)
```
POST https://<your-spendiq>/api/integration/load/po
X-Api-Key: <key>
Content-Type: application/json

{ "period": "2026-10",
  "rows": [ { "po_number": "4500001234", "po_line_no": 1, "po_created_date": "2026-10-05", "opco_code": "QAT",
              "supplier_id": "S100", "quantity": 10, "unit_price": 250.5, "currency": "QAR", "line_description": "Campus switch 48 port", ... } ] }
```
- Tables: `po`, `invoice`, and the master tables. The exact columns of each are listed at `GET /api/data/schemas` (and in the templates in `/console`).
- Send **every column** of the table (blank where unknown). Unknown fields are ignored and reported.
- `period` is the load month (`YYYY-MM`).
- Loads are **cumulative and repeatable**: a new key is added, a re-sent key overwrites the current value (the old value stays on record), a key not sent is kept. Sending the same data twice changes nothing.
- A record is identified by `opco_code` + document number + line number, so the same PO number in two OpCos never collides.
- Suggested pattern: a scheduled extract per OpCo (daily or monthly) that calls the API in batches of a few thousand rows.

## 4. What the platform guarantees about numbers
- The customer's **category taxonomy is loaded once and locked**. Only an Administrator can deliberately replace it.
- **Classification is stable.** Once a line is classified it keeps that classification when new data is loaded; it changes only if the line's own details change, or an Administrator runs a full reclassification. Every refresh records how many already-classified lines kept the same classification (target: at least 95%), visible in `/console` > Classification stability.
- Internal (source) classifications are never overwritten; AI results are shown next to them.

## 5. Not yet covered
Single sign-on, pulling directly from Oracle, retry queues and a bulk file route for very large initial loads. Large first loads are best done as files.

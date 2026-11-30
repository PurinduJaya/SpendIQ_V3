# SpendIQ — Architecture (v0.1)

## A. Solution architecture
```
React + TS SPA (Vite)  ──REST/JSON──▶  API (FastAPI)  ──▶  PostgreSQL
 17-section shell, drillable            auth/RBAC/OpCo scope   raw | std | enriched | analytical schemas
                                        audit, config, rules
                                              │
                         ┌────────────────────┼─────────────────────┐
                   Job queue (Celery/RQ+Redis)│            AI Service (abstraction)
                   ingest · DQ · standardize  │            AIProvider → Claude | OpenAI | Azure OpenAI | none
                   enrich · classify · match  │            (runtime AI ≠ dev tool; chosen by config)
                   KPI · price · concentration│
                         └──── Source Adapter layer ────┘
                   ExcelCsvAdapter (now) · Ariba · S/4HANA · iCertis · API/DWH (future)
                                  ▼
                        Standard Procurement Data Model
```
Security: dev-header auth placeholder → Entra ID/OIDC; roles Administrator, GroupProcurement, OpCoProcurement, CategoryManager, Executive, Analyst; OpCo-level scoping; append-only audit log.
Scale: indexed keys, server-side pagination, SQL aggregation, async jobs, no row-level processing in the browser.

## B. Data model (line-driven; no PO/Invoice header tables)
Schemas: `raw` (exact upload, JSONB + row hash) → `std` (cleaned) → `enr` (enriched) → `ana` (analytics).
- **Governance (Phase 1, implemented):** opco, app_user, user_opco_access, upload (versioned, is_demo), processing_job, audit_log, business_rule, config_entry
- **Reference (Phase 3):** supplier → supplier_site (separate IDs), material, service, manufacturer, taxonomy (L1–L4, addressability, led_category — all data-driven), gl, cost_centre, contract, buyer, currency, exchange_rate
- **Transactions (Phase 4):** po_line (PK opco+po_no+line_no), invoice_line; raw/std/enr versions linked by `raw_row_id`
- **Intelligence (Phases 5–7):** unified_item (+ unified_item_member, match_status CONFIRMED/PROBABLE/POSSIBLE/UNMATCHED, review_decision), classification_result, classification_comparison, po_invoice_match, price_observation, supplier_concentration, category_concentration, opportunity, kpi_definition/kpi_value, ai_insight, supplier_risk

## C. Data flow
Raw → Data Quality → Standardization → Master Enrichment → Unified Material/Service Master → Classification (L4→L1 fallback, never fabricated) → PO/Invoice Matching → Analytical Model → KPI / Price / Supplier analytics → Opportunity Engine → AI Intelligence → Executive Dashboard. Every stage writes a processing_job row and audit entries; no stage mutates raw.

## D. Phase 1 files
backend/app: `config.py` `db.py` `models.py` `navigation.py` `ai.py` `auth.py` `main.py` · `tests/test_foundation.py`
frontend: `package.json` `vite.config.ts` `tsconfig.json` `index.html` `src/main.tsx` `src/App.tsx`
Deferred to Phase 2+: upload/mapping, DQ, reference and transaction tables, migrations (Alembic).

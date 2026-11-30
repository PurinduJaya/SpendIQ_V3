# SpendIQ — procurement spend intelligence

Run: `cd backend && pip install -r requirements.txt && python -m unittest tests.test_engine tests.test_repo tests.test_pipeline tests.test_intel tests.test_ui tests.test_opps tests.test_security && uvicorn app.main:create_app --factory --port 8000`
Open `/app` (dashboards), `/console` (monthly loads, users, history), `/prototype` (demo data only).

## First start and sign-in
Create your administrator before first use (no password is stored in any file or shell history):
`cd backend && python -m app.manage you@company.com`  (it asks for the password; run it again any time to reset it).
Alternatively set `ADMIN_EMAIL` and `ADMIN_PASSWORD` for the very first start. If neither is set, the first start creates `admin@spendiq.local` with a one-time password in the server log.
Sign in on `/console`, change the password, then create users: pick a role and, for OpCo users, the OpCo codes they may see.
Set `SECRET_KEY` so sessions survive a restart. Enterprise SSO (Microsoft Entra ID) can replace this sign-in later without changing the data model.
Database: `DATA_URL` / `DATABASE_URL` (default local SQLite files; PostgreSQL URLs for deployment).

## Organisation and integrations
Every organisation has its own **code and name** at the top and its **operating entities** below it. On a hosted platform the platform owner sets all of this (see below) and customers cannot change it. In the single-organisation demonstration the organisation is Ooredoo with its 12 operating entities (Ooredoo Group, Qatar, Tunisia, Palestine, Algeria, Maldives, Kuwait, Oman, AsiaCell, Syntys, OFN, Ooredoo FinTech), maintained in `/console` > Organisation. No regional grouping. ERP systems push data through the integration API with adapters for SAP S/4HANA, Oracle E-Business Suite, Oracle Fusion Cloud and the SpendIQ standard format: see `docs/INTEGRATION-GUIDE-for-IT.md`.
The category taxonomy is loaded once and locked. Classifications are stable across refreshes (reported against a 95% target).

## Master data per OpCo
Supplier, site, material, service, GL, cost centre, contract and buyer master data is stored separately under each OpCo (each ERP instance has its own IDs). Only the taxonomy, manufacturer reference and FX rates are shared. Suppliers are matched across OpCos only on tax registration number or identical normalised name.

## Roles
- **Administrator**: everything, including users and sharing rules.
- **OpCo data steward**: everything except administration, for the OpCos assigned (or ALL). Can load data for those OpCos only.
- **OpCo data reviewer**: the same, but cannot load data.
OpCo-owned records are keyed by OpCo, so one OpCo can never overwrite another's data. Hosting: see `DEPLOY.md`.

## Monthly load rules (cumulative, append-only)
- Load each table with its fixed template; there is no column mapping. Wrong columns are rejected and named.
- New key -> added. Re-uploaded key -> current value overwritten. Key absent from the new file -> kept.
- Nothing is deleted. Superseded values stay in the ledger: `GET /api/data/history/{table}/{key}`.
- An identical file is ignored; a rejected file is logged and changes nothing.
- Keys: OpCo-owned tables = opco_code|document|line (e.g. QAT|PO100|1); shared masters = their id column.

## Drill-down
Every chart, KPI card and table row opens an explorer: break the selection down by OpCo, L1-L4 category, supplier, unified item, month, contract or maverick type, narrow by clicking bars, and see the source transactions (with internal vs AI classification) underneath. Other OpCos' detail stays masked.

## Manufacturer analysis and enrichment
Spend by manufacturer for POs and invoices uses the manufacturer in the Material Master. Where it is missing, SpendIQ proposes one (never written back) from part numbers, descriptions, the supplier and the optional Manufacturer Reference table (names, aliases, part-number prefixes), with confidence and evidence; reviewers accept or reject. Searching public online sources is not connected: load a reference list compiled from open sources instead.

## Group price compliance
For Group Led categories (taxonomy `led_category`), PO lines are checked per OpCo against that OpCo's contract price book (`contract_item` table): contract referenced, contract known, item on the price book, unit price equal. Items under several contracts are proposed for review. See `3-GUIDES/GROUP-PRICE-COMPLIANCE-Guide.md` in the package.

## Two data layers and review
Loaded data is enriched automatically (load layer) and reaches the reporting layer, which every report uses, only after category managers accept it. Users have a role (Administrator, OpCo data steward, OpCo data reviewer) and optionally the category manager designation with L1 categories. Notifications: in-app, plus e-mail when `SMTP_HOST` is set. See `3-GUIDES/ROLES-and-DATA-REVIEW-Guide.md` in the package.

## French and Arabic data
Text in French or Arabic is read correctly (accents, Arabic letter variants and digits, UTF-8, UTF-16 and the Excel code pages cp1252 and cp1256) and translated to English automatically. Every text column of every master and transaction table gets an English column `<column>_en`, plus `source_language` and `translation_confidence` on the row. Raw values are never changed. Classification, the unified material master (named in English), manufacturer proposals, supplier matching and price variation signals read both texts, so category strategy, opportunities and the AI analysis include this spend too. The screens stay in English.
- Browse or download any table with its English columns: `GET /api/data/rows/{table}` (add `?format=csv` for a file that opens correctly in Excel). The console has **Languages** and **Browse data** cards.
- Translation is done by the **built-in glossary** (offline, a literal gloss) by default. Fluent translation by an outside language model is optional: the platform owner sets `TRANSLATION_PROVIDER=llm` with `TRANSLATION_API_KEY` (and optionally `TRANSLATION_MODEL`), and each organisation's administrator must also allow it (console, Languages). A failure falls back to the glossary and never blocks a load.
- After the first French or Arabic load, an Administrator should run **Reclassify** once, because lines already classified keep their category.
- Not yet proven against a live language-model provider (tested with a stand-in).

## Running SpendIQ as a platform for many customers (you are the owner)
Set `DEPLOYMENT_MODE=platform`. There is then no default organisation and no demonstration data, and **only the platform owner creates customers**:
- Visitors ask for an account at `/signup`. Nothing is created until the owner approves the request at `/owner`.
- The owner creates each customer with its **own organisation code and name**, its plan and its **operating entities**: when creating the customer in `/owner`, or when approving a request. The code is suggested from the name and can be overtyped. Later the owner can change them under **Structure**: edit the organisation's code and name, rename or deactivate entities, and add entities in bulk (one `CODE, Name` per line). Entity codes cannot be changed once data is loaded, because the data refers to them; rename or deactivate instead. Customers cannot add or change entities, and every new customer starts empty: until data is loaded its screens show "No data has been loaded yet" and never sample figures.
- The first administrator of a customer gets a **one-time set-up link** (no password is ever sent) and then manages their own users, ERP connections and data loads.
- Each customer has its own data store (a PostgreSQL schema per organisation when `DATA_URL` is a PostgreSQL URL, otherwise a file per organisation). No table holding customer data is shared, enrichment and benchmarking use only the organisation's own data, and every request is bound to one organisation by a signed token.
- The owner has no everyday view of business data. The only way in is an audited **read-only support session** (a reason is required; it is recorded in the owner's log and in the customer's own audit log; it lasts one hour).
- The owner's sign-in is throttled and supports an authenticator-app second step. Set `PLATFORM_ADMIN_EMAIL` and `PLATFORM_ADMIN_PASSWORD` for the first start.
- In platform mode the application refuses to start without a `SECRET_KEY` of 32+ characters, hides its interface description, and sends security headers.
See the online Hosting Guide (its link is in `3-GUIDES/00-LINKS-TO-THE-GUIDES.md` of the package). `render.yaml` is the live platform; `render-demo.yaml` is the single-organisation demonstration.

# Putting SpendIQ online (plain-language guide)

> **Going live for customers?** Use `render.yaml` (live platform: you are the only owner, customers ask for accounts and you approve them) and follow the *SpendIQ Hosting Guide*. The steps below describe the single-organisation **demonstration** (`render-demo.yaml`: choose it as the blueprint file name on Render).

**Recommended for a demonstration: Render (render.com).** It runs the application and its database for you, you do not manage any servers,
and it gives you a web link you can share. It has a small monthly charge for the service and the database; please check the current price on their site.
Free plans can sleep or expire, so for a demo that others will watch, use the small paid plan.

## What you need
1. A free GitHub account (github.com) - it is just a place to keep the files.
2. A Render account (render.com).
3. Someone to help with steps 1-2 below if you prefer; it takes about 15 minutes.

## Steps
1. On GitHub choose **New repository**, name it `spendiq`, then **upload files** and drag in everything inside the `spend-intelligence` folder (including `render.yaml` and `Dockerfile`).
2. On Render choose **New > Blueprint**, connect your GitHub account and pick the `spendiq` repository.
3. Render shows the pieces it will create and asks for three values: **ADMIN_EMAIL** (your email), **ADMIN_PASSWORD** (a password of 10+ characters) and **DEMO_PASSWORD** (a shared password for the demo accounts). Fill them in and press **Apply**.
4. Wait for the build to finish (a few minutes). Render shows a link such as `https://spendiq-xxxx.onrender.com`. Open it and add `/app` at the end.
5. Sign in with the email and password you chose.

## Demonstration accounts (all use the DEMO_PASSWORD)
| Email | Can do |
|---|---|
| steward.qat@demo.local | Everything for Ooredoo Qatar, including loading data |
| reviewer.qat@demo.local | Everything for Ooredoo Qatar except loading data |
| steward.kwt@demo.local | Everything for Ooredoo Kuwait, including loading data |
| steward.group@demo.local | Everything for all OpCos, including loading data |
| your own email | Administrator: also manages users and sharing rules |

## A 10-minute demonstration
1. Sign in as the group steward: executive dashboard, KPIs against targets, click a KPI to see how it is calculated.
1b. Click any chart (a pie slice, a bar, a month on the area chart) or any KPI card: a panel opens with the data behind it. Use "Break down by" to go deeper (OpCo, category levels, supplier, item, month), click a bar to narrow further, and click the path at the top to step back. The transaction lines are always shown underneath.
2. Open Spend Classification: how SpendIQ classified every line (confidence, depth, evidence). Then open Classification Comparison: AI against your internal classification, spend before and after AI, and the lines that moved.
2a. Open Administration: the organisation hierarchy (Ooredoo, then its operating entities). Note the Spend Classification page shows the classification stability against the 95% target.
2b. Open Manufacturer Analysis: spend by manufacturer for invoices or POs, where each manufacturer came from (master data, proposed, unknown), and the list of proposed manufacturers to accept or reject. A CSV of the proposals can be downloaded.
3. Open Unified Material & Service Master: the same item written differently by each OpCo, grouped together; accept or reject a match.
4. Open Price Intelligence and Opportunities: price differences are shown as signals, never as savings.
5. Sign out and sign in as the Qatar reviewer: only Qatar's detail is visible; other OpCos' spend is hidden but material and price comparisons remain.
6. Open `/console` as the Qatar steward: download a template, load a file, see the load history. Try the same as the reviewer: loading is refused.
7. As the administrator, create a new user in `/console` and give them an OpCo and a role.

## Important before using real Ooredoo data
This setup is for **demonstration data only**. Before loading real Ooredoo data, please ask Ooredoo IT / security which cloud is approved for it
(this is often Microsoft Azure). The same package can be handed to them to host there; nothing needs to be rebuilt.

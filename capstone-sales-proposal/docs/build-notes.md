# RPA-1330 Sales Proposal: Phase 2 and 3 build (Supabase)

Built 2026-12-17. Status: working end to end on Supabase, tested.

## 1. What was built

| Layer | Where | What it does |
|---|---|---|
| Database | Supabase project `esk-sales-proposal` (ref `vxlsydkkwxhupbagiymh`, Singapore, org Crins Db Sandbox) | Postgres 17 with schemas `raw`, `dq`, `stg`, `rpt`, `etl` |
| Pipeline (Phase 2) | `etl.clean`, `etl.validate`, `etl.load_proposals` | Sheet rows (JSON) -> raw payload -> data-quality rules (DQ-01..20 at build; DQ-01..27 since the Dec 18 Colab/contract stage) -> upsert into `stg` tables. Blocked rows are kept out; the previous good version of a proposal stays. |
| Reporting views | `rpt.v_proposal`, `v_price_scenario`, `v_proposal_module`, `v_client`, `v_monthly_pipeline`, `v_offer_mix`, `v_topic`, `v_dq_last_load` | Read layer for the app and Power BI |
| Automated report (Phase 3) | `rpt.generate_digest()` + `rpt.report_run` + pg_cron job `weekly-sales-proposal-digest` | Pipeline digest built every Monday 08:00 Manila (00:00 UTC) and after every load |
| API | `public.api_dashboard`, `api_proposals`, `api_proposal_report`, `api_dq`, `api_validate`, `api_reports` | Read-only RPCs for the app, callable with the publishable key |
| Write path | Edge Function `load-proposals` -> `public.admin_load_proposals` | Commits an upload. Needs header `x-loader-key` = secret `LOADER_KEY`. Only `service_role` can execute the admin function. |
| Web app | `/capstone/app/index.html` (single file) | Dashboard, proposal list, one-page proposal report (print to PDF), data-quality monitor, CSV/XLSX upload with dry-run validation, digest history |

Migrations applied, in order: `p2_01_schema`, `p2_02_etl_clean`, `p2_03_etl_validate`, `p2_04_etl_load`, `p2_05_rpt_views`, `p3_01_digest_and_api`, `p3_02_schedule_digest`, `p3_03_pin_search_path`. Full SQL is in Supabase under Database > Migrations.

### Changes from the Phase 1 design
- Cleaning and validation moved from Python into SQL (`etl` schema), so the app can validate an upload without a local Python run. `load_proposals.py` still works as an offline alternative.
- `dq.exception` gained `row_number` so blocked rows with no valid id can still be traced.
- `stg.proposal_module` and `stg.price_scenario` gained `load_id`; views read only the rows written by the proposal's current load. The load is upsert-only (no deletes).
- New: `dq.rule` catalogue, `rpt.report_run`, `rpt.v_offer_mix`, `rpt.v_topic`.

## 2. Current data (load #3)

12 of 12 rows loaded, 0 blocking, 0 warnings, 6 info flags (DQ-20: six proposals carry proposal_no 2 but their deal has only one proposal).
Net proposal value PHP 1,570,555 vs PHP 1,620,200 at list; discounts PHP 49,645 (3.1%) on 4 proposals; in-kind shadow value PHP 53,921 on 3 proposals.

Load history: #1 initial load; #2 regression test with a bad date on row 2 (1 blocked, 11 loaded, old version of SYN_PROP_2026_001 kept); #3 clean reload.

## 3. Test evidence

| Test | Result |
|---|---|
| DQ rule negative tests: each of DQ-01..DQ-20 fed a broken row, plus one clean row | 22/22 pass |
| Blocked-row behaviour: reload with bad date on one row | 11 loaded, blocked proposal kept its previous version |
| Idempotent reload of same 12 rows | 12 proposals, 36 modules, 72 price scenarios, net total unchanged |
| Anon role: can call `api_*`; cannot call `admin_load_proposals`; no access to `raw/stg/dq/etl` | Pass |
| Web app in headless Chrome (all 5 views, search/filter, report, upload, commit with and without key, 390px mobile) | Pass, no script errors |

Security advisor: remaining warnings are the six `api_*` SECURITY DEFINER functions being callable by anon. That is intentional (read-only, synthetic data). If the data ever becomes real, put the app behind Supabase Auth and grant those functions to `authenticated` only.

## 4. How to use it

**Open the app:** download `index.html` and open it in Chrome or Edge, or drag the `app` folder onto https://app.netlify.com/drop to get a public URL. It talks to Supabase directly.

**Turn on uploads (one-time):** Supabase dashboard > project `esk-sales-proposal` > Edge Functions > Secrets > add `LOADER_KEY` with a long random value. Enter that value in the app's Load data page when committing.

**Load new data:** Google Sheet > File > Download > CSV (or XLSX) > drop it on Load data > review exceptions > Commit.

**Power BI:** Get Data > PostgreSQL. Server: the Session pooler host from Supabase > Connect (port 5432), database `postgres`, user `postgres.vxlsydkkwxhupbagiymh`, password = database password (reset it under Settings > Database if you don't have it). Import the `rpt` views only.

## 5. Open items
- `esk_core_v3` mapped load (adviser's 31-table schema): not built; needs `esk_local_setup_1.sql` from the local folder.
- Emailing the digest: generated and stored on schedule, but not sent. Sending needs an email provider account (e.g. Resend) and its API key as an Edge Function secret.
- Power BI report file (.pbix) not built; connection details above.

## 6. Update 2026-12-18: Colab cleanup stage and contracts
A Google Colab notebook now cleans the data before load and aligns proposal names to the contract (adviser ruling). Contracts (SOW) are loaded into `stg.contract`, and the proposal-vs-contract negotiation finding is in `rpt.v_proposal_contract` / `rpt.v_negotiation_summary` and on the app's Negotiation page. DQ rules are now DQ-01..27. Load #4 is the first Colab load. Details: `/capstone/colab/README.md`.

## 7. Update 2026-12-23: dashboard rebuilt for a sales head
The Dashboard now leads with contracted value (SOW net fee, pre-VAT) beside proposed value, ranks clients and programs by contract value, and explains the 1.98x contract-vs-proposal gap as mostly a pricing-basis change (proposal: flat rate card by delivery model; SOW: per-participant fee x headcount). It flags, as unresolved, that each client's three SOWs carry an identical fee block although service model and teaching hours differ (separate contract IDs and signing dates). It states that win rate, forecast and margin are out of scope and labels the monthly view descriptive only. New objects: `rpt.v_contract_fee_check`, `public.api_sales_overview()` (migration `p5_01_sales_overview`).

## 8. Update 2026-12-26: five sales graphs on the Dashboard
Added: waterfall from proposed to contracted value (pricing-basis effect PHP 1,533,550 of the PHP 1,543,445 gap, measured at proposal headcount; headcount +32,250; discounts +49,645 / -72,000), proposed vs contracted by delivery model, price per learner-hour by delivery model (total / total), proposed vs agreed discount by client (weighted). Client ranking by contract value was already there. New RPC `public.api_sales_charts()` (migration `p5_03_sales_charts`). Funnel, win rate, forecast, monthly trend, cycle length and margin are deliberately left out (no open/lost deals, no targets, one signing month, no delivery cost).

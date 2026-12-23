# RPA-1330 Sales Proposal Desk

Eskwelabs capstone project. A reporting pipeline and web app for sales proposals, built on Supabase (PostgreSQL 17).

**Live app:** https://n5n0.github.io/eskwelabs-portfolio/capstone-sales-proposal/app/  
**User guide:** https://n5n0.github.io/eskwelabs-portfolio/capstone-sales-proposal/guide/  
**How it works (PDF):** [docs/how-it-works.pdf](docs/how-it-works.pdf)

## What it does

- **Colab cleanup stage:** reads the raw Proposals and SOW/MOU sheets without editing them, standardises values, aligns client, sprint, topic and program names to the contract (adviser ruling, 18 Dec 2026), logs every change, and pushes proposals, contracts and the cleaning log to Supabase in one load.
- **Negotiation finding:** discount and hours differences between proposal (preliminary) and contract (final) are reported, not cleaned. See the app's Negotiation page.
- **Contract value finding:** contracted value is 1.98x proposed, mostly because the two documents price differently (flat rate card vs per-participant fee). Each client's three contracts also carry an identical fee block despite different service models and hours; this is flagged on the Dashboard as unresolved. Win rate, forecast and margin are out of scope (all proposals closed, no targets, no delivery cost).
- **Pipeline:** sheet rows (CSV/XLSX) go to a raw layer, pass the data-quality rules (DQ-01 to DQ-27, including proposal-vs-contract checks), and are upserted into staging tables. Blocked rows are held back and the last good version of a proposal is kept.
- **Reporting views:** `rpt` views feed the web app and Power BI.
- **Automated report:** a pipeline digest is generated every Monday 08:00 Manila time and after each load (pg_cron).
- **Web app:** sales dashboard that leads with contracted vs proposed value and flags what does not reconcile, proposal list, one-page proposal report (print to PDF), data-quality monitor, upload with dry-run validation, digest history.

All data in this project is synthetic.

## Repository layout

| Path | Contents |
|---|---|
| `app/index.html` | Single-file web app. Calls read-only Supabase RPCs with the publishable key. |
| `guide/` | User guide with screenshots |
| `colab/esk_sales_proposal_cleanup.ipynb` | Google Colab cleanup notebook (built by `colab/build_notebook.py`) |
| `colab/README.md` | Colab stage design, cleaning rules and finding |
| `colab/sample-output/` | Sample notebook outputs: cleaned proposals, cleaning log, pre-check, negotiation variance |
| `colab/supabase/` | Phase 4 SQL migration and the `load-proposals` Edge Function source |
| `sql/01_schema.sql` | Phase 1 schema design (raw, dq, stg) |
| `sql/02_rpt_views.sql` | Phase 1 reporting views |
| `etl/load_proposals.py` | Offline Python loader (pandas + psycopg), alternative to the in-database pipeline |
| `docs/esk_sales_proposal_erd.drawio` | ERD (open in draw.io / diagrams.net) |
| `docs/how-it-works.pdf` | Hand-off explainer of the pipeline |
| `docs/build-notes.md` | Phase 2/3 build notes: objects, test evidence, how to use |

## Security note

The app ships only the Supabase publishable key, which can call read-only `api_*` functions. Writes go through an Edge Function that requires a separate loader key that is not stored in this repository.

## Stack

Google Colab (pandas), PostgreSQL (Supabase), SQL-based ETL, pg_cron, Supabase Edge Functions, vanilla HTML/JS, Python (pandas), Power BI.

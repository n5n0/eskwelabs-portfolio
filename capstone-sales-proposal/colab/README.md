# RPA-1330 Sales Proposal: Google Colab data-cleanup stage

Added 18 Dec 2026. Status: built and tested. The Supabase side is live on project `esk-sales-proposal`.

## 1. Where Colab sits

```
Google Sheets (raw, never edited)          Colab notebook                        Supabase (system of record)
  Proposals (12 x 68)  ─┐     1 extract (read as text, fingerprint raw)
  SOW / MOU (12 x 74)  ─┼──►  2 profile                                 ──► Edge Function load-proposals
                        │     3 standardise (H-01..H-08)                    └► admin_load_bundle (one load_id)
                        │     4 align names to contract (N-00..N-04)          ├ proposals → etl.validate (DQ-01..20 + DQ-27) → stg
                        │     5 pre-check (mirror of blocking rules)          ├ contracts → DQ-21..26 → stg.contract
                        │     6 negotiation variance (finding)                └ cleaning log → dq.cleaning_log
                        │     7 save outputs to Drive                     rpt.v_proposal_contract, rpt.v_negotiation_summary
                        │     8 server dry run + push (source = colab)    → web app "Negotiation" page, Power BI
```

**Division of work.** Colab fixes what is safe to fix and documents every change. Supabase stays the gate: it re-runs every rule on load, and a blocked row never replaces the last good version. The web-app upload path still exists, but it now expects the Colab-cleaned file. DQ-27 blocks a raw sheet export once contracts are loaded.

## 2. Adviser ruling (18 Dec 2026) and how it is applied

| Ruling | Implementation |
|---|---|
| Client, sprint, topic and program names: Contract is correct (generation error) | Notebook step 4, rules N-01..N-04. 60 cells changed on 12 proposals, each logged with old value, new value, rule and reason |
| Don't delete or overwrite raw data | Raw sheets are read-only. Fingerprints are checked before and after. Supabase keeps the raw contract rows in `raw.contract_row` and the cleaned proposal rows in `raw.proposal_row`. The log holds the original values |
| Discount and hours differences are real negotiation (Proposal = preliminary, Contract = final) | Not cleaned. Reported in notebook step 6 and in `rpt.v_proposal_contract` / `rpt.v_negotiation_summary` |
| Use Contract values for "finally agreed" | `net_contract_php`, `hours_contract`, `discount_contract`, `participants_contract` in the variance view |

### Which values answer which question
| Business question | Values |
|---|---|
| What did we offer? Rate-card adherence, price scenarios, pipeline by month | Proposal |
| What was finally agreed? Contracted revenue, committed hours, client mix | Contract |
| How do negotiations go? Discount drift, hours added or cut, value uplift | Both |

### Clients that appear only in Proposals
All 12 proposal_ids have a contract, so every proposal maps to one of the 4 contract clients. *Isla Digital Services* (SYN_CLIENT_005) and *Pioneer Mobility Cooperative* (SYN_CLIENT_006) were artefacts of the generation error. They are retired: kept in the cleaning log and no longer attached to any proposal. Rule for future data: a proposal with no contract keeps its own names (N-00) and is reported as "no contract yet".

## 3. What the finding says (current data)

| Measure | Result |
|---|---|
| Net value | ₱1,570,555 proposed → ₱3,114,000 contracted (1.98×) |
| Teaching hours | added on 9, cut on 3, average +3.2 h per deal. Solo Instructor deals grew most (+7.75 h) |
| Discount | deeper on 2, reduced on 2, unchanged on 8 (net +0.04 pp) |
| Participants | +1 on 3 deals (35 → 36) |
| Sequence | 3 contracts dated before their proposal (DQ-25), all Bayanihan Energy Systems |
| Caveat | Proposals are priced from a rate card per program and contracts per participant, so part of the uplift is the pricing basis, not negotiation alone |

## 4. How to run it

1. Open https://colab.research.google.com → File → Upload notebook → `esk_sales_proposal_cleanup.ipynb`.
2. Optional, for pushing: key icon (Secrets) → add `LOADER_KEY` with the same value as the Edge Function secret in Supabase. Turn on notebook access.
3. In the settings cell, set `PUSH_TO_SUPABASE = True` if you want to commit. Use `DEMO_DIRTY = True` to demo the cleaning on a deliberately broken copy.
4. Runtime → Run all. Approve the Google sign-in (reads the sheets, mounts Drive).
5. Outputs land in `MyDrive/esk-capstone/colab-output/<timestamp>/`: `proposals_clean.csv`, `cleaning_log.csv`, `precheck.csv`, `negotiation_variance.csv`.

Without a loader key: upload `proposals_clean.csv` on the web app's Load data page. That path loads proposals only, not contracts or the log.

## 5. Supabase changes (migration `p4_01_contracts_and_cleaning_log`)

- Tables: `raw.contract_row`, `stg.contract` (PK proposal_id + contract_type), `dq.cleaning_log`. `dq.exception` gained `dataset` (proposals / contracts).
- Rules: DQ-21 contract id present/unique (block), DQ-22 contract key fields parse (block), DQ-23 fee arithmetic (warn), DQ-24 contract without proposal (info), DQ-25 contract before proposal (warn), DQ-26 retro before program end (warn), DQ-27 proposal names match contract (block).
- `etl.validate` now = `etl.validate_core` (DQ-01..20, unchanged) + `etl.validate_alignment` (DQ-27), so both the load and the app's dry run apply it.
- `public.admin_load_bundle` (service_role only) and Edge Function `load-proposals` v2: a body with `contracts` / `cleaning_log` goes to the bundle loader; a plain `rows` body behaves as before.
- Read layer: `rpt.v_proposal_contract`, `rpt.v_negotiation_summary`, `public.api_negotiation()` (anon, read-only).
- Source copies: `supabase/p4_01_contracts_and_cleaning_log.sql`, `supabase/load-proposals_index.ts`.

## 6. Test evidence

| Test | Result |
|---|---|
| Notebook, clean run on the real sheets | 0 format fixes needed, 60 name alignments, 0 blocking issues, raw fingerprints unchanged |
| Notebook, `DEMO_DIRTY` (9 bad cells + 1 blank row) | 12 logged fixes (H-01..H-08); cleaned output identical to the clean run |
| Bundle load #4 (cleaned proposals + SOW + log) | 12/12 proposals, 12/12 contracts, 60 log rows; exceptions: DQ-20 ×6 info, DQ-25 ×3, DQ-26 ×2 |
| Notebook vs `rpt.v_negotiation_summary` | Same figures (1.98×, 9 added / 3 cut, 2 deeper / 2 reduced, by-service uplift 2.01 / 1.58 / 2.63) |
| Regression: raw (unaligned) sheet through `api_validate` | 12 of 12 blocked by DQ-27; cleaned file: 0 blocked |
| Reporting after load | 4 clients × 3 proposals, 4 programs × 3 proposals, no DQ-18 warnings |
| Web app Negotiation page (desktop and 390 px) | Renders, no script errors (headless Chrome, API response mocked) |
| Not tested from here | The HTTP call to the Edge Function. This environment can't reach supabase.co, and the function needs `LOADER_KEY`. The RPC behind it was tested directly |

## 7. Assumptions and questions for the next consultation

- A4 SOW is the final contract when an MOU also exists (they differ only in scope_item_5).
- A5 Client display name = legal name without ", Inc.". The legal name is kept.
- A6 Curriculum content (modules, outcomes, tools) is left as proposed. Each old topic maps to two different contract programs, so `stg.sprint` keeps the outcomes/tools of the last proposal loaded per program. **Ask:** should curriculum content follow the contract program too?
- A7 The contract's `teaching_hours_proposal` column equals the contract hours, not the Proposals file `Hours`. The Proposals file is used as the proposal-side value. **Ask:** is that column meant to carry the proposal hours?
- A8 Bare dates are read month-first (M/D/YYYY).
- **Ask:** 3 contracts are dated before their proposals (DQ-25). Generation artefact, or should the proposal date be read as "last revised"?

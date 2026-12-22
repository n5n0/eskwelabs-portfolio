"""Builds the Colab cleanup notebook for RPA-1330 Sales Proposal."""
import sys
import nbformat as nbf

out = sys.argv[1]
cells = []
md = lambda s: cells.append(nbf.v4.new_markdown_cell(s.strip("\n")))
code = lambda s: cells.append(nbf.v4.new_code_cell(s.strip("\n")))

md(r"""
# RPA-1330 Sales Proposal: data cleanup in Google Colab

**Purpose.** This is where the raw proposal and contract data gets profiled, cleaned and reconciled before it reaches the Supabase pipeline. Every change is logged, and the source sheets are never edited.

```
Google Sheets (raw, read-only)
  Proposals  ─┐
  SOW / MOU  ─┼─►  THIS NOTEBOOK  ─►  Supabase Edge Function load-proposals  ─►  etl (27 DQ rules)  ─►  stg  ─►  rpt views  ─►  web app / Power BI
              │    1 extract          (source_system = 'colab')
              │    2 profile
              │    3 standardise
              │    4 align names to contract (adviser ruling)
              │    5 pre-check (mirror of blocking rules)
              │    6 negotiation variance (finding)
              │    7 save outputs to Drive
              │    8 dry run + push
```

**Adviser ruling (18 Dec 2026)** applied in step 4:
* Client and program names that differ between the Proposal and the Contract come from a data-generation error. **The Contract is correct.** Fix the names in the cleaning step, keep a note of what changed, and never overwrite the raw data.
* Differences in **discount and teaching hours** are real. The Proposal is the preliminary version and the Contract is the final one, so these differences are reported as a **finding** (step 6) and are not cleaned.

**How to run.** In Colab, set the options in the next cell and run *Runtime > Run all*. Pushing to Supabase needs the Colab secret `LOADER_KEY` (key icon in the left sidebar).
""")

md("## 0. Settings")
code(r"""
# ---- Sources (Google Sheets in the adviser's 'Sample Inputs' Drive folder) ----
PROPOSALS_SHEET_ID = "1Aadq_f0c_w6tbiinUfrQIcT4lsKCemdde7Nmny5RSc8"   # synthetic_proposals_technical_financial
SOW_SHEET_ID       = "1BL40JZM0Y94n00Vg787gAWqiHHzWzT6tDzyxTs7mI64"   # synthetic_bilog_client_contracts_sow
MOU_SHEET_ID       = ""   # optional: synthetic_bilog_client_contracts_mou, if you have it in Drive

# ---- Supabase ----
SUPABASE_URL     = "https://vxlsydkkwxhupbagiymh.supabase.co"
SUPABASE_ANON    = "sb_publishable_XEdKeTTHuU1JAnTUFwMmbA_6MCD8Yko"   # publishable key, read-only RPCs
PUSH_TO_SUPABASE = False   # set True to commit the load (needs Colab secret LOADER_KEY)

# ---- Behaviour ----
DEMO_DIRTY = False         # True = inject realistic errors into a COPY of the proposals to demo the cleaning
OUTPUT_DIR = "/content/drive/MyDrive/esk-capstone/colab-output"   # Drive folder for outputs
LOCAL_DATA_DIR = ""        # outside Colab: folder with proposals.csv, sow.csv (and optional mou.csv)
""")

code(r"""
import os, re, json, hashlib, datetime as dt
import pandas as pd, numpy as np
import matplotlib.pyplot as plt

pd.set_option("display.max_columns", 80); pd.set_option("display.width", 200)
LOCAL_DATA_DIR = os.environ.get("LOCAL_DATA_DIR", LOCAL_DATA_DIR)
try:
    import google.colab  # noqa: F401
    IN_COLAB = True
except ImportError:
    IN_COLAB = False
RUN_TS = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
print("Running in Colab" if IN_COLAB else f"Running locally, data from {LOCAL_DATA_DIR or '(not set)'}")
""")

md("## 1. Extract\nRead each sheet as text (no type guessing), so the raw values are preserved exactly. A fingerprint of each raw table is taken now and checked again at the end to prove the raw data was not modified.")
code(r"""
if IN_COLAB:
    from google.colab import auth, drive
    auth.authenticate_user()
    import gspread
    from google.auth import default
    creds, _ = default()
    gc = gspread.authorize(creds)
    drive.mount("/content/drive")

def read_sheet(sheet_id, local_name):
    if IN_COLAB:
        values = gc.open_by_key(sheet_id).sheet1.get_all_values()
        df = pd.DataFrame(values[1:], columns=values[0])
    else:
        df = pd.read_csv(os.path.join(LOCAL_DATA_DIR, local_name), dtype=str, keep_default_na=False)
    # de-duplicate repeated headers the way pandas does (no_field, no_field.1)
    cols, seen = [], {}
    for c in df.columns:
        seen[c] = seen.get(c, -1) + 1
        cols.append(c if seen[c] == 0 else f"{c}.{seen[c]}")
    df.columns = cols
    return df.astype(str)

def fingerprint(df):
    return hashlib.md5(pd.util.hash_pandas_object(df, index=True).values.tobytes()).hexdigest()

raw_proposals = read_sheet(PROPOSALS_SHEET_ID, "proposals.csv")
raw_contracts = {"SOW": read_sheet(SOW_SHEET_ID, "sow.csv")}
if MOU_SHEET_ID or (not IN_COLAB and os.path.exists(os.path.join(LOCAL_DATA_DIR, "mou.csv"))):
    raw_contracts["MOU"] = read_sheet(MOU_SHEET_ID, "mou.csv")

RAW_FINGERPRINTS = {"proposals": fingerprint(raw_proposals), **{k: fingerprint(v) for k, v in raw_contracts.items()}}
print("proposals", raw_proposals.shape, "|", {k: v.shape for k, v in raw_contracts.items()})
RAW_FINGERPRINTS
""")

md("### 1a. Optional: dirty copy for the demo\nThe synthetic sheet is already tidy. With `DEMO_DIRTY = True`, the notebook makes a **copy** and injects the kinds of errors a hand-maintained sheet usually has, so you can watch step 3 fix them. The raw table above is not touched.")
code(r"""
work = raw_proposals.copy()
if DEMO_DIRTY:
    F = "Financial - "
    work.loc[0, F + "Location"] = "online "
    work.loc[1, F + "Service Level"] = "co-teaching"
    work.loc[2, F + "date"] = "08/04/2026"
    work.loc[3, F + "Total Value"] = "PHP 184000"
    work.loc[4, F + "Impact Discount"] = "0.1"
    work.loc[5, F + "In-Kind"] = "YES"
    work.loc[6, F + "clientname"] = "  Northbridge Foods   Philippines "
    work.loc[7, F + "Expected Students"] = "35.0"
    work.loc[8, "proposal_id"] = " syn_prop_2026_009"
    work = pd.concat([work, pd.DataFrame([[""] * work.shape[1]], columns=work.columns)], ignore_index=True)
    print("Injected 9 cell errors and 1 blank row into the working copy.")
work.index = range(2, len(work) + 2)   # index = sheet row number (row 1 is the header)
""")

md("## 2. Profile\nOne line per column: fill rate, distinct values, a sample and the type the values look like. This is the evidence for the cleaning rules in step 3.")
code(r"""
def infer(s):
    v = s[s.str.strip() != ""]
    if v.empty: return "empty"
    if v.str.fullmatch(r"\s*₱?\s*-?[\d,]+(\.\d+)?\s*").all(): return "money/number"
    if v.str.fullmatch(r"\s*-?\d+(\.\d+)?\s*%\s*").all(): return "percent"
    if v.str.fullmatch(r"\d{4}-\d{2}-\d{2}").all(): return "date (ISO)"
    if v.nunique() <= 6: return "category"
    return "text"

def profile(df):
    rows = []
    for c in df.columns:
        s = df[c].astype(str)
        filled = (s.str.strip() != "").sum()
        rows.append({"column": c, "filled": f"{filled}/{len(s)}", "distinct": s[s.str.strip() != ""].nunique(),
                     "looks_like": infer(s), "sample": s[s.str.strip() != ""].head(3).str.slice(0, 40).tolist()})
    return pd.DataFrame(rows)

prof_p = profile(work)
display(prof_p) if IN_COLAB else print(prof_p.to_string(max_colwidth=60))
""")
code(r"""
for k, df in raw_contracts.items():
    pc = profile(df)
    print(f"\n{k}: {df.shape[0]} rows x {df.shape[1]} cols; empty columns:", pc.loc[pc.looks_like == "empty", "column"].tolist())
""")

md(r"""
## 3. Standardise
Format-level fixes that never change meaning. Each one is a rule with an id, and every changed cell is written to the cleaning log.

| Rule | What it does |
|---|---|
| H-01 | Trim and collapse whitespace in every text cell |
| H-02 | proposal_id upper-case |
| H-03 | Categories to their canonical spelling (Location, Service Level, Program Type, Client Type, Rate Card, In-Kind) |
| H-04 | Dates to `YYYY-MM-DD` (accepts `M/D/YYYY`, `YYYY/MM/DD`, `D-Mon-YYYY`) |
| H-05 | Money to `₱1,234.00` (accepts `PHP`, spaces, missing decimals) |
| H-06 | Percentages to `10.0%` (a bare value ≤ 1 is read as a fraction, a bare value > 1 as percentage points) |
| H-07 | Whole-number columns: `35.0` to `35` |
| H-08 | Remove rows that are completely blank |
""")
code(r"""
LOG = []
def log(step, file, row, pid, col, old, new, rule, reason):
    LOG.append(dict(step=step, source_file=file, row_number=int(row) if row is not None else None, proposal_id=pid,
                    column_name=col, old_value=old, new_value=new, rule_id=rule, reason=reason))

def apply(df, col, func, rule, reason, file="proposals"):
    if col not in df.columns: return
    for r, old in df[col].items():
        new = func(old)
        if new != old:
            df.at[r, col] = new
            log("standardise", file, r, df.at[r, "proposal_id"].strip().upper(), col, old, new, rule, reason)

F = "Financial - "
CANON = {
    F + "Location": ["Online", "On-Site"],
    F + "Service Level": ["Full Service", "Co-Teaching", "Solo Instructor"],
    F + "Program Type": ["Event", "Learning Sprint"],
    F + "Client Type": ["Impact", "Corporate"],
    F + "Rate Card": ["Impact", "Normal"],
}
key = lambda s: re.sub(r"[^a-z]", "", s.lower())
MONEY = [F + c for c in ["Total Value", "PPAX", "Per hour", "Per learner-hour", "rental_cost", "shadow_value",
                         "online_fs", "onsite_fs", "online_cot", "onsite_cot", "online_solo", "onsite_solo"]]
PCT = [F + "Impact Discount", F + "further_discount"]
INTS = [F + c for c in ["Expected Students", "Hours", "Sessions", "proposal_no"]] + ["Sprint Duration"]

def h01(v): return re.sub(r"\s+", " ", v).strip() if isinstance(v, str) else v
def h03(col):
    lookup = {key(x): x for x in CANON[col]}
    return lambda v: lookup.get(key(v), v) if v else v
def h04(v):
    if not v or re.fullmatch(r"\d{4}-\d{2}-\d{2}", v): return v
    for fmt in ("%m/%d/%Y", "%Y/%m/%d", "%d-%b-%Y", "%d %b %Y", "%B %d, %Y"):
        try: return dt.datetime.strptime(v, fmt).strftime("%Y-%m-%d")
        except ValueError: pass
    return v                                   # leave it; DQ-04 will block it
def h05(v):
    if not v: return v
    s = re.sub(r"(?i)php|₱|,|\s", "", v)
    try: return f"₱{float(s):,.2f}"
    except ValueError: return v                 # leave it; DQ-05 will block it
def h06(v):
    if not v: return v
    s = v.replace(" ", "")
    try:
        n = float(s.rstrip("%")) if s.endswith("%") else (float(s) * 100 if float(s) <= 1 else float(s))
        return f"{n:.1f}%"
    except ValueError: return v
def h07(v):
    try: return str(int(float(v))) if v and float(v).is_integer() else v
    except ValueError: return v

for c in work.columns: apply(work, c, h01, "H-01", "trim/collapse whitespace")
apply(work, "proposal_id", lambda v: v.upper(), "H-02", "proposal_id upper-case")
for c in CANON: apply(work, c, h03(c), "H-03", "canonical category spelling")
apply(work, F + "In-Kind", lambda v: v.lower() if v.lower() in ("yes", "no") else v, "H-03", "canonical category spelling")
apply(work, F + "date", h04, "H-04", "date to YYYY-MM-DD")
for c in MONEY: apply(work, c, h05, "H-05", "money to ₱#,##0.00")
for c in PCT: apply(work, c, h06, "H-06", "percent to 0.0%")
for c in INTS: apply(work, c, h07, "H-07", "whole number")

blank = work.apply(lambda r: all(str(x).strip() == "" for x in r), axis=1)
for r in work.index[blank]:
    log("standardise", "proposals", r, None, "(row)", "blank row", "removed", "H-08", "completely blank row")
work = work[~blank]
print(f"Standardise: {len(LOG)} cell changes;", pd.Series([l['rule_id'] for l in LOG]).value_counts().to_dict() if LOG else "{}")
""")

md(r"""
## 4. Align names to the contract (adviser ruling)
Join on `proposal_id`. Where a contract exists, the Contract's client and program names replace the Proposal's.

| Rule | Field(s) | Source of truth |
|---|---|---|
| N-01 | `clientname` | Contract `client_legal_name`, with the legal suffix (`, Inc.`) removed for display. The legal name is kept in the contract table |
| N-02 | `clientid` | The id this client already has in the Proposals file (where names agree); a new id only if the client is new |
| N-03 | `Topic`, `Sprint Name`, `Financial - Name` | Contract `program_name` |
| N-04 | `Course Description` | The client named in the sentence "…helps a fictional *X* team…" is replaced with the contract client |
| N-00 | (no change) | Proposal has no contract yet: keeps its own names and is reported as "no contract yet" |

Discount and hours are **not** touched here. They go to step 6.
""")
code(r"""
def contract_frame(df, ctype):
    c = df.copy()
    c.columns = [re.sub(r"^\{\{|\}\}$", "", x) for x in c.columns]
    c["contract_type"] = ctype
    c["proposal_id"] = c["proposal_id"].str.strip().str.upper()
    return c

contracts = pd.concat([contract_frame(v, k) for k, v in raw_contracts.items()], ignore_index=True)
# final contract per proposal: SOW wins over MOU
final = (contracts.assign(_rank=contracts.contract_type.map({"SOW": 0, "MOU": 1}))
         .sort_values(["proposal_id", "_rank"]).drop_duplicates("proposal_id").set_index("proposal_id"))

SUFFIX = re.compile(r",?\s+(Inc\.?|Incorporated|Corp\.?|Corporation|Co\.|Ltd\.?|LLC)$", re.I)
display_name = lambda s: SUFFIX.sub("", s.strip())
final["client_name"] = final["client_legal_name"].map(display_name)

# N-02: one id per contract client. Reuse the proposal id where the proposal already had the right name.
j = work[["proposal_id", F + "clientid", F + "clientname"]].merge(final[["client_name"]], left_on="proposal_id", right_index=True)
agree = j[j[F + "clientname"].str.lower() == j["client_name"].str.lower()]
CLIENT_ID = agree.groupby("client_name")[F + "clientid"].agg(lambda s: s.mode()[0]).to_dict()
n = 0
for name in sorted(set(final.client_name) - set(CLIENT_ID)):
    n += 1; CLIENT_ID[name] = f"SYN_CLIENT_C{n:02d}"
assert len(set(CLIENT_ID.values())) == len(CLIENT_ID), "two contract clients map to one id"

def set_cell(r, col, new, rule, reason):
    old = work.at[r, col]
    if old != new:
        work.at[r, col] = new
        log("align_to_contract", "proposals", r, work.at[r, "proposal_id"], col, old, new, rule, reason)

RULING = "adviser ruling 2026-12-18: contract names are correct"
for r, row in work.iterrows():
    pid = row["proposal_id"]
    if pid not in final.index:
        log("align_to_contract", "proposals", r, pid, "(row)", None, None, "N-00", "no contract yet: proposal names kept")
        continue
    k = final.loc[pid]
    old_client = row[F + "clientname"]
    set_cell(r, F + "clientname", k.client_name, "N-01", RULING)
    set_cell(r, F + "clientid", CLIENT_ID[k.client_name], "N-02", RULING + " (id follows the client)")
    for col in ["Financial - Topic", "Sprint Name", "Financial - Name"]:
        set_cell(r, col, k.program_name, "N-03", RULING)
    desc = row["Course Description"]
    new_desc = re.sub(r"(fictional )(.+?)( team)", lambda m: m.group(1) + k.client_name + m.group(3), desc, count=1)
    set_cell(r, "Course Description", new_desc, "N-04", RULING + " (client named in description)")

align = pd.DataFrame([l for l in LOG if l["step"] == "align_to_contract"])
print(align.groupby(["rule_id", "column_name"]).size().rename("cells changed").to_string())
""")
code(r"""
# Clients and programs that only existed because of the generation error
before = raw_proposals[[F + "clientid", F + "clientname"]].drop_duplicates()
after = work[[F + "clientid", F + "clientname"]].drop_duplicates()
retired = before[~before[F + "clientname"].isin(after[F + "clientname"])]
print("Client master after alignment:"); print(after.sort_values(F + "clientid").to_string(index=False))
print("\nRetired proposal-only client names (kept in the cleaning log, not loaded as clients):")
print(retired.to_string(index=False))
print("\nProgram mapping (proposal topic -> contract program):")
print(align[align.column_name == F + "Topic"].groupby(["old_value", "new_value"]).size().rename("proposals").to_string())
""")

md("## 5. Pre-check\nThe blocking rules DQ-01 to DQ-09 are mirrored here in pandas, so problems show up before anything is sent. Supabase still runs all of its rules on load (step 8), so this is a convenience check and not the gate. The contract rows get their own checks too.")
code(r"""
def num(s):  return pd.to_numeric(s.astype(str).str.replace(r"[₱,\s]", "", regex=True), errors="coerce")
def pct(s):  return pd.to_numeric(s.astype(str).str.rstrip("%"), errors="coerce") / 100
P = work.rename(columns=lambda c: c.replace(F, ""))
ALLOWED = {"Location": {"Online", "On-Site"}, "Service Level": {"Full Service", "Co-Teaching", "Solo Instructor"},
           "Program Type": {"Event", "Learning Sprint"}, "Client Type": {"Impact", "Corporate"}}
RATE = {("Online", "Full Service"): "online_fs", ("On-Site", "Full Service"): "onsite_fs", ("Online", "Co-Teaching"): "online_cot",
        ("On-Site", "Co-Teaching"): "onsite_cot", ("Online", "Solo Instructor"): "online_solo", ("On-Site", "Solo Instructor"): "onsite_solo"}
pid = P["proposal_id"]
checks = {
    "DQ-01 proposal_id present and unique": (pid == "") | pid.duplicated(keep=False),
    "DQ-02 proposal_id format": ~pid.str.fullmatch(r"SYN_PROP_\d{4}_\d{3}"),
    "DQ-03 deal and client ids present": (P["dealflow_id"] == "") | (P["clientid"] == ""),
    "DQ-04 date is YYYY-MM-DD": ~P["date"].str.fullmatch(r"\d{4}-\d{2}-\d{2}"),
    "DQ-05 money parses": P[[c.replace(F, "") for c in MONEY]].apply(num).isna().any(axis=1),
    "DQ-06 discounts 0-100%": ~P[["Impact Discount", "further_discount"]].apply(pct).apply(lambda s: s.between(0, 1)).all(axis=1),
    "DQ-07 categoricals allowed": ~pd.concat([P[c].isin(v) for c, v in ALLOWED.items()], axis=1).all(axis=1),
    "DQ-08 positive integers": ~P[["Expected Students", "Hours", "Sessions"]].apply(lambda s: s.str.fullmatch(r"[1-9]\d*")).all(axis=1),
    "DQ-09 rate-card cell present": P.apply(lambda r: pd.isna(num(pd.Series([r.get(RATE.get((r["Location"], r["Service Level"]), ""), "")]))[0]), axis=1),
}
K = final.reset_index()
kn = lambda c: num(K[c])
contract_checks = {
    "DQ-21 contract proposal_id present/unique": (K.proposal_id == "") | K.proposal_id.duplicated(keep=False),
    "DQ-22 contract key fields parse": kn("total_net_fee").isna() | kn("participant_count").isna() | pct(K["discount_rate"]).isna() | kn("teaching_hours_contract").isna(),
    "DQ-23 contract arithmetic (warn)": ((kn("unit_base_fee") * kn("participant_count") - kn("total_base_fee")).abs() > 1)
                                        | ((kn("total_base_fee") - kn("total_discount") - kn("total_net_fee")).abs() > 1),
    "DQ-24 contract without proposal (info)": ~K.proposal_id.isin(P.proposal_id),
    "DQ-25 contract signed before proposal (warn)": pd.to_datetime(K["agreement_date"]) < pd.to_datetime(K.proposal_id.map(P.set_index("proposal_id")["date"])),
    "DQ-26 retro before program end (warn)": pd.to_datetime(K["eos_retro_date"]) < pd.to_datetime(K["scheduled_end_date"]),
}
pre = pd.DataFrame([{"check": k, "rows_failing": int(v.fillna(True).sum()),
                     "proposal_ids": ", ".join((P if not k.startswith("DQ-2") else K).loc[v.fillna(True).values, "proposal_id"])}
                    for k, v in {**checks, **contract_checks}.items()])
BLOCKING = int(pre[pre.check.str.match(r"DQ-0|DQ-21|DQ-22")].rows_failing.sum())
print(pre.to_string(index=False))
print("\nBlocking issues:", BLOCKING)
""")

md(r"""
## 6. Finding: what changes between Proposal and Contract
Per the ruling, Proposal = preliminary terms and Contract = final terms. This table is the same logic as the Supabase view `rpt.v_proposal_contract`, so the notebook and the dashboard agree.

* **Effective proposal discount** = 1 − (1 − Impact Discount) × (1 − further discount)
* **Value** compares the proposal Total Value with the contract total net fee (before VAT). The two use different pricing bases (rate card per program vs fee per participant), so read the uplift as "how far the deal moved", not as a pure price increase.
""")
code(r"""
V = P.set_index("proposal_id").join(final, how="left", rsuffix="_k")
var = pd.DataFrame({
    "client": V["clientname"], "program": V["Topic"],
    "status": np.where(V["contract_type"].isna(), "no contract yet", "contracted"),
    "proposal_date": pd.to_datetime(V["date"]), "contract_date": pd.to_datetime(V["agreement_date"]),
    "offer_proposal": V["Location"] + " / " + V["Service Level"],
    "offer_contract": V["final_modality"] + " / " + V["final_service"],
    "students_proposal": num(V["Expected Students"]), "participants_contract": num(V["participant_count"]),
    "discount_proposal": (1 - (1 - pct(V["Impact Discount"])) * (1 - pct(V["further_discount"]))).round(4),
    "discount_contract": pct(V["discount_rate"]).round(4),
    "hours_proposal": num(V["Hours"]), "hours_contract": num(V["teaching_hours_contract"]),
    "net_proposal_php": num(V["Total Value"]), "net_contract_php": num(V["total_net_fee"]),
})
var["days_to_contract"] = (var.contract_date - var.proposal_date).dt.days
var["discount_delta_pp"] = ((var.discount_contract - var.discount_proposal) * 100).round(1)
var["discount_direction"] = np.select([var.discount_delta_pp > 0, var.discount_delta_pp < 0], ["deeper", "reduced"], "unchanged")
var["hours_delta"] = var.hours_contract - var.hours_proposal
var["hours_direction"] = np.select([var.hours_delta > 0, var.hours_delta < 0], ["added", "cut"], "unchanged")
var["value_uplift_x"] = (var.net_contract_php / var.net_proposal_php).round(2)
var["offer_changed"] = var.offer_proposal != var.offer_contract
print(var.drop(columns=["proposal_date", "contract_date"]).to_string())
""")
code(r"""
c = var[var.status == "contracted"]
summary = pd.Series({
    "proposals": len(var), "contracted": len(c),
    "discount deeper / unchanged / reduced": "/".join(str((c.discount_direction == d).sum()) for d in ["deeper", "unchanged", "reduced"]),
    "avg discount change (pp)": round(c.discount_delta_pp.mean(), 2),
    "hours added / unchanged / cut": "/".join(str((c.hours_direction == d).sum()) for d in ["added", "unchanged", "cut"]),
    "avg hours change": round(c.hours_delta.mean(), 2),
    "proposal net total (PHP)": f"{c.net_proposal_php.sum():,.0f}", "contract net total (PHP)": f"{c.net_contract_php.sum():,.0f}",
    "overall uplift (x)": round(c.net_contract_php.sum() / c.net_proposal_php.sum(), 2),
    "offer changed (modality/service)": int(c.offer_changed.sum()),
    "participants changed": int((c.students_proposal != c.participants_contract).sum()),
    "contract dated before proposal": int((c.days_to_contract < 0).sum()),
})
print(summary.to_string())
print("\nBy service level:")
print(c.assign(service=c.offer_proposal.str.split(" / ").str[1]).groupby("service")
        .agg(proposals=("client", "size"), avg_discount_delta_pp=("discount_delta_pp", "mean"), avg_hours_delta=("hours_delta", "mean"),
             net_proposal_php=("net_proposal_php", "sum"), net_contract_php=("net_contract_php", "sum"))
        .assign(uplift_x=lambda t: t.net_contract_php / t.net_proposal_php).round(2).to_string())
""")
code(r"""
fig, ax = plt.subplots(1, 3, figsize=(16, 4.8))
ids = c.index.str[-3:]
w = 0.38; x = np.arange(len(c))
ax[0].bar(x - w/2, c.discount_proposal * 100, w, label="Proposal", color="#9aa5b1")
ax[0].bar(x + w/2, c.discount_contract * 100, w, label="Contract", color="#2f6fde")
ax[0].set_title("Effective discount (%)"); ax[0].set_xticks(x, ids); ax[0].legend(frameon=False, ncol=2, loc="upper right"); ax[0].set_ylim(0, max(c.discount_proposal.max(), c.discount_contract.max()) * 100 * 1.25)
ax[1].bar(x - w/2, c.hours_proposal, w, label="Proposal", color="#9aa5b1")
ax[1].bar(x + w/2, c.hours_contract, w, label="Contract", color="#2f6fde")
ax[1].set_title("Teaching hours"); ax[1].set_xticks(x, ids); ax[1].legend(frameon=False, ncol=2, loc="upper left"); ax[1].set_ylim(0, c[["hours_proposal", "hours_contract"]].max().max() * 1.25)
ax[2].scatter(c.net_proposal_php / 1000, c.net_contract_php / 1000, color="#2f6fde")
lim = [0, max(c.net_contract_php.max(), c.net_proposal_php.max()) / 1000 * 1.08]
ax[2].plot(lim, lim, ls="--", color="#9aa5b1", lw=1); ax[2].set_xlim(lim); ax[2].set_ylim(lim)
for i, (px, cx) in enumerate(zip(c.net_proposal_php / 1000, c.net_contract_php / 1000)): ax[2].annotate(ids[i], (px, cx), fontsize=8, xytext=(3, 3), textcoords="offset points")
ax[2].set_title("Net value, PHP '000 (dashed = no change)"); ax[2].set_xlabel("Proposal"); ax[2].set_ylabel("Contract")
for a in ax: a.spines[["top", "right"]].set_visible(False)
fig.suptitle("Proposal (preliminary) vs Contract (final), by proposal", y=1.02); plt.tight_layout(); plt.show()
""")

md("## 7. Save outputs\nAll outputs go to a dated folder. The raw tables are fingerprinted again to prove they were not modified.")
code(r"""
after_fp = {"proposals": fingerprint(raw_proposals), **{k: fingerprint(v) for k, v in raw_contracts.items()}}
assert after_fp == RAW_FINGERPRINTS, "raw data changed!"
print("Raw data unchanged:", after_fp == RAW_FINGERPRINTS)

out_dir = os.path.join(OUTPUT_DIR if IN_COLAB else os.environ.get("OUTPUT_DIR", "output"), RUN_TS)
os.makedirs(out_dir, exist_ok=True)
clean_proposals = work.reset_index(drop=True)
cleaning_log = pd.DataFrame(LOG, columns=["step", "source_file", "row_number", "proposal_id", "column_name", "old_value", "new_value", "rule_id", "reason"])
clean_proposals.to_csv(f"{out_dir}/proposals_clean.csv", index=False)
cleaning_log.to_csv(f"{out_dir}/cleaning_log.csv", index=False)
pre.to_csv(f"{out_dir}/precheck.csv", index=False)
var.to_csv(f"{out_dir}/negotiation_variance.csv")
print("Saved to", out_dir, os.listdir(out_dir))
""")

md("## 8. Hand off to Supabase\nFirst a **dry run**: the server's own validation (`api_validate`, read-only) on the cleaned rows. If there are no blocking issues and `PUSH_TO_SUPABASE = True`, the cleaned proposals, the raw contract rows and the cleaning log are sent to the `load-proposals` Edge Function in one call, tagged `source_system = 'colab'`. Supabase re-runs every rule (DQ-01 to DQ-27) and keeps the previous good version of any blocked proposal.\n\nFallback without a key: upload `proposals_clean.csv` on the web app's *Load data* page.")
code(r"""
import requests
rows = clean_proposals.to_dict(orient="records")
contract_rows = []
for k, df in raw_contracts.items():
    contract_rows += df.to_dict(orient="records")       # raw, unmodified contract rows; Supabase parses them
log_rows = json.loads(cleaning_log.to_json(orient="records"))

H = {"apikey": SUPABASE_ANON, "Authorization": f"Bearer {SUPABASE_ANON}", "Content-Type": "application/json"}
try:
    r = requests.post(f"{SUPABASE_URL}/rest/v1/rpc/api_validate", headers=H, json={"p_rows": rows}, timeout=60)
    r.raise_for_status(); dry = r.json()
    print(f"Server dry run: {dry['rows_read']} rows, {dry['rows_blocked']} blocked, {len(dry['exceptions'])} exceptions")
    if dry["exceptions"]: print(pd.DataFrame(dry["exceptions"]).groupby(["rule_id", "severity"]).size().to_string())
except Exception as e:
    dry = None; print("Dry run not available here:", e)
""")
code(r"""
if PUSH_TO_SUPABASE:
    if BLOCKING: raise SystemExit(f"{BLOCKING} blocking issues in the pre-check; fix them first.")
    if IN_COLAB:
        from google.colab import userdata
        loader_key = userdata.get("LOADER_KEY")
    else:
        loader_key = os.environ["LOADER_KEY"]
    body = {"rows": rows, "contracts": contract_rows, "cleaning_log": log_rows,
            "source_system": "colab", "source_file_id": f"{PROPOSALS_SHEET_ID}|{SOW_SHEET_ID}|run {RUN_TS}"}
    r = requests.post(f"{SUPABASE_URL}/functions/v1/load-proposals", headers={**H, "x-loader-key": loader_key}, json=body, timeout=120)
    print(r.status_code, json.dumps(r.json(), indent=2))
else:
    print("PUSH_TO_SUPABASE is False: nothing sent. Payload ready:", len(rows), "proposals,", len(contract_rows), "contract rows,", len(log_rows), "log entries")
""")

md(r"""
## Assumptions (copy to the spec)
* **A1.** Proposals and Contracts join on `proposal_id`. Client, sprint, topic and program names are taken from the Contract (adviser ruling, 18 Dec 2026). The changes are made here, logged in `cleaning_log`, and never written back to the raw sheets.
* **A2.** Discount and teaching-hour differences between Proposal and Contract are real negotiation outcomes. Proposal = preliminary terms, Contract = final terms. Both are kept, and "finally agreed" reporting uses Contract values.
* **A3.** A proposal with no matching contract keeps its own client name and is reported as "no contract yet".
* **A4.** When both an MOU and a SOW exist, the SOW is the final contract. In the sample, they differ only in `scope_item_5`.
* **A5.** Client display name = contract legal name without the legal suffix (`, Inc.`). The legal name is kept in `stg.contract.client_legal_name`.
* **A6.** Curriculum content (modules, learning outcomes, required tools, description body) is left as proposed. It was written for the proposal's original topic, so after the rename some module content won't match the program name. *Raise this at the next consultation.*
* **A7.** The contract column `teaching_hours_proposal` doesn't match the Proposals file's `Hours` on any row, so the Proposals file is used as the proposal-side value.
* **A8.** Bare dates like `08/04/2026` are read month-first (M/D/YYYY).
""")

nb = nbf.v4.new_notebook(cells=cells, metadata={
    "colab": {"provenance": [], "name": "esk_sales_proposal_cleanup.ipynb"},
    "kernelspec": {"name": "python3", "display_name": "Python 3"}, "language_info": {"name": "python"}})
nbf.write(nb, out)
print("wrote", out)

"""RPA-1330 Sales Proposal loader: sheet CSV -> raw -> validate -> stg.

Usage:  DATABASE_URL=postgresql://... python load_proposals.py proposals.csv [source_file_id]
"""
import hashlib, json, os, re, sys
import pandas as pd
import psycopg

MONEY = ["Total Value", "PPAX", "Per hour", "Per learner-hour", "rental_cost", "shadow_value",
         "online_fs", "onsite_fs", "online_cot", "onsite_cot", "online_solo", "onsite_solo"]
PCT = ["Impact Discount", "further_discount"]
RATE_COLS = {("Online", "Full Service"): "online_fs", ("On-Site", "Full Service"): "onsite_fs",
             ("Online", "Co-Teaching"): "online_cot", ("On-Site", "Co-Teaching"): "onsite_cot",
             ("Online", "Solo Instructor"): "online_solo", ("On-Site", "Solo Instructor"): "onsite_solo"}
ALLOWED = {"Location": {"Online", "On-Site"},
           "Service Level": {"Full Service", "Co-Teaching", "Solo Instructor"},
           "Program Type": {"Event", "Learning Sprint"},
           "Client Type": {"Impact", "Corporate"}}
SHADOW_RATE = 0.15


def money(s):  return pd.to_numeric(s.astype(str).str.replace(r"[₱,\s]", "", regex=True), errors="coerce")
def pct(s):    return pd.to_numeric(s.astype(str).str.rstrip("%"), errors="coerce") / 100
def first_int(s): return pd.to_numeric(s.astype(str).str.extract(r"(\d+)")[0], errors="coerce")


def clean(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.copy()
    df.columns = [c.replace("Financial - ", "").strip() for c in df.columns]
    for c in MONEY: df[c] = money(df[c])
    for c in PCT:   df[c] = pct(df[c])
    df["date"] = pd.to_datetime(df["date"], format="%Y-%m-%d", errors="coerce")
    for c in ["Expected Students", "Hours", "Sessions", "Sprint Duration", "proposal_no"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["in_kind"] = df["In-Kind"].str.strip().str.lower().map({"yes": True, "no": False})
    df["learners_per_mentor"] = pd.to_numeric(
        df["mentor_ratio"].astype(str).str.extract(r":\s*(\d+)")[0], errors="coerce")
    df["list_price"] = [r.get(RATE_COLS.get((r["Location"], r["Service Level"]), ""), float("nan"))
                        for _, r in df.iterrows()]
    for i in range(1, 7):
        df[f"m{i}_hours"] = first_int(df[f"Module {i} Length"])
        df[f"m{i}_activity"] = first_int(df[f"Module {i} Activity Percentage"]) / 100
    df["module_hours"] = df[[f"m{i}_hours" for i in range(1, 7)]].sum(axis=1, min_count=1)
    df["desc_client"] = df["Course Description"].str.extract(r"fictional (.+?) team")[0]
    return df


def validate(df: pd.DataFrame):
    """Return list of (proposal_id, rule_id, severity, column, detail)."""
    ex = []
    def add(mask, rule, sev, col, msg):
        for _, r in df[mask.fillna(True)].iterrows():
            ex.append((r["proposal_id"], rule, sev, col, msg(r)))
    pid = df["proposal_id"]
    add(pid.isna() | pid.duplicated(keep=False), "DQ-01", "block", "proposal_id", lambda r: "missing or duplicate proposal_id")
    add(~pid.astype(str).str.fullmatch(r"SYN_PROP_\d{4}_\d{3}"), "DQ-02", "block", "proposal_id", lambda r: f"bad format: {r['proposal_id']}")
    add(df["dealflow_id"].isna() | df["clientid"].isna(), "DQ-03", "block", "dealflow_id/clientid", lambda r: "missing deal or client id")
    add(df["date"].isna(), "DQ-04", "block", "date", lambda r: "date is not YYYY-MM-DD")
    add(df[MONEY].isna().any(axis=1), "DQ-05", "block", "money", lambda r: "money value did not parse: " + ", ".join(c for c in MONEY if pd.isna(r[c])))
    add(df[PCT].isna().any(axis=1) | ~df[PCT].apply(lambda s: s.between(0, 1)).all(axis=1), "DQ-06", "block", "discounts", lambda r: "discount missing or outside 0-100%")
    bad_enum = pd.Series(False, index=df.index)
    for c, ok in ALLOWED.items(): bad_enum |= ~df[c].isin(ok)
    add(bad_enum, "DQ-07", "block", "categoricals", lambda r: "value outside allowed list")
    ints = df[["Expected Students", "Hours", "Sessions"]]
    add(ints.isna().any(axis=1) | (ints <= 0).any(axis=1) | (ints % 1 != 0).any(axis=1), "DQ-08", "block", "volumes", lambda r: "students, hours or sessions not a positive integer")
    add(df["list_price"].isna() | (df["list_price"] <= 0), "DQ-09", "block", "rate card", lambda r: "selected rate-card cell missing or zero")
    # Reconciliation warnings
    exp_total = (df["list_price"] * (1 - df["Impact Discount"]) * (1 - df["further_discount"])).round(2)
    add((exp_total - df["Total Value"]).abs() > 1, "DQ-10", "warn", "Total Value", lambda r: f"Total Value {r['Total Value']:,.2f} does not match rate card after discounts")
    add((df["Total Value"] / df["Expected Students"] - df["PPAX"]).abs() > 0.02, "DQ-11", "warn", "PPAX", lambda r: "PPAX != Total Value / students")
    add((df["Total Value"] / df["Hours"] - df["Per hour"]).abs() > 0.02, "DQ-12", "warn", "Per hour", lambda r: "Per hour != Total Value / hours")
    add((df["Total Value"] / (df["Expected Students"] * df["Hours"]) - df["Per learner-hour"]).abs() > 0.02, "DQ-13", "warn", "Per learner-hour", lambda r: "Per learner-hour != Total / (students x hours)")
    exp_shadow = (df["Total Value"] * SHADOW_RATE).where(df["in_kind"] == True, 0)
    add((exp_shadow - df["shadow_value"]).abs() > 1, "DQ-14", "warn", "shadow_value", lambda r: "shadow_value != 15% of Total Value on in-kind deals (0 otherwise)")
    add((df["Hours"] != df["Sprint Duration"]) | (df["Hours"] != df["module_hours"]), "DQ-15", "warn", "Hours", lambda r: f"Hours {r['Hours']}, Sprint Duration {r['Sprint Duration']}, module sum {r['module_hours']}")
    add(df["Name"] != df["Sprint Name"], "DQ-16", "warn", "Name", lambda r: "Financial Name differs from Sprint Name")
    add((df["Rate Card"] != df["Client Type"].map({"Impact": "Impact", "Corporate": "Normal"})) | ((df["Client Type"] == "Impact") != (df["Impact Discount"] > 0)), "DQ-17", "warn", "Client Type", lambda r: "Rate Card / Client Type / Impact Discount disagree")
    names_per_client = df.groupby("clientid")["clientname"].transform("nunique")
    add((names_per_client > 1) | (df["desc_client"] != df["clientname"]), "DQ-18", "warn", "clientname", lambda r: "client name inconsistent for this clientid")
    add(df["learners_per_mentor"].notna() != (df["Service Level"] == "Full Service"), "DQ-19", "warn", "mentor_ratio", lambda r: "mentor ratio should be present only on Full Service")
    props_per_deal = df.groupby("dealflow_id")["proposal_id"].transform("count")
    add((df["proposal_no"] > 1) & (props_per_deal < df["proposal_no"]), "DQ-20", "info", "proposal_no", lambda r: f"proposal_no {int(r['proposal_no'])} but only {int(props_per_deal[r.name])} proposal(s) on the deal")
    return ex


def main(csv_path, file_id="1Aadq_f0c_w6tbiinUfrQIcT4lsKCemdde7Nmny5RSc8"):
    raw = pd.read_csv(csv_path, dtype=str, keep_default_na=False).replace("", None)
    raw = raw.dropna(how="all")
    df = clean(raw)
    exceptions = validate(df)
    blocked = {e[0] for e in exceptions if e[2] == "block"}
    with psycopg.connect(os.environ["DATABASE_URL"]) as con, con.cursor() as cur:
        cur.execute("INSERT INTO dq.load_run (source_file_id, rows_read) VALUES (%s, %s) RETURNING load_id", (file_id, len(raw)))
        load_id = cur.fetchone()[0]
        hashes = {}
        for i, (_, r) in enumerate(raw.iterrows(), start=2):
            payload = json.dumps({k: (None if pd.isna(v) else v) for k, v in r.items()}, ensure_ascii=False, sort_keys=True)
            h = hashlib.md5(payload.encode()).hexdigest(); hashes[r["proposal_id"]] = h
            cur.execute("INSERT INTO raw.proposal_row VALUES (%s,%s,%s,%s,%s)", (load_id, i, r["proposal_id"], payload, h))
        cur.executemany("INSERT INTO dq.exception (load_id, proposal_id, rule_id, severity, column_name, detail) VALUES (%s,%s,%s,%s,%s,%s)",
                        [(load_id, *e) for e in exceptions])
        good = df[~df["proposal_id"].isin(blocked)]
        for _, r in good.drop_duplicates("clientid").iterrows():
            cur.execute("INSERT INTO stg.client VALUES (%s,%s) ON CONFLICT (client_id) DO UPDATE SET client_name=EXCLUDED.client_name", (r["clientid"], r["clientname"]))
        for _, r in good.drop_duplicates("Topic").iterrows():
            cur.execute("""INSERT INTO stg.sprint VALUES (%s,%s,%s,%s) ON CONFLICT (topic) DO UPDATE
                           SET sprint_name=EXCLUDED.sprint_name, required_tools=EXCLUDED.required_tools, learning_outcomes=EXCLUDED.learning_outcomes""",
                        (r["Topic"], r["Sprint Name"], r["Required Tools"], r["Learning Outcomes"]))
        for _, r in good.iterrows():
            cur.execute("INSERT INTO stg.deal VALUES (%s,%s) ON CONFLICT (deal_id) DO UPDATE SET client_id=EXCLUDED.client_id", (r["dealflow_id"], r["clientid"]))
            cur.execute("DELETE FROM stg.proposal WHERE proposal_id=%s", (r["proposal_id"],))  # cascades to modules and scenarios
            cur.execute("""INSERT INTO stg.proposal VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (
                r["proposal_id"], r["dealflow_id"], int(r["proposal_no"]), r["date"].date(), r["country"], r["Currency"],
                r["Topic"], r["Level"], r["Program Type"], r["Client Type"], r["Location"], r["Service Level"],
                int(r["Expected Students"]), int(r["Hours"]), int(r["Sessions"]), bool(r["in_kind"]),
                r["Impact Discount"], r["further_discount"], r["Total Value"], r["PPAX"], r["Per hour"], r["Per learner-hour"],
                r["rental_cost"], r["shadow_value"], None if pd.isna(r["learners_per_mentor"]) else int(r["learners_per_mentor"]),
                r["Course Description"], load_id, hashes[r["proposal_id"]]))
            for i in range(1, 7):
                if pd.notna(r[f"Module {i} Title"]):
                    cur.execute("INSERT INTO stg.proposal_module VALUES (%s,%s,%s,%s,%s,%s)",
                                (r["proposal_id"], i, r[f"Module {i} Title"], r[f"Module {i} Description"], int(r[f"m{i}_hours"]), r[f"m{i}_activity"]))
            for (loc, svc), col in RATE_COLS.items():
                cur.execute("INSERT INTO stg.price_scenario VALUES (%s,%s,%s,%s)", (r["proposal_id"], loc, svc, r[col]))
        cur.execute("UPDATE dq.load_run SET finished_at=now(), rows_loaded=%s, status='succeeded' WHERE load_id=%s", (len(good), load_id))
    print(f"load {load_id}: read {len(raw)}, loaded {len(good)}, exceptions {len(exceptions)} ({len(blocked)} blocked rows)")


if __name__ == "__main__":
    main(*sys.argv[1:])

-- RPA-1330 Sales Proposal: raw, staging, data-quality and reporting layers
-- PostgreSQL 15+ (tested on 16). Run once per database.
BEGIN;
CREATE SCHEMA raw;  -- payload exactly as received
CREATE SCHEMA stg;  -- cleaned, typed, normalised
CREATE SCHEMA dq;   -- load runs and validation exceptions
CREATE SCHEMA rpt;  -- reporting views for Power BI and the automated report

-- Load control -------------------------------------------------------------
CREATE TABLE dq.load_run (
  load_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source_system   text        NOT NULL DEFAULT 'google_sheets',
  source_file_id  text        NOT NULL,
  source_modified timestamptz,
  started_at      timestamptz NOT NULL DEFAULT now(),
  finished_at     timestamptz,
  rows_read       int,
  rows_loaded     int,
  status          text        NOT NULL DEFAULT 'running'
                  CHECK (status IN ('running','succeeded','failed'))
);

CREATE TABLE dq.exception (
  exception_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  load_id       bigint NOT NULL REFERENCES dq.load_run,
  proposal_id   text,
  rule_id       text   NOT NULL,          -- e.g. DQ-07
  severity      text   NOT NULL CHECK (severity IN ('block','warn','info')),
  column_name   text,
  detail        text   NOT NULL,
  recorded_at   timestamptz NOT NULL DEFAULT now()
);

-- Raw: one row per sheet row per load, untouched -----------------------------
CREATE TABLE raw.proposal_row (
  load_id      bigint NOT NULL REFERENCES dq.load_run,
  row_number   int    NOT NULL,           -- sheet row, header = 1
  proposal_id  text,
  payload      jsonb  NOT NULL,           -- all 68 columns as text, original headers
  row_hash     text   NOT NULL,           -- md5 of payload, for change detection
  PRIMARY KEY (load_id, row_number)
);

-- Staging: current, cleaned state -----------------------------------------
CREATE TABLE stg.client (
  client_id    text PRIMARY KEY,          -- SYN_CLIENT_001
  client_name  text NOT NULL
);

CREATE TABLE stg.sprint (
  topic             text PRIMARY KEY,     -- AI-Assisted Reporting
  sprint_name       text NOT NULL UNIQUE,
  required_tools    text,
  learning_outcomes text
);

CREATE TABLE stg.deal (
  deal_id    text PRIMARY KEY,            -- SYN_DEAL_001
  client_id  text NOT NULL REFERENCES stg.client
);

CREATE TABLE stg.proposal (
  proposal_id          text PRIMARY KEY,  -- SYN_PROP_2026_001
  deal_id              text NOT NULL REFERENCES stg.deal,
  proposal_no          smallint,
  proposal_date        date NOT NULL,
  country_code         char(2) NOT NULL,
  currency_code        char(3) NOT NULL,
  topic                text NOT NULL REFERENCES stg.sprint,
  level                text,
  program_type         text NOT NULL CHECK (program_type IN ('Event','Learning Sprint')),
  client_type          text NOT NULL CHECK (client_type IN ('Impact','Corporate')),
  location             text NOT NULL CHECK (location IN ('Online','On-Site')),
  service_level        text NOT NULL CHECK (service_level IN ('Full Service','Co-Teaching','Solo Instructor')),
  expected_students    int  NOT NULL CHECK (expected_students > 0),
  hours                int  NOT NULL CHECK (hours > 0),
  sessions             int  NOT NULL CHECK (sessions > 0),
  in_kind              boolean NOT NULL,
  impact_discount      numeric(5,4) NOT NULL CHECK (impact_discount  BETWEEN 0 AND 1),
  further_discount     numeric(5,4) NOT NULL CHECK (further_discount BETWEEN 0 AND 1),
  total_value_php      numeric(12,2) NOT NULL CHECK (total_value_php >= 0),
  ppax_php             numeric(12,2),
  per_hour_php         numeric(12,2),
  per_learner_hour_php numeric(12,2),
  rental_cost_php      numeric(12,2) NOT NULL DEFAULT 0,
  shadow_value_php     numeric(12,2) NOT NULL DEFAULT 0,
  learners_per_mentor  int,              -- NULL when no mentor ratio applies
  course_description   text,
  load_id              bigint NOT NULL REFERENCES dq.load_run,
  row_hash             text   NOT NULL
);

CREATE TABLE stg.proposal_module (
  proposal_id   text     NOT NULL REFERENCES stg.proposal ON DELETE CASCADE,
  module_no     smallint NOT NULL CHECK (module_no BETWEEN 1 AND 6),
  title         text     NOT NULL,
  description   text,
  hours         int      NOT NULL CHECK (hours > 0),
  activity_pct  numeric(5,4) CHECK (activity_pct BETWEEN 0 AND 1),
  PRIMARY KEY (proposal_id, module_no)
);

CREATE TABLE stg.price_scenario (
  proposal_id     text NOT NULL REFERENCES stg.proposal ON DELETE CASCADE,
  location        text NOT NULL CHECK (location IN ('Online','On-Site')),
  service_level   text NOT NULL CHECK (service_level IN ('Full Service','Co-Teaching','Solo Instructor')),
  list_price_php  numeric(12,2) NOT NULL CHECK (list_price_php > 0),
  PRIMARY KEY (proposal_id, location, service_level)
);
COMMIT;

-- p4_01_contracts_and_cleaning_log: Colab cleanup stage + adviser ruling (2026-12-18)
-- Adds raw/stg contract tables, the Colab cleaning log, contract DQ rules (DQ-21..26),
-- the name-alignment rule DQ-27, and a bundle loader.

ALTER TABLE dq.exception ADD COLUMN IF NOT EXISTS dataset text NOT NULL DEFAULT 'proposals';

CREATE TABLE IF NOT EXISTS raw.contract_row (
  load_id bigint NOT NULL REFERENCES dq.load_run(load_id),
  row_number int NOT NULL,
  contract_type text NOT NULL,
  proposal_id text,
  payload jsonb NOT NULL,
  row_hash text NOT NULL,
  PRIMARY KEY (load_id, contract_type, row_number)
);

CREATE TABLE IF NOT EXISTS stg.contract (
  proposal_id text NOT NULL,
  contract_type text NOT NULL CHECK (contract_type IN ('SOW', 'MOU', 'CONTRACT')),
  contract_uid text,
  client_legal_name text,
  client_name text,
  program_name text,
  agreement_date date,
  effective_date date,
  scheduled_start_date date,
  scheduled_end_date date,
  eos_retro_date date,
  modality text,
  service_model text,
  participant_count int CHECK (participant_count > 0),
  discount_rate numeric CHECK (discount_rate BETWEEN 0 AND 1),
  unit_base_fee_php numeric,
  unit_net_fee_php numeric,
  total_base_fee_php numeric,
  total_discount_php numeric,
  total_net_fee_php numeric,
  total_vat_php numeric,
  total_gross_php numeric,
  total_wht_php numeric,
  total_net_payable_php numeric,
  percent_upfront numeric,
  payment_1_due_date date,
  payment_2_due_date date,
  mentor_ratio text,
  teaching_hours int,
  load_id bigint NOT NULL REFERENCES dq.load_run(load_id),
  row_hash text,
  PRIMARY KEY (proposal_id, contract_type)
);

CREATE TABLE IF NOT EXISTS dq.cleaning_log (
  log_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  load_id bigint NOT NULL REFERENCES dq.load_run(load_id),
  step text, source_file text, row_number int, proposal_id text,
  column_name text, old_value text, new_value text, rule_id text, reason text,
  logged_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO dq.rule (rule_id, severity, rule_name) VALUES
  ('DQ-21', 'block', 'contract proposal_id present and unique per contract type'),
  ('DQ-22', 'block', 'contract date, participants, discount, net fee and hours parse'),
  ('DQ-23', 'warn',  'contract arithmetic: unit x participants = base; base - discount = net'),
  ('DQ-24', 'info',  'contract has a matching proposal'),
  ('DQ-25', 'warn',  'contract signed on or after the proposal date'),
  ('DQ-26', 'warn',  'end-of-sprint retro on or after the scheduled end date'),
  ('DQ-27', 'block', 'proposal client and program names match its contract (run the Colab cleanup)')
ON CONFLICT (rule_id) DO UPDATE SET severity = EXCLUDED.severity, rule_name = EXCLUDED.rule_name;

-- Contract parser: keys arrive as template headers like {{program_name}}.
CREATE OR REPLACE FUNCTION etl.clean_contract(p_rows jsonb)
RETURNS TABLE (row_number int, contract_type text, contract_uid text, proposal_id text, client_legal_name text,
  client_name text, program_name text, agreement_date date, effective_date date, scheduled_start_date date,
  scheduled_end_date date, eos_retro_date date, modality text, service_model text, participant_count numeric,
  discount_rate numeric, unit_base_fee numeric, unit_net_fee numeric, total_base_fee numeric, total_discount numeric,
  total_net_fee numeric, total_vat numeric, total_gross numeric, total_wht numeric, total_net_payable numeric,
  percent_upfront numeric, payment_1_due_date date, payment_2_due_date date, mentor_ratio text,
  teaching_hours numeric, payload jsonb)
LANGUAGE sql STABLE SET search_path = '' AS $$
WITH src AS (
  SELECT (i + 1)::int AS rn, obj AS payload,
         (SELECT jsonb_object_agg(regexp_replace(k, '^\{\{|\}\}$', '', 'g'), nullif(btrim(v #>> '{}'), ''))
          FROM jsonb_each(obj) e(k, v)) AS r
  FROM jsonb_array_elements(p_rows) WITH ORDINALITY a(obj, i)
)
SELECT rn,
  CASE WHEN r->>'row_UID' ILIKE '%sow%' THEN 'SOW' WHEN r->>'row_UID' ILIKE '%mou%' THEN 'MOU' ELSE 'CONTRACT' END,
  r->>'row_UID', upper(r->>'proposal_id'), r->>'client_legal_name',
  regexp_replace(r->>'client_legal_name', ',?\s+(Inc\.?|Incorporated|Corp\.?|Corporation|Co\.|Ltd\.?|LLC)$', '', 'i'),
  r->>'program_name', etl.try_date(r->>'agreement_date'), etl.try_date(r->>'effective_date'),
  etl.try_date(r->>'scheduled_start_date'), etl.try_date(r->>'scheduled_end_date'), etl.try_date(r->>'eos_retro_date'),
  coalesce(r->>'final_modality', r->>'delivery_modality'), coalesce(r->>'final_service', r->>'service_model'),
  etl.try_num(coalesce(r->>'final_participant_count', r->>'participant_count')),
  etl.pct(coalesce(r->>'final_discount_rate', r->>'discount_rate')),
  etl.money(r->>'unit_base_fee'), etl.money(r->>'unit_net_fee'), etl.money(r->>'total_base_fee'),
  etl.money(r->>'total_discount'), etl.money(r->>'total_net_fee'), etl.money(r->>'total_vat'),
  etl.money(r->>'total_gross'), etl.money(r->>'total_wht'), etl.money(r->>'total_net_payable'),
  etl.pct(r->>'percent_upfront'), etl.try_date(r->>'payment_1_due_date'), etl.try_date(r->>'payment_2_due_date'),
  nullif(r->>'mentor_ratio', 'N/A'), etl.try_num(r->>'teaching_hours_contract'), payload
FROM src
$$;

CREATE OR REPLACE FUNCTION etl.validate_contracts(p_rows jsonb)
RETURNS TABLE (row_number int, proposal_id text, rule_id text, severity text, column_name text, detail text)
LANGUAGE sql STABLE SET search_path = '' AS $$
WITH c AS (SELECT *, count(*) OVER (PARTITION BY contract_type, proposal_id) AS dup FROM etl.clean_contract(p_rows))
SELECT row_number, proposal_id, 'DQ-21', 'block', 'proposal_id', contract_type || ': missing or duplicate proposal_id'
  FROM c WHERE proposal_id IS NULL OR dup > 1
UNION ALL
SELECT row_number, proposal_id, 'DQ-22', 'block', 'key fields', contract_type || ': ' || concat_ws(', ',
    CASE WHEN agreement_date IS NULL THEN 'agreement_date' END, CASE WHEN participant_count IS NULL OR participant_count <= 0 THEN 'participants' END,
    CASE WHEN discount_rate IS NULL OR discount_rate NOT BETWEEN 0 AND 1 THEN 'discount_rate' END,
    CASE WHEN total_net_fee IS NULL THEN 'total_net_fee' END, CASE WHEN teaching_hours IS NULL OR teaching_hours <= 0 THEN 'teaching_hours' END) || ' did not parse'
  FROM c WHERE agreement_date IS NULL OR participant_count IS NULL OR participant_count <= 0 OR discount_rate IS NULL
     OR discount_rate NOT BETWEEN 0 AND 1 OR total_net_fee IS NULL OR teaching_hours IS NULL OR teaching_hours <= 0
UNION ALL
SELECT row_number, proposal_id, 'DQ-23', 'warn', 'fees', contract_type || ': fee arithmetic does not reconcile'
  FROM c WHERE abs(unit_base_fee * participant_count - total_base_fee) > 1 OR abs(total_base_fee - total_discount - total_net_fee) > 1
UNION ALL
SELECT c.row_number, c.proposal_id, 'DQ-25', 'warn', 'agreement_date',
       c.contract_type || ': signed ' || c.agreement_date || ', before proposal date ' || p.proposal_date
  FROM c JOIN stg.proposal p USING (proposal_id) WHERE c.agreement_date < p.proposal_date
UNION ALL
SELECT row_number, proposal_id, 'DQ-26', 'warn', 'eos_retro_date',
       contract_type || ': retro ' || eos_retro_date || ' is before scheduled end ' || scheduled_end_date
  FROM c WHERE eos_retro_date < scheduled_end_date
UNION ALL
SELECT c.row_number, c.proposal_id, 'DQ-24', 'info', 'proposal_id', c.contract_type || ': no proposal with this id'
  FROM c WHERE c.proposal_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM stg.proposal p WHERE p.proposal_id = c.proposal_id)
$$;

-- DQ-27: a proposal whose contract is already loaded must carry the contract's client and program names.
CREATE OR REPLACE FUNCTION etl.validate_alignment(p_rows jsonb)
RETURNS TABLE (row_number int, proposal_id text, rule_id text, severity text, column_name text, detail text)
LANGUAGE sql STABLE SET search_path = '' AS $$
WITH k AS (SELECT DISTINCT ON (proposal_id) * FROM stg.contract ORDER BY proposal_id, (contract_type = 'SOW') DESC)
SELECT c.row_number, c.proposal_id, 'DQ-27', 'block', 'clientname/Topic',
       'not aligned to ' || k.contract_type || ': ' || concat_ws('; ',
         CASE WHEN lower(c.client_name) IS DISTINCT FROM lower(k.client_name) THEN 'client "' || c.client_name || '" vs "' || k.client_name || '"' END,
         CASE WHEN c.topic IS DISTINCT FROM k.program_name OR c.sprint_name IS DISTINCT FROM k.program_name
              THEN 'program "' || c.topic || '" vs "' || k.program_name || '"' END)
FROM etl.clean(p_rows) c JOIN k USING (proposal_id)
WHERE lower(c.client_name) IS DISTINCT FROM lower(k.client_name)
   OR c.topic IS DISTINCT FROM k.program_name OR c.sprint_name IS DISTINCT FROM k.program_name
$$;

-- Route the existing validator through the alignment rule (load_proposals and api_validate call etl.validate).
ALTER FUNCTION etl.validate(jsonb) RENAME TO validate_core;
CREATE FUNCTION etl.validate(p_rows jsonb)
RETURNS TABLE (row_number int, proposal_id text, rule_id text, severity text, column_name text, detail text)
LANGUAGE sql STABLE SET search_path = '' AS $$
  SELECT * FROM etl.validate_core(p_rows)
  UNION ALL
  SELECT * FROM etl.validate_alignment(p_rows)
$$;

CREATE OR REPLACE FUNCTION etl.load_contracts(p_rows jsonb, p_load_id bigint)
RETURNS jsonb LANGUAGE plpgsql SET search_path = '' AS $$
DECLARE v_read int := jsonb_array_length(p_rows); v_loaded int; v_exc int;
BEGIN
  CREATE TEMP TABLE _kc ON COMMIT DROP AS SELECT * FROM etl.clean_contract(p_rows);
  CREATE TEMP TABLE _kx ON COMMIT DROP AS SELECT * FROM etl.validate_contracts(p_rows);

  INSERT INTO raw.contract_row (load_id, row_number, contract_type, proposal_id, payload, row_hash)
  SELECT p_load_id, row_number, contract_type, proposal_id, payload, md5(payload::text) FROM _kc;

  INSERT INTO dq.exception (load_id, row_number, proposal_id, rule_id, severity, column_name, detail, dataset)
  SELECT p_load_id, row_number, proposal_id, rule_id, severity, column_name, detail, 'contracts' FROM _kx;

  INSERT INTO stg.contract AS t
  SELECT proposal_id, contract_type, contract_uid, client_legal_name, client_name, program_name, agreement_date, effective_date,
         scheduled_start_date, scheduled_end_date, eos_retro_date, modality, service_model, participant_count::int, discount_rate,
         unit_base_fee, unit_net_fee, total_base_fee, total_discount, total_net_fee, total_vat, total_gross, total_wht,
         total_net_payable, percent_upfront, payment_1_due_date, payment_2_due_date, mentor_ratio, teaching_hours::int,
         p_load_id, md5(payload::text)
  FROM _kc
  WHERE row_number NOT IN (SELECT row_number FROM _kx WHERE severity = 'block')
  ON CONFLICT (proposal_id, contract_type) DO UPDATE SET
    contract_uid = EXCLUDED.contract_uid, client_legal_name = EXCLUDED.client_legal_name, client_name = EXCLUDED.client_name,
    program_name = EXCLUDED.program_name, agreement_date = EXCLUDED.agreement_date, effective_date = EXCLUDED.effective_date,
    scheduled_start_date = EXCLUDED.scheduled_start_date, scheduled_end_date = EXCLUDED.scheduled_end_date,
    eos_retro_date = EXCLUDED.eos_retro_date, modality = EXCLUDED.modality, service_model = EXCLUDED.service_model,
    participant_count = EXCLUDED.participant_count, discount_rate = EXCLUDED.discount_rate,
    unit_base_fee_php = EXCLUDED.unit_base_fee_php, unit_net_fee_php = EXCLUDED.unit_net_fee_php,
    total_base_fee_php = EXCLUDED.total_base_fee_php, total_discount_php = EXCLUDED.total_discount_php,
    total_net_fee_php = EXCLUDED.total_net_fee_php, total_vat_php = EXCLUDED.total_vat_php, total_gross_php = EXCLUDED.total_gross_php,
    total_wht_php = EXCLUDED.total_wht_php, total_net_payable_php = EXCLUDED.total_net_payable_php,
    percent_upfront = EXCLUDED.percent_upfront, payment_1_due_date = EXCLUDED.payment_1_due_date,
    payment_2_due_date = EXCLUDED.payment_2_due_date, mentor_ratio = EXCLUDED.mentor_ratio, teaching_hours = EXCLUDED.teaching_hours,
    load_id = EXCLUDED.load_id, row_hash = EXCLUDED.row_hash;
  GET DIAGNOSTICS v_loaded = ROW_COUNT;
  SELECT count(*) INTO v_exc FROM _kx;
  RETURN jsonb_build_object('contract_rows_read', v_read, 'contract_rows_loaded', v_loaded, 'contract_exceptions', v_exc);
END $$;

CREATE OR REPLACE FUNCTION etl.load_cleaning_log(p_rows jsonb, p_load_id bigint)
RETURNS int LANGUAGE plpgsql SET search_path = '' AS $$
DECLARE n int;
BEGIN
  INSERT INTO dq.cleaning_log (load_id, step, source_file, row_number, proposal_id, column_name, old_value, new_value, rule_id, reason)
  SELECT p_load_id, x->>'step', x->>'source_file', (x->>'row_number')::numeric::int, x->>'proposal_id', x->>'column_name',
         x->>'old_value', x->>'new_value', x->>'rule_id', x->>'reason'
  FROM jsonb_array_elements(coalesce(p_rows, '[]'::jsonb)) x;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END $$;

-- One call from Colab: proposals (cleaned) + contracts (raw) + cleaning log, all under one load_id.
CREATE OR REPLACE FUNCTION public.admin_load_bundle(p_rows jsonb, p_contracts jsonb DEFAULT '[]', p_cleaning_log jsonb DEFAULT '[]',
  p_source_system text DEFAULT 'colab', p_source_file_id text DEFAULT 'colab')
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE v jsonb; v_load bigint; k jsonb := '{}'; n int;
BEGIN
  v := etl.load_proposals(p_rows, p_source_system, p_source_file_id);
  v_load := (v->>'load_id')::bigint;
  IF jsonb_array_length(coalesce(p_contracts, '[]')) > 0 THEN k := etl.load_contracts(p_contracts, v_load); END IF;
  n := etl.load_cleaning_log(p_cleaning_log, v_load);
  RETURN v || k || jsonb_build_object('cleaning_log_rows', n, 'report_id', rpt.generate_digest('post_load'));
END $$;
REVOKE ALL ON FUNCTION public.admin_load_bundle(jsonb, jsonb, jsonb, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.admin_load_bundle(jsonb, jsonb, jsonb, text, text) TO service_role;

-- Reporting: proposal (preliminary) vs contract (final)
CREATE OR REPLACE VIEW rpt.v_proposal_contract AS
WITH k AS (SELECT DISTINCT ON (proposal_id) * FROM stg.contract ORDER BY proposal_id, (contract_type = 'SOW') DESC)
SELECT p.proposal_id, p.client_id, p.client_name, p.topic AS program, p.proposal_date, k.agreement_date AS contract_date,
  CASE WHEN k.proposal_id IS NULL THEN 'no contract yet' ELSE 'contracted' END AS contract_status,
  k.contract_type, k.client_legal_name,
  (k.agreement_date - p.proposal_date) AS days_to_contract,
  p.offer AS offer_proposal, k.modality || ' / ' || k.service_model AS offer_contract,
  (p.offer IS DISTINCT FROM k.modality || ' / ' || k.service_model) AND k.proposal_id IS NOT NULL AS offer_changed,
  p.service_level,
  p.expected_students AS students_proposal, k.participant_count AS participants_contract,
  k.participant_count - p.expected_students AS participants_delta,
  round(1 - (1 - p.impact_discount) * (1 - p.further_discount), 4) AS discount_proposal,
  k.discount_rate AS discount_contract,
  round((k.discount_rate - (1 - (1 - p.impact_discount) * (1 - p.further_discount))) * 100, 1) AS discount_delta_pp,
  CASE WHEN k.proposal_id IS NULL THEN NULL
       WHEN k.discount_rate > round(1 - (1 - p.impact_discount) * (1 - p.further_discount), 4) THEN 'deeper'
       WHEN k.discount_rate < round(1 - (1 - p.impact_discount) * (1 - p.further_discount), 4) THEN 'reduced'
       ELSE 'unchanged' END AS discount_direction,
  p.hours AS hours_proposal, k.teaching_hours AS hours_contract, k.teaching_hours - p.hours AS hours_delta,
  CASE WHEN k.proposal_id IS NULL THEN NULL WHEN k.teaching_hours > p.hours THEN 'added'
       WHEN k.teaching_hours < p.hours THEN 'cut' ELSE 'unchanged' END AS hours_direction,
  p.net_value_php AS net_proposal_php, k.total_net_fee_php AS net_contract_php,
  k.total_net_fee_php - p.net_value_php AS value_delta_php,
  round(k.total_net_fee_php / nullif(p.net_value_php, 0), 2) AS value_uplift_x,
  p.price_per_learner_hour_php AS per_learner_hour_proposal_php,
  round(k.total_net_fee_php / nullif(k.participant_count * k.teaching_hours, 0), 2) AS per_learner_hour_contract_php,
  k.total_gross_php AS contract_gross_php, k.total_net_payable_php AS contract_net_payable_php
FROM rpt.v_proposal p LEFT JOIN k ON k.proposal_id = p.proposal_id;

CREATE OR REPLACE VIEW rpt.v_negotiation_summary AS
SELECT CASE WHEN GROUPING(client_name) = 0 THEN 'client' WHEN GROUPING(program) = 0 THEN 'program'
            WHEN GROUPING(service_level) = 0 THEN 'service level' ELSE 'all' END AS dimension,
  coalesce(client_name, program, service_level, 'All proposals') AS member,
  count(*) AS proposals,
  count(*) FILTER (WHERE contract_status = 'contracted') AS contracted,
  count(*) FILTER (WHERE discount_direction = 'deeper') AS discount_deeper,
  count(*) FILTER (WHERE discount_direction = 'reduced') AS discount_reduced,
  round(avg(discount_delta_pp), 2) AS avg_discount_delta_pp,
  count(*) FILTER (WHERE hours_direction = 'added') AS hours_added,
  count(*) FILTER (WHERE hours_direction = 'cut') AS hours_cut,
  round(avg(hours_delta), 2) AS avg_hours_delta,
  sum(net_proposal_php) FILTER (WHERE contract_status = 'contracted') AS net_proposal_php,
  sum(net_contract_php) AS net_contract_php,
  round(sum(net_contract_php) / nullif(sum(net_proposal_php) FILTER (WHERE contract_status = 'contracted'), 0), 2) AS value_uplift_x,
  count(*) FILTER (WHERE days_to_contract < 0) AS contract_before_proposal
FROM rpt.v_proposal_contract
GROUP BY GROUPING SETS ((), (client_name), (program), (service_level));

CREATE OR REPLACE FUNCTION public.api_negotiation()
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $$
  SELECT jsonb_build_object(
    'rows', (SELECT coalesce(jsonb_agg(to_jsonb(v) ORDER BY proposal_id), '[]') FROM rpt.v_proposal_contract v),
    'summary', (SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY dimension, member), '[]') FROM rpt.v_negotiation_summary s),
    'cleaning_log', (SELECT coalesce(jsonb_agg(to_jsonb(l) ORDER BY log_id), '[]') FROM dq.cleaning_log l
                     WHERE load_id = (SELECT max(load_id) FROM dq.cleaning_log)))
$$;
REVOKE ALL ON FUNCTION public.api_negotiation() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.api_negotiation() TO anon, authenticated;

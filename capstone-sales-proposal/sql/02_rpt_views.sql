-- Reporting layer: Power BI and the automated report read only from rpt.*
CREATE OR REPLACE VIEW rpt.v_proposal AS
WITH s AS (
  SELECT proposal_id,
         min(list_price_php) AS min_option_php,
         max(list_price_php) AS max_option_php
  FROM stg.price_scenario GROUP BY proposal_id
)
SELECT p.proposal_id,
       p.deal_id,
       c.client_id,
       c.client_name,
       p.proposal_date,
       date_trunc('month', p.proposal_date)::date                       AS proposal_month,
       p.topic, sp.sprint_name, p.level, p.program_type, p.client_type,
       p.location, p.service_level,
       p.location || ' / ' || p.service_level                            AS offer,
       p.expected_students, p.hours, p.sessions,
       p.expected_students * p.hours                                     AS learner_hours,
       p.in_kind,
       ps.list_price_php,
       p.impact_discount, p.further_discount,
       round(ps.list_price_php * p.impact_discount, 2)                   AS impact_discount_php,
       round(ps.list_price_php * (1 - p.impact_discount) * p.further_discount, 2) AS further_discount_php,
       p.total_value_php                                                 AS net_value_php,
       round((ps.list_price_php - p.total_value_php) / ps.list_price_php, 4) AS discount_rate,
       p.shadow_value_php,
       round(p.total_value_php / p.expected_students, 2)                 AS price_per_learner_php,
       round(p.total_value_php / (p.expected_students * p.hours), 2)     AS price_per_learner_hour_php,
       p.rental_cost_php,
       p.total_value_php - p.rental_cost_php                             AS net_of_rental_php,
       s.min_option_php, s.max_option_php,
       round((ps.list_price_php - s.min_option_php)
             / nullif(s.max_option_php - s.min_option_php, 0), 4)        AS scenario_position,
       CASE WHEN p.learners_per_mentor IS NOT NULL
            THEN ceil(p.expected_students::numeric / p.learners_per_mentor)::int END AS mentors_required,
       EXISTS (SELECT 1 FROM dq.exception e
               WHERE e.proposal_id = p.proposal_id AND e.load_id = p.load_id
                 AND e.severity = 'warn')                                AS has_dq_warning,
       p.load_id
FROM stg.proposal p
JOIN stg.deal d            ON d.deal_id = p.deal_id
JOIN stg.client c          ON c.client_id = d.client_id
JOIN stg.sprint sp         ON sp.topic = p.topic
JOIN stg.price_scenario ps ON ps.proposal_id = p.proposal_id
                          AND ps.location = p.location
                          AND ps.service_level = p.service_level
JOIN s                     ON s.proposal_id = p.proposal_id;

CREATE OR REPLACE VIEW rpt.v_price_scenario AS
SELECT ps.proposal_id,
       ps.location, ps.service_level,
       ps.location || ' / ' || ps.service_level                         AS offer,
       ps.list_price_php,
       (ps.location = p.location AND ps.service_level = p.service_level) AS is_selected,
       round(ps.list_price_php * (1 - p.impact_discount) * (1 - p.further_discount), 2) AS net_if_chosen_php,
       ps.list_price_php - sel.list_price_php                           AS delta_vs_selected_php,
       rank() OVER (PARTITION BY ps.proposal_id ORDER BY ps.list_price_php) AS price_rank
FROM stg.price_scenario ps
JOIN stg.proposal p USING (proposal_id)
JOIN stg.price_scenario sel ON sel.proposal_id = p.proposal_id
                           AND sel.location = p.location
                           AND sel.service_level = p.service_level;

CREATE OR REPLACE VIEW rpt.v_proposal_module AS
SELECT m.proposal_id, m.module_no, m.title, m.hours,
       m.activity_pct,
       round(m.hours * m.activity_pct, 2) AS activity_hours
FROM stg.proposal_module m;

CREATE OR REPLACE VIEW rpt.v_client AS
SELECT c.client_id, c.client_name,
       count(*)                       AS proposals,
       sum(v.net_value_php)           AS net_value_php,
       sum(v.shadow_value_php)        AS shadow_value_php,
       string_agg(DISTINCT v.client_type, ', ') AS client_types,
       count(*) >= 2                  AS is_repeat_client
FROM stg.client c
JOIN rpt.v_proposal v USING (client_id)
GROUP BY c.client_id, c.client_name;

CREATE OR REPLACE VIEW rpt.v_monthly_pipeline AS
SELECT proposal_month,
       count(*)                     AS proposals,
       sum(list_price_php)          AS list_value_php,
       sum(impact_discount_php + further_discount_php) AS discount_php,
       sum(net_value_php)           AS net_value_php,
       sum(shadow_value_php)        AS shadow_value_php,
       sum(rental_cost_php)         AS rental_cost_php,
       sum(hours)                   AS hours,
       sum(sessions)                AS sessions,
       sum(learner_hours)           AS learner_hours,
       sum(mentors_required)        AS mentors_required
FROM rpt.v_proposal
GROUP BY proposal_month;

CREATE OR REPLACE VIEW rpt.v_dq_last_load AS
SELECT r.load_id, r.started_at, r.finished_at, r.status, r.rows_read, r.rows_loaded,
       round(r.rows_loaded::numeric / nullif(r.rows_read, 0), 4) AS load_pass_rate,
       e.rule_id, e.severity, count(e.exception_id) AS exceptions
FROM dq.load_run r
LEFT JOIN dq.exception e USING (load_id)
WHERE r.load_id = (SELECT max(load_id) FROM dq.load_run WHERE status = 'succeeded')
GROUP BY r.load_id, r.started_at, r.finished_at, r.status, r.rows_read, r.rows_loaded, e.rule_id, e.severity;

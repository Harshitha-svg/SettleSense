-- Reference schema (PostgreSQL). The app creates these tables automatically with pandas on the
-- first run, so you do NOT need to run this file. It documents the model and adds BI views.
-- Run the views after the first start:  psql "$DATABASE_URL" -f sql/schema.sql   (views only)

-- exceptions: one row per open/resolved reconciliation problem
--   exception_id, settlement_id, merchant_id, merchant_name, category, status, settlement_date,
--   expected_settlement, bank_amount, accounting_net, difference, exception_amount, delay_days,
--   reason_code, likely_reason, anomaly_score, priority_score, priority_label, explanation
-- settlements: one row per merchant/day settlement (matched or not)
-- gateway_transactions, bank_statements, accounting_records, merchants, bank_matches, resolutions

CREATE OR REPLACE VIEW v_daily_reconciliation AS
SELECT s.settlement_date::date AS day,
       COUNT(*)                                          AS settlements,
       SUM(CASE WHEN s.status = 'MATCHED' THEN 1 ELSE 0 END) AS matched,
       ROUND(100.0 * SUM(CASE WHEN s.status = 'MATCHED' THEN 1 ELSE 0 END) / COUNT(*), 2) AS reconciliation_rate,
       SUM(s.expected_settlement)                        AS expected_amount
FROM settlements s GROUP BY 1 ORDER BY 1;

CREATE OR REPLACE VIEW v_merchant_exceptions AS
SELECT merchant_id, merchant_name, category,
       COUNT(*) AS exceptions, SUM(exception_amount) AS amount_at_risk, AVG(priority_score) AS avg_priority
FROM exceptions WHERE status = 'OPEN' AND merchant_id IS NOT NULL
GROUP BY merchant_id, merchant_name, category;

CREATE OR REPLACE VIEW v_priority_queue AS
SELECT exception_id, merchant_name, category, exception_amount, anomaly_score, priority_score, priority_label, likely_reason
FROM exceptions WHERE status = 'OPEN' ORDER BY priority_score DESC;

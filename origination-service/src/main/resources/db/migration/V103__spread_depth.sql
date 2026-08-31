-- R10-C — spreading depth: annualisation of part-year periods + the flow/stock FX split.
--
-- Pure ADD COLUMN over financial_periods. No table rebuild is needed: nothing is being
-- relaxed or retyped, and every new column is either nullable or carries a DDL default
-- (SQLite refuses "ADD COLUMN ... NOT NULL" with no default on a table that already
-- holds rows, and this table holds rows on every existing deployment).
--
-- Why nullable rather than defaulted for the annualisation columns: a period spread
-- before this migration has NO recorded period length. Writing 12 / 1.0 into it would
-- assert something about the statement that nobody verified. Null reads as "not stated"
-- and the service treats it as a full year — exactly what it always did implicitly —
-- while a period spread from now on carries the real length and factor.
--
-- The cash-flow statement lines (CFO_INDIRECT / CFI / CFF / NET_CHANGE_IN_CASH / ...) need
-- NO schema change: they are ordinary derived rows in the existing spread_cells table,
-- distinguished only by their taxonomy_key.

-- Flow-line FX rate (period average when the FX_RATE master expresses one) + its provenance.
-- fx_to_presentation keeps its meaning: the CLOSING rate, applied to balance-sheet stocks.
ALTER TABLE financial_periods ADD COLUMN fx_flow_rate float;
ALTER TABLE financial_periods ADD COLUMN fx_flow_rate_source varchar(24);

-- Period length: the start date completes the span (period_end already exists), so the
-- annualisation factor can be DERIVED from the period rather than asserted by the caller.
ALTER TABLE financial_periods ADD COLUMN period_start varchar(12);
ALTER TABLE financial_periods ADD COLUMN period_months integer;

-- Annualisation, recorded on the spread so a reader can see why a ratio differs from the
-- figure printed on a part-year statement. stub_period is NOT NULL with a DDL default of 0
-- because every existing row is, by construction, a period nobody flagged as a stub.
ALTER TABLE financial_periods ADD COLUMN stub_period boolean DEFAULT 0 NOT NULL;
ALTER TABLE financial_periods ADD COLUMN annualisation_factor float;
ALTER TABLE financial_periods ADD COLUMN annualisation_basis varchar(24);

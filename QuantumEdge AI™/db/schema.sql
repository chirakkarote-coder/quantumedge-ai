-- QuantumEdge AI(TM) v1 schema (spec section 10.2). PAPER TRADING ONLY.
-- Applied automatically by docker compose on first start of the database.
-- v1 writes only event_log; the typed tables are created now so later
-- milestones can project event_log into them without a migration.

CREATE EXTENSION IF NOT EXISTS timescaledb;

-- Append-only event log (every bus message). Hypertable on event_ts.
CREATE TABLE IF NOT EXISTS event_log (
    event_id        TEXT        NOT NULL,
    topic           TEXT        NOT NULL,
    event_ts        TIMESTAMPTZ NOT NULL,
    instrument_id   TEXT,
    correlation_id  TEXT,
    doc             JSONB       NOT NULL,
    PRIMARY KEY (event_id, event_ts)
);
SELECT create_hypertable('event_log', 'event_ts', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS event_log_topic_ts ON event_log (topic, event_ts DESC);

CREATE TABLE IF NOT EXISTS instrument (
    instrument_id         TEXT PRIMARY KEY,
    provider_security_id  TEXT,
    exchange              TEXT,
    segment               TEXT,
    underlying            TEXT,
    type                  TEXT CHECK (type IN ('IDX','FUT','CE','PE')),
    expiry                DATE,
    strike                NUMERIC,
    lot_size              INTEGER,
    tick_size             NUMERIC,
    freeze_qty            INTEGER,
    valid_from            DATE,
    valid_to              DATE
);

CREATE TABLE IF NOT EXISTS cvmd_observation (
    instrument_id  TEXT        NOT NULL,
    exchange_ts    TIMESTAMPTZ NOT NULL,
    ltp NUMERIC, bid NUMERIC, ask NUMERIC, bid_qty BIGINT, ask_qty BIGINT,
    volume BIGINT, oi BIGINT, iv NUMERIC, greeks JSONB,
    provenance TEXT, quality TEXT, coverage NUMERIC, age_ms INTEGER, rule_version TEXT
);
SELECT create_hypertable('cvmd_observation', 'exchange_ts', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS option_chain_snapshot (
    snapshot_id  TEXT        NOT NULL,
    underlying   TEXT,
    expiry       DATE,
    captured_ts  TIMESTAMPTZ NOT NULL,
    rows         JSONB,
    PRIMARY KEY (snapshot_id, captured_ts)
);
SELECT create_hypertable('option_chain_snapshot', 'captured_ts', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS candle (
    instrument_id TEXT NOT NULL, timeframe TEXT NOT NULL,
    start_ts TIMESTAMPTZ NOT NULL, end_ts TIMESTAMPTZ,
    open NUMERIC, high NUMERIC, low NUMERIC, close NUMERIC, volume BIGINT,
    n_obs INTEGER, state TEXT, version INTEGER DEFAULT 1
);
SELECT create_hypertable('candle', 'start_ts', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS feature_value (
    feature_id TEXT, version TEXT, instrument_id TEXT, timeframe TEXT,
    as_of_ts TIMESTAMPTZ NOT NULL, value NUMERIC, evidence_score NUMERIC,
    provenance TEXT, quality TEXT, coverage NUMERIC, status TEXT, input_snapshot_id TEXT
);
SELECT create_hypertable('feature_value', 'as_of_ts', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS regime_state (
    regime_eval_id TEXT, underlying TEXT, as_of_ts TIMESTAMPTZ NOT NULL,
    regime_code SMALLINT CHECK (regime_code BETWEEN 1 AND 20),
    dimensions JSONB, composite_d NUMERIC, confidence NUMERIC, status TEXT,
    supporting JSONB, conflicting JSONB, invalidation JSONB, classifier_version TEXT
);
SELECT create_hypertable('regime_state', 'as_of_ts', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS forecast_vintage (
    forecast_id TEXT, underlying TEXT, vintage_ts TIMESTAMPTZ NOT NULL, horizon TEXT,
    p10 NUMERIC, p25 NUMERIC, p50 NUMERIC, p75 NUMERIC, p90 NUMERIC,
    scenarios JSONB, status TEXT, valid_until TIMESTAMPTZ, model_version TEXT,
    realised_value NUMERIC
);
SELECT create_hypertable('forecast_vintage', 'vintage_ts', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS strategy_candidate (
    candidate_id TEXT PRIMARY KEY, engine_id TEXT, strategy_id TEXT, underlying TEXT,
    direction TEXT, sub_scores JSONB, economics JSONB, gate_results JSONB,
    score NUMERIC, state TEXT, reasons JSONB, created_ts TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS trade_proposal (
    proposal_id TEXT PRIMARY KEY, candidate_id TEXT REFERENCES strategy_candidate,
    legs JSONB, quantity INTEGER, trigger JSONB, entry_limit NUMERIC, stop NUMERIC,
    exit_profile TEXT, max_loss NUMERIC, expected_hold TEXT, invalidation JSONB
);

CREATE TABLE IF NOT EXISTS decision_record (
    decision_id TEXT PRIMARY KEY,
    type TEXT CHECK (type IN ('ENTRY','RISK','SUPERVISOR','EXIT')),
    inputs JSONB, outcome TEXT, reason_codes JSONB, approver TEXT, versions JSONB,
    created_ts TIMESTAMPTZ DEFAULT now()
);
-- Append-only: block updates and deletes.
CREATE OR REPLACE RULE decision_record_no_update AS ON UPDATE TO decision_record DO INSTEAD NOTHING;
CREATE OR REPLACE RULE decision_record_no_delete AS ON DELETE TO decision_record DO INSTEAD NOTHING;

CREATE TABLE IF NOT EXISTS paper_order (
    order_id TEXT PRIMARY KEY, parent_id TEXT, leg INTEGER, side TEXT, qty INTEGER,
    limit_price NUMERIC, quote_snapshot_id TEXT, fill_model_version TEXT,
    created_ts TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS paper_fill (
    fill_id TEXT PRIMARY KEY, order_id TEXT REFERENCES paper_order, price NUMERIC,
    qty INTEGER, fill_ts TIMESTAMPTZ,
    label TEXT NOT NULL DEFAULT 'PAPER_FILL' CHECK (label = 'PAPER_FILL')
);

CREATE TABLE IF NOT EXISTS position (
    position_id TEXT PRIMARY KEY, trade_id TEXT, leg INTEGER, open_qty INTEGER,
    avg_price NUMERIC, stop NUMERIC, ratchet_stage TEXT
);

CREATE TABLE IF NOT EXISTS ratchet_event (
    position_id TEXT, event_ts TIMESTAMPTZ DEFAULT now(), previous_stop NUMERIC,
    new_stop NUMERIC, reference_price NUMERIC, reason TEXT
);

CREATE TABLE IF NOT EXISTS trade (
    trade_id TEXT PRIMARY KEY, status TEXT, gross_pnl NUMERIC, costs JSONB,
    net_pnl NUMERIC, mfe NUMERIC, mae NUMERIC, reconciliation_status TEXT,
    learning_eligibility TEXT
);

CREATE TABLE IF NOT EXISTS model_registry (
    model_id TEXT, version TEXT,
    stage TEXT CHECK (stage IN ('RESEARCH','SHADOW','PAPER_CHAMPION','RETIRED')),
    dataset_version TEXT, validation_report JSONB, approver TEXT,
    PRIMARY KEY (model_id, version)
);

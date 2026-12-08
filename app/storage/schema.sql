-- Source tables imported from the synthetic workbook (Step 1).
-- Money is integer paise; quantities are sellable SKU units; dates are ISO-8601 text.
-- Calling windows are half-open [start, end) minutes since midnight, Asia/Kolkata.

CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE distributors (
    distributor_id TEXT PRIMARY KEY
);

CREATE TABLE retailers (
    retailer_id             TEXT PRIMARY KEY,
    name                    TEXT NOT NULL,
    city                    TEXT NOT NULL,
    state                   TEXT NOT NULL,
    preferred_language      TEXT NOT NULL,
    outlet_type             TEXT NOT NULL,
    segment                 TEXT NOT NULL,
    distributor_id          TEXT NOT NULL REFERENCES distributors(distributor_id),
    contact_id              TEXT NOT NULL UNIQUE,
    est_monthly_sales_paise INTEGER NOT NULL CHECK (est_monthly_sales_paise >= 0)
);
CREATE INDEX ix_retailers_distributor ON retailers(distributor_id);

CREATE TABLE products (
    sku_id              TEXT PRIMARY KEY,
    brand               TEXT NOT NULL,
    product_name        TEXT NOT NULL,
    pack_size           TEXT NOT NULL,
    category            TEXT NOT NULL,
    mrp_paise           INTEGER NOT NULL CHECK (mrp_paise > 0),
    billing_price_paise INTEGER NOT NULL CHECK (billing_price_paise > 0),
    selling_unit        TEXT NOT NULL,
    moq_units           INTEGER NOT NULL CHECK (moq_units >= 1)
);

-- One summary row per retailer-SKU (not a transaction sequence).
CREATE TABLE purchase_history (
    transaction_id    TEXT PRIMARY KEY,
    retailer_id       TEXT NOT NULL REFERENCES retailers(retailer_id),
    sku_id            TEXT NOT NULL REFERENCES products(sku_id),
    order_date        TEXT NOT NULL,
    last_qty          INTEGER NOT NULL CHECK (last_qty >= 0),
    previous_qty      INTEGER NOT NULL CHECK (previous_qty >= 0),
    avg_monthly_qty   INTEGER NOT NULL CHECK (avg_monthly_qty >= 0),
    source_days_since INTEGER NOT NULL CHECK (source_days_since >= 0),
    UNIQUE (retailer_id, sku_id)
);

-- source_units is the immutable workbook snapshot; available_units is the simulated
-- available-to-promise balance that order reservations decrement (never below zero).
CREATE TABLE distributor_inventory (
    distributor_id  TEXT NOT NULL REFERENCES distributors(distributor_id),
    sku_id          TEXT NOT NULL REFERENCES products(sku_id),
    source_units    INTEGER NOT NULL CHECK (source_units >= 0),
    available_units INTEGER NOT NULL CHECK (available_units >= 0),
    source_status   TEXT NOT NULL,
    as_of           TEXT NOT NULL,
    PRIMARY KEY (distributor_id, sku_id)
);

CREATE TABLE retailer_preferences (
    retailer_id               TEXT PRIMARY KEY REFERENCES retailers(retailer_id),
    window_start_min          INTEGER NOT NULL CHECK (window_start_min BETWEEN 0 AND 1440),
    window_end_min            INTEGER NOT NULL CHECK (window_end_min BETWEEN 0 AND 1440),
    purchase_frequency_days   INTEGER NOT NULL CHECK (purchase_frequency_days > 0),
    typical_order_value_paise INTEGER NOT NULL CHECK (typical_order_value_paise >= 0),
    cross_sell_hint           TEXT NOT NULL,
    source_do_not_call        INTEGER NOT NULL CHECK (source_do_not_call IN (0, 1)),
    do_not_call               INTEGER NOT NULL CHECK (do_not_call IN (0, 1)),
    CHECK (window_end_min > window_start_min)
);

CREATE TABLE retailer_brand_preferences (
    retailer_id TEXT NOT NULL REFERENCES retailers(retailer_id),
    brand       TEXT NOT NULL,
    rank        INTEGER NOT NULL CHECK (rank >= 1),
    PRIMARY KEY (retailer_id, brand)
);

CREATE TABLE call_scenarios (
    scenario_id       TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    setup             TEXT NOT NULL,
    expected_behaviour TEXT NOT NULL,
    pass_criteria     TEXT NOT NULL
);

-- Runtime tables (Step 2). Identity is bound server-side; the model never supplies IDs.
CREATE TABLE sessions (
    session_id        TEXT PRIMARY KEY,
    mode              TEXT NOT NULL CHECK (mode IN ('outbound_sales', 'inbound_assistance')),
    role              TEXT NOT NULL CHECK (role IN ('retailer', 'distributor', 'admin')),
    retailer_id       TEXT REFERENCES retailers(retailer_id),
    distributor_id    TEXT REFERENCES distributors(distributor_id),
    language          TEXT NOT NULL,
    identity_verified INTEGER NOT NULL DEFAULT 0 CHECK (identity_verified IN (0, 1)),
    state             TEXT NOT NULL,
    outcome           TEXT,
    callback_id       TEXT REFERENCES callbacks(callback_id),  -- set when fulfilling an agreed callback
    created_at        TEXT NOT NULL,
    closed_at         TEXT,
    CHECK (role != 'retailer' OR retailer_id IS NOT NULL),
    CHECK (role != 'distributor' OR distributor_id IS NOT NULL)
);
CREATE INDEX ix_sessions_retailer ON sessions(retailer_id, created_at);

CREATE TABLE audit_events (
    event_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT REFERENCES sessions(session_id),
    at         TEXT NOT NULL,
    kind       TEXT NOT NULL,          -- e.g. access_denied, identity_verified, session_closed
    action     TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX ix_audit_session ON audit_events(session_id, event_id);

-- Draft carts and orders (Step 3). Every applied edit bumps the draft version and
-- supersedes any outstanding summary; confirmation binds to one finished summary.
CREATE TABLE drafts (
    draft_id   TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    version    INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
    status     TEXT NOT NULL CHECK (status IN ('open', 'committed', 'abandoned')),
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX ux_drafts_one_open_per_session ON drafts(session_id) WHERE status = 'open';

CREATE TABLE draft_lines (
    draft_id TEXT NOT NULL REFERENCES drafts(draft_id),
    sku_id   TEXT NOT NULL REFERENCES products(sku_id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    position INTEGER NOT NULL,
    PRIMARY KEY (draft_id, sku_id)
);

CREATE TABLE summaries (
    utterance_id  TEXT PRIMARY KEY,
    session_id    TEXT NOT NULL REFERENCES sessions(session_id),
    draft_id      TEXT NOT NULL REFERENCES drafts(draft_id),
    cart_version  INTEGER NOT NULL,
    generation    INTEGER NOT NULL,
    lines_json    TEXT NOT NULL,      -- [{sku_id, quantity, unit_price_paise, line_total_paise}]
    total_paise   INTEGER NOT NULL CHECK (total_paise >= 0),
    status        TEXT NOT NULL CHECK (status IN ('playing', 'finished', 'cancelled', 'superseded')),
    created_at    TEXT NOT NULL,
    finished_at   TEXT,
    UNIQUE (session_id, generation)
);

CREATE TABLE orders (
    order_id              TEXT PRIMARY KEY,
    idempotency_key       TEXT NOT NULL UNIQUE,
    session_id            TEXT NOT NULL REFERENCES sessions(session_id),
    retailer_id           TEXT NOT NULL REFERENCES retailers(retailer_id),
    distributor_id        TEXT NOT NULL REFERENCES distributors(distributor_id),
    draft_id              TEXT NOT NULL UNIQUE REFERENCES drafts(draft_id),
    cart_version          INTEGER NOT NULL,
    summary_utterance_id  TEXT NOT NULL REFERENCES summaries(utterance_id),
    total_paise           INTEGER NOT NULL CHECK (total_paise > 0),
    status                TEXT NOT NULL CHECK (status IN ('captured')),
    assent_text           TEXT NOT NULL,
    confirmed_at          TEXT NOT NULL
);
CREATE INDEX ix_orders_retailer ON orders(retailer_id, confirmed_at);

CREATE TABLE order_lines (
    order_id         TEXT NOT NULL REFERENCES orders(order_id),
    sku_id           TEXT NOT NULL REFERENCES products(sku_id),
    quantity         INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_paise INTEGER NOT NULL CHECK (unit_price_paise > 0),
    line_total_paise INTEGER NOT NULL CHECK (line_total_paise > 0),
    PRIMARY KEY (order_id, sku_id)
);

-- Transactional outbox for the simulated distributor integration: written in the same
-- transaction as the order, so the exported record can never disagree with the order.
CREATE TABLE distributor_outbox (
    order_id       TEXT PRIMARY KEY REFERENCES orders(order_id),
    distributor_id TEXT NOT NULL REFERENCES distributors(distributor_id),
    payload_json   TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    exported_at    TEXT
);

-- Call outcomes (Step 4). Timestamps are IST ISO-8601 from the simulation clock.
CREATE TABLE callbacks (
    callback_id          TEXT PRIMARY KEY,
    retailer_id          TEXT NOT NULL REFERENCES retailers(retailer_id),
    source_session_id    TEXT NOT NULL REFERENCES sessions(session_id),
    scheduled_at         TEXT NOT NULL,
    note                 TEXT NOT NULL DEFAULT '',
    status               TEXT NOT NULL CHECK (status IN ('pending', 'completed', 'cancelled', 'superseded')),
    created_at           TEXT NOT NULL,
    fulfilled_session_id TEXT REFERENCES sessions(session_id)
);
CREATE UNIQUE INDEX ux_callbacks_one_pending ON callbacks(retailer_id) WHERE status = 'pending';

CREATE TABLE complaints (
    complaint_id     TEXT PRIMARY KEY,                -- simulated ticket, e.g. CMP-0001
    retailer_id      TEXT NOT NULL REFERENCES retailers(retailer_id),
    session_id       TEXT NOT NULL REFERENCES sessions(session_id),
    category         TEXT NOT NULL,
    description      TEXT NOT NULL,
    related_order_id TEXT REFERENCES orders(order_id),
    status           TEXT NOT NULL CHECK (status IN ('open', 'resolved')),
    created_at       TEXT NOT NULL
);

CREATE TABLE escalations (
    escalation_id TEXT PRIMARY KEY,                   -- simulated ticket, e.g. ESC-0001
    retailer_id   TEXT NOT NULL REFERENCES retailers(retailer_id),
    session_id    TEXT NOT NULL REFERENCES sessions(session_id),
    reason        TEXT NOT NULL,
    summary       TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('open', 'closed')),
    created_at    TEXT NOT NULL
);

CREATE TABLE insights (
    insight_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    retailer_id TEXT NOT NULL REFERENCES retailers(retailer_id),
    session_id  TEXT NOT NULL REFERENCES sessions(session_id),
    kind        TEXT NOT NULL,
    sku_id      TEXT REFERENCES products(sku_id),
    text        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

-- Recommendation feedback (Step 5): drives the 30-day same-SKU rejection cooldown.
CREATE TABLE recommendation_events (
    event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    retailer_id TEXT NOT NULL REFERENCES retailers(retailer_id),
    session_id  TEXT NOT NULL REFERENCES sessions(session_id),
    sku_id      TEXT NOT NULL REFERENCES products(sku_id),
    kind        TEXT NOT NULL CHECK (kind IN ('offered', 'accepted', 'rejected')),
    at          TEXT NOT NULL
);
CREATE INDEX ix_reco_events ON recommendation_events(retailer_id, sku_id, kind, at);

-- Conversation transcript (Step 6): text only, synthetic records; no audio is stored.
CREATE TABLE conversation_turns (
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    seq        INTEGER NOT NULL,
    speaker    TEXT NOT NULL CHECK (speaker IN ('retailer', 'agent', 'system')),
    text       TEXT NOT NULL,
    meta_json  TEXT NOT NULL DEFAULT '{}',
    at         TEXT NOT NULL,
    PRIMARY KEY (session_id, seq)
);

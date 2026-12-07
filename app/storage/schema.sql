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

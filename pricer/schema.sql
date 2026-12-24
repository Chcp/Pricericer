-- Pricer database schema (SQLite). See README "Data model".
-- Catalogue (what a card IS) is kept apart from listings and observations
-- (what a site SAYS about it). Prices are stored in native currency.

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS card_set (
    game        TEXT NOT NULL,             -- 'mtg' | 'fab'
    set_code    TEXT NOT NULL,             -- lower case for mtg (Scryfall), upper case for fab
    name        TEXT NOT NULL,
    name_norm   TEXT NOT NULL,
    set_type    TEXT,
    parent_code TEXT,
    released_at TEXT,
    PRIMARY KEY (game, set_code)
);
CREATE INDEX IF NOT EXISTS card_set_name ON card_set (game, name_norm);

-- One row per card printing, both games.
-- mtg: printing_id = 'mtg:<scryfall id>'; fab: 'fab:<fab-cube printing unique_id>'
CREATE TABLE IF NOT EXISTS printing (
    printing_id      TEXT PRIMARY KEY,
    game             TEXT NOT NULL,
    set_code         TEXT NOT NULL,
    collector_number TEXT,
    name             TEXT NOT NULL,
    name_norm        TEXT NOT NULL,        -- full name, normalised
    front_norm       TEXT NOT NULL,        -- first face name, normalised (equals name_norm for single-faced)
    flavor_name      TEXT,
    lang             TEXT NOT NULL DEFAULT 'en',
    rarity           TEXT,
    released_at      TEXT,
    variant_tags     TEXT NOT NULL DEFAULT '',   -- space separated canonical tags, see pricer/match/variants.py
    finishes         TEXT NOT NULL,              -- space separated: nonfoil foil etched | standard rainbow cold gold_cold
    edition          TEXT,                       -- fab: alpha first unlimited none
    pitch            TEXT,                       -- fab: 1 2 3 or ''
    oracle_id        TEXT,                       -- mtg oracle id / fab card unique_id
    tcgplayer_id     TEXT,
    tcgplayer_etched_id TEXT,
    cardmarket_id    TEXT,
    image_url        TEXT,
    multiverse_ids   TEXT                        -- mtg: Wizards' Gatherer ids, space separated (one per face); NULL if none
);
CREATE INDEX IF NOT EXISTS printing_set_name   ON printing (game, set_code, name_norm);
CREATE INDEX IF NOT EXISTS printing_set_front  ON printing (game, set_code, front_norm);
CREATE INDEX IF NOT EXISTS printing_set_number ON printing (game, set_code, collector_number);
CREATE INDEX IF NOT EXISTS printing_number     ON printing (game, collector_number);
CREATE INDEX IF NOT EXISTS printing_name       ON printing (game, name_norm);
CREATE INDEX IF NOT EXISTS printing_front      ON printing (game, front_norm);

-- Printing x finish. mtg: 'mtg:<scryfall id>:<finish>'; fab: 'fab:<printing unique_id>' (finish is part of a FaB printing).
CREATE TABLE IF NOT EXISTS sku (
    sku_id         TEXT PRIMARY KEY,
    printing_id    TEXT NOT NULL REFERENCES printing (printing_id),
    game           TEXT NOT NULL,
    finish         TEXT NOT NULL,
    in_catalogue   INTEGER NOT NULL DEFAULT 1,   -- 0 = finish a site sells that the catalogue does not list
    UNIQUE (printing_id, finish)
);

CREATE TABLE IF NOT EXISTS site (
    site_id           TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    country           TEXT NOT NULL DEFAULT 'AU',
    currency          TEXT NOT NULL DEFAULT 'AUD',
    platform          TEXT,
    url               TEXT,
    gst_included      INTEGER,
    credit_multiplier REAL,
    login_required    INTEGER,
    is_market_anchor  INTEGER NOT NULL DEFAULT 0,  -- overseas reference prices, never "cheapest"
    notes             TEXT
);

-- A site's own product, as the site describes it.
CREATE TABLE IF NOT EXISTS listing (
    listing_id           INTEGER PRIMARY KEY,
    site_id              TEXT NOT NULL REFERENCES site (site_id),
    game                 TEXT NOT NULL,
    site_key             TEXT NOT NULL,    -- site product id, or a stable key built from the raw fields
    site_product_id      TEXT,
    url                  TEXT,
    raw_title            TEXT NOT NULL,
    raw_set              TEXT,
    raw_set_code         TEXT,
    raw_variant          TEXT,
    raw_collector_number TEXT,
    raw_finish           TEXT,
    raw_rarity           TEXT,
    raw_json             TEXT,
    first_seen           TEXT NOT NULL,
    last_seen            TEXT NOT NULL,
    raw_multiverse_id    TEXT,             -- if the site gives one: checked before any other measure
    UNIQUE (site_id, game, site_key)
);

-- Listing -> SKU link with method and confidence. reviewed = 1 means a person decided; the matcher never overwrites it.
CREATE TABLE IF NOT EXISTS listing_match (
    listing_id  INTEGER PRIMARY KEY REFERENCES listing (listing_id),
    sku_id      TEXT REFERENCES sku (sku_id),
    status      TEXT NOT NULL,      -- matched | review | unmatched
    method      TEXT,               -- multiverse_id | set+number | set+flavor_name | set+name+variant | set+name | fuzzy | manual
    confidence  REAL NOT NULL DEFAULT 0,
    reason      TEXT,
    candidates  INTEGER,
    reviewed    INTEGER NOT NULL DEFAULT 0,
    matched_at  TEXT NOT NULL,
    matcher_version TEXT
);
CREATE INDEX IF NOT EXISTS listing_match_sku ON listing_match (sku_id);
CREATE INDEX IF NOT EXISTS listing_match_status ON listing_match (status);

-- Append-only, change-only price history. A new row is written only when price or qty changes;
-- otherwise last_seen moves forward.
CREATE TABLE IF NOT EXISTS observation (
    obs_id     INTEGER PRIMARY KEY,
    listing_id INTEGER NOT NULL REFERENCES listing (listing_id),
    side       TEXT NOT NULL CHECK (side IN ('sell', 'buy_cash', 'buy_credit')),
    condition  TEXT NOT NULL DEFAULT 'NM',
    language   TEXT NOT NULL DEFAULT 'en',
    price      REAL,
    currency   TEXT NOT NULL,
    qty        INTEGER,            -- sell: stock on hand; buy: how many the store will buy at this price (0 = not buying)
    first_seen TEXT NOT NULL,
    last_seen  TEXT NOT NULL,
    run_id     INTEGER REFERENCES scrape_run (run_id)
);
CREATE INDEX IF NOT EXISTS observation_current ON observation (listing_id, side, condition, language, obs_id);

CREATE TABLE IF NOT EXISTS fx_rate (
    date     TEXT NOT NULL,
    currency TEXT NOT NULL,
    aud_rate REAL NOT NULL,       -- AUD per 1 unit of currency
    source   TEXT,
    PRIMARY KEY (date, currency)
);

CREATE TABLE IF NOT EXISTS my_inventory (
    inv_id          INTEGER PRIMARY KEY,
    sku_id          TEXT REFERENCES sku (sku_id),
    game            TEXT NOT NULL,
    raw_title       TEXT NOT NULL,
    raw_printing    TEXT,
    raw_set_code    TEXT,
    raw_finish      TEXT,
    condition       TEXT NOT NULL DEFAULT 'NM',
    qty             INTEGER NOT NULL DEFAULT 1,
    cost_basis      REAL,
    listed_price    REAL,
    listed_currency TEXT,
    listed_where    TEXT,
    source          TEXT,
    notes           TEXT,
    UNIQUE (source, raw_title, raw_printing, raw_set_code, raw_finish, condition)
);

CREATE TABLE IF NOT EXISTS scrape_run (
    run_id         INTEGER PRIMARY KEY,
    site_id        TEXT,
    kind           TEXT NOT NULL,     -- import | scrape | catalogue
    source         TEXT,
    started_at     TEXT NOT NULL,
    finished_at    TEXT,
    rows_seen      INTEGER DEFAULT 0,
    rows_new       INTEGER DEFAULT 0,
    rows_changed   INTEGER DEFAULT 0,
    rows_unchanged INTEGER DEFAULT 0,
    errors         INTEGER DEFAULT 0,
    status         TEXT NOT NULL DEFAULT 'running',
    notes          TEXT
);

-- Site set codes that differ from the catalogue's. site_id '*' applies to every site.
CREATE TABLE IF NOT EXISTS set_alias (
    site_id       TEXT NOT NULL,
    game          TEXT NOT NULL,
    site_set_code TEXT NOT NULL,
    set_code      TEXT NOT NULL,
    PRIMARY KEY (site_id, game, site_set_code)
);

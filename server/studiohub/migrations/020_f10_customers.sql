-- F10: the account's customers, one sign-in across Members, Groups, Bookings and gated Pages
-- (design §12.2). The tables are studioapps.customers' own (its SCHEMA, as of 0.6.0); `realm` is
-- the account's id. Customers are never staff: their own tables, sessions and cookie.

CREATE TABLE customers (
    id              TEXT PRIMARY KEY,
    realm           TEXT NOT NULL DEFAULT '',        -- '' standalone; the account's id in a hub
    email           TEXT NOT NULL,
    name            TEXT NOT NULL DEFAULT '',
    password_hash   TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'blocked')),
    contact_id      TEXT NOT NULL DEFAULT '',        -- Contact's id for them, once known
    created_at      TEXT NOT NULL,
    last_sign_in_at TEXT,
    UNIQUE (realm, email)
);
CREATE TABLE customer_sessions (
    token_hash   TEXT PRIMARY KEY,
    customer_id  TEXT NOT NULL REFERENCES customers (id) ON DELETE CASCADE,
    csrf_token   TEXT NOT NULL,
    user_agent   TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);
CREATE INDEX customer_sessions_by_customer ON customer_sessions (customer_id);
CREATE TABLE customer_links (
    token_hash TEXT PRIMARY KEY,
    realm      TEXT NOT NULL DEFAULT '',
    email      TEXT NOT NULL,
    name       TEXT NOT NULL DEFAULT '',
    next       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at    TEXT
);
CREATE TABLE customer_factors (
    id            TEXT PRIMARY KEY,
    customer_id   TEXT NOT NULL REFERENCES customers (id) ON DELETE CASCADE,
    name          TEXT NOT NULL DEFAULT '',
    credential_id TEXT NOT NULL UNIQUE,
    public_key    TEXT NOT NULL,
    sign_count    INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    last_used_at  TEXT
);

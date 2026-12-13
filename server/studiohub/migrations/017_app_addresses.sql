-- App addresses (README "App addresses"): a host name of the business's own that serves some of an
-- app's public pages, like members.swanriveryoga.com for Members' member area.
CREATE TABLE app_addresses (
    id          TEXT PRIMARY KEY,
    account_id  TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    app_id      TEXT NOT NULL REFERENCES apps (id) ON DELETE CASCADE,
    name        TEXT NOT NULL,          -- which of the app's declared addresses
    host        TEXT NOT NULL UNIQUE,
    -- waiting: for the DNS record; certificate: Caddy serves it and is getting the certificate;
    -- live: it answers securely; problem: see detail.
    status      TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'certificate', 'live', 'problem')),
    detail      TEXT NOT NULL DEFAULT '',
    checked_at  TEXT,
    live_at     TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (account_id, app_id, name)
);

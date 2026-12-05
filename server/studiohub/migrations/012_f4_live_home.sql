-- Iteration F4 (StudioHub-Functional-Iterations.md): the live Home screen (design §7).

-- Each app's figures for each account, fetched every 10 minutes, and when Home opens if older
-- than 2. A failed fetch leaves `data` empty, so the tile shows no figures rather than old ones.
CREATE TABLE app_stats (
    account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    app_id     TEXT NOT NULL REFERENCES apps (id) ON DELETE CASCADE,
    data       TEXT NOT NULL DEFAULT '{}',   -- {stat id: {value, text}}
    error      TEXT NOT NULL DEFAULT '',
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (account_id, app_id)
);

-- What each app says needs a person's attention, kept 2 minutes (the left panel asks every minute).
CREATE TABLE app_attention (
    user_id    TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    app_id     TEXT NOT NULL REFERENCES apps (id) ON DELETE CASCADE,
    items      TEXT NOT NULL DEFAULT '[]',
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (user_id, app_id)
);

-- Needs-attention items a person put aside for a day. One comes back sooner if its count goes up.
CREATE TABLE dismissed_attention (
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    key     TEXT NOT NULL,
    count   INTEGER NOT NULL DEFAULT 0,
    until   TEXT NOT NULL,
    PRIMARY KEY (user_id, key)
);

-- Which figures a person chose for each app's tile (up to two). No row: the first two allowed.
CREATE TABLE home_tiles (
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    app_id  TEXT NOT NULL REFERENCES apps (id) ON DELETE CASCADE,
    stats   TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (user_id, app_id)
);

-- Recent activity: an event's link to its record, and the feed read by account and time.
ALTER TABLE events ADD COLUMN link TEXT NOT NULL DEFAULT '';
CREATE INDEX events_feed ON events (account_id, received_at) WHERE feed_text != '';

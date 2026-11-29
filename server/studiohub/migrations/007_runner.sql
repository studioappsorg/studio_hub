-- 007: the runner, which installs, updates and removes apps on this server.

CREATE TABLE installs (
    id          TEXT PRIMARY KEY,
    type        TEXT NOT NULL CHECK (type IN ('install_app', 'update_app', 'remove_app', 'update_hub', 'reload_routes')),
    slug        TEXT NOT NULL DEFAULT '',
    image       TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'done', 'failed')),
    log         TEXT NOT NULL DEFAULT '',     -- what happened, step by step, for the owner to read
    requested_by TEXT,
    created_at  TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX installs_by_time ON installs (created_at);

ALTER TABLE apps ADD COLUMN image TEXT NOT NULL DEFAULT '';           -- registry/name@sha256:… now running
ALTER TABLE apps ADD COLUMN previous_image TEXT NOT NULL DEFAULT '';  -- what to roll back to
ALTER TABLE apps ADD COLUMN container TEXT NOT NULL DEFAULT '';       -- the running container's name

-- Small facts about this server the runner keeps, such as where Caddy reaches the hub after
-- the hub has updated itself.
CREATE TABLE server_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

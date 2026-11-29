-- 004: keeping apps in step with the hub.

-- Work the hub does for apps: tell one about a user change, provision an account, ask it to resync.
CREATE TABLE jobs (
    id              TEXT PRIMARY KEY,
    type            TEXT NOT NULL,     -- put_user, delete_user, revoke_sessions, provision, deprovision, sync
    app_id          TEXT NOT NULL REFERENCES apps (id) ON DELETE CASCADE,
    account_id      TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    user_id         TEXT,              -- not a foreign key: a delete_user job outlives its user
    payload         TEXT NOT NULL DEFAULT '{}',
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT NOT NULL,
    last_error      TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    finished_at     TEXT
);
CREATE INDEX jobs_due ON jobs (status, next_attempt_at);

-- What apps tell the hub: a new version, a migration result, an error.
CREATE TABLE events (
    id          TEXT PRIMARY KEY,
    app_id      TEXT NOT NULL REFERENCES apps (id) ON DELETE CASCADE,
    account_id  TEXT REFERENCES accounts (id) ON DELETE CASCADE,
    type        TEXT NOT NULL,
    payload     TEXT NOT NULL DEFAULT '{}',
    received_at TEXT NOT NULL
);
CREATE INDEX events_by_app ON events (app_id, received_at);

-- Goes up whenever anything an app keeps about the account's people changes, so an app's
-- hourly check can be answered with "no change".
ALTER TABLE accounts ADD COLUMN sync_version INTEGER NOT NULL DEFAULT 1;

-- The credential an app install uses to call the hub's API. Only its SHA-256 is kept.
ALTER TABLE apps ADD COLUMN credential_hash TEXT NOT NULL DEFAULT '';

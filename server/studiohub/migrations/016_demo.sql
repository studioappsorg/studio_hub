-- Demo accounts (README "Demo accounts"): the Demo module fills every app with a sample business.
-- demo_notice: what the bar shows on a demo account ("" when it isn't one).
ALTER TABLE accounts ADD COLUMN demo_notice TEXT NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN demo_at TEXT;
-- People the Demo module made: their password is published, so they can't change it.
ALTER TABLE users ADD COLUMN demo INTEGER NOT NULL DEFAULT 0;

CREATE TABLE demo_runs (
    id          TEXT PRIMARY KEY,
    account_id  TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    app_id      TEXT REFERENCES apps (id) ON DELETE SET NULL,   -- the Demo module that asked
    kind        TEXT NOT NULL CHECK (kind IN ('load', 'reset')),
    status      TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'partial', 'failed')),
    request     TEXT NOT NULL,          -- what to load, as JSON; cleared once run (it holds passwords)
    result      TEXT NOT NULL DEFAULT '{}',
    error       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    started_at  TEXT,
    finished_at TEXT
);
CREATE INDEX demo_runs_by_account ON demo_runs (account_id, created_at);
CREATE INDEX demo_runs_due ON demo_runs (status, created_at);

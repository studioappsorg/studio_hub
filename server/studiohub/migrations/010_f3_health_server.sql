-- Iteration F3 (StudioHub-Functional-Iterations.md): app health, server backups, and server
-- settings kept by the hub instead of only in environment variables (design §8, §9).

-- The latest health check of each installed app.
CREATE TABLE app_health (
    app_id          TEXT PRIMARY KEY REFERENCES apps (id) ON DELETE CASCADE,
    status          TEXT NOT NULL DEFAULT 'unknown'
                    CHECK (status IN ('unknown', 'running', 'not_responding', 'updating', 'stopped')),
    checks          TEXT NOT NULL DEFAULT '[]',   -- what the app reported: [{id, status, detail}]
    container       TEXT NOT NULL DEFAULT '{}',   -- Docker's view: state, restarts, memory, cpu
    last_error      TEXT NOT NULL DEFAULT '',
    checked_at      TEXT,
    failures_in_row INTEGER NOT NULL DEFAULT 0,
    down_since      TEXT,                         -- the first failed check of this outage
    emailed_at      TEXT                          -- the "down for 15 minutes" email for this outage
);

-- Checks per app per day, for 7-day uptime. Kept 30 days.
CREATE TABLE app_uptime (
    app_id TEXT NOT NULL REFERENCES apps (id) ON DELETE CASCADE,
    day    TEXT NOT NULL,                         -- YYYY-MM-DD, UTC
    checks INTEGER NOT NULL DEFAULT 0,
    ok     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (app_id, day)
);

-- Backups of what isn't any one account's: the apps' install-wide folders (/data/_apps/) and
-- StudioHub's own (/data/_hub/, without the backups themselves).
CREATE TABLE server_backups (
    id         TEXT PRIMARY KEY,
    kind       TEXT NOT NULL CHECK (kind IN ('scheduled', 'manual')),
    path       TEXT NOT NULL,
    bytes      INTEGER NOT NULL DEFAULT 0,
    offsite    TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

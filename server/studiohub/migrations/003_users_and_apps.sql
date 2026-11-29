-- 003: apps, which accounts use them, who may open them, and one-time links.

-- Studio apps this install knows about. Registered by hand until the runner installs them (iteration 10).
CREATE TABLE apps (
    id         TEXT PRIMARY KEY,
    slug       TEXT NOT NULL UNIQUE,        -- 'mail'; also the path the app is served at (/mail)
    name       TEXT NOT NULL,               -- 'MailStudio'
    version    TEXT NOT NULL DEFAULT '',
    manifest   TEXT NOT NULL,               -- the app's manifest, as JSON
    upstream   TEXT NOT NULL DEFAULT '',    -- where the gateway sends requests, e.g. http://mail:8080
    status     TEXT NOT NULL DEFAULT 'installed' CHECK (status IN ('installed', 'disabled')),
    created_at TEXT NOT NULL
);

-- Which apps each account uses. On hosted, one shared install serves many accounts.
CREATE TABLE account_apps (
    account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    app_id     TEXT NOT NULL REFERENCES apps (id) ON DELETE CASCADE,
    enabled_at TEXT NOT NULL,
    PRIMARY KEY (account_id, app_id)
);

-- Who may open which app, and their role in it (one of the app manifest's roles). No row, no access.
CREATE TABLE grants (
    user_id    TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    app_id     TEXT NOT NULL REFERENCES apps (id) ON DELETE CASCADE,
    role       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, app_id)
);
CREATE INDEX grants_by_app ON grants (app_id);

-- One-time links: invites and password resets. Only the token's SHA-256 is stored.
CREATE TABLE tokens (
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    purpose    TEXT NOT NULL CHECK (purpose IN ('invite', 'reset')),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at    TEXT
);
CREATE INDEX tokens_by_user ON tokens (user_id);

-- "I can't get into my email": a request an owner or admin approves by handing over a reset link.
CREATE TABLE recovery_requests (
    id           TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    requested_at TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'declined')),
    decided_by   TEXT REFERENCES users (id) ON DELETE SET NULL,
    decided_at   TEXT
);
CREATE INDEX recovery_by_user ON recovery_requests (user_id);

-- 002: accounts, the people in them, their account roles, and sign-in sessions.

CREATE TABLE accounts (
    id           TEXT PRIMARY KEY,
    username     TEXT NOT NULL UNIQUE,   -- subdomain and data folder name: see usernames.py
    display_name TEXT NOT NULL,
    plan         TEXT NOT NULL DEFAULT 'self-hosted',
    status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'deleting')),
    created_at   TEXT NOT NULL
);

CREATE TABLE users (
    id            TEXT PRIMARY KEY,
    account_id    TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    email         TEXT NOT NULL,          -- normalised to lower case
    name          TEXT NOT NULL DEFAULT '',
    password_hash TEXT,                   -- scrypt$<n>$<r>$<p>$<salt>$<hash>; NULL until an invite is accepted
    status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('invited', 'active', 'suspended')),
    created_at    TEXT NOT NULL,
    last_login_at TEXT,
    UNIQUE (account_id, email)
);

-- One row per user: what they may do in the account itself (not in the apps).
CREATE TABLE account_roles (
    user_id TEXT PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    role    TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'member'))
);

-- The session cookie holds a random token; only its SHA-256 is stored here.
CREATE TABLE sessions (
    token_hash   TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    account_id   TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    csrf_token   TEXT NOT NULL,          -- sent back by the web app on every change
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,          -- moves forward while the session is in use
    last_seen_at TEXT NOT NULL,
    ip           TEXT NOT NULL DEFAULT '',
    user_agent   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX sessions_by_user ON sessions (user_id);
CREATE INDEX sessions_by_expiry ON sessions (expires_at);

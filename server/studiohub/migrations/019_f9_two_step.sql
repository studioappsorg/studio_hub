-- F9: two-step sign-in and passkeys (design §10.2). Codes and secrets come from
-- studioapps.auth; only hashes of recovery codes and login tokens are kept.

CREATE TABLE mfa_factors (
    id            TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    kind          TEXT NOT NULL CHECK (kind IN ('totp', 'passkey')),
    name          TEXT NOT NULL DEFAULT '',
    secret        TEXT NOT NULL DEFAULT '',      -- totp: the base32 secret
    last_step     INTEGER,                       -- totp: the last code's time step, so it can't be used again
    credential_id TEXT UNIQUE,                   -- passkey: base64url
    public_key    TEXT NOT NULL DEFAULT '',      -- passkey: base64url COSE key
    sign_count    INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    last_used_at  TEXT
);
CREATE INDEX mfa_factors_by_user ON mfa_factors (user_id);

CREATE TABLE recovery_codes (
    user_id    TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    code_hash  TEXT NOT NULL,
    created_at TEXT NOT NULL,
    used_at    TEXT,
    PRIMARY KEY (user_id, code_hash)
);

-- A sign-in half done: the password is right and a second step (or setting one up) is next;
-- or a passkey ceremony waiting for the browser's answer. Lives 10 minutes.
CREATE TABLE login_steps (
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT REFERENCES users (id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    purpose    TEXT NOT NULL CHECK (purpose IN ('second', 'set_up', 'passkey_sign_in', 'add')),
    secret     TEXT NOT NULL DEFAULT '',      -- a new authenticator secret waiting for its first code
    challenge  TEXT NOT NULL DEFAULT '',      -- a passkey ceremony's challenge
    attempts   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

ALTER TABLE accounts ADD COLUMN mfa_policy TEXT NOT NULL DEFAULT 'optional'
    CHECK (mfa_policy IN ('optional', 'admins', 'everyone'));

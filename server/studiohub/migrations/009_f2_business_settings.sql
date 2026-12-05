-- Iteration F2 (StudioHub-Functional-Iterations.md): the business's details, held once by the
-- hub and sent to every app that uses them (design §5), and one way for app emails to go out.

-- One row per section the account has filled in. Sections never set aren't sent to apps, so
-- the apps keep their own values for those.
CREATE TABLE account_settings (
    account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    section    TEXT NOT NULL,       -- profile, branding, regional, tax, sending, website, roles
    value      TEXT NOT NULL,       -- the section as JSON (studioapps.settings)
    updated_at TEXT NOT NULL,
    updated_by TEXT,                -- user id; not a foreign key, the setting outlives them
    PRIMARY KEY (account_id, section)
);

-- Bumped on every change, like sync_version for people. Apps pull with the last one they saw.
ALTER TABLE accounts ADD COLUMN settings_version INTEGER NOT NULL DEFAULT 0;

-- Which areas admins may change (design §3.5). No row: the default, which is yes except for
-- sending and tax.
CREATE TABLE settings_admin_areas (
    account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    section    TEXT NOT NULL,
    admins     INTEGER NOT NULL CHECK (admins IN (0, 1)),
    PRIMARY KEY (account_id, section)
);

-- An app's own values, asked for when it's turned on for the account (design §5.4), waiting
-- for the owner to use them or not. Nothing is applied until they confirm.
CREATE TABLE settings_offers (
    id          TEXT PRIMARY KEY,
    account_id  TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    app_id      TEXT NOT NULL REFERENCES apps (id) ON DELETE CASCADE,
    value       TEXT NOT NULL,      -- {section: value}
    status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'used', 'dismissed')),
    received_at TEXT NOT NULL,
    decided_at  TEXT,
    decided_by  TEXT
);
CREATE INDEX settings_offers_open ON settings_offers (account_id, status);

-- An app that sends with its own setup rather than through the hub (design §5.3).
ALTER TABLE account_apps ADD COLUMN own_sending INTEGER NOT NULL DEFAULT 0;

-- Every email apps asked the hub to send, and what happened. Kept for 90 days.
CREATE TABLE mail_log (
    id              TEXT PRIMARY KEY,
    account_id      TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    app_id          TEXT REFERENCES apps (id) ON DELETE SET NULL,   -- NULL: the hub's own (a test)
    to_addr         TEXT NOT NULL,
    subject         TEXT NOT NULL,
    message         TEXT NOT NULL,  -- the studioapps.mail Message as JSON; cleared once sent
    via             TEXT NOT NULL DEFAULT '' CHECK (via IN ('', 'notifications', 'account', 'server')),
    status          TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'sent', 'failed')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT NOT NULL,
    last_error      TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    sent_at         TEXT,
    dismissed_at    TEXT            -- a failure the owner has seen and cleared from Needs attention
);
CREATE INDEX mail_log_due ON mail_log (status, next_attempt_at);
CREATE INDEX mail_log_by_account ON mail_log (account_id, created_at);

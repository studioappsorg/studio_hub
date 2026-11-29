-- 006: backups of each account's app data, and deleting an account after a grace period.

CREATE TABLE backups (
    id         TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    kind       TEXT NOT NULL CHECK (kind IN ('scheduled', 'manual', 'before-restore')),
    path       TEXT NOT NULL,        -- relative to _hub/backups/
    bytes      INTEGER NOT NULL DEFAULT 0,
    offsite    TEXT NOT NULL DEFAULT '',  -- what the off-site command said, if one is set
    created_at TEXT NOT NULL
);
CREATE INDEX backups_by_account ON backups (account_id, created_at);

ALTER TABLE accounts ADD COLUMN delete_after TEXT;  -- set when the owner asks to delete the account

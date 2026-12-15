-- F10: "Bring in existing contacts" (design §12.1): a run that asks each app for its people
-- (`people.list`) and adds or updates them in Contact (`contact.upsert`).

CREATE TABLE contact_imports (
    id          TEXT PRIMARY KEY,
    account_id  TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    status      TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed')),
    started_by  TEXT REFERENCES users (id) ON DELETE SET NULL,
    counts      TEXT NOT NULL DEFAULT '{}',    -- {app slug: {"people": n, "added": n, "updated": n}}
    problems    TEXT NOT NULL DEFAULT '[]',    -- in words
    started_at  TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX contact_imports_by_account ON contact_imports (account_id, started_at);

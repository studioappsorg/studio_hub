-- Iteration F1 (StudioHub-Functional-Iterations.md): History, signed-in devices, contract 2
-- events, and the account role "member" renamed "user" (design §3.7).

-- The account role "member" is now "user". SQLite can't change a CHECK constraint, so the
-- table is rebuilt; nothing references it.
CREATE TABLE account_roles_new (
    user_id TEXT PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    role    TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'user'))
);
INSERT INTO account_roles_new (user_id, role)
    SELECT user_id, CASE role WHEN 'member' THEN 'user' ELSE role END FROM account_roles;
DROP TABLE account_roles;
ALTER TABLE account_roles_new RENAME TO account_roles;

-- Every change made in the hub, for the History screen. Kept for a year.
CREATE TABLE audit (
    id          TEXT PRIMARY KEY,
    account_id  TEXT REFERENCES accounts (id) ON DELETE CASCADE,   -- NULL: the whole install
    at          TEXT NOT NULL,
    actor_type  TEXT NOT NULL CHECK (actor_type IN ('user', 'support', 'app', 'system', 'automation')),
    actor_id    TEXT,               -- not a foreign key: History outlives the people in it
    actor_name  TEXT NOT NULL DEFAULT '',
    kind        TEXT NOT NULL,      -- sign-in, people, access, apps, backups, settings, security, account
    action      TEXT NOT NULL,      -- e.g. user.invited
    summary     TEXT NOT NULL,      -- in plain words, written at the time
    target_type TEXT NOT NULL DEFAULT '',
    target_id   TEXT NOT NULL DEFAULT '',
    details     TEXT NOT NULL DEFAULT '{}',
    ip          TEXT NOT NULL DEFAULT '',
    user_agent  TEXT NOT NULL DEFAULT ''
);
CREATE INDEX audit_by_account ON audit (account_id, at);
CREATE INDEX audit_by_actor ON audit (actor_id, at);

-- Sessions get an id people can see and end, separate from the cookie's hash.
ALTER TABLE sessions ADD COLUMN id TEXT;
UPDATE sessions SET id = 'ses_' || lower(hex(randomblob(10))) WHERE id IS NULL;
CREATE UNIQUE INDEX sessions_by_id ON sessions (id);

-- Devices each person has signed in from, so a new one can be pointed out by email.
CREATE TABLE known_devices (
    user_id    TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    device     TEXT NOT NULL,       -- "Chrome on Mac"
    first_seen TEXT NOT NULL,
    PRIMARY KEY (user_id, device)
);
INSERT OR IGNORE INTO known_devices (user_id, device, first_seen)
    SELECT user_id, '', MIN(created_at) FROM sessions GROUP BY user_id;

-- NULL: the default for their role (on for owners and admins).
ALTER TABLE users ADD COLUMN new_device_email INTEGER;

-- Contract 2 events: the app's own id (repeats are ignored), when it happened, and the
-- automation run that caused it.
ALTER TABLE events ADD COLUMN app_event_id TEXT;
ALTER TABLE events ADD COLUMN occurred_at TEXT;
ALTER TABLE events ADD COLUMN caused_by TEXT;
ALTER TABLE events ADD COLUMN feed_text TEXT NOT NULL DEFAULT '';
CREATE UNIQUE INDEX events_once ON events (app_id, app_event_id) WHERE app_event_id IS NOT NULL;

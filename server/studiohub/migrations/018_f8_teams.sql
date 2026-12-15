-- F8: teams. A team gives everyone in it the same apps in one go (design §2.4, iteration F8).
-- `grants` stays what the gateway and every app read: each person's effective role per app, the
-- highest of the role given directly (`direct_role`) and every team's role, by manifest order.

CREATE TABLE teams (
    id          TEXT PRIMARY KEY,
    account_id  TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (account_id, name)
);

CREATE TABLE team_members (
    team_id    TEXT NOT NULL REFERENCES teams (id) ON DELETE CASCADE,
    user_id    TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (team_id, user_id)
);
CREATE INDEX team_members_by_user ON team_members (user_id);

CREATE TABLE team_grants (
    team_id    TEXT NOT NULL REFERENCES teams (id) ON DELETE CASCADE,
    app_id     TEXT NOT NULL REFERENCES apps (id) ON DELETE CASCADE,
    role       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (team_id, app_id)
);

-- The role given to the person directly; NULL when they have the app only through a team.
ALTER TABLE grants ADD COLUMN direct_role TEXT;
UPDATE grants SET direct_role = role;

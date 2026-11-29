-- 005: people moved over from an app's own logins.

CREATE TABLE local_imports (
    user_id          TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    app_id           TEXT NOT NULL REFERENCES apps (id) ON DELETE CASCADE,
    local_user_id    TEXT NOT NULL,   -- their login's ID in the app
    imported_at      TEXT NOT NULL,
    link_sent_at     TEXT,            -- when they were emailed a link to choose a StudioHub password
    password_set_at  TEXT,
    local_deleted_at TEXT,            -- when the app removed the old login
    PRIMARY KEY (app_id, local_user_id)
);
CREATE INDEX local_imports_by_user ON local_imports (user_id);

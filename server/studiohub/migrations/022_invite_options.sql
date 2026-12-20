-- What the Add someone box asked for an app (an app that declares `invite_options`), kept for the
-- person and sent to the app with them as "urn:studioapps:options" (invite_options.py).
CREATE TABLE user_app_options (
    user_id     TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    app_id      TEXT NOT NULL REFERENCES apps (id) ON DELETE CASCADE,
    options     TEXT NOT NULL,          -- JSON object, as the app checked it
    created_at  TEXT NOT NULL,
    PRIMARY KEY (user_id, app_id)
);

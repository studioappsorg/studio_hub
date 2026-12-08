-- Each person's own look for StudioHub and every app (Appearance, in the name menu).
-- No row: the standard look.
CREATE TABLE looks (
    user_id    TEXT PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    mode       TEXT NOT NULL CHECK (mode IN ('light', 'dark', 'system')),
    light      TEXT NOT NULL,       -- the background used when light: linen, white, mist
    dark       TEXT NOT NULL,       -- the background used when dark: navy, charcoal, black
    accent     TEXT NOT NULL,       -- six hex digits, or 'app': each app's own colour
    buttons    TEXT NOT NULL CHECK (buttons IN ('left', 'right')),
    updated_at TEXT NOT NULL
);

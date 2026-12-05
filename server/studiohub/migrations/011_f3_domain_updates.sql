-- Iteration F3, part 2 (StudioHub-Functional-Iterations.md): changing the domain after setup
-- and per-app updates (design §9).
--
-- The runner gains `reconfigure_app`, which recreates an app's container with the hub's new
-- address, and each job can carry the address it's for. SQLite can't change a CHECK, so the
-- table is rebuilt; nothing refers to it.

CREATE TABLE installs_new (
    id          TEXT PRIMARY KEY,
    type        TEXT NOT NULL CHECK (type IN ('install_app', 'update_app', 'remove_app', 'update_hub',
                                              'reload_routes', 'reconfigure_app')),
    slug        TEXT NOT NULL DEFAULT '',
    image       TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'done', 'failed')),
    log         TEXT NOT NULL DEFAULT '',
    requested_by TEXT,
    created_at  TEXT NOT NULL,
    finished_at TEXT,
    base_url    TEXT NOT NULL DEFAULT ''      -- reconfigure_app: the address the app is moving to
);
INSERT INTO installs_new (id, type, slug, image, status, log, requested_by, created_at, finished_at)
    SELECT id, type, slug, image, status, log, requested_by, created_at, finished_at FROM installs;
DROP TABLE installs;
ALTER TABLE installs_new RENAME TO installs;
CREATE INDEX installs_by_time ON installs (created_at);

-- server_state gains (no schema change):
--   domain_previous, domain_changed_at   the address before the last change, for the redirect
--                                        and for undoing it within 30 days
--   app_updates:<slug>                   'auto' or 'notify' for each app
--   update_window                        'any' or 'HH-HH' (UTC hours) for automatic updates

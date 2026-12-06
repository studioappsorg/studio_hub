-- Iteration F6 (StudioHub-Functional-Iterations.md): the automations engine (design §6).

-- An automation: when one app's event happens (and its conditions hold), run steps in order.
CREATE TABLE automations (
    id            TEXT PRIMARY KEY,
    account_id    TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    trigger_app   TEXT NOT NULL,                 -- the app's slug
    trigger_event TEXT NOT NULL,                 -- e.g. 'response.received'
    conditions    TEXT NOT NULL DEFAULT '[]',    -- [{field, op, value}], all must hold
    status        TEXT NOT NULL DEFAULT 'on' CHECK (status IN ('on', 'paused')),
    author_id     TEXT REFERENCES users (id) ON DELETE SET NULL,  -- whose app roles it runs within
    recipe        TEXT NOT NULL DEFAULT '',      -- F7: the recipe it came from
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX automations_by_trigger ON automations (account_id, trigger_app, trigger_event);

-- Its steps, in order. `name` is how later steps refer to this one's outputs: {{steps.<name>.…}}.
CREATE TABLE automation_steps (
    automation_id TEXT NOT NULL REFERENCES automations (id) ON DELETE CASCADE,
    position      INTEGER NOT NULL,
    name          TEXT NOT NULL,
    app           TEXT NOT NULL,                 -- an app's slug, or 'hub' for the built-in actions
    action        TEXT NOT NULL,
    input         TEXT NOT NULL DEFAULT '{}',    -- {field: fixed value or "{{placeholder}}"}
    secret        TEXT NOT NULL DEFAULT '',      -- webhook.post: the HMAC secret, shown once
    PRIMARY KEY (automation_id, position),
    UNIQUE (automation_id, name)
);

-- One run per matching event. Kept 90 days.
CREATE TABLE automation_runs (
    id            TEXT PRIMARY KEY,
    automation_id TEXT NOT NULL REFERENCES automations (id) ON DELETE CASCADE,
    account_id    TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    event_id      TEXT,                          -- events.id (not a foreign key: events are trimmed)
    event         TEXT NOT NULL DEFAULT '{}',    -- what the steps saw: {id, type, app, occurred_at, actor, data}
    caused_by     TEXT,                          -- the run whose step led to this event
    depth         INTEGER NOT NULL DEFAULT 1,
    status        TEXT NOT NULL DEFAULT 'running'
                  CHECK (status IN ('queued', 'running', 'done', 'failed', 'stopped')),
    error         TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    started_at    TEXT,
    finished_at   TEXT,
    dismissed_at  TEXT                           -- a failure the owner has seen and cleared
);
CREATE INDEX automation_runs_by_automation ON automation_runs (automation_id, created_at);
CREATE INDEX automation_runs_by_account ON automation_runs (account_id, created_at);
CREATE INDEX automation_runs_by_status ON automation_runs (status, created_at);

-- Each step of a run, with what it was given, what it gave back and why it failed. The step's
-- own retry state lives here too: steps are run by the job runner with the jobs' back-off.
CREATE TABLE automation_run_steps (
    run_id          TEXT NOT NULL REFERENCES automation_runs (id) ON DELETE CASCADE,
    position        INTEGER NOT NULL,
    name            TEXT NOT NULL,
    app             TEXT NOT NULL,
    action          TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'waiting', 'done', 'failed', 'skipped')),
    template        TEXT NOT NULL DEFAULT '{}',  -- the step's input as saved, when the run started
    input           TEXT,                        -- with placeholders filled, once it has run
    output          TEXT,
    error           TEXT NOT NULL DEFAULT '',
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,                        -- NULL: not this step's turn yet
    started_at      TEXT,
    finished_at     TEXT,
    PRIMARY KEY (run_id, position)
);
CREATE INDEX automation_run_steps_due ON automation_run_steps (status, next_attempt_at);

-- The built-in `notify` action's items in Needs attention, one per person told.
CREATE TABLE automation_notices (
    id         TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    user_id    TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    run_id     TEXT,
    title      TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT '',
    link       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX automation_notices_by_user ON automation_notices (user_id, created_at);

-- Pause every automation in the account at once, e.g. while importing data.
ALTER TABLE accounts ADD COLUMN automations_paused INTEGER NOT NULL DEFAULT 0;

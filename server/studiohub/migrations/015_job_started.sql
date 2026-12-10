-- When the runner picked a job up. A change made while a job is being sent can't be folded into
-- it (it has already read what to send), so it gets a job of its own.
ALTER TABLE jobs ADD COLUMN started_at TEXT;

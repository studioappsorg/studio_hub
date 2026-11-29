-- 001: this install. One row, created on first start.

CREATE TABLE install (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    install_id TEXT NOT NULL,   -- random, identifies this hub to apps and in support requests
    created_at TEXT NOT NULL
);

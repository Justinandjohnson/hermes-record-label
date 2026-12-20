CREATE TABLE IF NOT EXISTS ableton_watch_roots (root TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS ableton_watch_files (
    root TEXT NOT NULL, path TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
    PRIMARY KEY (root, path)
);
CREATE TABLE IF NOT EXISTS ableton_observed_saves (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER REFERENCES ableton_sessions(id),
    project_name TEXT NOT NULL, file_path TEXT NOT NULL, saved_at TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL, source TEXT NOT NULL, UNIQUE(file_path, mtime_ns)
);

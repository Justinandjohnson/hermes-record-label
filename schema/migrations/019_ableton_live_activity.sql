CREATE TABLE IF NOT EXISTS ableton_live_activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_path TEXT NOT NULL,
    project_name TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    active_seconds REAL NOT NULL CHECK(active_seconds >= 0),
    playback_seconds REAL NOT NULL CHECK(playback_seconds >= 0),
    interaction_seconds REAL NOT NULL CHECK(interaction_seconds >= 0),
    source TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ableton_live_activity_project ON ableton_live_activity(project_path, started_at);

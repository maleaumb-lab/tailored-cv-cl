CREATE TABLE events (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    ref_id TEXT,
    data_json TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX events_by_profile ON events(profile_id, created_at);

CREATE INDEX events_by_ref ON events(profile_id, kind, ref_id);

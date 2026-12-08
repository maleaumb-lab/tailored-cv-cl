-- Keyword labels: the groups a profile labels its documents with ("Leadership", "Data"...).
-- The labels themselves live in each document's content (its "labels" list).
CREATE TABLE label_groups (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    color TEXT NOT NULL,
    position INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX label_groups_by_name ON label_groups(profile_id, name_key);

CREATE INDEX label_groups_by_profile ON label_groups(profile_id, position);

CREATE TABLE documents (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('resume','letter')),
    title TEXT NOT NULL,
    language TEXT NOT NULL,
    template TEXT NOT NULL DEFAULT 'classic',
    content_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    category TEXT CHECK(category IS NULL OR category IN ('generic','specific','industry')),
    company TEXT,
    role TEXT,
    industry TEXT
);

CREATE INDEX documents_by_profile ON documents(profile_id, kind, updated_at);

CREATE TABLE document_versions (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    content_json TEXT NOT NULL,
    template TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX document_versions_by_document ON document_versions(document_id, created_at);

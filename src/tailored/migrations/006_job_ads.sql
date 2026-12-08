CREATE TABLE job_ads (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    company TEXT,
    role TEXT,
    industry TEXT,
    language TEXT CHECK(language IS NULL OR language IN ('en','fr')),
    text TEXT NOT NULL,
    source_name TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX job_ads_by_profile ON job_ads(profile_id, created_at);

CREATE TABLE tailorings (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    job_ad_id TEXT NOT NULL REFERENCES job_ads(id) ON DELETE CASCADE,
    base_document_id TEXT NOT NULL,
    result_document_id TEXT,
    inputs_json TEXT NOT NULL,
    request_json TEXT,
    proposal_id TEXT,
    gaps_json TEXT,
    checks_json TEXT,
    summary_json TEXT,
    status TEXT NOT NULL CHECK(status IN ('draft','waiting','done','failed')),
    error TEXT,
    prompt_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX tailorings_by_profile ON tailorings(profile_id, status, updated_at);

CREATE INDEX tailorings_by_result ON tailorings(profile_id, result_document_id);

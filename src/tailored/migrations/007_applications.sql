-- One row per job applied to (a résumé and a letter for one job are one application).
-- The document links carry no foreign key on purpose: a deleted document leaves its id here,
-- so the application still counts and can say that its résumé or letter was removed.
CREATE TABLE applications (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    job_ad_id TEXT REFERENCES job_ads(id) ON DELETE SET NULL,
    company TEXT,
    role TEXT,
    industry TEXT,
    language TEXT,
    resume_document_id TEXT,
    letter_document_id TEXT,
    status TEXT NOT NULL CHECK(status IN ('draft','sent','reply','interview','offer','rejected')),
    sent_on TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX applications_by_profile ON applications(profile_id, sent_on);

CREATE UNIQUE INDEX applications_by_job_ad ON applications(profile_id, job_ad_id) WHERE job_ad_id IS NOT NULL;

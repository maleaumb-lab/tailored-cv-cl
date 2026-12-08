-- Job Spotter: offers the user brings in (pasted, or from files), scored against what they want.
-- source_key refuses the same offer twice in a profile. job_ad_id points to the job ad made when
-- the user tailors a résumé for the offer; application_id to the application once it is sent.
CREATE TABLE job_offers (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    title TEXT,
    company TEXT,
    city TEXT,
    country TEXT,
    contract TEXT,
    start_date TEXT,
    link TEXT,
    language TEXT CHECK(language IS NULL OR language IN ('en','fr')),
    description TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('paste','file','mailbox','search','import')),
    source_name TEXT,
    source_key TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'new'
        CHECK(stage IN ('new','shortlisted','applied','interview','offer','rejected','archived')),
    stage_dates TEXT NOT NULL DEFAULT '{}',
    quick_score INTEGER,
    quick_reasons TEXT NOT NULL DEFAULT '[]',
    ai_score INTEGER,
    ai_reasons TEXT,
    preference TEXT NOT NULL DEFAULT 'none' CHECK(preference IN ('liked','disliked','none')),
    note TEXT,
    job_ad_id TEXT REFERENCES job_ads(id) ON DELETE SET NULL,
    application_id TEXT REFERENCES applications(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX job_offers_by_key ON job_offers(profile_id, source_key);

CREATE INDEX job_offers_by_profile ON job_offers(profile_id, stage, created_at);

-- What the user wants (My targets), the résumé the quick score compares with, and the view.
CREATE TABLE job_spotter_settings (
    profile_id TEXT PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
    targets_json TEXT NOT NULL DEFAULT '{}',
    resume_id TEXT,
    view TEXT NOT NULL DEFAULT 'table' CHECK(view IN ('table','cards')),
    updated_at TEXT NOT NULL
);

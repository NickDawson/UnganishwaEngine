CREATE TABLE IF NOT EXISTS studio_campaigns (
    slug TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS studio_posts (
    id TEXT PRIMARY KEY, article_id TEXT NOT NULL, article_version INTEGER NOT NULL,
    campaign TEXT NOT NULL REFERENCES studio_campaigns(slug),
    platform TEXT NOT NULL, language TEXT NOT NULL, format TEXT NOT NULL,
    copy TEXT NOT NULL, image TEXT, credit TEXT, status TEXT NOT NULL, version INTEGER NOT NULL,
    created_at TEXT NOT NULL, due_at TEXT, next_attempt TEXT, attempts INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'manual', destination TEXT, remote_id TEXT, error TEXT,
    published_at TEXT, reach INTEGER, engagement INTEGER
);
CREATE INDEX IF NOT EXISTS studio_due ON studio_posts(status, next_attempt);
CREATE INDEX IF NOT EXISTS studio_article ON studio_posts(article_id);
CREATE TABLE IF NOT EXISTS studio_events (
    id TEXT PRIMARY KEY, post_id TEXT NOT NULL REFERENCES studio_posts(id),
    actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS studio_event_post ON studio_events(post_id, created_at);
CREATE TABLE IF NOT EXISTS studio_visits (
    id TEXT PRIMARY KEY, post_id TEXT NOT NULL REFERENCES studio_posts(id),
    day TEXT NOT NULL, visitor TEXT NOT NULL,
    UNIQUE(post_id, day, visitor)
);
CREATE TABLE IF NOT EXISTS studio_assets (
    post_id TEXT PRIMARY KEY REFERENCES studio_posts(id),
    content TEXT NOT NULL, mime TEXT NOT NULL, filename TEXT NOT NULL
);

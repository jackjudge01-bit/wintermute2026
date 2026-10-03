-- ClawHub skills catalog — SQLite schema
-- Per Jack's field list: slug, name, description, link (source)
-- + categories (52-taxonomy multi-label) + tags (free-form multi-label)

PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS skills (
    slug        TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT,
    link        TEXT,
    flags       TEXT DEFAULT '[]'   -- JSON array: "boilerplate", "classify_failed"
);

CREATE TABLE IF NOT EXISTS categories (
    id   TEXT PRIMARY KEY,          -- taxonomy id, e.g. "web-search-api"
    name TEXT NOT NULL              -- human-readable name
);

CREATE TABLE IF NOT EXISTS skill_categories (
    slug       TEXT NOT NULL REFERENCES skills(slug) ON DELETE CASCADE,
    category_id TEXT NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    PRIMARY KEY (slug, category_id)
);

CREATE TABLE IF NOT EXISTS tags (
    tag  TEXT PRIMARY KEY            -- free-form, normalized (lowercase, trimmed)
);

CREATE TABLE IF NOT EXISTS skill_tags (
    slug TEXT NOT NULL REFERENCES skills(slug) ON DELETE CASCADE,
    tag  TEXT NOT NULL REFERENCES tags(tag) ON DELETE CASCADE,
    PRIMARY KEY (slug, tag)
);

-- Browsing queries get indexes on the join columns' reverse side
CREATE INDEX IF NOT EXISTS idx_skill_categories_cat ON skill_categories(category_id);
CREATE INDEX IF NOT EXISTS idx_skill_tags_tag       ON skill_tags(tag);

-- Convenience views for browsing
CREATE VIEW IF NOT EXISTS v_skills_with_tags AS
SELECT s.slug, s.name, s.description, s.link, s.flags,
       (SELECT GROUP_CONCAT(DISTINCT sc.category_id) FROM skill_categories sc WHERE sc.slug = s.slug) AS categories,
       (SELECT GROUP_CONCAT(DISTINCT st.tag) FROM skill_tags st WHERE st.slug = s.slug) AS tags
FROM skills s;

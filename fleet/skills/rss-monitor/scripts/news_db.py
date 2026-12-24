#!/usr/bin/env python3
"""
news_db.py - News Intelligence database module.

Provides init, archive, query, and pruning functions for the news archive DB.
Follows the Mnemosyne pattern: SQLite + WAL + FTS5, separate from workspace.
"""
import sqlite3
import json
import os
from uuid import uuid4
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

DB_PATH = "/var/lib/news-intel/news.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id TEXT UNIQUE NOT NULL,
    feed_url TEXT NOT NULL,
    feed_label TEXT NOT NULL,
    title TEXT NOT NULL,
    link TEXT NOT NULL,
    pub_date TEXT,
    fetched_at TEXT NOT NULL,
    article_text TEXT,
    summary TEXT,
    relevance INTEGER DEFAULT 3,
    tags TEXT,
    key_claims TEXT,
    entities TEXT,
    topic TEXT,
    processed INTEGER DEFAULT 0,
    process_error TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_articles_link ON articles(link);
CREATE INDEX IF NOT EXISTS idx_articles_fetched ON articles(fetched_at);
CREATE INDEX IF NOT EXISTS idx_articles_topic ON articles(topic);
CREATE INDEX IF NOT EXISTS idx_articles_relevance ON articles(relevance);

CREATE TABLE IF NOT EXISTS threads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id TEXT UNIQUE NOT NULL,
    topic TEXT NOT NULL,
    summary TEXT NOT NULL,
    article_count INTEGER DEFAULT 0,
    first_seen TEXT NOT NULL,
    last_updated TEXT NOT NULL,
    status TEXT DEFAULT 'active',
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS article_threads (
    article_id INTEGER NOT NULL REFERENCES articles(id),
    thread_id INTEGER NOT NULL REFERENCES threads(id),
    PRIMARY KEY (article_id, thread_id)
);

CREATE TABLE IF NOT EXISTS synthesis_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id TEXT UNIQUE NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    status TEXT NOT NULL,
    articles_processed INTEGER DEFAULT 0,
    threads_created INTEGER DEFAULT 0,
    threads_updated INTEGER DEFAULT 0,
    briefing_text TEXT,
    total_duration_ms INTEGER,
    created_at TEXT DEFAULT (datetime('now'))
);
"""

# FTS5 tables created separately (can't use IF NOT EXISTS with virtual tables the same way)
FTS_SCHEMA = [
    """CREATE VIRTUAL TABLE IF NOT EXISTS articles_fts USING fts5(
        title, summary, article_text, key_claims, entities, tags,
        content=articles, content_rowid=id
    )""",
    """CREATE VIRTUAL TABLE IF NOT EXISTS threads_fts USING fts5(
        topic, summary,
        content=threads, content_rowid=id
    )""",
]

# Triggers to keep FTS5 in sync with content tables
FTS_TRIGGERS = [
    # Articles FTS sync
    """CREATE TRIGGER IF NOT EXISTS articles_ai AFTER INSERT ON articles BEGIN
        INSERT INTO articles_fts(rowid, title, summary, article_text, key_claims, entities, tags)
        VALUES (new.id, new.title, new.summary, new.article_text, new.key_claims, new.entities, new.tags);
    END""",
    """CREATE TRIGGER IF NOT EXISTS articles_ad AFTER DELETE ON articles BEGIN
        INSERT INTO articles_fts(articles_fts, rowid, title, summary, article_text, key_claims, entities, tags)
        VALUES ('delete', old.id, old.title, old.summary, old.article_text, old.key_claims, old.entities, old.tags);
    END""",
    """CREATE TRIGGER IF NOT EXISTS articles_au AFTER UPDATE ON articles BEGIN
        INSERT INTO articles_fts(articles_fts, rowid, title, summary, article_text, key_claims, entities, tags)
        VALUES ('delete', old.id, old.title, old.summary, old.article_text, old.key_claims, old.entities, old.tags);
        INSERT INTO articles_fts(rowid, title, summary, article_text, key_claims, entities, tags)
        VALUES (new.id, new.title, new.summary, new.article_text, new.key_claims, new.entities, new.tags);
    END""",
    # Threads FTS sync
    """CREATE TRIGGER IF NOT EXISTS threads_ai AFTER INSERT ON threads BEGIN
        INSERT INTO threads_fts(rowid, topic, summary) VALUES (new.id, new.topic, new.summary);
    END""",
    """CREATE TRIGGER IF NOT EXISTS threads_ad AFTER DELETE ON threads BEGIN
        INSERT INTO threads_fts(threads_fts, rowid, topic, summary)
        VALUES ('delete', old.id, old.topic, old.summary);
    END""",
    """CREATE TRIGGER IF NOT EXISTS threads_au AFTER UPDATE ON threads BEGIN
        INSERT INTO threads_fts(threads_fts, rowid, topic, summary)
        VALUES ('delete', old.id, old.topic, old.summary);
        INSERT INTO threads_fts(rowid, topic, summary) VALUES (new.id, new.topic, new.summary);
    END""",
]


def get_connection(readonly=False):
    """Get a database connection."""
    if readonly:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(DB_PATH)
        conn.execute("PRAGMA journal_mode=WAL")
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Initialize the database schema. Safe to call multiple times."""
    conn = get_connection()
    conn.executescript(SCHEMA)
    for stmt in FTS_SCHEMA:
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError:
            pass  # Already exists
    for stmt in FTS_TRIGGERS:
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError:
            pass  # Already exists
    conn.commit()
    conn.close()


def normalize_pub_date(raw_date):
    """Normalize various date formats to ISO 8601."""
    if not raw_date:
        return None
    # Try RFC 2822 first (most RSS feeds)
    try:
        dt = parsedate_to_datetime(raw_date)
        return dt.isoformat()
    except Exception:
        pass
    # Try ISO 8601 as-is
    try:
        datetime.fromisoformat(raw_date.replace('Z', '+00:00'))
        return raw_date
    except Exception:
        pass
    # Give up, store raw
    return raw_date


def archive_article(feed_url, feed_label, title, link, pub_date,
                     article_text=None, analysis=None):
    """
    Archive an article to the database. Deduplicates on link URL.

    Args:
        feed_url: RSS feed URL
        feed_label: Human-readable feed name
        title: Article title
        link: Article URL
        pub_date: Publication date (any format, will be normalized)
        article_text: Extracted article text (optional)
        analysis: Dict from summarize_article() with summary, relevance, tags,
                  key_claims, entities, topic (optional)

    Returns:
        True if inserted, False if already existed
    """
    conn = get_connection()
    try:
        now = datetime.now(timezone.utc).isoformat()
        ext_id = str(uuid4())
        norm_date = normalize_pub_date(pub_date)

        processed = 0
        summary = None
        relevance = 3
        tags = None
        key_claims = None
        entities = None
        topic = None

        if analysis:
            processed = 1
            summary = analysis.get('summary')
            relevance = analysis.get('relevance', 3)
            tags = json.dumps(analysis.get('tags', []))
            key_claims = json.dumps(analysis.get('key_claims', []))
            entities = json.dumps(analysis.get('entities', []))
            topic = analysis.get('topic')

        conn.execute("""
            INSERT OR IGNORE INTO articles
            (external_id, feed_url, feed_label, title, link, pub_date, fetched_at,
             article_text, summary, relevance, tags, key_claims, entities, topic, processed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (ext_id, feed_url, feed_label, title, link, norm_date, now,
              article_text, summary, relevance, tags, key_claims, entities, topic, processed))

        inserted = conn.total_changes > 0
        conn.commit()
        return inserted
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()


def get_article_by_link(link):
    """Check if an article with this link already exists."""
    conn = get_connection(readonly=True)
    try:
        row = conn.execute("SELECT id, processed FROM articles WHERE link = ?", (link,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_article(article_id):
    """Get a full article by ID."""
    conn = get_connection(readonly=True)
    try:
        row = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        # Parse JSON fields
        for field in ('tags', 'key_claims', 'entities'):
            if d.get(field):
                try:
                    d[field] = json.loads(d[field])
                except json.JSONDecodeError:
                    pass
        return d
    finally:
        conn.close()


def update_article_analysis(article_id, article_text, analysis):
    """Update an existing article with analysis results."""
    conn = get_connection()
    try:
        conn.execute("""
            UPDATE articles SET
                article_text = ?,
                summary = ?,
                relevance = ?,
                tags = ?,
                key_claims = ?,
                entities = ?,
                topic = ?,
                processed = 1,
                process_error = NULL
            WHERE id = ?
        """, (
            article_text,
            analysis.get('summary'),
            analysis.get('relevance', 3),
            json.dumps(analysis.get('tags', [])),
            json.dumps(analysis.get('key_claims', [])),
            json.dumps(analysis.get('entities', [])),
            analysis.get('topic'),
            article_id
        ))
        conn.commit()
    finally:
        conn.close()


def prune_old_text(days=90):
    """NULL out article_text for articles older than N days. Keep metadata."""
    conn = get_connection()
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        result = conn.execute("""
            UPDATE articles SET article_text = NULL
            WHERE fetched_at < ? AND article_text IS NOT NULL
        """, (cutoff,))
        count = result.rowcount
        conn.commit()
        return count
    finally:
        conn.close()


def get_stats():
    """Get database statistics."""
    conn = get_connection(readonly=True)
    try:
        total = conn.execute("SELECT COUNT(*) as c FROM articles").fetchone()['c']
        processed = conn.execute("SELECT COUNT(*) as c FROM articles WHERE processed = 1").fetchone()['c']
        threads_active = conn.execute(
            "SELECT COUNT(*) as c FROM threads WHERE status = 'active'"
        ).fetchone()['c']
        threads_total = conn.execute("SELECT COUNT(*) as c FROM threads").fetchone()['c']

        topic_rows = conn.execute("""
            SELECT topic, COUNT(*) as c FROM articles
            WHERE topic IS NOT NULL GROUP BY topic ORDER BY c DESC
        """).fetchall()
        topics = {row['topic']: row['c'] for row in topic_rows}

        last_run = conn.execute("""
            SELECT started_at, articles_processed, threads_created, threads_updated
            FROM synthesis_runs WHERE status = 'completed'
            ORDER BY completed_at DESC LIMIT 1
        """).fetchone()

        return {
            'total_articles': total,
            'processed_articles': processed,
            'threads_active': threads_active,
            'threads_total': threads_total,
            'topics': topics,
            'last_synthesis': dict(last_run) if last_run else None
        }
    finally:
        conn.close()

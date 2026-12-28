"""SQLite storage.

A listing is one entry in one feed. A job is one or more listings for the same opening.
Job state: baseline (existed at setup), pending (may need an email), sent, skipped.
"""
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from . import matching

DAY = 86400
ALERT_MAX_AGE = 14 * DAY   # older postings never trigger an email
REPOST_WINDOW = 30 * DAY   # a job re-added this soon after closing is not new
PRUNE_AFTER = 90 * DAY

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY, company TEXT NOT NULL, title TEXT NOT NULL, locations TEXT NOT NULL,
  url TEXT NOT NULL, posted INTEGER NOT NULL, first_seen INTEGER NOT NULL, closed_at INTEGER,
  state TEXT NOT NULL, saved INTEGER NOT NULL DEFAULT 0, applied INTEGER NOT NULL DEFAULT 0,
  hidden INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS listings(
  feed TEXT NOT NULL, id TEXT NOT NULL, job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  active INTEGER NOT NULL, PRIMARY KEY(feed, id));
CREATE INDEX IF NOT EXISTS listings_job ON listings(job_id);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state);
CREATE TABLE IF NOT EXISTS feeds(
  url TEXT PRIMARY KEY, etag TEXT, last_ok INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""
_CITY = {"nyc": "new york", "new york city": "new york", "sf": "san francisco", "la": "los angeles"}


def _norm(text):
    return re.sub(r"[\W_]+", " ", text.lower()).strip()


def dedupe_keys(company, title, locations):
    company = re.sub(r"\b(inc|llc|ltd|corp|corporation|co)\b", "", _norm(company)).strip()
    cities = set()
    for loc in locations or [""]:
        city = _norm(loc.split(",")[0])
        cities.add(_CITY.get(city, city))
    return [(company, _norm(title), c) for c in sorted(cities)]


def _sync_closed(c, now):
    c.execute("UPDATE jobs SET closed_at=NULL WHERE closed_at IS NOT NULL AND id IN "
              "(SELECT job_id FROM listings WHERE active=1)")
    c.execute("UPDATE jobs SET closed_at=? WHERE closed_at IS NULL AND id NOT IN "
              "(SELECT job_id FROM listings WHERE active=1)", (now,))


class Store:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.db() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def db(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        try:
            with c:
                yield c
        finally:
            c.close()

    # feeds
    def feeds(self):
        with self.db() as c:
            return {r["url"]: dict(r) for r in c.execute("SELECT * FROM feeds")}

    def feed_error(self, url, message):
        with self.db() as c:
            c.execute("INSERT INTO feeds(url,error) VALUES(?,?) "
                      "ON CONFLICT(url) DO UPDATE SET error=excluded.error", (url, message))

    def feed_unchanged(self, url, now):
        with self.db() as c:
            c.execute("UPDATE feeds SET last_ok=?, error=NULL WHERE url=?", (int(now), url))

    def drop_feeds_except(self, urls, now):
        """Forget feeds removed from the settings, closing jobs that only they listed."""
        with self.db() as c:
            gone = [(r["url"],) for r in c.execute("SELECT url FROM feeds") if r["url"] not in urls]
            if gone:
                c.executemany("UPDATE listings SET active=0 WHERE feed=?", gone)
                c.executemany("DELETE FROM feeds WHERE url=?", gone)
                _sync_closed(c, int(now))

    def ingest(self, feed_url, listings, etag, now=None):
        """Store one full feed download in a single transaction. Returns number of new jobs."""
        now = int(now or time.time())
        with self.db() as c:
            row = c.execute("SELECT last_ok FROM feeds WHERE url=?", (feed_url,)).fetchone()
            # Baseline is per feed, so a feed that was down at setup cannot cause a flood later.
            state = "pending" if row and row["last_ok"] else "baseline"
            known = {r["id"]: r["job_id"] for r in
                     c.execute("SELECT id, job_id FROM listings WHERE feed=?", (feed_url,))}
            by_key = {}
            for r in c.execute("SELECT id,company,title,locations FROM jobs "
                               "WHERE closed_at IS NULL OR closed_at>?", (now - REPOST_WINDOW,)):
                for key in dedupe_keys(r["company"], r["title"], json.loads(r["locations"])):
                    by_key[key] = r["id"]
            c.execute("UPDATE listings SET active=0 WHERE feed=?", (feed_url,))
            created = 0
            for item in listings:
                if item["id"] in known:
                    c.execute("UPDATE listings SET active=1 WHERE feed=? AND id=?", (feed_url, item["id"]))
                    continue
                keys = dedupe_keys(item["company"], item["title"], item["locations"])
                job_id = next((by_key[k] for k in keys if k in by_key), None)
                if job_id is None:
                    job_id = c.execute(
                        "INSERT INTO jobs(company,title,locations,url,posted,first_seen,state) VALUES(?,?,?,?,?,?,?)",
                        (item["company"], item["title"], json.dumps(item["locations"]), item["url"],
                         item["posted"], now, state)).lastrowid
                    created += 1
                for k in keys:
                    by_key.setdefault(k, job_id)
                known[item["id"]] = job_id
                c.execute("INSERT INTO listings(feed,id,job_id,active) VALUES(?,?,?,1)",
                          (feed_url, item["id"], job_id))
            _sync_closed(c, now)
            c.execute("DELETE FROM jobs WHERE closed_at<? AND saved=0 AND applied=0", (now - PRUNE_AFTER,))
            c.execute("INSERT INTO feeds(url,etag,last_ok,error) VALUES(?,?,?,NULL) ON CONFLICT(url) "
                      "DO UPDATE SET etag=excluded.etag, last_ok=excluded.last_ok, error=NULL",
                      (feed_url, etag, now))
            return created

    # jobs
    @staticmethod
    def _decorate(rows, cfg):
        out = []
        for r in rows:
            job = dict(r)
            job["locations"] = json.loads(job["locations"])
            keep, job["remote"], job["location_note"] = matching.location_info(job["locations"])
            job["roles"] = matching.roles_for(job["title"], cfg["roles"], cfg["include_words"], cfg["exclude_words"])
            job["match"] = bool(keep and job["roles"])
            out.append(job)
        return out

    def jobs(self, cfg):
        with self.db() as c:
            rows = c.execute("SELECT * FROM jobs WHERE closed_at IS NULL OR saved=1 OR applied=1 "
                             "ORDER BY posted DESC, id DESC").fetchall()
        return [j for j in self._decorate(rows, cfg) if j["match"] or j["saved"] or j["applied"]]

    def to_notify(self, cfg, now=None):
        """Jobs that need an email. Pending jobs that do not qualify become 'skipped'."""
        now = int(now or time.time())
        with self.db() as c:
            jobs = self._decorate(c.execute(
                "SELECT * FROM jobs WHERE state='pending' ORDER BY posted DESC, id DESC").fetchall(), cfg)
            due, skip = [], []
            for j in jobs:
                ok = (j["match"] and not j["hidden"] and not j["closed_at"]
                      and j["posted"] >= now - ALERT_MAX_AGE)
                (due if ok else skip).append(j)
            c.executemany("UPDATE jobs SET state='skipped' WHERE id=?", [(j["id"],) for j in skip])
        return due

    def mark_sent(self, ids):
        with self.db() as c:
            c.executemany("UPDATE jobs SET state='sent' WHERE id=?", [(i,) for i in ids])

    def flag(self, job_id, name, value):
        if name not in ("saved", "applied", "hidden"):
            raise ValueError("Unknown action")
        with self.db() as c:
            if not c.execute("UPDATE jobs SET %s=? WHERE id=?" % name, (int(bool(value)), job_id)).rowcount:
                raise ValueError("That job no longer exists")

    # status values
    def get(self, key, default=None):
        with self.db() as c:
            row = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set(self, **values):
        with self.db() as c:
            c.executemany("INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                          [(k, json.dumps(v)) for k, v in values.items()])

"""Download job feeds and normalize their listings.

Two kinds of feed: the GitHub internship lists, and company job boards hosted by
Greenhouse, Lever or Ashby, whose public APIs need no account.
"""
import datetime
import gzip
import json
import re
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from . import matching

MAX_BYTES = 150 * 1024 * 1024
BOARDS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/%s/jobs",
    "lever": "https://api.lever.co/v0/postings/%s?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/%s",
}


def all_feeds(cfg):
    feeds = [{"name": l["name"], "url": l["url"], "kind": "list"} for l in cfg["lists"]]
    for c in cfg["companies"]:
        feeds.append({"name": c["name"], "url": BOARDS[c["board"]] % c["token"], "kind": c["board"]})
    return feeds


def parse_company_link(link):
    """Turn a careers link into {'board', 'token'}, or raise ValueError."""
    parts = urlsplit(link.strip() if "//" in link else "https://" + link.strip())
    host = (parts.hostname or "").lower()
    path = [p for p in parts.path.split("/") if p]
    board = None
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io"):
        board = "greenhouse"
        if path and path[0] == "embed":
            found = re.search(r"(?:^|&)for=([^&]+)", parts.query)
            path = [found.group(1)] if found else []
    elif host == "jobs.lever.co":
        board = "lever"
    elif host == "jobs.ashbyhq.com":
        board = "ashby"
    if not board or not path or not re.fullmatch(r"[A-Za-z0-9._%\-]+", path[0]):
        raise ValueError("Use a link that starts with boards.greenhouse.io, job-boards.greenhouse.io, "
                         "jobs.lever.co or jobs.ashbyhq.com, followed by the company name")
    return {"board": board, "token": path[0]}


def safe_url(url):
    url = str(url or "").strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return url if parts.scheme in ("http", "https") and parts.netloc else ""


def fetch(url, etag=None, timeout=60):
    """Return (parsed JSON, etag), or (None, etag) if the feed has not changed."""
    if not url.startswith("https://"):
        raise ValueError("Feed addresses must use https")
    headers = {"User-Agent": "jobwatcher/1.0", "Accept-Encoding": "gzip"}
    if etag:
        headers["If-None-Match"] = etag
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
            body = r.read(MAX_BYTES + 1)
            new_etag = r.headers.get("ETag")
            zipped = r.headers.get("Content-Encoding") == "gzip"
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return None, etag
        raise
    if len(body) > MAX_BYTES:
        raise ValueError("Feed is unexpectedly large")
    if zipped:
        body = gzip.decompress(body)
    return json.loads(body.decode("utf-8")), new_etag


def _iso(value):
    text = re.sub(r"\.\d+", "", str(value)).replace("Z", "+00:00")
    return int(datetime.datetime.fromisoformat(text).timestamp())


def _with_country(loc, country):
    """Use the board's country field when the location text alone is ambiguous."""
    country = str(country or "").strip()
    if loc and country and matching.classify_location(loc) in ("unknown", "remote"):
        us = country.lower() in ("us", "usa", "united states", "united states of america")
        return loc + (", USA" if us else " (International)")
    return loc


def _list_item(x, name):
    if x.get("active") is not True or x.get("is_visible") is False:
        return None
    locs = x.get("locations")
    return x["id"], x["company_name"], x["title"], locs if isinstance(locs, list) else [], x["url"], int(x["date_posted"])


def _greenhouse_item(x, name):
    loc = (x.get("location") or {}).get("name") or ""
    return (x["id"], name, x["title"], re.split(r"\s*[;|•]\s*", loc), x["absolute_url"],
            _iso(x.get("first_published") or x["updated_at"]))


def _lever_item(x, name):
    cat = x.get("categories") or {}
    locs = cat.get("allLocations") or [cat.get("location") or ""]
    if len(locs) == 1:
        locs = [_with_country(locs[0], x.get("country"))]
    if x.get("workplaceType") == "remote":
        locs = [l if re.search("remote", l, re.I) else l + " (Remote)" for l in locs]
    return x["id"], name, x["text"], locs, x["hostedUrl"], int(x["createdAt"]) // 1000


def _ashby_item(x, name):
    if x.get("isListed") is False:
        return None

    def place(p):
        country = ((p.get("address") or {}).get("postalAddress") or {}).get("addressCountry")
        return _with_country(p.get("location") or "", country)
    locs = [place(x)] + [place(s) for s in x.get("secondaryLocations") or []]
    if x.get("workplaceType") == "Remote":
        locs = [l if re.search("remote", l, re.I) else l + " (Remote)" for l in locs]
    return x["id"], name, x["title"], locs, x["jobUrl"], _iso(x["publishedAt"])


_PARSERS = {"list": _list_item, "greenhouse": _greenhouse_item, "lever": _lever_item, "ashby": _ashby_item}


def normalize(raw, kind="list", name=""):
    """Open internships in one common shape. Malformed entries are skipped, but a feed
    in which nothing can be read raises, so a format change is never mistaken for 'no jobs'."""
    items = raw.get("jobs") if kind in ("greenhouse", "ashby") and isinstance(raw, dict) else raw
    if not isinstance(items, list) or (kind == "list" and not items):
        raise ValueError("Feed is empty or has an unexpected format")
    out, readable = [], 0
    for item in items:
        try:
            parsed = _PARSERS[kind](item, name)
            readable += 1
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if parsed is None:
            continue
        jid, company, title, locs, url, posted = parsed
        title, company, url = " ".join(str(title).split()), " ".join(str(company).split()), safe_url(url)
        if jid and title and company and url and matching.is_internship(title):
            out.append({"id": str(jid), "title": title, "company": company, "url": url, "posted": posted,
                        "locations": [str(l).strip() for l in locs if str(l).strip()]})
    if items and (not readable or (kind == "list" and not out)):
        raise ValueError("Feed could not be read; its format may have changed")
    return out

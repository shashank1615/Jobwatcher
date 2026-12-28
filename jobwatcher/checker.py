"""One check: download feeds, store new jobs, send one email. Plus the background schedule."""
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
from concurrent.futures import ThreadPoolExecutor

from . import config, mailer, sources, store as store_module

RETRY_SECONDS = 300  # after a check in which nothing could be reached, e.g. just after waking


def _explain(error):
    if isinstance(error, urllib.error.HTTPError):
        return "Not found; the address may have changed" if error.code == 404 else "Server error %d" % error.code
    if isinstance(error, urllib.error.URLError):
        return "Could not connect"
    return str(error)[:200] or type(error).__name__


def _download(feed, etag):
    try:
        raw, new_etag = sources.fetch(feed["url"], etag)
        if raw is None:
            return feed, None, etag, None
        return feed, sources.normalize(raw, feed["kind"], feed["name"]), new_etag, None
    except Exception as e:  # one broken feed must not stop the others
        return feed, None, None, _explain(e)


def run_check(store, cfg, now=None):
    now = int(now or time.time())
    feeds = sources.all_feeds(cfg)
    store.drop_feeds_except({f["url"] for f in feeds}, now)
    state = store.feeds()
    failed = new = 0
    with ThreadPoolExecutor(6) as pool:
        for feed, listings, etag, error in pool.map(
                lambda f: _download(f, state.get(f["url"], {}).get("etag")), feeds):
            if error:
                failed += 1
                store.feed_error(feed["url"], error)
            elif listings is None:
                store.feed_unchanged(feed["url"], now)
            else:
                new += store.ingest(feed["url"], listings, etag, now)
    sent, mail_error = notify(store, cfg, now)
    result = {"at": now, "feeds": len(feeds), "failed": failed, "new": new, "emailed": sent}
    store.set(last_check=result, mail_error=mail_error)
    return result


def notify(store, cfg, now):
    """Returns (number of jobs emailed, error text). Unsent jobs stay pending for next time."""
    sent = 0
    try:
        password = mailer.get_password(cfg)
        if mailer.missing_setup(cfg, password):
            return 0, ""  # the interface shows what is missing
        due = store.to_notify(cfg, now)
        for i in range(0, len(due), mailer.BATCH):
            batch = due[i:i + mailer.BATCH]
            mailer.send(cfg, password, mailer.jobs_message(batch, "http://127.0.0.1:%d" % cfg["port"]))
            store.mark_sent([j["id"] for j in batch])
            sent += len(batch)
            store.set(last_email={"at": int(time.time()), "jobs": len(batch)})
        return sent, ""
    except Exception as e:
        if not isinstance(e, mailer.MailError):
            traceback.print_exc()
        return sent, str(e)[:300] or type(e).__name__


class Scheduler(threading.Thread):
    def __init__(self, store):
        super().__init__(daemon=True)
        self.store = store
        self.running = False
        self.error = ""
        self._wake = threading.Event()
        self._forced = True  # always check at startup

    def check_now(self):
        self._forced = True
        self._wake.set()

    def next_due(self, cfg):
        last = self.store.get("last_check")
        if not last:
            return 0
        unreachable = last["feeds"] and last["failed"] == last["feeds"]
        return last["at"] + (RETRY_SECONDS if unreachable else cfg["interval_minutes"] * 60)

    def run(self):
        attempted = 0
        while True:
            try:
                # Compares clock times rather than sleeping an hour, so it catches up after sleep.
                cfg = config.load()
                crashed_recently = self.error and time.time() - attempted < RETRY_SECONDS
                if self._forced or (time.time() >= self.next_due(cfg) and not crashed_recently):
                    self._forced, self.running, attempted = False, True, time.time()
                    # A separate process, so the memory used to read the large feeds is freed.
                    done = subprocess.run([sys.executable, "-m", "jobwatcher.checker"],
                                          cwd=str(config.ROOT), timeout=1200)
                    if done.returncode:
                        raise RuntimeError("see data/log.txt for details")
                    self.error = ""
            except Exception as e:
                traceback.print_exc()
                self.error = str(e)[:300] or type(e).__name__
            finally:
                self.running = False
            self._wake.wait(20)
            self._wake.clear()


if __name__ == "__main__":
    run_check(store_module.Store(config.DATA_DIR / "jobs.db"), config.load())

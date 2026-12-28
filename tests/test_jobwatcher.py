import http.client
import json
import smtpd
import asyncore
import smtplib
import tempfile
import threading
import time
import unittest
import warnings
from pathlib import Path
from unittest import mock

from jobwatcher import checker, config, mailer, matching, server, sources, store

NOW = int(time.time())
CFG = dict(config.DEFAULTS, companies=[], sender="from@example.com", recipient="to@example.com")
URL = CFG["lists"][0]["url"]


def item(i, title="Software Engineer Intern", company="Acme", locs=("Austin, TX",), posted=NOW):
    return {"id": str(i), "title": title, "company": company, "locations": list(locs),
            "url": "https://example.com/%s" % i, "posted": posted}


class Titles(unittest.TestCase):
    def test_accepted(self):
        for title, role in [("Software Developer Intern", "software"), ("SWE Co-op", "software"),
                            ("Engineering Intern - Software", "software"), ("Web Developer Intern", "web"),
                            ("Front-End Intern", "web"), ("QA Intern", "qa"), ("Test Automation Intern", "qa"),
                            ("Data Intern", "data"), ("Data & Analytics Intern", "data"), ("IT Intern", "it"),
                            ("Help Desk Internship", "it")]:
            self.assertIn(role, matching.roles_for(title), title)

    def test_rejected(self):
        for title in ["Internal Tools Software Engineer", "International Data Analyst", "Software Engineer",
                      "Make it Happen Intern", "Data Center Engineer Intern", "Embedded Software Engineer Intern",
                      "Food Quality Assurance Intern", "Marketing Intern", "Machine Learning Intern"]:
            self.assertEqual(matching.roles_for(title), [], title)

    def test_user_words(self):
        self.assertEqual(matching.roles_for("Cloud Intern", include=["cloud"]), ["custom"])
        self.assertEqual(matching.roles_for("Data Analyst Intern, PhD", exclude=["phd"]), [])
        self.assertEqual(matching.roles_for("Data Analyst Intern", enabled=["it"]), [])


class Locations(unittest.TestCase):
    def test_kinds(self):
        for loc, kind in [("Austin, TX", "us"), ("NYC", "us"), ("LA", "us"), ("New Mexico", "us"), ("Remote in USA", "us"),
                          ("Washington, D.C.", "us"), ("Ontario, CA", "us"), ("Toronto, ON, Canada", "foreign"),
                          ("London, UK", "foreign"), ("Bengaluru, IN, India", "foreign"),
                          ("Remote in Canada", "foreign"), ("Remote", "remote"), ("Multiple Locations", "unknown"),
                          ("Berlin (International)", "foreign")]:
            self.assertEqual(matching.classify_location(loc), kind, loc)

    def test_keep(self):
        self.assertTrue(matching.location_info(["London, UK", "Boston, MA"])[0])
        self.assertFalse(matching.location_info(["London, UK"])[0])
        self.assertTrue(matching.location_info([])[0])


class Sources(unittest.TestCase):
    def test_company_links(self):
        for link, want in [("https://boards.greenhouse.io/stripe/jobs/1", ("greenhouse", "stripe")),
                           ("job-boards.greenhouse.io/figma", ("greenhouse", "figma")),
                           ("https://boards.greenhouse.io/embed/job_board?for=lyft", ("greenhouse", "lyft")),
                           ("https://jobs.lever.co/zoox", ("lever", "zoox")),
                           ("https://jobs.ashbyhq.com/ramp/x", ("ashby", "ramp"))]:
            got = sources.parse_company_link(link)
            self.assertEqual((got["board"], got["token"]), want)
        for bad in ["https://evil.com/stripe", "https://jobs.lever.co/", "https://jobs.lever.co/a@b"]:
            with self.assertRaises(ValueError):
                sources.parse_company_link(bad)

    def test_unsafe_and_unreadable(self):
        raw = {"id": 1, "title": "IT Intern", "company_name": "A", "locations": [], "url": "javascript:x",
               "date_posted": NOW, "active": True}
        with self.assertRaises(ValueError):
            sources.normalize([raw])
        with self.assertRaises(ValueError):
            sources.normalize({"jobs": [{"renamed": 1}]}, "greenhouse", "A")
        self.assertEqual(sources.normalize({"jobs": []}, "greenhouse", "A"), [])


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.s = store.Store(Path(self.dir.name) / "t.db")

    def due(self, cfg=CFG, now=NOW):
        return [j["url"].rsplit("/", 1)[1] for j in self.s.to_notify(cfg, now)]

    def test_baseline_is_per_feed(self):
        self.s.ingest("a", [item(1)], None, NOW)
        self.s.ingest("b", [item(2, company="Other")], None, NOW)
        self.assertEqual(self.due(), [])
        self.s.ingest("a", [item(1), item(3, title="IT Intern")], None, NOW)
        self.assertEqual(self.due(), ["3"])

    def test_duplicates(self):
        self.s.ingest("a", [item(1, company="Acme, Inc.", locs=["NYC"])], None, NOW)
        self.s.ingest("b", [item(5, company="Zed")], None, NOW)
        self.assertEqual(self.s.ingest("b", [item(5, company="Zed"), item(6, locs=["New York, NY"])], None, NOW), 0)
        self.assertEqual(self.s.ingest("b", [item(5, company="Zed"), item(6), item(7, locs=["Boston, MA"])], None, NOW), 1)

    def test_old_foreign_and_repost_do_not_alert(self):
        self.s.ingest("a", [item(1)], None, NOW)
        self.s.ingest("a", [item(2, title="QA Intern")], None, NOW)   # 1 closes
        self.s.ingest("a", [item(9), item(3, company="Old", posted=NOW - 15 * store.DAY),
                            item(4, company="Far", locs=["Paris, France"])], None, NOW)
        self.assertEqual(self.due(), [])

    def test_changed_filters_do_not_flood(self):
        only_it = dict(CFG, roles=["it"])
        self.s.ingest("a", [item(1, title="Law Intern")], None, NOW)
        self.s.ingest("a", [item(1, title="Law Intern"), item(2)], None, NOW)
        self.assertEqual(self.due(only_it), [])
        self.assertEqual(self.due(CFG), [])

    def test_failed_ingest_changes_nothing(self):
        self.s.ingest("a", [item(1)], "e1", NOW)
        with self.assertRaises(KeyError):
            self.s.ingest("a", [item(2, company="N"), {"id": "x"}], "e2", NOW)
        self.assertEqual(self.s.feeds()["a"]["etag"], "e1")
        self.assertEqual(len(self.s.jobs(CFG)), 1)

    def test_removed_feed_closes_its_jobs(self):
        self.s.ingest("a", [item(1)], None, NOW)
        self.s.drop_feeds_except({"b"}, NOW)
        self.assertEqual(self.s.jobs(CFG), [])


class FakeSMTP(smtpd.SMTPServer):
    def __init__(self):
        self.map = {}
        self.messages = []
        super().__init__(("127.0.0.1", 0), None, map=self.map)
        self._smtp_map = self.map

    def process_message(self, peer, mailfrom, rcpttos, data, **kw):
        self.messages.append((mailfrom, rcpttos, data))


class PlainSMTP(smtplib.SMTP):
    """The fake server has no TLS or login; real connections always use both."""
    def login(self, *a, **k):
        return 235, b"ok"


class Alerts(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.s = store.Store(Path(self.dir.name) / "t.db")
        self.feed = [item(1, company="Base")]
        self.smtp = FakeSMTP()
        self.stop = False
        port = self.smtp.socket.getsockname()[1]

        def loop():
            while not self.stop:
                asyncore.loop(0.02, map=self.smtp.map, count=1)
        t = threading.Thread(target=loop, daemon=True)
        t.start()
        self.addCleanup(self.smtp.close)
        self.addCleanup(t.join, 5)
        self.addCleanup(lambda: setattr(self, "stop", True))
        for p in (mock.patch.object(checker, "_download", lambda f, e: (f, list(self.feed), None, None)),
                  mock.patch.object(mailer, "get_password", lambda cfg: "pw"),
                  mock.patch.object(mailer, "_connect", lambda cfg: PlainSMTP("127.0.0.1", port, timeout=5))):
            p.start()
            self.addCleanup(p.stop)
        self.cfg = dict(CFG, lists=CFG["lists"][:1])
        checker.run_check(self.s, self.cfg)

    def test_one_email_then_none(self):
        self.assertEqual(self.smtp.messages, [])
        self.feed += [item(2, title="Web Developer Intern <b>"), item(3, title="IT Intern")]
        self.assertEqual(checker.run_check(self.s, self.cfg)["emailed"], 2)
        self.assertEqual(checker.run_check(self.s, self.cfg)["emailed"], 0)
        self.assertEqual(len(self.smtp.messages), 1)
        body = self.smtp.messages[0][2].decode()
        self.assertIn("2 new internships", body)
        self.assertIn("&lt;b&gt;", body)

    def test_failed_send_is_retried(self):
        self.feed.append(item(2, title="QA Intern"))
        with mock.patch.object(mailer, "_connect", side_effect=OSError("offline")):
            self.assertEqual(checker.run_check(self.s, self.cfg)["emailed"], 0)
        self.assertIn("offline", self.s.get("mail_error"))
        self.assertEqual(checker.run_check(self.s, self.cfg)["emailed"], 1)
        self.assertEqual(self.s.get("mail_error"), "")


class ServerSecurity(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        p = mock.patch.object(config, "CONFIG_PATH", Path(self.dir.name) / "config.json")
        p.start()
        self.addCleanup(p.stop)
        s = store.Store(Path(self.dir.name) / "t.db")
        self.srv = server.Server(0, s, checker.Scheduler(s))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def call(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=5)
        headers = {k.replace("_", "-"): v for k, v in headers.items()}
        c.request(method, path, json.dumps(body) if body is not None else None, headers)
        r = c.getresponse()
        out = r.status, r.read().decode()
        c.close()
        return out

    def test_requests(self):
        tok = self.srv.token
        self.assertEqual(self.call("GET", "/")[0], 200)
        self.assertEqual(self.call("GET", "/api/jobs", Host="evil.com")[0], 403)
        self.assertEqual(self.call("POST", "/api/settings", {"interval_minutes": 30})[0], 403)
        self.assertEqual(self.call("POST", "/api/settings", {}, X_Token=tok, Origin="http://evil.com")[0], 403)
        self.assertEqual(self.call("POST", "/api/settings", {"interval_minutes": 30}, X_Token=tok)[0], 200)
        self.assertEqual(config.load()["interval_minutes"], 30)
        for bad in [{"interval_minutes": 1}, {"port": 1}, {"sender": "a\nb@c.com"}, {"smtp_host": "x y"}]:
            self.assertEqual(self.call("POST", "/api/settings", bad, X_Token=tok)[0], 400, bad)
        self.assertEqual(self.call("GET", "/../config.json")[0], 404)
        self.assertNotIn("pw", self.call("GET", "/api/status")[1].replace("password", ""))


if __name__ == "__main__":
    warnings.simplefilter("ignore")
    unittest.main()

"""Local web server: the interface and its JSON API. Listens on this Mac only."""
import hmac
import json
import secrets
import socketserver
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import checker, config, mailer, sources, store as store_module

PAGE = config.ROOT / "static" / "index.html"


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, store, scheduler):
        self.store, self.scheduler = store, scheduler
        self.token = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", port), Handler)
        self.hosts = {"127.0.0.1:%d" % self.server_port, "localhost:%d" % self.server_port}

    def server_bind(self):
        # Skips HTTPServer's reverse DNS lookup, which can stall for seconds.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, *args):
        pass

    def _send(self, status, body, kind="application/json", extra=()):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        for name, value in (("Content-Type", kind + "; charset=utf-8"), ("Content-Length", str(len(data))),
                            ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                            ("Referrer-Policy", "no-referrer"), ("X-Frame-Options", "DENY")) + tuple(extra):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self):
        # Stops other websites reaching this server through a domain pointed at 127.0.0.1.
        return self.headers.get("Host", "").lower() in self.server.hosts

    def do_GET(self):
        try:
            if not self._host_ok():
                return self._send(403, {"error": "Forbidden"})
            path = self.path.split("?")[0]
            if path == "/":
                nonce = secrets.token_urlsafe(16)
                page = PAGE.read_text().replace("{{TOKEN}}", self.server.token).replace("{{NONCE}}", nonce)
                csp = ("default-src 'none'; connect-src 'self'; style-src 'nonce-%s'; script-src 'nonce-%s'; "
                       "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'" % (nonce, nonce))
                return self._send(200, page.encode(), "text/html", (("Content-Security-Policy", csp),))
            if path == "/api/jobs":
                return self._send(200, self._jobs())
            if path == "/api/status":
                return self._send(200, self._status())
            self._send(404, {"error": "Not found"})
        except Exception as e:
            self._fail(e)

    def do_POST(self):
        try:
            origin = self.headers.get("Origin")
            if (not self._host_ok() or (origin and origin.lower() not in {"http://" + h for h in self.server.hosts})
                    or not hmac.compare_digest(self.headers.get("X-Token", "").encode(), self.server.token.encode())):
                return self._send(403, {"error": "This page is out of date. Reload it and try again."})
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= 100000:
                return self._send(413, {"error": "Request too large"})
            data = json.loads(self.rfile.read(length) or b"{}")
            action = getattr(self, "_post_" + self.path[len("/api/"):].replace("-", "_"), None) \
                if self.path.startswith("/api/") else None
            if action is None:
                return self._send(404, {"error": "Not found"})
            self._send(200, action(data) or {"ok": True})
        except (ValueError, KeyError, mailer.MailError) as e:
            self._send(400, {"error": "Missing value: %s" % e if isinstance(e, KeyError) else str(e)})
        except Exception as e:
            self._fail(e)

    def _fail(self, error):
        if isinstance(error, (BrokenPipeError, ConnectionResetError)):
            return
        traceback.print_exc()
        self._send(500, {"error": "Something went wrong: %s" % str(error)[:200]})

    # reads
    def _jobs(self):
        keep = ("id", "company", "title", "locations", "url", "posted", "first_seen", "saved", "applied",
                "hidden", "remote", "location_note", "roles")
        return [dict({k: j[k] for k in keep}, fresh=j["state"] != "baseline", closed=bool(j["closed_at"]))
                for j in self.server.store.jobs(config.load())]

    def _status(self):
        cfg, store, scheduler = config.load(), self.server.store, self.server.scheduler
        state = store.feeds()
        password = mailer.get_password(cfg)
        feeds = []
        for f in sources.all_feeds(cfg):
            s = state.get(f["url"], {})
            feeds.append({"name": f["name"], "kind": f["kind"], "ok": s.get("last_ok"), "error": s.get("error")})
        for f, c in zip(feeds[len(cfg["lists"]):], cfg["companies"]):
            f["token"] = c["token"]
        return {"running": scheduler.running, "error": scheduler.error, "last_check": store.get("last_check"),
                "next_check": scheduler.next_due(cfg), "last_email": store.get("last_email"),
                "mail_error": store.get("mail_error"), "mail_missing": mailer.missing_setup(cfg, password),
                "has_password": bool(password), "feeds": feeds,
                "settings": {k: cfg[k] for k in config.EDITABLE}}

    # changes
    def _post_check(self, data):
        self.server.scheduler.check_now()

    def _post_job(self, data):
        self.server.store.flag(int(data["id"]), data["flag"], data["value"])

    def _post_settings(self, data):
        config.update(data)

    def _post_password(self, data):
        mailer.set_password(config.load(), str(data["password"]))

    def _post_test_email(self, data):
        cfg = config.load()
        password = mailer.get_password(cfg)
        missing = mailer.missing_setup(cfg, password)
        if missing:
            raise ValueError("Still needed: %s" % missing)
        mailer.send(cfg, password, mailer.test_message())
        self.server.store.set(mail_error="")

    def _post_company_add(self, data):
        company = sources.parse_company_link(str(data["link"]))
        name = " ".join(str(data.get("name") or "").split())[:60]
        company["name"] = name or company["token"].replace("-", " ").title()
        try:
            raw, _ = sources.fetch(sources.BOARDS[company["board"]] % company["token"], timeout=30)
            found = sources.normalize(raw, company["board"], company["name"])
        except Exception:
            raise ValueError("No public job board was found at that link")
        config.add_company(company)
        self.server.scheduler.check_now()
        return {"ok": True, "message": "Added %s (%d internships open now)" % (company["name"], len(found))}

    def _post_company_remove(self, data):
        config.remove_company(data["board"], data["token"])
        self.server.scheduler.check_now()


def main():
    cfg = config.load()
    store = store_module.Store(config.DATA_DIR / "jobs.db")
    scheduler = checker.Scheduler(store)
    server = Server(cfg["port"], store, scheduler)  # fails here if already running, before any check
    scheduler.start()
    print("Job Watcher is at http://127.0.0.1:%d" % server.server_port)
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

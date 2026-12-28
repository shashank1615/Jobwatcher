"""Non-secret settings, stored in config.json. The email password lives in Keychain."""
import copy
import json
import os
import re
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
COMPANIES_PATH = ROOT / "companies.json"   # starter list; copied into config.json on first change
DATA_DIR = ROOT / "data"
ROLE_NAMES = ["software", "web", "qa", "data", "it"]

_RAW = "https://raw.githubusercontent.com/%s/dev/.github/scripts/listings.json"
DEFAULTS = {
    "lists": [
        {"name": "SimplifyJobs list", "url": _RAW % "SimplifyJobs/Summer2027-Internships"},
        {"name": "vanshb03 list", "url": _RAW % "vanshb03/Summer2027-Internships"},
    ],
    "roles": list(ROLE_NAMES),
    "include_words": [],
    "exclude_words": [],
    "interval_minutes": 60,
    "sender": "",
    "recipient": "",
    "smtp_host": "smtp.gmail.com",
    "smtp_port": 465,
    "port": 8765,
}
EDITABLE = ("roles", "include_words", "exclude_words", "interval_minutes",
            "sender", "recipient", "smtp_host", "smtp_port")
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)+")
_lock = threading.Lock()


def load(path=None):
    path = Path(path or CONFIG_PATH)
    cfg = copy.deepcopy(DEFAULTS)
    cfg["companies"] = json.loads(COMPANIES_PATH.read_text()) if COMPANIES_PATH.exists() else []
    if path.exists():
        # A malformed file raises: silently resetting would lose the user's settings.
        cfg.update(json.loads(path.read_text()))
    return cfg


def _whole(value, name, low, high):
    if isinstance(value, bool) or not re.fullmatch(r"\d{1,6}", str(value).strip()):
        raise ValueError("%s must be a whole number" % name)
    number = int(value)
    if not low <= number <= high:
        raise ValueError("%s must be between %d and %d" % (name, low, high))
    return number


def validate(changes):
    """Return cleaned changes, or raise ValueError with a message for the user."""
    out = {}
    for key, value in changes.items():
        if key not in EDITABLE:
            raise ValueError("Unknown setting: %s" % key)
        if key == "roles":
            if not isinstance(value, list) or any(r not in ROLE_NAMES for r in value):
                raise ValueError("Unknown role")
            value = [r for r in ROLE_NAMES if r in value]
        elif key in ("include_words", "exclude_words"):
            if not isinstance(value, list) or any(not isinstance(w, str) for w in value):
                raise ValueError("Words must be a list of text")
            value = [w.strip()[:60] for w in value if w.strip()][:50]
        elif key == "interval_minutes":
            value = _whole(value, "Check interval", 15, 1440)
        elif key == "smtp_port":
            value = _whole(value, "Mail server port", 1, 65535)
        elif key in ("sender", "recipient"):
            value = str(value).strip()
            if value and not _EMAIL.fullmatch(value):
                raise ValueError("The %s address is not a valid email address" % key)
        elif key == "smtp_host":
            value = str(value).strip().lower()
            if not re.fullmatch(r"[a-z0-9][a-z0-9.\-]*", value):
                raise ValueError("Mail server is not a valid host name")
        out[key] = value
    return out


def _modify(change, path):
    path = Path(path or CONFIG_PATH)
    with _lock:
        cfg = load(path)
        change(cfg)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, indent=2) + "\n")
        os.chmod(str(tmp), 0o600)
        os.replace(str(tmp), str(path))
    return cfg


def update(changes, path=None):
    clean = validate(changes)
    return _modify(lambda cfg: cfg.update(clean), path)


def add_company(company, path=None):
    def change(cfg):
        if any(c["board"] == company["board"] and c["token"].lower() == company["token"].lower()
               for c in cfg["companies"]):
            raise ValueError("%s is already on the list" % company["name"])
        cfg["companies"].append(company)
    return _modify(change, path)


def remove_company(board, token, path=None):
    def change(cfg):
        cfg["companies"] = [c for c in cfg["companies"] if (c["board"], c["token"]) != (board, token)]
    return _modify(change, path)

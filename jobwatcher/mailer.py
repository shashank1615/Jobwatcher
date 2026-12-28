"""Build and send alert emails. The password is kept in the macOS Keychain."""
import datetime
import html
import smtplib
import ssl
import subprocess
from email.message import EmailMessage

SERVICE = "jobwatcher-smtp"
BATCH = 150
ROLE_LABELS = {"software": "Software", "web": "Web", "qa": "QA", "data": "Data", "it": "IT", "custom": "Your words"}


class MailError(Exception):
    """A problem worth showing to the user as written."""


def _account(cfg):
    # Tied to the server too, so a password is never sent to a different mail server.
    return "%s|%s" % (cfg["sender"].lower(), cfg["smtp_host"])


def set_password(cfg, password):
    if not cfg["sender"]:
        raise ValueError("Save the sender address first")
    password = password.strip()
    if cfg["smtp_host"] == "smtp.gmail.com":
        password = password.replace(" ", "")  # Google shows app passwords in groups of four
    if not password or len(password) > 200 or any(not 32 <= ord(ch) < 127 for ch in password):
        raise ValueError("That password is empty or has characters that cannot be used")
    quoted = password.replace("\\", "\\\\").replace('"', '\\"')
    # Sent on standard input: command-line arguments are visible to other programs.
    subprocess.run(["/usr/bin/security", "-i"], universal_newlines=True, capture_output=True, timeout=30,
                   input='add-generic-password -U -s %s -a "%s" -w "%s"\n' % (SERVICE, _account(cfg), quoted))
    if get_password(cfg) != password:
        raise MailError("Keychain did not save the password")


def get_password(cfg):
    if not cfg["sender"]:
        return None
    r = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", SERVICE, "-a", _account(cfg), "-w"],
                       universal_newlines=True, capture_output=True, timeout=30)
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


def missing_setup(cfg, password):
    """What still has to be filled in before email can work, or ''."""
    missing = [label for label, ok in (("sender address", cfg["sender"]), ("recipient address", cfg["recipient"]),
                                       ("app password", password)) if not ok]
    return ", ".join(missing)


def _connect(cfg):
    context = ssl.create_default_context()
    if cfg["smtp_port"] == 465:
        return smtplib.SMTP_SSL(cfg["smtp_host"], 465, timeout=30, context=context)
    server = smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=30)
    try:
        server.starttls(context=context)
    except Exception:
        server.close()
        raise
    return server


def send(cfg, password, msg):
    msg["From"], msg["To"] = cfg["sender"], cfg["recipient"]
    server = None
    try:
        server = _connect(cfg)
        server.login(cfg["sender"], password)
        server.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise MailError("The mail server rejected the sign-in. For Gmail, use an app password, "
                        "not your normal password.")
    except (smtplib.SMTPException, OSError) as e:
        raise MailError("Email could not be sent: %s" % e)
    finally:
        if server is not None:
            try:
                server.quit()
            except (smtplib.SMTPException, OSError):
                pass  # the message was already accepted or the error already raised


def test_message():
    msg = EmailMessage()
    msg["Subject"] = "Job Watcher test"
    msg.set_content("Email alerts are working. You will get a message here when new internships match.")
    return msg


def jobs_message(jobs, page_url):
    msg = EmailMessage()
    count = len(jobs)
    msg["Subject"] = ("New internship: %s at %s" % (jobs[0]["title"], jobs[0]["company"]) if count == 1
                      else "%d new internships" % count)
    text, rows = [], []
    for role, label in ROLE_LABELS.items():
        group = [j for j in jobs if j["roles"][0] == role]  # each job once, under its first role
        if not group:
            continue
        text.append("%s (%d)\n" % (label.upper(), len(group)))
        rows.append('<h2 style="font-size:16px;margin:24px 0 4px">%s (%d)</h2>' % (label, len(group)))
        for j in group:
            place = "; ".join(j["locations"][:4]) or "Location not stated"
            if len(j["locations"]) > 4:
                place += " and %d more" % (len(j["locations"]) - 4)
            if j["location_note"]:
                place += " (%s)" % j["location_note"].lower()
            day = datetime.datetime.fromtimestamp(j["posted"])
            detail = "%s | %s | posted %s %d" % (j["company"], place, day.strftime("%b"), day.day)
            text.append("%s\n%s\n%s\n" % (j["title"], detail, j["url"]))
            rows.append('<p style="margin:12px 0"><a href="%s" style="font-weight:600">%s</a><br>'
                        '<span style="color:#555">%s</span></p>'
                        % (html.escape(j["url"], quote=True), html.escape(j["title"]), html.escape(detail)))
    footer = "See all jobs or change alerts on your Mac: %s" % page_url
    msg.set_content("\n".join(text) + "\n" + footer + "\n")
    msg.add_alternative('<div style="font:15px/1.5 -apple-system,Arial,sans-serif;max-width:640px">%s'
                        '<p style="color:#555;margin-top:28px">%s</p></div>'
                        % ("".join(rows), html.escape(footer)), subtype="html")
    return msg

"""Mail over IMAP and SMTP, always encrypted with the certificate checked.

Reading never marks a message as read: the mailbox is opened read only and
every fetch uses BODY.PEEK. `mail_mode` limits what can be written.
"""
from __future__ import annotations

import datetime as dt
import email
import email.policy
import email.utils
import imaplib
import re
import smtplib
import ssl
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from email.message import EmailMessage
from html.parser import HTMLParser

from . import TIMEOUT, CheckResult, ConnectorError, checked, has_control, one_line

SETTINGS = ("mail_provider", "mail_address", "mail_password", "mail_imap_host",
            "mail_imap_port", "mail_smtp_host", "mail_smtp_port", "mail_mode")
# provider -> (IMAP host, IMAP port, SMTP host, SMTP port). Port 465 is TLS from
# the first byte; any other SMTP port must upgrade with STARTTLS.
PRESETS = {
    "gmail": ("imap.gmail.com", 993, "smtp.gmail.com", 465),
    "icloud": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587),
    "fastmail": ("imap.fastmail.com", 993, "smtp.fastmail.com", 465),
    "yahoo": ("imap.mail.yahoo.com", 993, "smtp.mail.yahoo.com", 465),
}
UNSUPPORTED_DOMAINS = ("outlook.com", "hotmail.com", "live.com", "msn.com")

# The client classes, looked up at call time so tests can swap them.
IMAP_CLASS = imaplib.IMAP4_SSL
SMTP_SSL_CLASS = smtplib.SMTP_SSL
SMTP_STARTTLS_CLASS = smtplib.SMTP

MAX_RESULTS = 50
MAX_TEXT = 20_000
MAX_FETCH = 2 * 1024 * 1024
MAX_FULL_MESSAGE = 30 * 1024 * 1024
MAX_RECIPIENTS = 20
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_ADDRESS = re.compile(r"[^@\s<>()\[\],;:\"\\]+@[^@\s<>()\[\],;:\"\\]+")

_NO_CERT = "The mail server's security certificate could not be verified."
_NO_REACH = "Could not reach the mail server. Check the server name and port."


@dataclass
class Account:
    address: str
    password: str = field(repr=False)
    provider: str
    imap_host: str
    imap_port: int
    smtp_host: str
    smtp_port: int
    mode: str

    def refused(self) -> str:
        who = {"gmail": "Google", "icloud": "Apple", "fastmail": "Fastmail",
               "yahoo": "Yahoo"}.get(self.provider, "The mail server")
        return f"{who} refused the password. Use an app password, not your normal one."


def account(settings: dict) -> Account:
    provider = (settings.get("mail_provider") or "").strip().lower()
    address = (settings.get("mail_address") or "").strip()
    password = settings.get("mail_password") or ""
    if provider in ("", "none"):
        raise ConnectorError("Mail is not set up. Choose a mail provider first.")
    if not _ADDRESS.fullmatch(address) or has_control(address):
        raise ConnectorError("Enter your full mail address.")
    if address.rsplit("@", 1)[1].lower() in UNSUPPORTED_DOMAINS:
        raise ConnectorError("Personal Outlook accounts are not supported yet.")
    if not password or has_control(password):
        raise ConnectorError("Enter the app password for your mail.")
    if provider in PRESETS:
        imap_host, imap_port, smtp_host, smtp_port = PRESETS[provider]
        if provider == "gmail":  # shown in groups of four; the spaces are not part of it
            password = password.replace(" ", "")
    elif provider == "other":
        imap_host = (settings.get("mail_imap_host") or "").strip()
        smtp_host = (settings.get("mail_smtp_host") or "").strip()
        if not imap_host:
            raise ConnectorError("Enter the IMAP server name.")
        try:
            imap_port = int(settings.get("mail_imap_port") or 993)
            smtp_port = int(settings.get("mail_smtp_port") or 465)
        except ValueError:
            raise ConnectorError("A mail server port must be a number.") from None
    else:
        raise ConnectorError("That mail provider is not known.")
    mode = (settings.get("mail_mode") or "read").strip().lower()
    if mode not in ("draft", "send"):
        mode = "read"  # anything unexpected gets the narrowest access
    return Account(address, password, provider, imap_host, imap_port, smtp_host, smtp_port, mode)


def _require(acct: Account, *modes: str) -> None:
    if acct.mode not in modes:
        raise ConnectorError(f"Mail is set to '{acct.mode}', which does not allow this. "
                             "The owner changes it with the mail_mode setting.")


# ---------------------------------------------------------------- connections

@contextmanager
def _imap(acct: Account):
    try:
        conn = IMAP_CLASS(acct.imap_host, acct.imap_port,
                          ssl_context=ssl.create_default_context(), timeout=TIMEOUT)
    except ssl.SSLCertVerificationError:
        raise ConnectorError(_NO_CERT) from None
    except (OSError, imaplib.IMAP4.error):
        raise ConnectorError(_NO_REACH) from None
    try:
        try:
            conn.login(acct.address, acct.password)
        except imaplib.IMAP4.abort:
            raise ConnectorError(_NO_REACH) from None
        except (imaplib.IMAP4.error, UnicodeError):
            raise ConnectorError(acct.refused()) from None
        yield conn
    except (OSError, imaplib.IMAP4.error):
        # The server's own words are dropped: they can echo the command.
        raise ConnectorError("The mail server refused the request or stopped answering.") from None
    finally:
        try:
            conn.logout()
        except Exception:
            pass


@contextmanager
def _smtp(acct: Account):
    if not acct.smtp_host:
        raise ConnectorError("Enter the SMTP server name.")
    conn = None
    try:
        context = ssl.create_default_context()
        if acct.smtp_port == 465:
            conn = SMTP_SSL_CLASS(acct.smtp_host, acct.smtp_port, timeout=TIMEOUT, context=context)
        else:
            conn = SMTP_STARTTLS_CLASS(acct.smtp_host, acct.smtp_port, timeout=TIMEOUT)
            conn.starttls(context=context)  # raises if not offered: never goes on in the clear
        conn.login(acct.address, acct.password)
        yield conn
    except ssl.SSLCertVerificationError:
        raise ConnectorError(_NO_CERT) from None
    except smtplib.SMTPAuthenticationError:
        raise ConnectorError(acct.refused()) from None
    except smtplib.SMTPRecipientsRefused:
        raise ConnectorError("The mail server refused every recipient.") from None
    except smtplib.SMTPNotSupportedError:
        raise ConnectorError("The mail server does not offer an encrypted sign-in.") from None
    except UnicodeError:
        raise ConnectorError(acct.refused()) from None
    except smtplib.SMTPResponseException:
        raise ConnectorError("The mail server refused the message.") from None
    except OSError:
        raise ConnectorError(_NO_REACH) from None
    finally:
        if conn is not None:
            try:
                conn.quit()
            except Exception:
                conn.close()


def _open_inbox(conn) -> None:
    status, _ = conn.select("INBOX", readonly=True)
    if status != "OK":
        raise ConnectorError("The inbox could not be opened.")


# ---------------------------------------------------------------- reading

def _quoted(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _term(value, name: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or has_control(value):
        raise ConnectorError(f"'{name}' must be one line of text.")
    return value


def _search_uids(conn, sender, subject, text, unread, since) -> list:
    base, literals = [], []
    for key, value in (("FROM", sender), ("SUBJECT", subject), ("TEXT", text)):
        if not value:
            continue
        if value.isascii():
            base += [key, _quoted(value)]
        else:
            literals.append((key, value.encode("utf-8")))
    if unread:
        base.append("UNSEEN")
    if since:
        try:
            day = dt.date.fromisoformat(since)
        except (TypeError, ValueError):
            raise ConnectorError("'since' must be a date like 2026-01-31.") from None
        base += ["SINCE", f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"]

    def run(*criteria):
        status, data = conn.uid("SEARCH", *criteria)
        if status != "OK":
            raise ConnectorError("The mail server could not run that search.")
        return {int(n) for n in (data[0] or b"").split()}

    if not literals:
        return sorted(run(*(base or ["ALL"])), reverse=True)
    found = None
    for key, raw in literals:  # one literal per command, so one search each
        conn.literal = raw
        hits = run("CHARSET", "UTF-8", *base, key)
        found = hits if found is None else found & hits
    return sorted(found, reverse=True)


def _fetched(data) -> list:
    """[(text around the literal, literal bytes)] from an IMAP FETCH answer."""
    out = []
    for item in data or []:
        if isinstance(item, tuple):
            out.append([item[0], item[1]])
        elif isinstance(item, bytes) and out:
            out[-1][0] += b" " + item
    return out


def _header(msg, name: str) -> str:
    try:
        return one_line(msg.get(name, ""))
    except Exception:  # the parser raises on some malformed headers
        return ""


def search(settings, sender=None, subject=None, text=None, unread=False, since=None,
           limit=20) -> list:
    acct = account(settings)
    sender, subject = _term(sender, "sender"), _term(subject, "subject")
    text = _term(text, "text")
    limit = max(1, min(int(limit or 20), MAX_RESULTS))
    with _imap(acct) as conn:
        _open_inbox(conn)
        uids = _search_uids(conn, sender, subject, text, unread, since)[:limit]
        if not uids:
            return []
        status, data = conn.uid("FETCH", ",".join(map(str, uids)),
                                "(UID FLAGS BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE)])")
        if status != "OK":
            raise ConnectorError("The mail server could not list those messages.")
    found = {}
    for meta, raw in _fetched(data):
        uid = re.search(rb"\bUID (\d+)", meta)
        if not uid:
            continue
        flags = re.search(rb"FLAGS \(([^)]*)\)", meta)
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        found[int(uid.group(1))] = {
            "id": uid.group(1).decode(),
            "from": _header(msg, "from"), "to": _header(msg, "to"),
            "subject": _header(msg, "subject"), "date": _header(msg, "date"),
            "unread": bool(flags) and b"\\seen" not in flags.group(1).lower(),
        }
    return [found[u] for u in uids if u in found]


class _HtmlText(HTMLParser):
    SKIP = {"script", "style", "head", "title", "template", "noscript"}
    BREAKS = {"p", "div", "br", "li", "tr", "table", "ul", "ol", "blockquote",
              "h1", "h2", "h3", "h4", "h5", "h6", "hr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skipping = [], []

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.skipping = []  # a head that was never closed
        if tag in self.SKIP:
            self.skipping.append(tag)
        elif tag in self.BREAKS:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.skipping:
            self.skipping.remove(tag)
        elif tag in self.BREAKS:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skipping:
            self.out.append(data)


def html_to_text(html: str) -> str:
    parser = _HtmlText()
    parser.feed(html)
    parser.close()
    lines = [" ".join(l.split()) for l in "".join(parser.out).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _decode(part) -> str:
    raw = part.get_payload(decode=True) or b""
    try:
        return raw.decode(part.get_content_charset() or "utf-8", "replace")
    except LookupError:
        return raw.decode("utf-8", "replace")


def _extract(msg):
    """(plain text, [{name, size}]). Attachment contents are never returned."""
    plain, html, attachments = [], [], []

    def walk(part, depth=0):
        if depth > 20:
            return
        if part.get_content_maintype() == "multipart":
            for sub in part.get_payload() if part.is_multipart() else []:
                walk(sub, depth + 1)
            return
        try:
            name = part.get_filename()
            disposition = part.get_content_disposition()
        except Exception:
            name, disposition = None, "attachment"
        kind = part.get_content_type()
        if name or disposition == "attachment" or kind not in ("text/plain", "text/html"):
            if part.is_multipart():  # an attached message
                size = sum(len(p.as_bytes()) for p in part.get_payload())
            else:
                size = len(part.get_payload(decode=True) or b"")
            attachments.append({"name": one_line(name or "(no name)", 200), "size": size})
        elif kind == "text/plain":
            plain.append(_decode(part))
        else:
            html.append(_decode(part))

    walk(msg)
    text = "\n\n".join(p.strip() for p in plain if p.strip())
    if not text:
        text = "\n\n".join(html_to_text(h) for h in html)
    return text.replace("\r\n", "\n"), attachments


def read(settings, message_id) -> dict:
    acct = account(settings)
    uid = str(message_id or "")
    if not re.fullmatch(r"[0-9]{1,12}", uid):
        raise ConnectorError("'id' must be a message id from mail_search.")
    with _imap(acct) as conn:
        _open_inbox(conn)
        _, data = conn.uid("FETCH", uid, "(UID RFC822.SIZE)")
        sizes = [re.search(rb"RFC822\.SIZE (\d+)", d) for d in data or [] if isinstance(d, bytes)]
        if not sizes or not sizes[0]:
            raise ConnectorError("No message has that id.")
        partial = int(sizes[0].group(1)) > MAX_FULL_MESSAGE
        _, data = conn.uid("FETCH", uid, f"(BODY.PEEK[]<0.{MAX_FETCH}>)" if partial
                           else "(BODY.PEEK[])")
    items = _fetched(data)
    if not items:
        raise ConnectorError("No message has that id.")
    msg = email.message_from_bytes(items[0][1], policy=email.policy.default)
    text, attachments = _extract(msg)
    out = {"id": uid, "from": _header(msg, "from"), "to": _header(msg, "to"),
           "cc": _header(msg, "cc"), "subject": _header(msg, "subject"),
           "date": _header(msg, "date"), "text": text[:MAX_TEXT], "attachments": attachments}
    if partial:
        out["note"] = "Very large message: only the start was read."
    elif len(text) > MAX_TEXT:
        out["note"] = "Long message: the text is cut off."
    return out


# ---------------------------------------------------------------- writing

def _recipients(value, name: str) -> list:
    values = value if isinstance(value, list) else [value] if value else []
    out = []
    for item in values:
        if not isinstance(item, str) or has_control(item):
            raise ConnectorError(f"'{name}' must not contain line breaks.")
        for address in item.split(","):
            address = address.strip()
            if not address:
                continue
            if not address.isascii() or not _ADDRESS.fullmatch(address):
                raise ConnectorError(f"'{name}' must be plain mail addresses, "
                                     "separated by commas.")
            out.append(address)
    return out


def compose(acct: Account, to, subject, body, cc=None) -> EmailMessage:
    to, cc = _recipients(to, "to"), _recipients(cc, "cc")
    if not to:
        raise ConnectorError("Say who the message is to.")
    if len(to) + len(cc) > MAX_RECIPIENTS:
        raise ConnectorError(f"At most {MAX_RECIPIENTS} recipients.")
    if not isinstance(subject, str) or not subject.strip() or has_control(subject):
        raise ConnectorError("'subject' must be one line of text.")
    if not isinstance(body, str) or not body.strip():
        raise ConnectorError("'body' must have some text.")
    msg = EmailMessage()
    msg["From"] = acct.address
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Subject"] = subject
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain=acct.address.rsplit("@", 1)[1])
    msg.set_content(body)
    return msg


def _drafts_folder(conn) -> str:
    """The folder flagged \\Drafts (SPECIAL-USE), quoted for a command. A server
    that flags nothing may still have a folder named Drafts."""
    status, data = conn.list()
    if status != "OK":
        raise ConnectorError("The mail folders could not be listed.")
    named = ""
    for item in data or []:
        literal = item[1] if isinstance(item, tuple) else None
        line = item[0] if isinstance(item, tuple) else item
        match = re.match(rb'\(([^)]*)\)\s+(?:NIL|"(?:\\.|[^"\\])*")\s+(.*)$', line or b"")
        if not match:
            continue
        if literal is not None:
            name = _quoted(literal.decode("utf-8", "replace"))
        else:
            name = match.group(2).decode("utf-8", "replace").strip()
            if not name.startswith('"'):
                name = _quoted(name)
        flags = match.group(1).lower().split()
        if b"\\drafts" in flags:
            return name
        if name.lower() == '"drafts"':
            named = name
    if named:
        return named
    raise ConnectorError("No Drafts folder was found in this mailbox.")


def draft(settings, to, subject, body, cc=None) -> dict:
    acct = account(settings)
    _require(acct, "draft", "send")
    msg = compose(acct, to, subject, body, cc)
    with _imap(acct) as conn:
        folder = _drafts_folder(conn)
        status, _ = conn.append(folder, r"(\Draft)", imaplib.Time2Internaldate(time.time()),
                                msg.as_bytes(policy=email.policy.SMTP))
        if status != "OK":
            raise ConnectorError("The draft could not be saved.")
    return {"saved": True, "folder": one_line(folder.strip('"'))}


def send(settings, to, subject, body, cc=None) -> dict:
    acct = account(settings)
    _require(acct, "send")
    msg = compose(acct, to, subject, body, cc)
    with _smtp(acct) as conn:
        refused = conn.send_message(msg)
    out = {"sent": True, "to": msg["To"]}
    if refused:
        out["refused"] = sorted(refused)
    return out


@checked
def check(answers) -> CheckResult:
    acct = account(answers)
    with _imap(acct) as conn:
        _open_inbox(conn)
        if acct.mode != "read":
            _drafts_folder(conn)
    if acct.mode == "send":
        with _smtp(acct):
            pass
    can = {"read": "read", "draft": "read and saved as drafts",
           "send": "read, drafted and sent"}[acct.mode]
    return CheckResult(True, f"Connected. Mail can be {can}.", {"mode": acct.mode})

"""Mail connector against loopback IMAP and SMTP fakes."""
import imaplib
import shutil
import smtplib
import socket
import socketserver
import ssl
import subprocess
import threading
from email.message import EmailMessage

import pytest

from connector_fakes import fake_imap, fake_smtp, imap_class, smtp_classes, stop
from connectors import ConnectorError, mail

SECRET = "app-pass"


def raw(subject, body="Hello", html=None, attach=None, sender="Alex <alex@example.com>"):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, "hearth@example.com", subject
    msg["Date"] = "Tue, 01 Dec 2026 10:00:00 +0000"
    if html:
        msg.set_content(html, subtype="html")
    else:
        msg.set_content(body)
    if attach:
        msg.add_attachment(attach[1], maintype="application", subtype="pdf", filename=attach[0])
    return msg.as_bytes().replace(b"\n", b"\r\n")


def settings(**extra):
    return {"mail_provider": "fastmail", "mail_address": "hearth@example.com",
            "mail_password": SECRET, **extra}


@pytest.fixture
def servers(monkeypatch):
    imap = fake_imap({
        3: (raw("Old news"), {"\\Seen"}),
        7: (raw("Invoice", attach=("invoice.pdf", b"x" * 1234)), set()),
        9: (raw("Page", html="<html><head><style>p{color:red}</style></head><body><p>Dear you</p>"
                             "<script>steal()</script><div>Second line</div></body></html>"), set()),
    })
    smtp = fake_smtp()
    seen_imap, seen_smtp = [], []
    ssl_cls, starttls_cls = smtp_classes(smtp, seen_smtp)
    monkeypatch.setattr(mail, "IMAP_CLASS", imap_class(imap, seen_imap))
    monkeypatch.setattr(mail, "SMTP_SSL_CLASS", ssl_cls)
    monkeypatch.setattr(mail, "SMTP_STARTTLS_CLASS", starttls_cls)
    yield imap, smtp, seen_imap, seen_smtp
    stop(imap)
    stop(smtp)


def test_defaults_are_the_tls_classes():
    assert mail.IMAP_CLASS is imaplib.IMAP4_SSL
    assert mail.SMTP_SSL_CLASS is smtplib.SMTP_SSL


def test_search_newest_first_and_marks_nothing_read(servers):
    imap, _, seen, _ = servers
    found = mail.search(settings())
    assert [m["id"] for m in found] == ["9", "7", "3"]
    assert [m["unread"] for m in found] == [True, True, False]
    assert found[1]["subject"] == "Invoice" and "alex@example.com" in found[1]["from"]
    assert imap.messages[7]["flags"] == set()
    assert any(c.startswith("EXAMINE") for c in imap.commands)
    assert not any(c.startswith("SELECT") for c in imap.commands)
    fetches = [c for c in imap.commands if "BODY" in c]
    assert fetches and all("BODY.PEEK[" in c for c in fetches)
    context = seen[0]["context"]
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert seen[0]["timeout"] == 10


def test_search_criteria(servers):
    imap = servers[0]
    assert [m["id"] for m in mail.search(settings(), subject="Invoice", unread=True)] == ["7"]
    mail.search(settings(), sender="Alex", since="2026-01-31", limit=500)
    assert any('FROM "Alex" SINCE 31-Jan-2026' in c for c in imap.commands)
    mail.search(settings(), text="Grüße")
    assert any("CHARSET UTF-8" in c and c.endswith("TEXT") for c in imap.commands)
    assert len(mail.search(settings(), limit=1)) == 1


@pytest.mark.parametrize("bad", ['a"\r\nA1 DELETE INBOX', "a\nb"])
def test_search_refuses_command_injection(servers, bad):
    with pytest.raises(ConnectorError):
        mail.search(settings(), subject=bad)
    assert not servers[0].commands


def test_read_strips_html_and_lists_attachments(servers):
    imap = servers[0]
    page = mail.read(settings(), "9")
    assert page["text"] == "Dear you\n\nSecond line"
    invoice = mail.read(settings(), "7")
    assert invoice["attachments"] == [{"name": "invoice.pdf", "size": 1234}]
    assert "xxxx" not in str(invoice)
    assert imap.messages[9]["flags"] == set() and imap.messages[7]["flags"] == set()
    bodies = [c for c in imap.commands if "BODY" in c]
    assert len(bodies) == 2 and all("BODY.PEEK[" in c for c in bodies)
    with pytest.raises(ConnectorError, match="No message"):
        mail.read(settings(), "99")
    with pytest.raises(ConnectorError):
        mail.read(settings(), "1 (BODY[])")


@pytest.mark.parametrize("mode", [None, "read", "nonsense"])
def test_read_mode_refuses_draft_and_send(servers, mode):
    imap, smtp, _, _ = servers
    chosen = settings(**({"mail_mode": mode} if mode else {}))
    for call in (mail.draft, mail.send):
        with pytest.raises(ConnectorError, match="does not allow"):
            call(chosen, "a@example.com", "Hi", "Body")
    assert not imap.appended and not smtp.sent and not imap.commands


def test_draft_mode_saves_to_the_flagged_folder_and_refuses_send(servers):
    imap, smtp, _, _ = servers
    out = mail.draft(settings(mail_mode="draft"), "a@example.com", "Hi", "Body text")
    assert out == {"saved": True, "folder": "[Mail]/Entw&APw-rfe"}
    command, message = imap.appended[0]
    assert command.startswith('APPEND "[Mail]/Entw&APw-rfe" (\\Draft)')
    assert b"To: a@example.com" in message and b"Body text" in message
    with pytest.raises(ConnectorError, match="does not allow"):
        mail.send(settings(mail_mode="draft"), "a@example.com", "Hi", "Body")
    assert not smtp.sent


def test_drafts_folder_missing(servers):
    servers[0].folders = ['(\\HasNoChildren) "/" "INBOX"']
    with pytest.raises(ConnectorError, match="No Drafts folder"):
        mail.draft(settings(mail_mode="draft"), "a@example.com", "Hi", "Body")


def test_send(servers):
    _, smtp, _, seen = servers
    out = mail.send(settings(mail_mode="send"), "a@example.com, b@example.com", "Hi", "Body",
                    cc="c@example.com")
    assert out == {"sent": True, "to": "a@example.com, b@example.com"}
    assert b"From: hearth@example.com" in smtp.sent[0] and b"Subject: Hi" in smtp.sent[0]
    assert sum(c.lower().startswith("rcpt") for c in smtp.commands) == 3
    assert seen[0]["tls"] == "implicit" and seen[0]["context"].check_hostname


def test_icloud_uses_starttls_on_587(servers):
    _, smtp, _, seen = servers
    mail.send(settings(mail_provider="icloud", mail_mode="send"), "a@example.com", "Hi", "Body")
    assert seen[0]["host"] == "smtp.mail.me.com" and seen[0]["port"] == 587
    assert seen[0]["tls"] == "starttls" and seen[0]["context"].verify_mode == ssl.CERT_REQUIRED


@pytest.mark.parametrize("to,subject", [
    ("a@example.com\r\nBcc: x@example.com", "Hi"),
    ("a@example.com\n", "Hi"),
    (["a@example.com", "b@example.com\nBcc: x@example.com"], "Hi"),
    ("a@example.com", "Hi\nBcc: x@example.com"),
    ("a@example.com", "Hi\u2028Bcc: x@example.com"),
    ("Alex <a@example.com>", "Hi"),
])
def test_header_injection_is_refused(servers, to, subject):
    imap, smtp, _, _ = servers
    for call in (mail.send, mail.draft):
        with pytest.raises(ConnectorError):
            call(settings(mail_mode="send"), to, subject, "Body")
    with pytest.raises(ConnectorError):
        mail.send(settings(mail_mode="send"), "a@example.com", "Hi", "Body", cc="x@y.z\nTo: q@y.z")
    assert not smtp.sent and not imap.appended


def test_newline_in_own_address_is_refused():
    with pytest.raises(ConnectorError):
        mail.account(settings(mail_address="hearth@example.com\nx"))


def test_providers():
    gmail = mail.account(settings(mail_provider="gmail", mail_password="abcd efgh"))
    assert (gmail.imap_host, gmail.smtp_port, gmail.password) == ("imap.gmail.com", 465, "abcdefgh")
    other = mail.account(settings(mail_provider="other", mail_imap_host="imap.example.com",
                                  mail_smtp_host="smtp.example.com", mail_smtp_port="587"))
    assert (other.imap_port, other.smtp_port) == (993, 587)
    assert SECRET not in repr(other)
    with pytest.raises(ConnectorError, match="Outlook"):
        mail.account(settings(mail_address="alex@outlook.com"))


def test_check(servers):
    imap, smtp, _, _ = servers
    ok = mail.check(settings(mail_mode="send"))
    assert ok.ok and ok.message == "Connected. Mail can be read, drafted and sent."
    assert any(c.upper().startswith("AUTH") for c in smtp.commands)
    bad = mail.check(settings(mail_provider="gmail", mail_password="wrong-secret"))
    assert not bad.ok and bad.message.startswith("Google refused the password")
    assert "wrong-secret" not in str(bad)  # the fake echoes the login line back
    smtp.accept = False
    refused = mail.check(settings(mail_mode="send"))
    assert not refused.ok and SECRET not in str(refused)
    assert not mail.check({"mail_provider": "none"}).ok
    assert not mail.check({}).ok


def test_unreachable_server_message(monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    result = mail.check(settings(mail_provider="other", mail_imap_host="127.0.0.1",
                                 mail_imap_port=str(port)))
    assert not result.ok and result.message.startswith("Could not reach the mail server")


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl to make a certificate")
def test_a_certificate_that_cannot_be_verified_is_refused(tmp_path):
    cert, key = tmp_path / "cert", tmp_path / "key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(cert)],
                   check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            try:
                with context.wrap_socket(self.request, server_side=True) as tls:
                    tls.sendall(b"* OK ready\r\n")
                    tls.recv(100)
            except OSError:
                pass

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        result = mail.check(settings(mail_provider="other", mail_imap_host="localhost",
                                     mail_imap_port=str(server.server_address[1])))
    finally:
        stop(server)
    assert not result.ok and "certificate could not be verified" in result.message

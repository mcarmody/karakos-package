"""The page on which a folder request is answered from another device.

The server is part of the Mac app and is tested in Swift
(desktop/macos/Tests/main.swift). Here: the page's three files, how build.sh
takes them, the script's "folders places", and the page in Chromium with its
virtual passkey against a stub server.

KARAKOS_APPROVE_SHOTS=DIR keeps a picture of each page.
"""
from __future__ import annotations

import base64
import http.server
import json
import os
import re
import threading
from pathlib import Path

import pytest

import test_macos_folders as shared
from test_macos_folders import ROOT, mac  # noqa: F401  (the fixture)

MAC_APP = ROOT / "desktop" / "macos"
PAGE = MAC_APP / "Resources" / "approve"
BUILD = (MAC_APP / "build.sh").read_text(encoding="utf-8")
HTML = (PAGE / "index.html").read_text(encoding="utf-8")
CSS = (PAGE / "approve.css").read_text(encoding="utf-8")
SCRIPT = (PAGE / "approve.js").read_text(encoding="utf-8")
FILES = ["approve.css", "approve.js", "index.html"]
SVG_NAMESPACE = "http://www.w3.org/2000/svg"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


# --- the files ---------------------------------------------------------------


def test_the_page_is_three_files():
    assert sorted(path.name for path in PAGE.iterdir()) == FILES


def test_no_inline_script_or_style():
    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", HTML, re.S | re.I)
    assert scripts, "the page has no script"
    for attributes, body in scripts:
        assert "src=" in attributes and not body.strip()
    assert not re.search(r"<style\b", HTML, re.I)
    assert not re.search(r"<[^>]*\s(style|on[a-z]+)\s*=", HTML, re.I)
    assert not re.search(r"javascript:", HTML, re.I)
    # The same from the script: the content rules would drop it.
    assert not re.search(r"""\.style\b|setAttribute\(\s*["'](style|on)|cssText""", SCRIPT)


def test_nothing_is_loaded_from_another_server():
    for name, text in (("index.html", HTML), ("approve.css", CSS), ("approve.js", SCRIPT)):
        found = re.findall(r"(?:https?:)?//[\w.-]+\.\w+[^\s\"')]*", text.replace(SVG_NAMESPACE, ""))
        assert not found, f"{name}: {found}"
    for target in re.findall(r"""\b(?:src|href)\s*=\s*["']([^"']*)""", HTML):
        assert target.startswith("/") and not target.startswith("//"), target
    assert not re.search(r"@import|url\(|@font-face", CSS)
    assert not re.search(r"\bimport\s*\(|^\s*import\s", SCRIPT, re.M)


def test_text_never_goes_in_as_markup():
    for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "DOMParser",
                 "createContextualFragment", "srcdoc", "eval(", "new Function"):
        assert word not in SCRIPT and word not in HTML, word


def test_the_server_sends_the_content_rules():
    source = (MAC_APP / "Sources" / "Core" / "ApprovalHTTP.swift").read_text(encoding="utf-8")
    assert f'("Content-Security-Policy", "{CSP}")' in source
    for header in ('("X-Content-Type-Options", "nosniff")', '("Referrer-Policy", "no-referrer")',
                   '("Cache-Control", "no-store")'):
        assert header in source


def test_build_copies_the_page():
    loop = re.search(r"for file in ([^;]+); do\n(.*?)\n    done", BUILD, re.S)
    assert loop, "build.sh has no loop that copies the page"
    assert sorted(loop.group(1).split()) == FILES
    assert ('cp "${SCRIPT_DIR}/Resources/approve/${file}" '
            '"${APP_DIR}/Contents/Resources/approve/${file}"') in loop.group(2)


def test_build_compiles_every_source():
    for folder in ("Core", "App"):
        for source in (MAC_APP / "Sources" / folder).glob("*.swift"):
            assert f'"${{SCRIPT_DIR}}/Sources/{folder}/{source.name}"' in BUILD, source.name


# --- the script --------------------------------------------------------------


@pytest.mark.skipif(shared.pytestmark.args[0], reason=shared.pytestmark.kwargs["reason"])
def test_places_says_which_folders_may_be_shared(mac):
    fine = mac.home / "Pictures" / "Family photos"
    library = mac.home / "Library"
    own = mac.home / "karakos"
    system = mac.system / "usr"
    for folder in (fine, library, own, system, mac.app):
        folder.mkdir(parents=True, exist_ok=True)
    asked = [fine, library, mac.home, own, mac.app, system, mac.home / "gone", fine.parent]
    result = mac.run("folders", "places", *map(str, asked))
    assert result.returncode == 0, result.stderr
    assert result.stdout.split("\n") == ["1", "0", "0", "0", "0", "0", "0", "1", ""]


# --- the page in a browser ---------------------------------------------------

ASK = {"id": "0123456789", "agent": "Hearth", "folder": "Family photos", "level": "look",
       "reason": "I can look through it and pick the best school photos of each year.",
       "asked_at": "2026-01-05T10:00:00Z"}
OTHER = {"id": "abcdef0123", "agent": "Ledger", "folder": None, "level": "change",
         "reason": "Where do you keep the invoices? I would like to read them to total the year.",
         "asked_at": "2026-01-05T11:00:00Z"}
# token: (name, parent token, trail of the folder's parents, shared, children)
TREE = {
    "home": ("Home folder", None, [], None, ["desktop", "documents", "pictures"]),
    "desktop": ("Desktop", "home", [], None, []),
    "documents": ("Documents", "home", [], None, ["bakery", "invoices", "recipes", "long"]),
    "pictures": ("Pictures", "home", [], None, ["photos"]),
    "photos": ("Family photos", "pictures", ["Pictures"], None, []),
    "bakery": ("Bakery", "documents", ["Documents"], None, []),
    "invoices": ("Invoices 2026", "documents", ["Documents"], None, []),
    "recipes": ("Recipes", "documents", ["Documents"], "look", []),
    "long": ("A folder with a very long name that goes on and on_and_on_without_a_break_at_all_2026",
             "documents", ["Documents"], None, []),
}


# --- the address the machine is told -----------------------------------------


def told(mac) -> list:
    log = mac.box / "folders.log"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


BAD_ADDRESSES = [
    "", "-h", "--help", "-https://approve.example", "approve.example", "http://approve.example",
    "https://", "https://approve.example/", "https://approve.example/path",
    "https://user@approve.example", "https://approve.example?n=1", "https://approve .example",
    "https://approve.example ", 'https://approve.example"', "https://'approve'.example",
    'https://a.example"; touch MARK; "', "https://$(touch MARK).example",
    "https://`touch MARK`.example", "https://a.example;touch MARK", "javascript:alert(1)",
    "https://192.0.2.5", "https://-a.example", "https://a-.example", "https://a..example",
    "https://approve.example:", "https://approve.example:0", "https://approve.example:65536",
    "https://approve.example:1:2", "https://" + "a." * 124 + "example",
    "https://" + "a" * 64 + ".example",
]


@pytest.mark.skipif(shared.pytestmark.args[0], reason=shared.pytestmark.kwargs["reason"])
def test_a_bad_address_runs_nothing(mac):
    mac.set("state", "Running")
    marker = mac.base / "marker"
    for value in BAD_ADDRESSES:
        result = mac.run("folders", "approve-address", value.replace("MARK", str(marker)))
        assert result.returncode == 2, (value, result.returncode, result.stderr)
    for args in ((), ("none", "extra"), ("https://approve.example", "none")):
        assert mac.run("folders", "approve-address", *args).returncode == 2, args
    assert mac.calls() == [], "refused before anything reaches the machine"
    assert not marker.exists()


@pytest.mark.skipif(shared.pytestmark.args[0], reason=shared.pytestmark.kwargs["reason"])
def test_a_good_address_reaches_the_machine(mac):
    mac.set("state", "Running")
    values = ["https://approve.example", "https://studio.tailnet.example:8443",
              "https://" + "a." * 122 + "example.a", "none"]
    for value in values:
        mac.ok("folders", "approve-address", value)
    assert told(mac) == [["address", value] for value in values]


@pytest.mark.skipif(shared.pytestmark.args[0], reason=shared.pytestmark.kwargs["reason"])
def test_the_address_needs_a_running_machine_that_takes_it(mac):
    mac.set("state", "Stopped")
    assert mac.run("folders", "approve-address", "none").returncode == 1
    assert told(mac) == []
    mac.set("state", "Running")
    mac.set("no_script")
    assert mac.run("folders", "approve-address", "none").returncode == 1


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


class Stub:
    """Answers as ApprovalService does. It checks no signature."""

    def __init__(self):
        self.requests = [dict(ASK)]
        self.answer = None
        self.signed_in = False
        self.code = "c" * 43
        self.seen = []
        self.challenges = {}
        self.conflict = None
        self.away = False
        stub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body=b"", kind="application/json"):
                if not isinstance(body, bytes):
                    body = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Content-Security-Policy", CSP)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path, _, query = self.path.partition("?")
                if path in ("/", "/add"):
                    return self.reply(200, HTML.encode(), "text/html; charset=utf-8")
                if path == "/approve.css":
                    return self.reply(200, CSS.encode(), "text/css; charset=utf-8")
                if path == "/approve.js":
                    return self.reply(200, SCRIPT.encode(), "text/javascript; charset=utf-8")
                if stub.away:
                    self.close_connection = True
                    return None
                if not path.startswith("/api/"):
                    return self.reply(404)
                if not stub.signed_in:
                    return self.reply(401)
                if path == "/api/requests":
                    return self.reply(200, {"mac": "the Mac mini", "requests": stub.requests, "answer": stub.answer})
                token = query.removeprefix("at=") or "home"
                if token == "desktop":
                    return self.reply(409, {"error": "needs_mac"})
                name, parent, trail, level, children = TREE[token]
                return self.reply(200, {
                    "here": {"token": token, "name": name, "home": token == "home", "shared": level},
                    "parent": parent, "trail": trail,
                    "folders": [{"token": c, "name": TREE[c][0], "shared": TREE[c][3]} for c in children]})

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                stub.seen.append((self.path, body, dict(self.headers)))
                if self.headers.get("Content-Type") != "application/json" or self.headers.get("Origin") != stub.origin:
                    return self.reply(403)
                return self.reply(*stub.post(self.path, body))

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://localhost:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def challenge(self, purpose: str) -> str:
        value = b64(os.urandom(32))
        self.challenges[value] = purpose
        return value

    def ceremony(self, body, purpose: str, kind: str) -> bool:
        client = json.loads(unb64(body["clientDataJSON"]))
        return (client["type"] == kind and client["origin"] == self.origin
                and self.challenges.pop(client["challenge"], None) == purpose)

    def post(self, path, body):
        if path == "/api/add/start":
            if body.get("code") != self.code:
                return 403, {"error": "invite"}
            return 200, {
                "challenge": self.challenge("add"), "rp": {"id": "localhost", "name": "Karakos"},
                "user": {"id": b64(b"u" * 16), "name": "Karakos", "displayName": "Karakos"},
                "pubKeyCredParams": [{"type": "public-key", "alg": -7}],
                "authenticatorSelection": {"residentKey": "required", "requireResidentKey": True,
                                           "userVerification": "required"},
                "attestation": "none", "excludeCredentials": [], "timeout": 120000}
        if path == "/api/add/finish":
            if not (body.get("attestationObject") and self.ceremony(body, "add", "webauthn.create")):
                return 403, {"error": "passkey"}
            return 200, {"name": body["name"]}
        if path == "/api/session/start":
            return 200, {"challenge": self.challenge("signIn"), "rpId": "localhost",
                         "userVerification": "required", "allowCredentials": [], "timeout": 120000}
        if path == "/api/session/finish":
            if not (body.get("signature") and body.get("userHandle")
                    and self.ceremony(body, "signIn", "webauthn.get")):
                return 403, {"error": "passkey"}
            self.signed_in = True
            self.credential = body["credentialId"]
            return 200, {}
        if not self.signed_in:
            return 401, {}
        _, _, _, request, verb = path.split("/")
        if self.conflict is not None:
            return 409, {"error": "conflict", **self.conflict}
        if verb == "prepare":
            name, shared_level = TREE[body["folder"]][0], TREE[body["folder"]][3]
            self.chosen = (name, body["level"])
            return 200, {"challenge": self.challenge(f"allow {request}"), "rpId": "localhost",
                         "credentialId": self.credential, "name": name, "level": body["level"],
                         "restarts": not (shared_level and body["level"] == "look"), "expires_in": 120}
        if verb == "allow":
            if not (body.get("signature") and self.ceremony(body, f"allow {request}", "webauthn.get")):
                return 403, {"error": "passkey"}
            self.answer = {"request": request, "agent": "Hearth", "folder": self.chosen[0],
                           "level": self.chosen[1], "phase": "working", "by": "Phone",
                           "at": "2026-01-05T18:42:00Z", "allowed": True}
            return 200, {}
        self.requests = [r for r in self.requests if r["id"] != request]
        return 200, {}

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Look:
    """One browser page with a virtual passkey, and the checks on each picture."""

    def __init__(self, browser, stub, size=(390, 844), scheme="light", motion="no-preference"):
        self.stub = stub
        self.context = browser.new_context(viewport={"width": size[0], "height": size[1]},
                                           color_scheme=scheme, reduced_motion=motion)
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        # A refusal of the server is logged by the browser; the page handles it.
        self.page.on("console", lambda message: message.type == "error"
                     and "Failed to load resource" not in message.text and self.errors.append(message.text))
        session = self.context.new_cdp_session(self.page)
        session.send("WebAuthn.enable")
        session.send("WebAuthn.addVirtualAuthenticator", {"options": {
            "protocol": "ctap2", "transport": "internal", "hasResidentKey": True,
            "hasUserVerification": True, "isUserVerified": True, "automaticPresenceSimulation": True}})

    def see(self, text):
        self.page.get_by_text(text).first.wait_for(timeout=15000)

    def press(self, name, exact=True):
        self.page.get_by_role("button", name=name, exact=exact).click(timeout=10000)

    def ready(self):
        """Until "Allow with passkey" can be pressed."""
        self.page.wait_for_function(
            "() => [...document.querySelectorAll('button')].some(b => b.textContent === 'Allow with passkey' && !b.disabled)")

    def picture(self, name):
        wide, small = self.page.evaluate("""() => {
            const small = [...document.querySelectorAll('button, input:not([type=radio]), .seg label')]
                .map(e => [e, e.getBoundingClientRect()])
                .filter(([e, r]) => r.width && (r.width < 43.5 || r.height < 43.5))
                .map(([e, r]) => `${e.textContent || e.tagName} ${r.width}x${r.height}`);
            return [document.documentElement.scrollWidth - innerWidth, small];
        }""")
        assert wide <= 0, f"{name}: scrolls sideways by {wide}px"
        assert not small, f"{name}: targets under 44px: {small}"
        assert not self.errors, f"{name}: {self.errors}"
        folder = os.environ.get("KARAKOS_APPROVE_SHOTS")
        if folder:
            Path(folder).mkdir(parents=True, exist_ok=True)
            self.page.screenshot(path=str(Path(folder) / f"{name}.png"))

    def add_and_sign_in(self):
        self.page.goto(f"{self.stub.origin}/add#{self.stub.code}")
        self.see("Add this device")
        self.press("Add this device")
        self.see("This device is added")
        self.press("Continue")
        self.press("Sign in with your passkey")

    def choose_photos(self):
        self.press("Choose folder")
        self.see("Which folder?")
        self.press("Open Pictures")
        self.page.locator(".dirs .pick", has_text="Family photos").click()
        self.press("Use Family photos")
        self.ready()


@pytest.fixture(scope="module")
def browser():
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as playwright:
        try:
            made = playwright.chromium.launch()
        except api.Error as error:
            pytest.skip(f"no Chromium: {str(error).splitlines()[0]}")
        yield made
        made.close()


@pytest.fixture
def stub():
    made = Stub()
    yield made
    made.close()


def test_add_a_device_choose_and_allow(browser, stub):
    look = Look(browser, stub)
    page = look.page
    page.goto(f"{stub.origin}/add#{stub.code}")
    look.see("Name of this device")
    look.picture("add")
    assert page.url == f"{stub.origin}/add", "the code stays in the address bar"
    page.get_by_label("Name of this device").fill("Phone")
    look.press("Add this device")
    look.see("This device is added")
    look.picture("added")
    finish = [body for path, body, _ in stub.seen if path == "/api/add/finish"]
    assert finish[0]["name"] == "Phone"
    look.press("Continue")

    page.get_by_role("button", name="Sign in with your passkey").wait_for()
    assert page.locator("#view").inner_text().strip() == "Sign in with your passkey", "the start shows nothing else"
    look.picture("start")
    look.press("Sign in with your passkey")

    look.see("Hearth asks for a folder")
    look.see('It asked for "Family photos".')
    look.see("on the Mac mini")
    assert page.get_by_role("button", name="Allow with passkey").is_disabled(), "allowed without a folder"
    look.picture("ask")

    look.press("Choose folder")
    look.see("Which folder?")
    assert page.get_by_role("button", name="Choose a folder").is_disabled(), "the home folder was offered"
    look.press("Open Desktop")
    look.see("macOS asks for this folder at the Mac first.")
    look.picture("needs-mac")
    look.press("Open Documents")
    page.locator(".dirs .pick", has_text="Invoices 2026").click()
    look.see("Already shared")
    page.get_by_role("button", name="Use Invoices 2026").wait_for()
    look.picture("pick")
    look.press("‹ Home folder")
    look.press("Open Pictures")
    page.locator(".dirs .pick", has_text="Family photos").click()
    look.press("Use Family photos")
    look.see("In Pictures, in your home folder")
    look.ready()

    page.get_by_text("Look and change", exact=True).click()
    look.see("This includes deleting.")
    look.ready()
    look.picture("ask-change")
    page.get_by_text("Look only", exact=True).click()
    assert not page.get_by_text("This includes deleting.").is_visible()
    look.ready()
    look.picture("ask-chosen")
    look.press("Allow with passkey")

    look.see("Adding Family photos")
    look.see("Waiting until Hearth has finished its current work")
    look.picture("wait")
    stub.answer["phase"] = "restarting"
    look.see("Hearth finished its current work")
    look.picture("wait-restarting")
    stub.away = True
    look.see("The Mac does not answer. It may be busy or asleep. This page keeps asking.")
    look.picture("wait-away")
    stub.away = False
    stub.answer["phase"] = "done"
    stub.requests = []
    look.see("Hearth has the folder")
    look.see("Phone, with its passkey")
    look.picture("ok")
    look.press("Done")
    look.see("Nothing is waiting.")
    look.picture("nothing")

    prepared = [body for path, body, _ in stub.seen if path.endswith("/prepare")]
    assert prepared[-1] == {"folder": "photos", "level": "look"}, "a path went to the server, or the wrong choice"
    allowed = [body for path, body, _ in stub.seen if path.endswith("/allow")]
    assert len(allowed) == 1 and allowed[0]["signature"]


def test_the_folder_is_chosen_again_after_a_failure(browser, stub):
    look = Look(browser, stub)
    look.add_and_sign_in()
    look.see("Hearth asks for a folder")
    look.choose_photos()
    look.press("Allow with passkey")
    look.see("Adding Family photos")
    stub.answer["phase"] = "restarting"
    look.see("Hearth finished its current work")
    stub.answer["phase"] = "failed"
    look.see("The folder was not added")
    look.see("The virtual machine did not start with it, so Karakos started it without.")
    look.picture("fail")
    look.press("Try again")
    look.see("Not chosen yet")


def test_several_requests_a_list_first_then_refused(browser, stub):
    stub.requests = [dict(ASK), dict(OTHER)]
    look = Look(browser, stub)
    look.add_and_sign_in()
    look.see("Ledger asks for a folder")
    look.picture("list")
    look.press("Ledger asks for a folder", exact=False)
    look.see("Ledger does not know its name.")
    assert look.page.get_by_role("radio", name="Look and change").is_checked(), "the level that was asked"
    look.press("Refuse")
    look.see("You refused")
    look.see("Ledger does not get the folder, and it has been told.")
    look.picture("no")


def test_already_answered(browser, stub):
    look = Look(browser, stub)
    look.add_and_sign_in()
    look.see("Hearth asks for a folder")
    stub.conflict = {"by": "Kitchen tablet", "at": "2026-01-05T18:42:00Z", "allowed": True, "answered_level": "look"}
    look.press("Refuse")
    look.see("Already answered")
    look.see(re.compile(r"Kitchen tablet allowed this at .*, look only\. There is nothing left to do\."))
    look.picture("old")


def test_a_device_without_a_passkey_sees_nothing(browser, stub):
    look = Look(browser, stub)
    look.page.goto(stub.origin)
    look.press("Sign in with your passkey")
    look.see("This device has no passkey yet")
    look.picture("nokey")
    body = look.page.locator("body").inner_text()
    assert "Hearth" not in body and "Family photos" not in body
    look.press("Try my passkey again")
    look.see("Sign in with your passkey")


def test_a_code_that_no_longer_works(browser, stub):
    look = Look(browser, stub)
    look.page.goto(f"{stub.origin}/add#{'x' * 43}")
    look.see("This code no longer works. Make a new one in the Karakos app.")
    look.picture("add-dead")
    assert look.page.get_by_role("button", name="Add this device").is_disabled()


def test_names_are_shown_as_text(browser, stub):
    stub.requests = [dict(ASK, agent="<img src=x onerror=alert(1)>", reason="<b>bold</b>", folder="<i>x</i>")]
    look = Look(browser, stub)
    look.add_and_sign_in()
    look.see("<b>bold</b>")
    assert look.page.locator("#view img, #view b, #view i").count() == 0
    assert not look.errors


@pytest.mark.parametrize("name,size,scheme", [
    ("ask-dark", (390, 844), "dark"), ("ask-desktop", (1280, 800), "light"),
    ("ask-desktop-dark", (1280, 800), "dark"), ("ask-short", (390, 664), "light")])
def test_the_request_at_other_sizes(browser, stub, name, size, scheme):
    look = Look(browser, stub, size=size, scheme=scheme)
    look.add_and_sign_in()
    look.see("Hearth asks for a folder")
    look.choose_photos()
    look.picture(name)


def test_long_names_fit(browser, stub):
    stub.requests = [dict(ASK, reason="word " * 59, folder="n" * 79)]
    look = Look(browser, stub)
    look.add_and_sign_in()
    look.see("Hearth asks for a folder")
    look.press("Choose folder")
    look.press("Open Documents")
    look.see("A folder with a very long name")
    look.picture("pick-long")
    look.page.locator(".dirs .pick", has_text="A folder with a very long name").click()
    look.page.locator(".ask-foot .btn.main").click()
    look.ready()
    look.picture("ask-long")


def test_reduced_motion_has_no_animation(browser, stub):
    stub.answer = {"request": ASK["id"], "agent": "Hearth", "folder": "Family photos", "level": "look",
                   "phase": "working"}
    moving = "() => getComputedStyle(document.querySelector('.spin')).animationName"
    for motion, expected in (("no-preference", "turn"), ("reduce", "none")):
        look = Look(browser, stub, motion=motion)
        look.add_and_sign_in()
        look.see("Adding Family photos")
        assert look.page.evaluate(moving) == expected


def test_every_control_shows_its_focus(browser, stub):
    look = Look(browser, stub)
    look.add_and_sign_in()
    look.see("Hearth asks for a folder")
    look.choose_photos()
    reached = set()
    for _ in range(8):
        look.page.keyboard.press("Tab")
        outline, label = look.page.evaluate("""() => {
            const e = document.activeElement;
            if (e === document.body) return ['', ''];
            const shown = e.type === 'radio' ? e.parentElement : e;
            return [getComputedStyle(shown).outlineStyle, e.value && e.type === 'radio' ? e.value : e.textContent];
        }""")
        if label:
            assert outline == "solid", f"no visible focus on {label!r}"
            reached.add(label)
    assert {"Choose another", "look", "Refuse", "Allow with passkey"} <= reached

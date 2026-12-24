"""Google Calendar over its REST API, signed in with a saved refresh token.

Secrets travel in request bodies and headers, never in an address.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import http.server
import json
import re
import secrets
import time
import urllib.parse

from . import ConnectorError, one_line, request

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/calendar/v3"
CALLBACK_HOST = "127.0.0.1"
CALLBACK_PORT = 8790
REDIRECT_URI = f"http://{CALLBACK_HOST}:{CALLBACK_PORT}/oauth/google/callback"
SCOPE_READONLY = "https://www.googleapis.com/auth/calendar.readonly"
SCOPE_EVENTS = "https://www.googleapis.com/auth/calendar.events"
MAX_PAGES = 4
_EVENT_ID = re.compile(r"[A-Za-z0-9_\-]{1,1024}")


def scopes_for(write: bool) -> tuple[str, ...]:
    """OAuth scopes for Google Calendar access."""
    if write:
        return (SCOPE_READONLY, SCOPE_EVENTS)
    return (SCOPE_READONLY,)


def pkce_pair() -> tuple[str, str]:
    """Return (code_verifier, code_challenge) for OAuth PKCE S256."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def auth_url(client_id: str, state: str, code_challenge: str, *,
             write: bool = False, redirect_uri: str = REDIRECT_URI) -> str:
    """Build the Google OAuth 2.0 sign-in address with PKCE."""
    query = urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes_for(write)),
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    })
    return f"{AUTH_URL}?{query}"


def exchange_code(client_id: str, client_secret: str, code: str,
                  code_verifier: str, redirect_uri: str = REDIRECT_URI) -> str:
    """Exchange an authorization code for a refresh token."""
    if not all((client_id, client_secret, code, code_verifier)):
        raise ConnectorError("Google sign-in did not return all required values.")
    body = urllib.parse.urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "code_verifier": code_verifier,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }).encode()
    response = request("POST", TOKEN_URL, plain_http="loopback",
                       headers={"Content-Type": "application/x-www-form-urlencoded"},
                       body=body)
    if response.status == 200:
        data = response.json() or {}
        refresh = data.get("refresh_token")
        if refresh:
            return str(refresh)
        raise ConnectorError(
            "Google did not return a refresh token. Remove this app in your Google "
            "account permissions and sign in again."
        )
    try:
        error = (response.json() or {}).get("error")
    except ConnectorError:
        error = None
    if error in ("invalid_client", "unauthorized_client"):
        raise ConnectorError("Google did not accept the client ID and secret.")
    if error == "invalid_grant":
        raise ConnectorError("The Google sign-in code expired or was already used. Try again.")
    raise ConnectorError("Google did not complete sign-in.")


def wait_for_callback(expected_state: str, *, host: str = CALLBACK_HOST,
                      port: int = CALLBACK_PORT, timeout: float = 300.0) -> str:
    """Listen on loopback for Google's OAuth callback and return the code."""
    if host not in ("127.0.0.1", "localhost"):
        raise ConnectorError("The Google callback listener may only bind to 127.0.0.1.")
    outcome: dict = {}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            parts = urllib.parse.urlsplit(self.path)
            if parts.path != "/oauth/google/callback":
                self.send_response(404)
                self.end_headers()
                return
            params = urllib.parse.parse_qs(parts.query)
            state = (params.get("state") or [""])[0]
            if not state or not hmac.compare_digest(state, expected_state):
                self._reply(400, "Sign-in failed",
                            "This address belongs to another sign-in. Close this tab and use the "
                            "newest link.")
                return  # Any program may call this port: go on waiting for the real answer.
            if params.get("error"):
                self._reply(400, "Sign-in cancelled",
                            "Google did not finish sign-in. Close this tab and return to the terminal.")
                outcome["error"] = "Google sign-in was cancelled or refused."
                return
            code = (params.get("code") or [""])[0]
            if not code:
                self._reply(400, "Sign-in failed",
                            "Google did not return a sign-in code. Close this tab and try again.")
                outcome["error"] = "Google did not return a sign-in code."
                return
            self._reply(200, "Signed in",
                        "You can close this tab and return to the terminal.")
            outcome["code"] = code

        def _reply(self, status: int, title: str, message: str):
            body = (
                f"<!doctype html><meta charset='utf-8'><title>{title}</title>"
                f"<body style='font-family:sans-serif;max-width:32rem;margin:4rem auto;padding:1rem'>"
                f"<h1>{title}</h1><p>{message}</p></body>"
            ).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):  # noqa: A002
            return

    try:
        server = http.server.HTTPServer((host, port), _Handler)
    except OSError:
        raise ConnectorError(
            f"Could not listen on {host}:{port}. Close anything using that port and try again."
        ) from None
    server.timeout = 1.0
    deadline = time.monotonic() + timeout
    try:
        while "code" not in outcome and "error" not in outcome:
            if time.monotonic() >= deadline:
                raise ConnectorError("Timed out waiting for Google sign-in.")
            server.handle_request()
    finally:
        server.server_close()
    if "error" in outcome:
        raise ConnectorError(outcome["error"])
    return outcome["code"]


def access_token(settings: dict) -> str:
    fields = {name: settings.get(f"google_{name}") or ""
              for name in ("client_id", "client_secret", "refresh_token")}
    if not all(fields.values()):
        raise ConnectorError("Google is not signed in yet. Add the client ID and secret, "
                             "then sign in with Google.")
    fields["grant_type"] = "refresh_token"
    response = request("POST", TOKEN_URL, plain_http="loopback",
                       headers={"Content-Type": "application/x-www-form-urlencoded"},
                       body=urllib.parse.urlencode(fields).encode())
    if response.status == 200:
        token = (response.json() or {}).get("access_token")
        if token:
            return token
    try:
        error = (response.json() or {}).get("error")
    except ConnectorError:
        error = None
    if error == "invalid_grant":
        raise ConnectorError("The Google sign-in has expired. Sign in with Google again.")
    if error in ("invalid_client", "unauthorized_client"):
        raise ConnectorError("Google did not accept the client ID and secret.")
    raise ConnectorError("Google did not let us sign in.")


def _call(token: str, method: str, settings: dict, tail: str = "", query=None, body=None):
    calendar_id = settings.get("google_calendar_id") or "primary"
    url = f"{API}/calendars/{urllib.parse.quote(calendar_id, safe='')}/events{tail}"
    if query:
        url += "?" + urllib.parse.urlencode(query)
    headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode()
    response = request(method, url, headers=headers, body=body, plain_http="loopback")
    if response.status in (200, 204):
        return response.json() if response.body else {}
    if response.status == 401:
        raise ConnectorError("Google refused the sign-in. Sign in with Google again.")
    if response.status == 403:
        raise ConnectorError("Google does not allow this. Check that the calendar API is on "
                             "and that the sign-in may change events.")
    if response.status in (404, 410):
        raise ConnectorError("Google could not find that calendar or event.")
    raise ConnectorError(f"Google refused the request (error {response.status}).")


def _event(raw: dict, zone: dt.tzinfo):
    start, end = raw.get("start") or {}, raw.get("end") or {}
    try:
        if "date" in start:
            first = dt.date.fromisoformat(start["date"])
            last = dt.date.fromisoformat(end.get("date") or start["date"])
            sort = dt.datetime.combine(first, dt.time(), tzinfo=zone)
            shown, until = first.isoformat(), max(first, last - dt.timedelta(days=1)).isoformat()
        else:
            first = dt.datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00"))
            last = dt.datetime.fromisoformat(
                (end.get("dateTime") or start["dateTime"]).replace("Z", "+00:00"))
            sort = first
            shown = first.astimezone(zone).isoformat()
            until = last.astimezone(zone).isoformat()
    except (KeyError, ValueError):
        return None
    item = {"id": str(raw.get("id") or ""), "title": one_line(raw.get("summary"), 200) or "(no title)",
            "start": shown, "end": until, "all_day": "date" in start,
            "location": one_line(raw.get("location"), 200),
            "description": str(raw.get("description") or "").strip()[:500],
            "calendar": "Google", "_sort": sort.astimezone(dt.timezone.utc)}
    if raw.get("recurringEventId"):
        item["repeats"] = True
    return item


def events(settings, begin: dt.datetime, finish: dt.datetime, zone: dt.tzinfo) -> list:
    token = access_token(settings)
    query = {"timeMin": begin.isoformat(), "timeMax": finish.isoformat(),
             "singleEvents": "true", "orderBy": "startTime", "maxResults": "250"}
    out = []
    for _ in range(MAX_PAGES):
        page = _call(token, "GET", settings, query=query) or {}
        out += filter(None, (_event(e, zone) for e in page.get("items") or []
                             if e.get("status") != "cancelled"))
        if not page.get("nextPageToken"):
            break
        query["pageToken"] = page["nextPageToken"]
    return out


def add(settings, event: dict) -> dict:
    def moment(value):
        if not isinstance(value, dt.datetime):
            return {"date": value.isoformat()}
        out = {"dateTime": value.isoformat()}
        name = getattr(event["zone"], "key", "")
        if name:
            out["timeZone"] = name
        return out

    body = {"summary": event["title"], "start": moment(event["start"]),
            "end": moment(event["end"])}
    for key in ("location", "description"):
        if event[key]:
            body[key] = event[key]
    made = _call(access_token(settings), "POST", settings, body=body) or {}
    return {"added": True, "id": str(made.get("id") or "")}


def delete(settings, event_id: str) -> dict:
    if not _EVENT_ID.fullmatch(event_id):
        raise ConnectorError("'id' must be an event id from calendar_list.")
    _call(access_token(settings), "DELETE", settings, tail="/" + event_id)
    return {"deleted": True, "id": event_id}


def count(settings) -> int:
    """For the check: the chosen calendar can be read."""
    _call(access_token(settings), "GET", settings, query={"maxResults": "1"})
    return 1

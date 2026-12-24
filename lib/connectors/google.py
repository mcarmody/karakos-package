"""Google Calendar over its REST API, signed in with a saved refresh token.

Secrets travel in request bodies and headers, never in an address.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.parse

from . import ConnectorError, one_line, request

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/calendar/v3"
MAX_PAGES = 4
_EVENT_ID = re.compile(r"[A-Za-z0-9_\-]{1,1024}")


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

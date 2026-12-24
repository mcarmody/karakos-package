"""CalDAV: find the calendars with PROPFIND, read with a calendar-query REPORT."""
from __future__ import annotations

import base64
import datetime as dt
import urllib.parse
import uuid
import xml.etree.ElementTree as ET

from . import ConnectorError, check_url, has_control, may_send_credentials, one_line, request
from .calendar import events_between

DAV = "{DAV:}"
CAL = "{urn:ietf:params:xml:ns:caldav}"
_HEADER = ('<?xml version="1.0" encoding="utf-8"?>'
           '<d:{0} xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">{1}</d:{0}>')


class _Server:
    def __init__(self, settings: dict):
        url = (settings.get("caldav_url") or "").strip()
        user = settings.get("caldav_user") or ""
        password = settings.get("caldav_password") or ""
        if not url or not user or not password:
            raise ConnectorError("Enter the CalDAV address, user name and password.")
        check_url(url, plain_http="local")
        self.url = url
        self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    def call(self, method: str, url: str, body: bytes = None, headers=None):
        if not may_send_credentials(self.url, url):
            raise ConnectorError("The calendar server pointed to a different server.")
        response = request(method, url, body=body, plain_http="local",
                           headers={"Authorization": self.auth, **(headers or {})})
        if response.status == 401:
            raise ConnectorError("The calendar server refused the password. Use an app "
                                 "password if your provider offers one.")
        return response

    def xml(self, method: str, url: str, root: str, inner: str, depth: str):
        """(parsed multistatus or None, the address that answered)."""
        response = self.call(method, url, _HEADER.format(root, inner).encode(),
                             {"Depth": depth, "Content-Type": "application/xml; charset=utf-8"})
        if response.status != 207:
            return None, response.url
        if b"<!DOCTYPE" in response.body or b"<!ENTITY" in response.body:
            raise ConnectorError("The calendar server sent an answer that could not be read.")
        try:
            return ET.fromstring(response.body), response.url
        except ET.ParseError:
            raise ConnectorError("The calendar server sent an answer that could not be read.") from None

    def href(self, base: str, element) -> str:
        """An address the server gave, resolved; "" when it leads elsewhere."""
        if element is None or not (element.text or "").strip():
            return ""
        url = urllib.parse.urljoin(base, element.text.strip())
        return url if may_send_credentials(self.url, url) else ""

    def find(self, url: str, prop: str):
        """The address in one property of one resource, or ""."""
        tree, at = self.xml("PROPFIND", url, "propfind", f"<d:prop><{prop}/></d:prop>", "0")
        if tree is None:
            return ""
        tag = (DAV if prop.startswith("d:") else CAL) + prop.split(":")[1]
        for found in tree.iter(tag):
            return self.href(at, found.find(DAV + "href"))
        return ""

    def listing(self, url: str, depth: str) -> list:
        """The calendars at `url` (depth 0) or inside it (depth 1)."""
        tree, at = self.xml("PROPFIND", url, "propfind",
                            "<d:prop><d:resourcetype/><d:displayname/>"
                            "<c:supported-calendar-component-set/></d:prop>", depth)
        out = []
        for response in [] if tree is None else tree.findall(DAV + "response"):
            if not any(True for r in response.iter(DAV + "resourcetype")
                       if r.find(CAL + "calendar") is not None):
                continue
            kinds = [c.get("name") for c in response.iter(CAL + "comp")]
            if kinds and "VEVENT" not in kinds:
                continue  # a task list
            href = self.href(at, response.find(DAV + "href"))
            if not href:
                continue
            name = next((n.text for n in response.iter(DAV + "displayname") if n.text), "")
            out.append({"url": href if href.endswith("/") else href + "/",
                        "name": one_line(name, 100) or "Calendar"})
        return out

    def calendars(self) -> list:
        principal = self.find(self.url, "d:current-user-principal")
        if not principal:
            well_known = urllib.parse.urljoin(self.url, "/.well-known/caldav")
            principal = self.find(well_known, "d:current-user-principal")
        home = self.find(principal, "c:calendar-home-set") if principal else ""
        found = self.listing(home, "1") if home else []
        if not found:  # the address may be one calendar, or the folder holding them
            found = self.listing(self.url, "1")
        if not found:
            raise ConnectorError("No calendar was found at that address.")
        return found


def events(settings, begin: dt.datetime, finish: dt.datetime, zone: dt.tzinfo) -> list:
    server = _Server(settings)
    stamp = "%Y%m%dT%H%M%SZ"
    query = ('<d:prop><d:getetag/><c:calendar-data/></d:prop><c:filter>'
             '<c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
             f'<c:time-range start="{begin.strftime(stamp)}" end="{finish.strftime(stamp)}"/>'
             '</c:comp-filter></c:comp-filter></c:filter>')
    out = []
    for calendar in server.calendars():
        response = server.call(
            "REPORT", calendar["url"],
            ('<?xml version="1.0" encoding="utf-8"?><c:calendar-query xmlns:d="DAV:" '
             f'xmlns:c="urn:ietf:params:xml:ns:caldav">{query}</c:calendar-query>').encode(),
            {"Depth": "1", "Content-Type": "application/xml; charset=utf-8"})
        if response.status != 207 or b"<!DOCTYPE" in response.body or b"<!ENTITY" in response.body:
            raise ConnectorError("The calendar server could not list events.")
        try:
            tree = ET.fromstring(response.body)
        except ET.ParseError:
            raise ConnectorError("The calendar server could not list events.") from None
        for item in tree.findall(DAV + "response"):
            href = item.findtext(DAV + "href", "").strip()
            data = next((d.text for d in item.iter(CAL + "calendar-data") if d.text), "")
            if not data:
                continue
            event_id = urllib.parse.urlsplit(href).path
            for event in events_between(data, begin, finish, zone, calendar["name"]):
                out.append({"id": event_id, **event})
    return out


def _ical_text(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = "".join(c for c in value if c == "\n" or not has_control(c))
    for old, new in (("\\", "\\\\"), (";", "\\;"), (",", "\\,"), ("\n", "\\n")):
        value = value.replace(old, new)
    return value


def _fold(line: str) -> str:
    """Lines of at most 75 bytes, never splitting a character."""
    out, current, size = [], "", 0
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > 74:
            out.append(current)
            current, size = "", 0
        current += char
        size += width
    out.append(current)
    return "\r\n ".join(out)


def _stamp(value) -> str:
    if not isinstance(value, dt.datetime):
        return ";VALUE=DATE:" + value.strftime("%Y%m%d")
    return ":" + value.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def add(settings, event: dict) -> dict:
    server = _Server(settings)
    calendars = server.calendars()
    wanted = event["calendar"].strip().lower()
    chosen = next((c for c in calendars if not wanted or c["name"].lower() == wanted), None)
    if chosen is None:
        raise ConnectorError("No calendar has that name.")
    uid = str(uuid.uuid4())
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Karakos//Connectors//EN",
             "BEGIN:VEVENT", f"UID:{uid}",
             "DTSTAMP" + _stamp(dt.datetime.now(dt.timezone.utc)),
             "DTSTART" + _stamp(event["start"]), "DTEND" + _stamp(event["end"]),
             "SUMMARY:" + _ical_text(event["title"])]
    for key in ("location", "description"):
        if event[key]:
            lines.append(f"{key.upper()}:" + _ical_text(event[key]))
    lines += ["END:VEVENT", "END:VCALENDAR", ""]
    url = chosen["url"] + uid + ".ics"
    response = server.call("PUT", url, "\r\n".join(map(_fold, lines)).encode("utf-8"),
                           {"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"})
    if response.status not in (200, 201, 204):
        raise ConnectorError("The calendar server did not accept the event.")
    return {"added": True, "id": urllib.parse.urlsplit(url).path}


def event_url(calendars: list, event_id: str) -> str:
    """The address of one event, only if it sits directly inside a calendar.
    Deleting a calendar's own address would delete the whole calendar."""
    bad = ConnectorError("'id' must be an event id from calendar_list.")
    if (not event_id.startswith("/") or event_id.startswith("//") or has_control(event_id)
            or any(c in event_id for c in "?#\\ ")):
        raise bad
    path = urllib.parse.unquote(event_id)
    if "\\" in path or any(part in (".", "..") for part in path.split("/")):
        raise bad
    folders = [urllib.parse.unquote(urllib.parse.urlsplit(c["url"]).path) for c in calendars]
    if path.rstrip("/") in {f.rstrip("/") for f in folders}:
        raise bad
    for calendar, folder in zip(calendars, folders):
        name = path[len(folder):] if path.startswith(folder) else ""
        if name and "/" not in name:
            return urllib.parse.urljoin(calendar["url"], event_id)
    raise bad


def delete(settings, event_id: str) -> dict:
    server = _Server(settings)
    url = event_url(server.calendars(), event_id)
    response = server.call("DELETE", url)
    if response.status == 404:
        raise ConnectorError("That event was not found.")
    if response.status not in (200, 204):
        raise ConnectorError("The calendar server did not delete the event.")
    return {"deleted": True, "id": event_id}


def count(settings) -> int:
    return len(_Server(settings).calendars())

"""Calendar connector: the iCal reader, private links, Google and CalDAV."""
import datetime as dt
import json
import urllib.parse
from zoneinfo import ZoneInfo

import pytest

from connector_fakes import fake_http, stop
from connectors import ConnectorError, caldav, calendar, google

NY = ZoneInfo("America/New_York")


def ical(*events, extra=""):
    body = "".join(f"BEGIN:VEVENT\r\n{e.strip()}\r\nEND:VEVENT\r\n".replace("\n\n", "\n")
                   for e in events)
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{extra}{body}END:VCALENDAR\r\n"


def between(text, first, last, zone=NY):
    begin, finish = calendar.window(first, last, zone)
    found = calendar.events_between(text, begin, finish, zone)
    return sorted(found, key=lambda e: e["_sort"])


def starts(text, first, last, **kwargs):
    return [e["start"] for e in between(text, first, last, **kwargs)]


def event(start, rule="", uid="u1", extra=""):
    return "\n".join(l for l in (f"UID:{uid}", f"SUMMARY:{uid}", start, rule, extra) if l)


def test_weekly_with_exdate_moved_cancelled_and_clock_change():
    text = ical(
        event("DTSTART;TZID=America/New_York:20261019T090000\n"
              "DTEND;TZID=America/New_York:20261019T100000",
              "RRULE:FREQ=WEEKLY;BYDAY=MO,WE",
              extra="EXDATE;TZID=America/New_York:20261026T090000"),
        "UID:u1\nRECURRENCE-ID;TZID=America/New_York:20261028T090000\n"
        "DTSTART;TZID=America/New_York:20261029T150000\nSUMMARY:moved",
        "UID:u1\nRECURRENCE-ID;TZID=America/New_York:20261102T090000\nSTATUS:CANCELLED\n"
        "DTSTART;TZID=America/New_York:20261102T090000\nSUMMARY:gone")
    assert starts(text, "2026-10-19", "2026-11-04") == [
        "2026-10-19T09:00:00-04:00", "2026-10-21T09:00:00-04:00",
        "2026-10-29T15:00:00-04:00", "2026-11-04T09:00:00-05:00"]


@pytest.mark.parametrize("start,rule,first,last,days", [
    ("20260301", "FREQ=DAILY;COUNT=3", "2026-03-01", "2026-03-30", ["03-01", "03-02", "03-03"]),
    ("20260301", "FREQ=DAILY;INTERVAL=10", "2026-03-01", "2026-03-31",
     ["03-01", "03-11", "03-21", "03-31"]),
    ("20260303", "FREQ=WEEKLY;INTERVAL=2;UNTIL=20260331", "2026-03-01", "2026-04-30",
     ["03-03", "03-17", "03-31"]),
    ("20260113", "FREQ=MONTHLY;BYDAY=2TU", "2026-03-01", "2026-04-30", ["03-10", "04-14"]),
    ("20260131", "FREQ=MONTHLY;BYMONTHDAY=-1", "2026-02-01", "2026-03-31", ["02-28", "03-31"]),
    ("20260131", "FREQ=MONTHLY", "2026-02-01", "2026-03-31", ["03-31"]),
    ("20260130", "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1", "2026-02-01", "2026-03-31",
     ["02-27", "03-31"]),
    ("20200329", "FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU", "2026-03-01", "2026-04-30", ["03-29"]),
    ("19900314", "FREQ=YEARLY", "2026-03-01", "2026-03-31", ["03-14"]),
    ("19900101", "FREQ=DAILY", "2026-03-01", "2026-03-02", ["03-01", "03-02"]),
    ("20260301", "FREQ=WEEKLY;COUNT=2", "2026-03-15", "2026-04-30", []),
])
def test_repeat_rules(start, rule, first, last, days):
    text = ical(event(f"DTSTART;VALUE=DATE:{start}", f"RRULE:{rule}"))
    assert starts(text, first, last) == [f"2026-{d}" for d in days]


def test_a_rule_that_cannot_be_read_is_not_guessed():
    text = ical(event("DTSTART:20260302T100000Z", "RRULE:FREQ=YEARLY;BYWEEKNO=10;BYDAY=MO"))
    found = between(text, "2026-03-01", "2026-04-30")
    assert len(found) == 1 and "cannot be read" in found[0]["note"]


def test_all_day_span_text_folding_and_escapes():
    text = ical("UID:trip\nDTSTART;VALUE=DATE:20260310\nDTEND;VALUE=DATE:20260313\n"
                "SUMMARY:Trip to the\r\n  coast\\, again\nDESCRIPTION:one\\ntwo\n"
                'ATTENDEE;CN="Doe: J":mailto:j@example.com')
    (found,) = between(text, "2026-03-12", "2026-03-12")
    assert (found["start"], found["end"], found["all_day"]) == ("2026-03-10", "2026-03-12", True)
    assert found["title"] == "Trip to the coast, again" and found["description"] == "one\ntwo"
    assert not between(text, "2026-03-13", "2026-03-13")


def test_time_zones():
    zone_block = ("BEGIN:VTIMEZONE\r\nTZID:Custom\r\nBEGIN:STANDARD\r\n"
                  "DTSTART:19701101T020000\r\nRRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU\r\n"
                  "TZOFFSETFROM:+0400\r\nTZOFFSETTO:+0300\r\nEND:STANDARD\r\nBEGIN:DAYLIGHT\r\n"
                  "DTSTART:19700308T020000\r\nRRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU\r\n"
                  "TZOFFSETFROM:+0300\r\nTZOFFSETTO:+0400\r\nEND:DAYLIGHT\r\nEND:VTIMEZONE\r\n")
    text = ical(event("DTSTART:20260701T120000Z", uid="utc"),
                event("DTSTART;TZID=Pacific Standard Time:20260701T120000", uid="windows"),
                event("DTSTART:20260701T120000", uid="floating"),
                event("DTSTART;TZID=Custom:20260701T120000", uid="summer"),
                event("DTSTART;TZID=Custom:20261201T120000", uid="winter"), extra=zone_block)
    got = {e["title"]: e["start"] for e in between(text, "2026-07-01", "2026-07-02")}
    assert got == {"utc": "2026-07-01T08:00:00-04:00", "windows": "2026-07-01T15:00:00-04:00",
                   "floating": "2026-07-01T12:00:00-04:00", "summer": "2026-07-01T04:00:00-04:00"}
    assert starts(text, "2026-12-01", "2026-12-02") == ["2026-12-01T04:00:00-05:00"]


def test_range_limit():
    calendar.window("2026-01-01", "2026-03-03", NY)  # 62 days
    with pytest.raises(ConnectorError, match="62 days"):
        calendar.window("2026-01-01", "2026-03-04", NY)
    with pytest.raises(ConnectorError):
        calendar.window("2026-01-02", "2026-01-01", NY)
    with pytest.raises(ConnectorError):
        calendar.window("tomorrow", None, NY)


# ---------------------------------------------------------------- links

LINK_ICS = ical(event("DTSTART:20261210T100000Z", uid="dentist"))


def test_link_mode_reads_and_is_read_only():
    server = fake_http(lambda m, p, h, b: (200, LINK_ICS) if p.startswith("/private-token-123")
                       else (404, "no"))
    try:
        conf = {"calendar_mode": "link", "timezone": "UTC", "calendar_write": "true",
                "calendar_links": f"{server.url}/private-token-123/a.ics|{server.url}/gone"}
        out = calendar.list_events(conf, "2026-12-01", "2026-12-31")
        assert [e["title"] for e in out["events"]] == ["dentist"]
        assert out["problems"] == ["Calendar 2: The calendar address was refused. "
                                   "Copy the private address again."]
        result = calendar.check(conf)
        assert not result.ok and "private-token-123" not in str(result)
        ok = calendar.check({**conf, "calendar_links": f"{server.url}/private-token-123/a.ics"})
        assert ok.ok and ok.message == "Connected. 1 calendar found."
        for call in (lambda: calendar.add_event(conf, "x", "2026-12-02"),
                     lambda: calendar.delete_event(conf, "/x")):
            with pytest.raises(ConnectorError, match="read only"):
                call()
        assert {r["method"] for r in server.seen} == {"GET"}
    finally:
        stop(server)


def test_links_must_be_https():
    result = calendar.check({"calendar_mode": "link",
                             "calendar_links": "http://calendar.example.com/secret.ics"})
    assert not result.ok and "https" in result.message and "secret" not in result.message
    assert calendar._links({"calendar_links": "webcal://example.com/a"}) == ["https://example.com/a"]


# ---------------------------------------------------------------- Google

@pytest.fixture
def fake_google(monkeypatch):
    def route(method, path, headers, body):
        if path == "/token":
            form = urllib.parse.parse_qs(body.decode())
            if form["refresh_token"] != ["refresh-1"]:
                return 400, {"error": "invalid_grant"}
            return 200, {"access_token": "access-1"}
        assert headers["Authorization"] == "Bearer access-1"
        if method == "DELETE":
            return 204, ""
        if method == "POST":
            return 200, {"id": "made1"}
        if "pageToken" not in path:
            return 200, {"nextPageToken": "p2", "items": [
                {"id": "a1", "summary": "All day", "start": {"date": "2026-12-05"},
                 "end": {"date": "2026-12-06"}}]}
        return 200, {"items": [
            {"id": "b2_20261206T150000Z", "recurringEventId": "b2", "summary": "Call",
             "start": {"dateTime": "2026-12-06T15:00:00Z"},
             "end": {"dateTime": "2026-12-06T16:00:00Z"}},
            {"id": "c3", "status": "cancelled"}]}

    server = fake_http(route)
    monkeypatch.setattr(google, "TOKEN_URL", server.url + "/token")
    monkeypatch.setattr(google, "API", server.url)
    yield server
    stop(server)


def google_settings(**extra):
    return {"calendar_mode": "google", "google_client_id": "cid", "google_client_secret": "csec",
            "google_refresh_token": "refresh-1", "timezone": "America/New_York", **extra}


def test_google_list_add_delete(fake_google):
    out = calendar.list_events(google_settings(), "2026-12-01", "2026-12-10")
    assert [(e["id"], e["start"]) for e in out["events"]] == [
        ("a1", "2026-12-05"), ("b2_20261206T150000Z", "2026-12-06T10:00:00-05:00")]
    assert out["events"][0]["end"] == "2026-12-05" and out["events"][1]["repeats"]
    assert all("refresh-1" not in r["path"] and "csec" not in r["path"] for r in fake_google.seen)

    writable = google_settings(calendar_write="true")
    assert calendar.add_event(writable, "Party", "2026-12-20", "2026-12-21") == {
        "added": True, "id": "made1"}
    posted = json.loads(fake_google.seen[-1]["body"])
    assert (posted["start"], posted["end"]) == ({"date": "2026-12-20"}, {"date": "2026-12-22"})
    calendar.add_event(writable, "Lunch", "2026-12-20T12:00")
    posted = json.loads(fake_google.seen[-1]["body"])
    assert posted["start"] == {"dateTime": "2026-12-20T12:00:00-05:00",
                               "timeZone": "America/New_York"}
    calendar.delete_event(writable, "b2_20261206T150000Z")
    assert fake_google.seen[-1]["method"] == "DELETE"
    assert fake_google.seen[-1]["path"] == "/calendars/primary/events/b2_20261206T150000Z"
    with pytest.raises(ConnectorError):
        calendar.delete_event(writable, "../../calendars/primary")


@pytest.mark.parametrize("write", [None, "false", "yes"])
def test_google_writes_need_calendar_write(fake_google, write):
    conf = google_settings(**({"calendar_write": write} if write else {}))
    with pytest.raises(ConnectorError, match="switched off"):
        calendar.add_event(conf, "x", "2026-12-02")
    with pytest.raises(ConnectorError, match="switched off"):
        calendar.delete_event(conf, "a1")
    assert not fake_google.seen


def test_google_check(fake_google):
    assert calendar.check(google_settings()).message == "Connected. 1 calendar found."
    expired = calendar.check(google_settings(google_refresh_token="stale-secret"))
    assert not expired.ok and "expired" in expired.message
    assert "stale-secret" not in str(expired) and "csec" not in str(expired)


# ---------------------------------------------------------------- CalDAV

def multistatus(*responses):
    return ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" '
            'xmlns:c="urn:ietf:params:xml:ns:caldav">' + "".join(responses) + "</d:multistatus>")


def response(href, props):
    return (f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{props}</d:prop>"
            "</d:propstat></d:response>")


def collection(href, name, comp="VEVENT"):
    return response(href, "<d:resourcetype><d:collection/><c:calendar/></d:resourcetype>"
                    f"<d:displayname>{name}</d:displayname><c:supported-calendar-component-set>"
                    f'<c:comp name="{comp}"/></c:supported-calendar-component-set>')


@pytest.fixture
def dav():
    def route(method, path, headers, body):
        if not headers.get("Authorization", "").startswith("Basic "):
            return 401, ""
        if headers["Authorization"] != "Basic aGVhcnRoOmRhdi1wYXNz":
            return 401, ""
        if method == "PROPFIND" and path == "/":
            return 301, "", {"Location": "/dav/"}
        if method == "PROPFIND" and path == "/dav/":
            return 207, multistatus(response("/dav/", "<d:current-user-principal><d:href>/dav/me/"
                                             "</d:href></d:current-user-principal>"))
        if method == "PROPFIND" and path == "/dav/me/":
            return 207, multistatus(response("/dav/me/", "<c:calendar-home-set><d:href>/dav/cal/"
                                             "</d:href></c:calendar-home-set>"))
        if method == "PROPFIND" and path == "/dav/cal/":
            return 207, multistatus(collection("/dav/cal/family/", "Family"),
                                    collection("/dav/cal/todo/", "Tasks", "VTODO"))
        if method == "REPORT":
            data = ical(event("DTSTART:20261210T100000Z", uid="dentist"))
            return 207, multistatus(response("/dav/cal/family/dentist.ics",
                                             f"<c:calendar-data>{data}</c:calendar-data>"))
        if method == "PUT":
            return 201, ""
        if method == "DELETE":
            return 204, ""
        return 404, ""

    server = fake_http(route)
    yield server
    stop(server)


def dav_settings(server, **extra):
    return {"calendar_mode": "caldav", "caldav_url": server.url + "/", "caldav_user": "hearth",
            "caldav_password": "dav-pass", "timezone": "UTC", **extra}


def test_caldav_discovers_and_reads(dav):
    out = calendar.list_events(dav_settings(dav), "2026-12-01", "2026-12-31")
    assert [(e["id"], e["title"], e["calendar"]) for e in out["events"]] == [
        ("/dav/cal/family/dentist.ics", "dentist", "Family")]
    report = [r for r in dav.seen if r["method"] == "REPORT"]
    assert [r["path"] for r in report] == ["/dav/cal/family/"]  # the task list is left alone
    assert b'start="20261201T000000Z" end="20270101T000000Z"' in report[0]["body"]
    assert calendar.check(dav_settings(dav)).message == "Connected. 1 calendar found."
    bad = calendar.check(dav_settings(dav, caldav_password="nope-secret"))
    assert not bad.ok and "refused the password" in bad.message and "nope" not in str(bad)


def test_caldav_add_and_delete(dav):
    conf = dav_settings(dav, calendar_write="true")
    made = calendar.add_event(conf, "Lunch; with, friends", "2026-12-20T12:00",
                              description="line\r\nATTENDEE:mailto:x@example.com")
    put = next(r for r in dav.seen if r["method"] == "PUT")
    assert made["id"] == put["path"] and put["headers"]["If-None-Match"] == "*"
    assert b"SUMMARY:Lunch\\; with\\, friends\r\n" in put["body"]
    assert b"\r\nATTENDEE" not in put["body"] and b"DTSTART:20261220T120000Z" in put["body"]
    calendar.delete_event(conf, "/dav/cal/family/dentist.ics")
    assert dav.seen[-1]["method"] == "DELETE"


@pytest.mark.parametrize("event_id", [
    "/dav/cal/family/", "/dav/cal/family", "/dav/cal/", "/dav/cal/family/../", "/dav/cal/family/%2e%2e",
    "/dav/cal/family/a%2Fb", "/dav/cal/other/x.ics", "//evil.example.com/dav/cal/family/x.ics",
    "https://evil.example.com/x.ics", "/dav/cal/family/x.ics?all=1",
])
def test_caldav_delete_only_removes_one_event(dav, event_id):
    with pytest.raises(ConnectorError):
        calendar.delete_event(dav_settings(dav, calendar_write="true"), event_id)
    assert "DELETE" not in {r["method"] for r in dav.seen}


def test_caldav_writes_need_calendar_write(dav):
    with pytest.raises(ConnectorError, match="switched off"):
        calendar.add_event(dav_settings(dav), "x", "2026-12-02")
    with pytest.raises(ConnectorError, match="switched off"):
        calendar.delete_event(dav_settings(dav), "/dav/cal/family/dentist.ics")
    assert not dav.seen


def test_caldav_needs_https_off_the_home_network():
    result = calendar.check({"calendar_mode": "caldav", "caldav_url": "http://dav.example.com/",
                             "caldav_user": "u", "caldav_password": "p"})
    assert not result.ok and "https" in result.message


def test_caldav_does_not_follow_a_server_to_a_stranger(monkeypatch):
    server = fake_http(lambda m, p, h, b: (207, multistatus(response(
        "/", "<d:current-user-principal><d:href>https://evil.example.net/p/</d:href>"
             "</d:current-user-principal>"))))
    asked = []
    real = caldav.request
    monkeypatch.setattr(caldav, "request", lambda m, url, **kw: asked.append(url) or real(m, url, **kw))
    try:
        assert not calendar.check(dav_settings(server)).ok
    finally:
        stop(server)
    assert asked and all(u.startswith(server.url) for u in asked)

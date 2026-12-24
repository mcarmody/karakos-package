"""Calendars: private iCal links (read only), Google and CalDAV.

The iCal reader here covers what calendar services publish: daily, weekly,
monthly and yearly repeats, moved and cancelled occurrences, EXDATE, RDATE,
all-day events and time zones. A repeat rule it cannot read is never guessed:
the first occurrence is listed and marked.
"""
from __future__ import annotations

import calendar as _months
import datetime as dt
import re
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from . import (CheckResult, ConnectorError, checked, one_line, request, split_list, truthy)

SETTINGS = ("calendar_mode", "calendar_links", "google_client_id", "google_client_secret",
            "google_refresh_token", "google_calendar_id", "caldav_url", "caldav_user",
            "caldav_password", "calendar_write", "timezone")
MAX_DAYS = 62
MAX_EVENTS = 200
MAX_PERIODS = 100_000

_DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_RULE_PARTS = {"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "BYMONTHDAY", "BYMONTH",
               "BYSETPOS", "WKST"}
# Outlook and Exchange name zones their own way.
_WINDOWS_ZONES = {
    "Dateline Standard Time": "Etc/GMT+12", "Hawaiian Standard Time": "Pacific/Honolulu",
    "Alaskan Standard Time": "America/Anchorage", "Pacific Standard Time": "America/Los_Angeles",
    "US Mountain Standard Time": "America/Phoenix", "Mountain Standard Time": "America/Denver",
    "Central Standard Time": "America/Chicago", "Eastern Standard Time": "America/New_York",
    "Atlantic Standard Time": "America/Halifax", "Newfoundland Standard Time": "America/St_Johns",
    "E. South America Standard Time": "America/Sao_Paulo", "UTC": "UTC",
    "GMT Standard Time": "Europe/London", "W. Europe Standard Time": "Europe/Berlin",
    "Romance Standard Time": "Europe/Paris", "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw", "GTB Standard Time": "Europe/Bucharest",
    "FLE Standard Time": "Europe/Helsinki", "Israel Standard Time": "Asia/Jerusalem",
    "South Africa Standard Time": "Africa/Johannesburg", "Russian Standard Time": "Europe/Moscow",
    "Arabian Standard Time": "Asia/Dubai", "India Standard Time": "Asia/Kolkata",
    "SE Asia Standard Time": "Asia/Bangkok", "China Standard Time": "Asia/Shanghai",
    "Singapore Standard Time": "Asia/Singapore", "W. Australia Standard Time": "Australia/Perth",
    "Tokyo Standard Time": "Asia/Tokyo", "Korea Standard Time": "Asia/Seoul",
    "AUS Eastern Standard Time": "Australia/Sydney", "New Zealand Standard Time": "Pacific/Auckland",
}


# ---------------------------------------------------------------- time zones

def user_zone(settings: dict) -> dt.tzinfo:
    name = (settings.get("timezone") or "").strip().lstrip(":")
    if name:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return dt.datetime.now().astimezone().tzinfo


class _FileZone(dt.tzinfo):
    """A zone described only by a VTIMEZONE block in the calendar itself."""

    def __init__(self, name: str, component: dict):
        self.name, self.rules = name, []
        for part in component["children"]:
            start = _prop(part, "DTSTART")
            offset = _offset(_prop(part, "TZOFFSETTO"))
            if not start or offset is None:
                continue
            try:
                first = dt.datetime.strptime(start[1][:15], "%Y%m%dT%H%M%S")
            except ValueError:
                continue
            rule = _prop(part, "RRULE")
            self.rules.append((first, parse_rule(rule[1]) if rule else None, offset))

    def utcoffset(self, when):
        if when is None or not self.rules:
            return dt.timedelta(0)
        wall = when.replace(tzinfo=None)
        best = None
        for first, rule, offset in self.rules:
            onset = first if first <= wall else None
            if rule and onset:
                last = wall.date()
                if rule.until[:8].isdigit():  # an old rule that has since ended
                    last = min(last, dt.datetime.strptime(rule.until[:8], "%Y%m%d").date())
                for day in rule_dates(rule, first.date(), last, last - dt.timedelta(days=800)):
                    moment = dt.datetime.combine(day, first.time())
                    if moment <= wall:
                        onset = moment
            if onset and (best is None or onset > best[0]):
                best = (onset, offset)
        return best[1] if best else min(self.rules, key=lambda r: r[0])[2]

    def dst(self, when):
        return dt.timedelta(0)

    def tzname(self, when):
        return self.name

    def fromutc(self, when):
        return when + self.utcoffset(when)


def _offset(prop):
    match = re.fullmatch(r"([+-])(\d\d)(\d\d)(\d\d)?", prop[1].strip()) if prop else None
    if not match:
        return None
    delta = dt.timedelta(hours=int(match[2]), minutes=int(match[3]), seconds=int(match[4] or 0))
    return -delta if match[1] == "-" else delta


def _zone(tzid: str, file_zones: dict, default: dt.tzinfo) -> dt.tzinfo:
    name = tzid.strip().strip('"')
    pieces = name.split("/")
    # Some programs prefix the standard name: /vendor.example/America/New_York
    for candidate in [_WINDOWS_ZONES.get(name)] + ["/".join(pieces[i:]) for i in range(len(pieces))]:
        if candidate:
            try:
                return ZoneInfo(candidate)
            except Exception:
                continue
    if name in file_zones:
        return _FileZone(name, file_zones[name])
    return default


# ---------------------------------------------------------------- iCal text

def _split(text: str, sep: str) -> list:
    """Split on `sep`, ignoring one inside double quotes."""
    out, quoted, last = [], False, 0
    for i, char in enumerate(text):
        if char == '"':
            quoted = not quoted
        elif char == sep and not quoted:
            out.append(text[last:i])
            last = i + 1
    out.append(text[last:])
    return out


def parse_ical(text: str) -> dict:
    """A component tree: {name, props: [(NAME, params, value)], children}."""
    root = {"name": "", "props": [], "children": []}
    stack = [root]
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    for line in unfolded.split("\n"):
        line = line.rstrip("\r")
        pieces = _split(line, ":")
        if len(pieces) < 2:
            continue
        head, value = pieces[0], line[len(pieces[0]) + 1:]
        name, *raw = _split(head, ";")
        name = name.upper()
        if name == "BEGIN":
            child = {"name": value.strip().upper(), "props": [], "children": []}
            stack[-1]["children"].append(child)
            stack.append(child)
        elif name == "END":
            if len(stack) > 1:
                stack.pop()
        else:
            params = {}
            for item in raw:
                key, _, val = item.partition("=")
                params[key.upper()] = val.strip('"')
            stack[-1]["props"].append((name, params, value))
    return root


def _prop(component: dict, name: str):
    """(params, value) of the first property called `name`, or None."""
    for key, params, value in component["props"]:
        if key == name:
            return params, value
    return None


def _walk(component: dict, name: str):
    for child in component["children"]:
        if child["name"] == name:
            yield child
        else:
            yield from _walk(child, name)


def _text(component: dict, name: str) -> str:
    prop = _prop(component, name)
    if not prop:
        return ""
    return re.sub(r"\\([nN,;\\])", lambda m: "\n" if m[1] in "nN" else m[1], prop[1])


def _moment(value: str, params: dict, file_zones: dict, default: dt.tzinfo):
    """A date (all-day) or an aware datetime, or None when it cannot be read."""
    value = value.strip()
    try:
        if len(value) == 8:
            return dt.datetime.strptime(value, "%Y%m%d").date()
        stamp = dt.datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
    except ValueError:
        return None
    if value.endswith("Z"):
        return stamp.replace(tzinfo=dt.timezone.utc)
    zone = _zone(params["TZID"], file_zones, default) if params.get("TZID") else default
    return stamp.replace(tzinfo=zone)


def _duration(value: str) -> dt.timedelta:
    match = re.fullmatch(r"\+?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?",
                         value.strip())
    if not match:
        return dt.timedelta(0)
    w, d, h, m, s = (int(g or 0) for g in match.groups())
    return dt.timedelta(weeks=w, days=d, hours=h, minutes=m, seconds=s)


# ---------------------------------------------------------------- repeat rules

@dataclass
class Rule:
    freq: str
    interval: int = 1
    count: int = 0
    until: str = ""
    byday: list = field(default_factory=list)      # [(ordinal or 0, weekday 0-6)]
    bymonthday: list = field(default_factory=list)
    bymonth: list = field(default_factory=list)
    bysetpos: list = field(default_factory=list)
    wkst: int = 0


def parse_rule(value: str):
    """A Rule, or None when it uses a part this reader does not handle."""
    parts = dict(p.split("=", 1) for p in value.strip().upper().split(";") if "=" in p)
    if set(parts) - _RULE_PARTS or parts.get("FREQ") not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        return None
    try:
        rule = Rule(parts["FREQ"], int(parts.get("INTERVAL", 1)), int(parts.get("COUNT", 0)),
                    parts.get("UNTIL", ""))
        for item in filter(None, parts.get("BYDAY", "").split(",")):
            rule.byday.append((int(item[:-2] or 0), _DAYS.index(item[-2:])))
        for key in ("bymonthday", "bymonth", "bysetpos"):
            setattr(rule, key, [int(x) for x in parts.get(key.upper(), "").split(",") if x])
        rule.wkst = _DAYS.index(parts.get("WKST", "MO"))
    except ValueError:
        return None
    if rule.interval < 1 or any(not 1 <= m <= 12 for m in rule.bymonth):
        return None
    return rule


def _nth_weekdays(days: list, byday: list) -> list:
    """The days of a month or year (in order) that match BYDAY."""
    out = []
    for ordinal, weekday in byday:
        matching = [d for d in days if d.weekday() == weekday]
        if not ordinal:
            out += matching
        elif -len(matching) <= ordinal <= len(matching):
            out.append(matching[ordinal - 1 if ordinal > 0 else ordinal])
    return out


def _month_days(rule: Rule, year: int, month: int, start: dt.date) -> list:
    length = _months.monthrange(year, month)[1]
    days = [dt.date(year, month, d) for d in range(1, length + 1)]
    if rule.bymonthday:
        wanted = {d if d > 0 else length + 1 + d for d in rule.bymonthday}
        picked = [day for day in days if day.day in wanted]
        if rule.byday:
            allowed = set(_nth_weekdays(days, rule.byday))
            picked = [day for day in picked if day in allowed]
        return picked
    if rule.byday:
        return _nth_weekdays(days, rule.byday)
    return [days[start.day - 1]] if start.day <= length else []


def _period(rule: Rule, start: dt.date, index: int):
    """(first day of the index-th period, the dates the rule picks in it)."""
    step = index * rule.interval
    if rule.freq == "DAILY":
        day = start + dt.timedelta(days=step)
        length = _months.monthrange(day.year, day.month)[1]
        keep = ((not rule.bymonth or day.month in rule.bymonth)
                and (not rule.bymonthday or day.day in rule.bymonthday
                     or day.day - length - 1 in rule.bymonthday)
                and (not rule.byday or day.weekday() in {w for _, w in rule.byday}))
        first, days = day, [day] if keep else []
    elif rule.freq == "WEEKLY":
        first = start - dt.timedelta(days=(start.weekday() - rule.wkst) % 7)
        first += dt.timedelta(weeks=step)
        weekdays = {w for _, w in rule.byday} or {start.weekday()}
        days = [first + dt.timedelta(days=i) for i in range(7)]
        days = [d for d in days if d.weekday() in weekdays
                and (not rule.bymonth or d.month in rule.bymonth)]
    elif rule.freq == "MONTHLY":
        year, month = divmod(start.year * 12 + start.month - 1 + step, 12)
        first = dt.date(year, month + 1, 1)
        days = ([] if rule.bymonth and month + 1 not in rule.bymonth
                else _month_days(rule, year, month + 1, start))
    else:
        year = start.year + step
        first = dt.date(year, 1, 1)
        if rule.bymonth or rule.bymonthday:
            months = sorted(rule.bymonth) if rule.bymonth else range(1, 13)
            days = [d for m in months for d in _month_days(rule, year, m, start)]
        elif rule.byday:
            length = 366 if _months.isleap(year) else 365
            days = _nth_weekdays([first + dt.timedelta(days=i) for i in range(length)], rule.byday)
        else:
            try:
                days = [start.replace(year=year)]
            except ValueError:  # 29 February
                days = []
    days = sorted(set(days))
    if rule.bysetpos:
        days = sorted({days[p - 1 if p > 0 else p] for p in rule.bysetpos
                       if p and -len(days) <= p <= len(days)})
    return first, days


def _first_index(rule: Rule, start: dt.date, after: dt.date) -> int:
    """A period index safely before `after`, so an old series is not walked day
    by day. Only for rules without COUNT, which must be counted from the start."""
    passed = {"DAILY": (after - start).days, "WEEKLY": (after - start).days // 7,
              "MONTHLY": (after.year - start.year) * 12 + after.month - start.month,
              "YEARLY": after.year - start.year}[rule.freq]
    return max(0, passed // rule.interval - 1)


def rule_dates(rule: Rule, start: dt.date, last: dt.date, after: dt.date = None):
    """The dates of a series up to `last`, in order. DTSTART is always the first
    occurrence and counts towards COUNT. `after` lets earlier ones be skipped."""
    index = 0 if rule.count or not after else _first_index(rule, start, after)
    made = 0
    if index == 0:
        made = 1
        yield start
    for index in range(index, index + MAX_PERIODS):
        try:
            first, days = _period(rule, start, index)
        except (ValueError, OverflowError):
            return
        if first > last:
            return
        for day in days:
            if day <= start:
                continue
            if day > last or (rule.count and made >= rule.count):
                return
            made += 1
            yield day


# ---------------------------------------------------------------- events

def _instant(moment, zone: dt.tzinfo) -> dt.datetime:
    """A date or datetime as a UTC instant; a date is midnight in `zone`."""
    if not isinstance(moment, dt.datetime):
        moment = dt.datetime.combine(moment, dt.time(), tzinfo=zone)
    return moment.astimezone(dt.timezone.utc)


def _key(moment):
    return moment if not isinstance(moment, dt.datetime) else moment.astimezone(dt.timezone.utc)


def _series_starts(event: dict, start, zones: dict, zone: dt.tzinfo, window_start, window_end):
    """(occurrence starts, whether the repeat rule could be read)."""
    prop = _prop(event, "RRULE")
    starts, understood = [start], True
    if prop:
        rule = parse_rule(prop[1])
        all_day = not isinstance(start, dt.datetime)
        until = _moment(rule.until, {}, zones, zone if all_day else start.tzinfo) \
            if rule and rule.until else None
        if rule is None or (rule.until and until is None):
            understood = False
        else:
            margin = dt.timedelta(days=MAX_DAYS + 2)
            first_day = start if all_day else start.date()
            starts = []
            for day in rule_dates(rule, first_day, (window_end + margin).date(),
                                  (window_start - margin).date()):
                occurrence = day if all_day else dt.datetime.combine(day, start.timetz())
                if until is not None:
                    if not isinstance(until, dt.datetime):
                        if day > until:
                            break
                    elif all_day:
                        if day > until.date():
                            break
                    elif occurrence > until:
                        break
                starts.append(occurrence)
    for name, params, value in event["props"]:
        if name == "RDATE" and params.get("VALUE") != "PERIOD":
            starts += filter(None, (_moment(v, params, zones, zone) for v in value.split(",")))
    return starts, understood


def _times(event: dict, start, zones: dict, zone: dt.tzinfo):
    """How long one occurrence lasts."""
    all_day = not isinstance(start, dt.datetime)
    end_prop, length = _prop(event, "DTEND"), _prop(event, "DURATION")
    if end_prop:
        end = _moment(end_prop[1], end_prop[0], zones, zone)
        if end is not None and isinstance(end, dt.datetime) != all_day:
            span = end - start if all_day else _instant(end, zone) - _instant(start, zone)
            if span > dt.timedelta(0):
                return span
    if length:
        span = _duration(length[1])
        if span > dt.timedelta(0):
            return span
    return dt.timedelta(days=1) if all_day else dt.timedelta(0)


def events_between(text: str, window_start: dt.datetime, window_end: dt.datetime,
                   zone: dt.tzinfo, source: str = "") -> list:
    """Every occurrence in an iCal file that touches the window, unsorted."""
    tree = parse_ical(text)
    zones = {_text(c, "TZID"): c for c in _walk(tree, "VTIMEZONE")}
    events = list(_walk(tree, "VEVENT"))
    moved = {}
    for event in events:
        prop = _prop(event, "RECURRENCE-ID")
        if prop:
            when = _moment(prop[1], prop[0], zones, zone)
            if when is not None:
                moved.setdefault(_text(event, "UID"), set()).add(_key(when))
    out = []
    for event in events:
        prop = _prop(event, "DTSTART")
        if not prop or _text(event, "STATUS").upper() == "CANCELLED":
            continue
        start = _moment(prop[1], prop[0], zones, zone)
        if start is None:
            continue
        span = _times(event, start, zones, zone)
        one_off = _prop(event, "RECURRENCE-ID") is not None
        repeats = bool(_prop(event, "RRULE") or _prop(event, "RDATE"))
        if one_off:
            starts, understood, skip, skip_days = [start], True, set(), set()
        else:
            starts, understood = _series_starts(event, start, zones, zone,
                                                window_start, window_end)
            skip, skip_days = set(moved.get(_text(event, "UID"), ())), set()
            for name, params, value in event["props"]:
                if name != "EXDATE":
                    continue
                for item in value.split(","):
                    when = _moment(item, params, zones, zone)
                    if isinstance(when, dt.datetime):
                        skip.add(_key(when))
                    elif when is not None:
                        skip_days.add(when)
        seen = set()
        for occurrence in starts:
            day = occurrence.date() if isinstance(occurrence, dt.datetime) else occurrence
            key = _key(occurrence)
            if key in skip or day in skip_days or key in seen:
                continue
            seen.add(key)
            begin = _instant(occurrence, zone)
            all_day = not isinstance(occurrence, dt.datetime)
            finish = _instant(occurrence + span, zone) if all_day else begin + span
            if not (begin < window_end and (finish > window_start or begin >= window_start)):
                continue
            if all_day:
                shown = occurrence.isoformat()
                last = (occurrence + span - dt.timedelta(days=1)).isoformat()
            else:
                shown = begin.astimezone(zone).isoformat()
                last = finish.astimezone(zone).isoformat()
            item = {"title": one_line(_text(event, "SUMMARY"), 200) or "(no title)",
                    "start": shown, "end": last, "all_day": all_day,
                    "location": one_line(_text(event, "LOCATION"), 200),
                    "description": _text(event, "DESCRIPTION").strip()[:500],
                    "calendar": source, "_sort": begin}
            if repeats or one_off:
                item["repeats"] = True
            if not understood:
                item["note"] = "Repeats in a way that cannot be read; only the first date is shown."
            out.append(item)
    return out


# ---------------------------------------------------------------- the calls

def mode_of(settings: dict) -> str:
    mode = (settings.get("calendar_mode") or "none").strip().lower()
    if mode not in ("link", "google", "caldav"):
        raise ConnectorError("The calendar is not set up. Choose how to connect it first.")
    return mode


def parse_when(value, zone: dt.tzinfo, name: str):
    """'2026-01-31' -> date; '2026-01-31T15:00[+01:00]' -> aware datetime."""
    text = str(value or "").strip()
    try:
        if re.fullmatch(r"\d{4}-\d\d-\d\d", text):
            return dt.date.fromisoformat(text)
        if re.match(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d", text):
            moment = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
            return moment if moment.tzinfo else moment.replace(tzinfo=zone)
    except ValueError:
        pass
    raise ConnectorError(f"'{name}' must be a date like 2026-01-31, or a date and time "
                         "like 2026-01-31T15:00.")


def window(start, end, zone: dt.tzinfo):
    """The asked range as two instants. A date as `to` includes that whole day."""
    first = parse_when(start, zone, "from") if start else dt.datetime.now(zone).date()
    last = parse_when(end, zone, "to") if end else None
    if last is None:
        base = first.date() if isinstance(first, dt.datetime) else first
        last = base + dt.timedelta(days=6)
    if not isinstance(last, dt.datetime):
        last = last + dt.timedelta(days=1)
    begin, finish = _instant(first, zone), _instant(last, zone)
    if finish <= begin:
        raise ConnectorError("'to' must be after 'from'.")
    # an hour of slack for a range that crosses a clock change
    if finish - begin > dt.timedelta(days=MAX_DAYS, hours=1):
        raise ConnectorError(f"Ask for at most {MAX_DAYS} days at a time.")
    return begin, finish


def _links(settings: dict) -> list:
    links = split_list(settings.get("calendar_links"))
    if not links:
        raise ConnectorError("Add at least one private calendar address.")
    return ["https://" + l[9:] if l.lower().startswith("webcal://") else l for l in links]


def _fetch_link(link: str) -> str:
    # The address is the secret, and it only goes where it already points.
    response = request("GET", link, plain_http="loopback", credentials=False)
    if response.status != 200:
        raise ConnectorError("The calendar address was refused. Copy the private address again.")
    text = response.body.decode("utf-8", "replace")
    if "BEGIN:VCALENDAR" not in text[:2000].upper():
        raise ConnectorError("That address does not give a calendar. Use the private "
                             "address in iCal format.")
    return text


def list_events(settings, start=None, end=None) -> dict:
    """{"events": [...], "problems": [...], "truncated": bool}"""
    mode, zone = mode_of(settings), user_zone(settings)
    begin, finish = window(start, end, zone)
    problems = []
    if mode == "google":
        from . import google
        events = google.events(settings, begin, finish, zone)
    elif mode == "caldav":
        from . import caldav
        events = caldav.events(settings, begin, finish, zone)
    else:
        events, links = [], _links(settings)
        for number, link in enumerate(links, 1):
            try:
                events += events_between(_fetch_link(link), begin, finish, zone,
                                         f"calendar {number}")
            except ConnectorError as exc:
                problems.append(f"Calendar {number}: {exc}")
        if len(problems) == len(links):
            raise ConnectorError(problems[0])
    events.sort(key=lambda e: (e["_sort"], e["title"]))
    for event in events:
        del event["_sort"]
    return {"events": events[:MAX_EVENTS], "problems": problems,
            "truncated": len(events) > MAX_EVENTS}


def _writer(settings):
    mode = mode_of(settings)
    if mode == "link":
        raise ConnectorError("Calendar links are read only. Connect Google or CalDAV to "
                             "add or delete events.")
    if not truthy(settings.get("calendar_write")):
        raise ConnectorError("Changing the calendar is switched off (calendar_write is false).")
    if mode == "google":
        from . import google
        return google
    from . import caldav
    return caldav


def add_event(settings, title, start, end=None, location="", description="",
              calendar_name="") -> dict:
    backend = _writer(settings)
    zone = user_zone(settings)
    title = one_line(title, 500)
    if not title:
        raise ConnectorError("Give the event a title.")
    first = parse_when(start, zone, "start")
    all_day = not isinstance(first, dt.datetime)
    if end:
        last = parse_when(end, zone, "end")
        if isinstance(last, dt.datetime) == all_day:
            raise ConnectorError("'start' and 'end' must both be dates, or both have a time.")
    else:
        last = first if all_day else first + dt.timedelta(hours=1)
    if last < first or (not all_day and last == first):
        raise ConnectorError("'end' must be after 'start'.")
    if all_day:
        last = last + dt.timedelta(days=1)  # the end is the day after, as calendars store it
    return backend.add(settings, {"title": title, "start": first, "end": last, "zone": zone,
                                  "location": str(location or "")[:500],
                                  "description": str(description or "")[:4000],
                                  "calendar": str(calendar_name or "")})


def delete_event(settings, event_id) -> dict:
    backend = _writer(settings)
    if not isinstance(event_id, str) or not event_id:
        raise ConnectorError("'id' must be an event id from calendar_list.")
    return backend.delete(settings, event_id)


@checked
def check(answers) -> CheckResult:
    mode = mode_of(answers)
    if mode == "google":
        from . import google
        found = google.count(answers)
    elif mode == "caldav":
        from . import caldav
        found = caldav.count(answers)
    else:
        links = _links(answers)
        for number, link in enumerate(links, 1):
            try:
                _fetch_link(link)
            except ConnectorError as exc:
                raise ConnectorError(f"Calendar {number}: {exc}") from None
        found = len(links)
    noun = "calendar" if found == 1 else "calendars"
    return CheckResult(True, f"Connected. {found} {noun} found.", {"calendars": found})

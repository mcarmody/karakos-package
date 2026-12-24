"""Home Assistant over its REST API. Reading is always allowed; acting needs
`ha_control`, and only on the kinds of device listed in CONTROLLABLE.

Locks, alarm panels and covers (doors, gates, blinds) are never controlled.
The other ways in are closed too: a general service, a script or a scene can
open a lock, so only the listed domains are callable, each on its own entities.
"""
from __future__ import annotations

import json
import re

from . import CheckResult, ConnectorError, check_url, checked, one_line, request, truthy

SETTINGS = ("ha_url", "ha_token", "ha_control")
BLOCKED = ("lock", "alarm_control_panel", "cover")
CONTROLLABLE = ("light", "switch", "fan", "climate", "media_player", "vacuum", "humidifier",
                "water_heater", "input_boolean", "input_number", "input_select", "number",
                "select")
# Keys that would aim a call somewhere other than the checked entity.
_TARGET_KEYS = {"entity_id", "device_id", "area_id", "label_id", "floor_id", "target",
                "group_members"}
MAX_STATES = 200
_ENTITY = re.compile(r"([a-z0-9_]+)\.[a-z0-9_]+")
_SERVICE = re.compile(r"[a-z0-9_]+")
_AREAS = ("[{% for a in areas() %}{\"area\": {{ area_name(a) | to_json }}, "
          "\"entities\": {{ area_entities(a) | list | to_json }}}"
          "{% if not loop.last %},{% endif %}{% endfor %}]")


def _call(settings: dict, method: str, path: str, body=None):
    url = (settings.get("ha_url") or "").strip().rstrip("/")
    token = (settings.get("ha_token") or "").strip()
    if not url or not token:
        raise ConnectorError("Home Assistant is not set up. Enter its address and a token.")
    check_url(url, plain_http="local")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    response = request(method, url + path, headers=headers, plain_http="local",
                       body=None if body is None else json.dumps(body).encode())
    if response.status == 401:
        raise ConnectorError("Home Assistant refused the token. Make a new long-lived token.")
    if response.status not in (200, 201):
        raise ConnectorError(f"Home Assistant refused the request (error {response.status}).")
    return response


def _areas(settings: dict) -> dict:
    """{entity id: area name}. The state list has no areas, so ask for them."""
    listing = _call(settings, "POST", "/api/template", {"template": _AREAS}).json()
    return {entity: item["area"] for item in listing or [] for entity in item["entities"]}


def states(settings, area=None, domain=None, name=None) -> dict:
    found = _call(settings, "GET", "/api/states").json() or []
    try:
        areas = _areas(settings)
    except (ConnectorError, KeyError, TypeError):
        if area:
            raise ConnectorError("The areas could not be read, so they cannot be used to "
                                 "filter.") from None
        areas = {}
    area, domain, name = (str(v or "").strip().lower() for v in (area, domain, name))
    out = []
    for state in found:
        entity = str(state.get("entity_id") or "")
        attributes = state.get("attributes") or {}
        label = one_line(attributes.get("friendly_name") or entity, 120)
        where = one_line(areas.get(entity), 80)
        if (domain and entity.split(".")[0] != domain) or (area and where.lower() != area) \
                or (name and name not in label.lower() and name not in entity.lower()):
            continue
        item = {"entity_id": one_line(entity, 200), "name": label,
                "state": one_line(state.get("state"), 120), "area": where}
        if attributes.get("unit_of_measurement"):
            item["unit"] = one_line(attributes["unit_of_measurement"], 20)
        out.append(item)
    out.sort(key=lambda s: s["entity_id"])
    return {"states": out[:MAX_STATES], "truncated": len(out) > MAX_STATES}


def call(settings, entity_id, service, data=None) -> dict:
    if not truthy(settings.get("ha_control")):
        raise ConnectorError("Controlling the home is switched off (ha_control is false).")
    match = _ENTITY.fullmatch(entity_id) if isinstance(entity_id, str) else None
    if not match:
        raise ConnectorError("'entity_id' must be one device, like light.kitchen.")
    domain = match[1]
    if isinstance(service, str) and service.startswith(domain + "."):
        service = service[len(domain) + 1:]
    if domain in BLOCKED:
        raise ConnectorError("Locks, alarms and covers are never controlled from here. "
                             "Use Home Assistant itself.")
    if domain not in CONTROLLABLE:
        raise ConnectorError(f"Devices of the kind '{domain}' cannot be controlled from here.")
    if not isinstance(service, str) or not _SERVICE.fullmatch(service):
        raise ConnectorError("'service' must be a name like turn_on.")
    data = data or {}
    if not isinstance(data, dict) or _TARGET_KEYS & set(data):
        raise ConnectorError("'data' holds settings only (brightness, temperature); it cannot "
                             "name other devices or areas.")
    _call(settings, "POST", f"/api/services/{domain}/{service}", {**data, "entity_id": entity_id})
    return {"done": True, "entity_id": entity_id, "service": f"{domain}.{service}"}


@checked
def check(answers) -> CheckResult:
    found = _call(answers, "GET", "/api/states").json()
    if not isinstance(found, list):
        raise ConnectorError("That address does not look like Home Assistant.")
    return CheckResult(True, f"Connected. {len(found)} devices and sensors found.",
                       {"entities": len(found), "control": truthy(answers.get("ha_control"))})

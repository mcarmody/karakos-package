"""One push message to the configured address, ntfy style: the message is the
body, the title is the `Title` header. The address itself is a secret."""
from __future__ import annotations

import base64

from . import CheckResult, ConnectorError, checked, has_control, request

SETTINGS = ("notify_url",)
MAX_TITLE = 200
MAX_MESSAGE = 4000


def send(settings, title, message) -> dict:
    url = (settings.get("notify_url") or "").strip()
    if not url:
        raise ConnectorError("Alerts are not set up. Enter the alert address.")
    if not isinstance(title, str) or not title.strip() or has_control(title):
        raise ConnectorError("'title' must be one line of text.")
    if not isinstance(message, str) or not message.strip():
        raise ConnectorError("'message' must have some text.")
    title = title.strip()[:MAX_TITLE]
    if not title.isascii():  # headers are ASCII; ntfy reads this encoding
        title = "=?UTF-8?B?" + base64.b64encode(title.encode("utf-8")).decode() + "?="
    response = request("POST", url, plain_http="local", body=message[:MAX_MESSAGE].encode("utf-8"),
                       headers={"Title": title, "Content-Type": "text/plain; charset=utf-8"})
    if not 200 <= response.status < 300:
        raise ConnectorError(f"The alert service refused the message (error {response.status}).")
    return {"sent": True}


@checked
def check(answers) -> CheckResult:
    send(answers, "Karakos test", "This is a test alert. Alerts are working.")
    return CheckResult(True, "Sent a test message. Check that it arrived.")

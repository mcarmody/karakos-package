"""The Google sign-in on the server's side: one pending attempt, whose state
value is accepted once and only for ten minutes. The address and the code
exchange are the connector's (lib/connectors/google.py), shared with the
terminal wizard."""
from __future__ import annotations

import hmac
import secrets
import time

from connectors import ConnectorError
from connectors import google as calendar_api

STATE_LIFETIME = 600


class GoogleSignIn:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._pending = None

    def start(self, client_id: str, client_secret: str, write: bool, redirect_uri: str) -> str:
        state = secrets.token_urlsafe(24)
        verifier, challenge = calendar_api.pkce_pair()
        self._pending = {"state": state, "verifier": verifier, "client_id": client_id,
                         "client_secret": client_secret, "redirect_uri": redirect_uri,
                         "expires": self.clock() + STATE_LIFETIME}
        return calendar_api.auth_url(client_id, state, challenge, write=write,
                                     redirect_uri=redirect_uri)

    def take(self, state: str):
        """The pending sign-in for ``state``, once. None when unknown or old."""
        pending = self._pending
        if not pending or not hmac.compare_digest(pending["state"].encode(),
                                                  str(state or "").encode()):
            return None
        self._pending = None
        return pending if self.clock() <= pending["expires"] else None

    @staticmethod
    def exchange(pending: dict, code: str) -> str:
        """The refresh token for ``code``, or "". Blocking."""
        try:
            return calendar_api.exchange_code(
                pending["client_id"], pending["client_secret"], code, pending["verifier"],
                pending["redirect_uri"])
        except ConnectorError:
            return ""

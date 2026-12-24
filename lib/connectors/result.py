"""What a connector reports, and the one error it raises."""
from __future__ import annotations

from dataclasses import dataclass, field

# Every network operation gives up after this long.
TIMEOUT = 10


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    message: str  # one plain sentence for the user; never holds a secret
    details: dict = field(default_factory=dict)


class ConnectorError(Exception):
    """A failure with a plain message that is safe to show. It never holds a
    secret, a URL or text sent back by a server."""

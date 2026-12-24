"""The house estimate rule (agents/HOUSE_STYLE.md) as a gate (habit missing-estimate-line).

Every work item carries `**Estimate:** ~N min agent time · ~N% of the weekly limit`.
Used by lib/build_queue_mcp.py (action=add) and lib/taskboard_mcp.py (action=create).
No estimate_exempt bypass: no automated caller needed one (every automated enqueuer
either goes through build_queue.enqueue() directly, which is not gated, or carries the
line in its template).
"""
import re

ESTIMATE_RE = re.compile(r"\*\*Estimate:\*\*.*min.*%")
REQUIRED_FORMAT = "**Estimate:** ~15 min agent time · ~0.15% of the weekly limit"


def has_estimate(*texts) -> bool:
    return any(ESTIMATE_RE.search(t) for t in texts if isinstance(t, str))


def missing_message(what: str) -> str:
    return (f"Error: {what} has no estimate line. Add one near the top, in this format "
            f"(agents/HOUSE_STYLE.md; run the /estimate skill for the figures): `{REQUIRED_FORMAT}`")

"""Did a check actually run? — the distinction the gitops CI gate was missing.

GitHub reports a job the runner never picked up as `conclusion: failure`,
identically to a job that ran the suite and watched it go red. The gate in
bin/gitops-pull-and-restart.py conflated the two, so a runner outage, an
exhausted quota or any other refusal to start read as a test regression:
the head was recorded in `skipped{}` — which is consulted *before* CI is
re-read, and never expires — so that commit could never deploy again, even
after a green re-run.

The two are cleanly separable in the API payload. A job the runner refused
carries no runner, no steps, and a few seconds of wall clock; a real verdict
carries all three. Measured on this repo 2026-09-14:

    never ran    runner_name=''                       steps=0     3-4s
    real red     runner_name='GitHub Actions 1000..'  steps=7-9   34-90s
    cancelled    runner_name='GitHub Actions 1000..'  steps=9     ~2m

`never ran` is not a verdict, so the caller should keep waiting rather than
record a red. The refusal that bin/lib/ci_hold.py covers is one
*instance* of this shape, matched by error text; this module is the
structural test and outlives that hold.

Pure functions over API payloads — no network, so the fixtures under
tests/fixtures/ci drive them directly.
"""
from __future__ import annotations

from datetime import datetime

# A refused job is stamped started/completed within a few seconds. Real jobs on
# this repo's smallest suite take 34s. 15s sits well clear of both.
NEVER_RAN_MAX_SECONDS = 15

# Conclusions that are a genuine statement about the code under test. Anything
# else ("cancelled", "stale", "action_required", ...) is a statement about the
# infrastructure, and `failure` is only a verdict when the job actually ran.
_PASSING = ("success", "skipped", "neutral")


def is_failing(job: dict) -> bool:
    """Did this check report anything other than a pass?"""
    return (job.get("status") == "completed"
            and job.get("conclusion") not in _PASSING)


def job_duration_seconds(job: dict) -> float | None:
    """Wall clock, or None when either timestamp is absent/unparseable."""
    start, end = job.get("started_at"), job.get("completed_at")
    if not start or not end:
        return None
    try:
        t0 = datetime.fromisoformat(str(start).replace("Z", "+00:00"))
        t1 = datetime.fromisoformat(str(end).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t1 - t0).total_seconds()


def job_never_ran(job: dict) -> bool:
    """True when GitHub failed this job without a runner ever starting it.

    Requires all of: a non-pass conclusion, no runner assigned, and no step
    executed. Duration corroborates when both timestamps are present — if
    they are missing we do not hold that against the other three signals,
    and if they say the job ran for a minute we trust that over them.
    """
    if not is_failing(job):
        return False
    if job.get("runner_name"):
        return False
    if job.get("steps"):
        return False
    seconds = job_duration_seconds(job)
    if seconds is not None and seconds > NEVER_RAN_MAX_SECONDS:
        return False
    return True


def classify(jobs: list[dict]) -> str:
    """'success' | 'pending' | 'never-ran' | 'failure' for a commit's checks.

    'never-ran' is returned only when *every* failing check never started. One
    genuine red among them is still a red: a runner outage that takes out two
    of three jobs tells you nothing about the third, which really did fail.
    """
    if not jobs:
        return "pending"
    if any(j.get("status") != "completed" for j in jobs):
        return "pending"
    failing = [j for j in jobs if is_failing(j)]
    if not failing:
        return "success"
    if all(job_never_ran(j) for j in failing):
        return "never-ran"
    return "failure"

---
name: ship-checks
description: "Before merging or reporting done: tests re-run after the last edit, no row closed with an item open. Use before merging a PR, reporting a build done or closing a row."
---

# Ship checks

Stale results and early closes. 2026-10-21 (N-2026-10-09-145): never merge a PR, or report a build done, on tests that ran before your last code change. Re-run every test file that imports a touched module. "I did not re-run X after the removal" is a stop, not a caveat. Checks you can run yourself (a flag such as `claim_enabled`, which shard runs a loop) follow N-2026-10-20-027. Run them; never hand them to a principal. 2026-10-26 (N-2026-10-25-017): a check result is only as current as your last edit. Re-run before the final reply, and never repeat a fixed warning. "All pass" covers only suites run after your last edit; one you cannot re-run is named stale (N-2026-10-10-205). 2026-10-21 (N-2026-10-18-087): never set a row `done` while your note names an item on it as unwritten, unchecked or "still open". Finish the item or keep the row `in-progress`. An ERECH commitment row closes only when the commitment is kept or the requester withdraws it. A posted audit alone does not keep a promise made in it.

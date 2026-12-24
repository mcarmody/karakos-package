# fleet

Tools from a running household installation of Karakos, published as a snapshot.
Nothing in the package imports this directory, and an installation does not need it.

- `lib/`: Python modules for the message queue, the task board, the classifier, usage budgets, Discord posts and embeds.
- `bin/`: scripts and scheduled jobs that keep a set of agents running: restarts, watchdogs, usage reports, audits.
- `skills/`: instructions and helper scripts for Claude Code agents.
- `mcp/`, `services/`: one MCP server and small daemons.
- `tests/`: the tests that run without the household. `cd fleet && python3 -m pytest -q`.

## What it is not

It is not the whole system. Files that name the household, its accounts or its devices stay private,
and so does every file that needs one of them. Some scripts therefore mention a program that is not here.

## Where it reads its settings

`lib/paths.py` and `bin/lib/paths.sh` find two places:

- the engine: this directory, or `KARAKOS_CORE`;
- the installation: `KARAKOS_HOME`, or `~/.karakos/workspace`.

Settings live in `<installation>/config/`. `config/household.json` holds names and accounts,
`config/hosts.json` holds host names and addresses. Without the first, the lookups in
`lib/household.py` fail with a message that names the key. Without the second, `lib/hosts.py`
uses `config/hosts.example.json` from this directory.

`EXPORT.json` gives the date of the snapshot. Do not edit files here: the next export replaces the directory.

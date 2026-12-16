# Asks

Two ways for an agent to put a question to its owner in Discord.

- `ask_user` blocks the turn until a button is clicked.
- `ask` does not block. It posts the question, the turn ends, and the answer wakes the agent later. The ask is stored in `data/asks/<id>.json`, so it survives a restart.

Use `ask_user` when the answer is needed inside this turn. Use `ask` when the turn can end and resume on the answer.

The rest of this page covers the `ask` tool and `bin/ask.py`: the spec, how answers are recorded, the commands, exit codes, statuses, the ask file, the install settings in `asks.json`, and the hook seam.

## Spec

The spec is the JSON object an agent (or `bin/ask.py post --spec FILE`) passes in. Keys marked *required* are refused when missing. Every problem found in one spec is reported together in one error (`ask spec rejected, missing/invalid: ...`), except `channel` and `title`, which are reported on their own.

| Key | Required | Meaning | Example |
|---|---|---|---|
| `channel` | yes | channel name (leading `#` ignored) from the `resolve_channel` hook or `config/channels.json`, or a numeric channel id | `"channel": "general"` |
| `title` | yes | embed title | `"title": "Pick a host"` |
| `problem` | yes | embed description; must be non-empty | `"problem": "Where should the build run?"` |
| `options` | yes | 2 to 9 entries (the `kind`'s `min_options` replaces the 2). Each is an object (see *Options*) or a bare string, which is taken as the label | `"options": [{"label": "local"}, "remote"]` |
| `recommendation` | yes | 0-based index into `options` of the recommended option, or `null` | `"recommendation": 0` |
| `no_recommendation` | when `recommendation` is `null` | the reason for no recommendation; shown as a field | `"no_recommendation": "Both cost the same."` |
| `footer` | no | footer text; replaces the default "Press a button to answer" line | `"footer": "Reply within a day"` |
| `ui` | no | `buttons`, `reactions` or `both`. Default: the `ui_for` hook, then `default_ui` in `asks.json` | `"ui": "reactions"` |
| `mention` | no | list of principal names, resolved by the `resolve_principal` hook; each gets pinged in the post. An unknown name refuses the spec before anything is posted | `"mention": ["owner"]` |
| `mention_owner` | no | `true` pings the owners in the post (the `owner_ids` hook, else the owner id) | `"mention_owner": true` |
| `on_answer` | no | where the answer goes: `{"type":"poke","agent":A}`, `{"type":"buzz","shard":S}` or `{"type":"command","argv":[...]}`. Default for the CLI: `poke` to the calling agent (`KARAKOS_AGENT` or `KARAKOS_SHARD`) | `"on_answer": {"type": "poke", "agent": "main"}` |
| `poll_only` | no | `true` means the ask has no wake route: answers are recorded and read by poll, nothing wakes an agent | `"poll_only": true` |
| `expires_s` | no | seconds until the ask expires. Positive number. Default 1209600 (14 days) | `"expires_s": 86400` |
| `kind` | no | `edit-grant`, or a name under `kinds` in `asks.json` | `"kind": "ticket"` |
| `grant` | with `kind: "edit-grant"` | the grant the relay applies on approval (see *Edit-grant asks*) | `"grant": {"agent": "main", "paths": ["config/*.json"], "ttl_min": 30}` |
| `visuals` | no | 1 to 4 files attached to the post (see *Visuals*) | `"visuals": [{"path": "docs/chart.png", "caption": "Last week"}]` |

The CLI (`post --spec`) also needs an answer route: the spec must have `on_answer`, or `poll_only`, or an `action` on every option, or the calling agent must supply a default route. Otherwise it is refused with exit 2. The `post()` API does not apply this check.

Spec keys that are not in this table are ignored, unless `asks.json` lists them in `passthrough_keys` (see *Configuration and hooks*).

A `prepare_spec` hook may replace the whole spec before any check. A `validate_spec` hook may refuse it or change the stored ask.

### Options

An option is an object. A bare string is the same as `{"label": "<string>"}`.

| Key | Required | Meaning | Example |
|---|---|---|---|
| `label` | yes | the option's text. Non-empty. Stored, and shown in the button and field | `"label": "local"` |
| `rationale` | no | text under the option's field in the embed | `"rationale": "free, slower"` |
| `action` | no | a command run when this option is chosen: `{"type":"command","argv":[...]}` or a bare argv list. `argv[0]` must be in `allowed_commands`. When an option has an `action`, that action runs in place of the ask's `on_answer` | `"action": {"type": "command", "argv": ["scripts/build-host.sh", "{label}"]}` |
| `url` | no | an `https://` link with no spaces. Renders as a link button (style 5), takes no `action`, gets no reaction, and is never an answer. `{ask_id}` in it is filled in | `"url": "https://example.com/ask/{ask_id}"` |
| `emoji` | no | one of `✅` or `🚫`, unique within the ask. Shown in the field name and used as this option's reaction. Default: the option's number | `"emoji": "✅"` |

Option commands run with `{label}` and `{index}` replaced by the chosen option's label and 0-based index. A text answer runs no option action (see *Answering*).

### A complete spec

```bash
cat > /tmp/spec.json <<'JSON'
{"channel": "general", "title": "Pick a host", "problem": "Where should the build run?",
 "options": [{"label": "local", "rationale": "free"}, {"label": "remote"}],
 "recommendation": 0, "on_answer": {"type": "poke", "agent": "main"}}
JSON
python3 bin/ask.py post --spec /tmp/spec.json
python3 bin/ask.py list
```

### Kinds

A `kind` changes the minimum number of options and, with config, what runs on a text answer or a dismissal. The kind is stored on the ask.

| Kind | Min options | Config | Example |
|---|---|---|---|
| `edit-grant` | 2 | the relay applies the `grant` block on approval | `"kind": "edit-grant"` |
| a name under `kinds` | `min_options` (1 to 9), default 2 | `on_dismiss` and `on_text` argv | `"kind": "ticket"` |

Any other kind is refused.

### Edit-grant asks

`kind: "edit-grant"` asks an owner to approve a time-boxed edit grant for the asking agent. The spec must carry `grant` with:

- `agent`: the asking agent. Must equal `KARAKOS_AGENT`.
- `paths`: a non-empty list of globs (letters, digits and `_ . * ? / [ ] -` only). Example `["config/*.json"]`.
- `ttl_min`: an integer from 1 to 1440. Example `30`.

The `problem` text must contain `protected paths: <globs>. ` with the globs joined by `, `, and must end with `. Valid for <ttl_min> min after approval.`. `bin/edit-grant.py` builds it.

### Visuals

`visuals` is a list of 1 to 4 `{path, caption?}` objects.

| Rule | Detail | Example |
|---|---|---|
| `path` | required; relative to the workspace root, or absolute. The real path must be inside the workspace | `"path": "docs/chart.png"` |
| file types | images `png`, `jpg`, `jpeg`, `webp`, `gif`, at most one `pdf` | `"path": "docs/report.pdf"` |
| `caption` | text of at most 100 characters | `"caption": "Week 50"` |
| total size | 9 MiB across all files | (refused above 9 MiB) |
| refused paths | any path with a `.git` or `secrets` part, or a file named `.env*` | (refused) |

On post, each file is copied to `<ask dir>/<id>/visual-<n><ext>` (mode `0640`) and sent with the message. The first image is the embed picture. The ask file keeps the sanitised name and the stored path, never the source path. Edits keep the image and send no attachments. `post` prints `visuals: <n>` to stderr when there are visuals.

## Answering

Each option is a button with custom id `<custom_id_prefix>:<ask id>:<index>` (default prefix `kask2`, distinct from the blocking `kask:` buttons). Number reactions 1 to 9 on the same message also work, and `✅` or `🚫` for an option with that `emoji`. The `ask-poll` job reads reactions every minute, or `ask.py watch` does so in a loop. Link options are never answers.

Only an owner can answer. Owners are the `owner_ids` hook when the install defines one; otherwise `OWNER_DISCORD_ID` (read from the environment, then `config/.env`) plus any ids in the comma list `ASK_EXTRA_OWNER_IDS`. A press or reaction from anyone else is ignored without a reply. A `may_answer` hook can refuse a particular owner for a particular ask. The first answer wins: a second answer gets `already`.

The answer is written before the agent is woken. If the wake fails, the ask is marked `wake: wake_failed` and `poll` or `watch` retries it. A command action runs once and is never retried.

### Text, signed and dismissed answers

These come from the app, not from a button or reaction. They are signed: they need `--via NAME` (any name other than `button` or `reaction`), `--device ID`, and `--signed-file PATH` (a JSON object with a `device_id` equal to `--device`). The `verify_answer` hook must accept the payload; with no hook, or when it refuses or raises, the ask stays pending and the answer is refused (`ignored`).

| Kind (`--kind`) | Payload | Effect | Example |
|---|---|---|---|
| `option` (default without a signed file) | index, no signed payload for the built-in vias. With `--signed-file`, a payload with no `v` key is an option answer | records the option; runs its `action`, or `on_answer` | `answer ID 0 --by "$OWNER_ID"` |
| `text` | `kind: "text"` and `text` in the signed payload; no index. With no `--text-file` the words are the payload's `text` | records the words (the embed shows the first 200 characters); runs `on_text` for the kind when config gives one, else `on_answer` with the words in place of the label. A command `on_answer` goes to `text_answer_route` | `answer ID --kind text --via app --device D --signed-file p.json` |
| `dismiss` | `kind: "dismiss"`; no index | closes the ask as `dismissed` with no `answer` key; runs the kind's `on_dismiss`; no wake | `answer ID --kind dismiss --via app --device D --signed-file p.json` |

With `--signed-file`, the kind comes from the payload: a payload with a `v` key takes its `kind` (`option`, `text` or `dismiss`), and a payload with none is an option answer. Any other kind prints `ask: signed answer has no valid kind` (exit 1). A `--kind` that differs from the payload prints `ask: --kind <k> does not match the signed answer` (exit 1). `--kind` has no default: with no signed file it falls back to `option`.

`--text-file` must match the signed text exactly when given.

## Waking the agent

The wake message is `ask <id> answered: <label>` (for a text answer, the words replace the label).

- `poke` calls `bin/poke.sh --agent <agent> --source ask --reply-channel <channel>`. The agent's turn replies in the channel the ask was posted in.
- `buzz` posts to the agent server at `AGENT_SERVER_URL` (default `http://localhost:<AGENT_SERVER_PORT or 18791>`) at `/hive/buzz`, with `AGENT_SERVER_TOKEN` as a bearer token. A `202` is delivered. Any other result falls back to `bin/poke.sh` for the shard.
- `command` runs an argv (see *Options*) and is never a wake.

A `deliver` hook can replace the `buzz` and `poke` delivery. A dict it returns is the result; `None` means the package default.

Discord calls use `DISCORD_BOT_TOKEN_PRIMARY` (or `DISCORD_BOT_TOKEN`), or the `bot_tokens` hook.

## Commands

`bin/ask.py` is stdlib only. Every command reads its state from the ask directory and its log from `logs/ask.jsonl`.

| Command | Meaning | Example |
|---|---|---|
| `post --spec FILE` | validate, post and store an ask; prints its id | `python3 bin/ask.py post --spec /tmp/spec.json` |
| `poll` | one pass: retries failed wakes, expires overdue asks, reads owner reactions (at most 25 asks per pass); run every minute by the scheduler. Prints one JSON line: `{"answered": N, "expired": N, "pending": N, "errors": N}`, this pass's counts (`pending` is the number still pending after it) | `python3 bin/ask.py poll` |
| `poll --message-id ID` | one ask's poll step for a reaction event on that Discord message. Waits up to 10 s for the ask's lock | `python3 bin/ask.py poll --message-id 0123` |
| `watch [--fast S] [--idle S]` | `poll` in a loop: `--fast` (default 3 s) while an ask is pending or a wake needs a retry, `--idle` (default 15 s) otherwise. A service in place of the per-minute `poll` | `python3 bin/ask.py watch --fast 5 --idle 30` |
| `answer ID [INDEX] [USER]` | record an answer; the relay calls it for a button press. Flag forms: `--index N`, `--by USER`, `--via NAME`, `--device ID`, `--signed-file PATH`, `--interaction-id ID`, `--kind option\|text\|dismiss`, `--text-file PATH`. Prints one outcome word | `python3 bin/ask.py answer ask-7c1e0f3a9b 0 --by "$OWNER_ID"` |
| `list [--all]` | one line per pending ask; `--all` lists every ask with its status | `python3 bin/ask.py list --all` |
| `cancel ID [--note T \| --note-file PATH\|-]` | close a pending ask as `cancelled`; the note is optional | `python3 bin/ask.py cancel ask-7c1e0f3a9b --note "no longer needed"` |
| `resolve ID (--note T \| --note-file PATH\|-)` | close a pending ask that was settled elsewhere as `resolved`; the note is required and non-empty | `python3 bin/ask.py resolve ask-7c1e0f3a9b --note-file /tmp/note.txt` |

A note is prose and is read from a file with `--note-file PATH`, or from stdin with `--note-file -`. `--note` is for short text only.

`post` prints the id on stdout. When `config/channels.json` has a `server_id`, the message link goes to stderr as `url: ...`. `list` prints `<id>  #<channel>  <age>h  <title>  [<labels>]`, the age in hours to one decimal place (`0.0h`, `12.5h`); under `--all` the status comes first.

`cancel` and `resolve` print `<id> cancelled` or `<id> resolved`.

## Exit codes

| Code | Meaning | Example |
|---|---|---|
| `0` | done. `answer` prints `answered` | `answer ID 0` prints `answered`, exit 0 |
| `1` | error, or an `answer` outcome of `already`, `closed` or `ignored` | `answer ID 9` prints `ignored`, exit 1 |
| `2` | the spec was refused. An argparse usage error (for example `resolve` with no note) also exits 2 | `post --spec bad.json` exits 2 with `ask spec rejected, ...` |
| `3` | no pending ask: `poll --message-id` with no ask for that message, or `answer` on a missing ask | `answer ask-0000000000 0` prints `missing`, exit 3 |

`answer` outcome words:

| Word | Exit | Meaning | Example |
|---|---|---|---|
| `answered` | 0 | recorded; the actions run after | `answer ID 0` |
| `already` | 1 | the ask already has an answer | a second press |
| `closed` | 1 | the ask is not pending, or past its expiry | a press after expiry |
| `ignored` | 1 | the answerer is not an owner or not a target, or the option is out of range, a link, or the signed answer was refused | `answer ID 7` |
| `missing` | 3 | no ask with that id | `answer ask-0000000000 0` |

## Statuses

| Status | Set by | Example |
|---|---|---|
| `pending` | `post` | `"status": "pending"` |
| `answered` | an option, text answer (`answer`) | `"status": "answered"` |
| `dismissed` | a dismiss answer | `"status": "dismissed"` |
| `expired` | `poll` (past `expires_at`, or the Discord message was deleted) | `"status": "expired"` |
| `cancelled` | `cancel` | `"status": "cancelled"` |
| `resolved` | `resolve` | `"status": "resolved"` |

`list` shows pending asks only. `poll` reads reactions and expiry for pending asks, and it retries a failed `buzz` or `poke` wake on an answered ask. An answer to any ask that is not pending gets `already` or `closed`. Files from older versions load through a normaliser: `open` reads as `pending`, and `created` and `expires` read as `created_at` and `expires_at`.

The `wake` field tracks delivery of the answer's route: `pending` (not run yet), `sent`, or `wake_failed` (a `buzz` or `poke` route that did not deliver; retried by `poll` and `watch`).

## Ask file

Each ask is `<state_dir>/<id>.json`, written atomically under a per-ask lock. The id is `ask-` followed by 10 hex characters.

| Field | Meaning | Example |
|---|---|---|
| `id` | the ask's id | `"id": "ask-7c1e0f3a9b"` |
| `status` | one of the statuses above | `"status": "pending"` |
| `created_at`, `expires_at` | Unix seconds | `"expires_at": 1798000000.0` |
| `answered_at` | Unix seconds of the answer, or `null` | `"answered_at": null` |
| `ui` | `buttons`, `reactions` or `both` | `"ui": "both"` |
| `channel_id`, `channel_name` | the Discord channel id and its config name (`""` when not listed) | `"channel_name": "general"` |
| `title`, `problem` | the embed text | `"title": "Pick a host"` |
| `options` | stored options: `label`, `rationale`, and `emoji`, `url` or `action` when given | `[{"label": "local", "rationale": "free"}]` |
| `recommendation`, `no_recommendation` | the index or `null`, and the reason when `null` | `"recommendation": 0` |
| `footer` | footer text, or `""` | `"footer": ""` |
| `poll_only` | `true` for a poll-only ask | `"poll_only": false` |
| `mention_owner` | whether owners were pinged | `"mention_owner": true` |
| `on_answer` | the wake route, or `null` | `{"type": "poke", "agent": "main"}` |
| `asked_by` | `KARAKOS_SHARD`, else `KARAKOS_AGENT` | `"asked_by": "main"` |
| `message_id` | the Discord message id (`null` before a post succeeds) | `"message_id": null` |
| `answer` | the answer record (see below); `null` until answered, and absent after a dismissal or a resolve | `{"index": 0, "label": "local", ...}` |
| `wake` | `pending`, `sent` or `wake_failed` | `"wake": "sent"` |
| `action_result` | what the answer ran: `{type, exit, out, err}`, or `{type, exit: null, error}` when it could not run | `{"type": "poke", "exit": 0, "out": "", "err": ""}` |
| `note` | the note from cancel, resolve or dismiss, or the note `poll` sets on expiry (`No answer before the ask expired.` or `message deleted`) | `"note": "no longer needed"` |
| `kind` | the kind, when given | `"kind": "ticket"` |
| `grant` | the grant block, for `edit-grant` | `{"agent": "main", "paths": ["config/*.json"], "ttl_min": 30}` |
| `visuals` | stored visuals: `n`, `kind`, `name`, `mime`, `bytes`, `caption`, `stored` (relative to the ask dir) | `{"n": 0, "kind": "image", "name": "chart.png", "stored": "ask-7c1e0f3a9b/visual-0.png"}` |
| `embed` | the stored open-state embed | `{"title": "Pick a host", ...}` |
| `cancelled_at`, `resolved_at`, `dismissed_at` | Unix seconds, set by the matching status | `"resolved_at": 1798000100.0` |
| `dismissal` | `{by, by_id, via, device_id, signed}` on a dismissal | `{"by": "owner", "by_id": "<owner id>", "via": "app"}` |

Keys not listed here are kept as written. A `passthrough_keys` entry copies a spec key onto the ask unchanged.

### Answer record

`answer` on an answered ask:

| Field | Meaning | Example |
|---|---|---|
| `index` | the option index, or `null` for a text answer | `"index": 0` |
| `label` | the option label, or `null` for a text answer | `"label": "local"` |
| `text` | the words of a text answer | `"text": "use the spare host"` |
| `kind` | `text` for a text answer; absent for an option | `"kind": "text"` |
| `by` | the name from the `display_name` hook, else a mention | `"by": "<@owner id>"` |
| `by_id` | the answerer's Discord user id | `"by_id": "<owner id>"` |
| `via` | `button`, `reaction`, or a signed answer's name | `"via": "button"` |
| `interaction_id` | the Discord interaction id, when given | `"interaction_id": "<interaction id>"` |
| `device`, `device_id`, `signed` | a signed answer's device and payload | `"device_id": "phone-1"` |

## Configuration and hooks

### `asks.json`, the install config

The install owns `asks.json`, in the config directory. The package ships only `config/asks.example.json`, which holds the defaults. Every key is optional. A missing or unreadable file means the defaults. Unknown keys are ignored.

| Key | Default | Meaning | Example |
|---|---|---|---|
| `state_dir` | `"data/asks"` | where ask files live, under the workspace root. Absolute or escaping paths are refused | `"state_dir": "data/asks"` |
| `custom_id_prefix` | `"kask2"` | prefix of the answer buttons' custom ids. The relay's button handler matches only `kask2:`, so keep the default unless the relay changes with it | `"custom_id_prefix": "kask2"` |
| `id_hex_len` | `10` | hex digits in a new ask id (`ask-` plus this many). An int from 6 to 32; any other value is refused with `ask: id_hex_len must be an int from 6 to 32: <value>`, and nothing posts. A minted id that clashes with an existing ask file is minted again, up to 5 tries, then `ask: could not mint a unique id` (exit 1) | `"id_hex_len": 10` |
| `default_ui` | `"both"` | UI mode when neither the hook nor the spec sets `ui` | `"default_ui": "buttons"` |
| `allowed_commands` | `[]` | relative script paths under the workspace root that an option action, `on_answer` command, or kind hook may run. Compared after normalising. With none, no command is accepted | `"allowed_commands": ["scripts/build-host.sh"]` |
| `kinds` | `{}` | kinds: `{"<name>": {"min_options": 1, "on_dismiss": [...], "on_text": [...]}}`. `min_options` is 1 to 9 (default 2). `on_dismiss` and `on_text` are argv lists; `{ask_id}` and `{text_file}` are filled in. `{text_file}` is a private temp file holding the words of a text answer, deleted afterwards | `"kinds": {"ticket": {"min_options": 1, "on_dismiss": ["scripts/tickets.sh", "{ask_id}"]}}` |
| `passthrough_keys` | `[]` | spec keys copied onto the ask after `validate_spec` runs. A key the ask already has is never overwritten | `"passthrough_keys": ["ticket_ref"]` |
| `text_answer_route` | `null` | `{"type":"poke","agent":A}` or `{"type":"buzz","shard":S}`. Used when a text answer's `on_answer` is a command | `"text_answer_route": {"type": "poke", "agent": "main"}` |
| `hooks` | `null` | path under the workspace root to a `.py` file that defines hook functions | `"hooks": "hooks/ask_hooks.py"` |

A kind's `on_dismiss` runs after a dismissal is recorded; `on_text` runs instead of `on_answer` for a text answer. A failure is logged as `card-hook-failed` and does not undo the recorded answer. Kind hooks run with the workspace root as their working directory and a 120 s timeout, and each `argv[0]` must be in `allowed_commands`, checked again when the hook runs.

Option commands and `on_answer` commands run the same way: `argv[0]` is run directly (not through a shell), from the workspace root, with a 120 s timeout. The file must be executable.

### Hooks file

The hooks file is loaded from inside the workspace: `hooks` is resolved under the workspace root, and an absolute path or one that escapes it is refused (`hooks-refused` in the log). The file is loaded once per process. A file that fails to import is logged once as `hooks-error` and treated as no hooks.

The hooks module may define any of the functions below. A missing function means the package default, so the install defines only the ones it needs. A function that raises is handled as the table says.

```
owner_ids() -> iterable[str]                       who may answer (default OWNER_DISCORD_ID + ASK_EXTRA_OWNER_IDS)
resolve_principal(name) -> {"id","display"} | None  for spec "mention"
display_name(user_id) -> str | None                 name shown in "Answered ... by <name>"
resolve_channel(name) -> str | None                 tried before config/channels.json
bot_tokens(path) -> list[str] | None                tokens to try for a REST path, best first
validate_spec(raw, clean) -> None                   may raise SpecError, may mutate clean
ui_for(raw) -> "buttons"|"reactions"|"both"|None
decorate_embed(ask, embed) -> embed
on_posting(ask) -> None                             before the Discord post; may raise; may add fields
on_close(ask) -> None                               after the save that moves status off "pending"
verify_answer(via, ask, index, by_id, signed, now) -> None   raises AnswerRefused(reason)
deliver(ask, route, index, text) -> dict | None     replaces wake delivery; None means package default
on_resolved(ask, note) -> None
pre_dispatch(argv) -> int | None                    a returned int is the exit code; nothing else runs
```

The table above is the hook seam as specified. Two hooks in use are not in that table, and are documented here:

```
prepare_spec(spec) -> dict | None                   runs first in post(); a dict it returns replaces the spec
may_answer(ask, user_id) -> bool | None             False refuses this owner; None or True allows
```

`pre_dispatch` is part of the seam, but no code in this release calls it. A hooks file may define it; nothing runs it yet.

What each hook does, and the default when it is missing:

| Hook | Called | Default | Raises |
|---|---|---|---|
| `owner_ids` | answer checks; mention of owners | `OWNER_DISCORD_ID` and `ASK_EXTRA_OWNER_IDS` | the post or answer fails |
| `resolve_principal` | a `mention` name | (none: a name with no hook is refused) | the exception propagates; nothing is posted |
| `display_name` | the `by` field of an answer | `<@id>` mention | logged as `display-name-error`, the mention is used |
| `resolve_channel` | `channel` name | `config/channels.json` | the post fails |
| `bot_tokens` | every Discord call | `DISCORD_BOT_TOKEN_PRIMARY`, then `DISCORD_BOT_TOKEN` from the environment, then `config/.env` | the call fails |
| `validate_spec` | after the spec is checked, before the post | nothing extra | `SpecError` refuses the spec |
| `ui_for` | UI mode | the spec's `ui`, then `default_ui` | the post fails |
| `decorate_embed` | the open embed, before the post | the embed as built | the post fails |
| `on_posting` | before the Discord post | nothing | the post is not made |
| `on_close` | the save that moves an ask off `pending` | nothing | logged as `on_close-error`; the save stands |
| `verify_answer` | a signed answer | none: signed answers are refused (fail closed) | `AnswerRefused` refuses the answer; any other error refuses it and is logged as `verify-error` |
| `deliver` | the `buzz` or `poke` wake | the package wake | logged as `deliver-error`; the wake counts as failed and is retried |
| `on_resolved` | after a resolve | nothing | logged as `on_resolved-error`; the resolve stands |
| `prepare_spec` | start of `post()` | the spec as given | the post fails |
| `may_answer` | each answer and each reaction | every owner may answer | the exception propagates; the answer is not recorded |

`ask.SpecError` and `ask.AnswerRefused` are the package's classes; the hooks raise them. A hooks file that is loaded under its own name matches `AnswerRefused` by its name, so its reason is kept.

Hooks are install code. They run in the same process as `bin/ask.py` with the same privileges.

## Environment

| Variable | Use |
|---|---|
| `OWNER_DISCORD_ID` | the owner's Discord user id: an answerer by default |
| `ASK_EXTRA_OWNER_IDS` | comma list of further owner ids |
| `DISCORD_BOT_TOKEN_PRIMARY`, `DISCORD_BOT_TOKEN` | Discord bot token for REST calls |
| `KARAKOS_AGENT`, `KARAKOS_SHARD` | the calling agent: the default `poke` route, `asked_by`, and the `grant.agent` check |
| `AGENT_SERVER_URL`, `AGENT_SERVER_PORT` | where `buzz` goes (default port 18791) |
| `AGENT_SERVER_TOKEN` | bearer token for `buzz` |

## Limits and retries

| Case | Behaviour |
|---|---|
| Discord 429 | retried up to 3 tries in all, sleeping `retry_after` capped at 10 s |
| connection failure | retried once after 3 s; a read timeout is not retried, because the request may have landed |
| Discord call timeout | 15 s |
| message deleted (404) | the ask closes as `expired` with the note `message deleted`, and its embed is not edited (no PATCH to the gone message) |
| expiry | `poll` closes a pending ask past `expires_at` as `expired`, with the note `No answer before the ask expired.` The embed says `No answer in N days.` (N rounded up) |
| poll pass | at most 25 asks read for reactions per pass; one bad ask is counted as an error and the pass goes on |

## Log events

`logs/ask.jsonl` gets one JSON line per event: `post`, `answered`, `dismissed`, `cancelled`, `resolved`, `expired`, `wake`, `answer-refused`, `card-hook-failed`, `poll-message-locked`, `error`, `watch-error`, and the hook errors above (`hooks-refused`, `hooks-error`, `on_close-error`, `on_resolved-error`, `deliver-error`, `verify-error`, `display-name-error`).

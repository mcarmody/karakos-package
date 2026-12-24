# gdoc-edit.py — Google Docs in-place editing

Closes the gap found 2026-05-21: the Drive connectors can list / read / copy /
create Google Docs but cannot **edit a Doc body in place**. This wires the
Docs API `documents.batchUpdate` so edits land on the live Doc with formatting
preserved — no export-to-docx round-trip.

## Auth — reuses the existing gog grant, no bootstrap needed

This reuses the gog CLI's `--client drive` OAuth grant for
`<the principal's email, from data/household-identity.json>` (the same one `google_drive`/`gog drive ...` already
use) via `lib/google_api.py`'s keyring decryption. That grant's scope
(`https://www.googleapis.com/auth/drive`) is accepted by the Docs API for
both reads (`documents.get`) and writes (`documents.batchUpdate`) — Google
lists full Drive scope as a valid authorizing scope for the Docs API, no
separate `documents` scope consent required. Verified against the live API
2026-07-30 (read, targeted replace with formatting preserved, and a
delete+reinsert paragraph move all round-tripped correctly under this scope).

Needs `GOG_KEYRING_PASSWORD` in the environment to decrypt the token, same as
every other consumer of `lib/google_api.py` in this repo — source
`~/.karakos/secrets/gog-keyring.env` (or `.env`) first.

If the `drive` client bucket has never been authorized for
`<the principal's email, from data/household-identity.json>` at all (check with
`gog auth status --account $(python3 lib/household.py email <account>) --client drive`), it needs
the normal one-time interactive bootstrap — same as any other gog account:

```sh
gog auth add $(python3 lib/household.py email <account>) --client drive
```

That is the *only* consent step, and it's the same grant Drive browsing
already depends on — there is no gdoc-edit-specific auth flow anymore.

## Usage

```sh
gdoc-edit.py get <docId>                    # dump doc with index ranges
gdoc-edit.py replace <docId> <find> <repl>  # targeted replace (formatting kept)
gdoc-edit.py replace <docId> <find> <repl> --case   # case-sensitive
gdoc-edit.py insert <docId> <index> <text>  # insert at a character index
gdoc-edit.py delete <docId> <start> <end>   # delete a character range
gdoc-edit.py move <docId> <start> <end> <dest>  # move a paragraph, formatting kept
gdoc-edit.py batch  <docId> <file.json>     # raw batchUpdate request list
```

`<docId>` is the long ID in the Doc URL: `docs.google.com/document/d/<docId>/edit`.

## Common task: rewording a document

`replace` is the workhorse — it needs no index math and preserves run
formatting (bold, font, links, etc.):

```sh
gdoc-edit.py replace 1AbC... "Draft title" "Final title"
gdoc-edit.py replace 1AbC... "old bullet line" "new bullet line"
```

For structural edits, run `get` first to see character indices, then
`insert` / `delete` / `move` against them.

## Paragraph reorder

`move <docId> <start> <end> <dest>` reorders a paragraph (e.g. reordering
bullet points in an experience section) while keeping its run-level
formatting (bold/italic/etc per span) and paragraph style. `start`/`end` come
from `get`'s index-annotated dump; `dest` is the target insertion point,
given in the *original* (pre-move) index space — the tool adjusts internally.

It composes three separate, ordered `batchUpdate` calls under the hood
(delete+insert, then paragraph style, then per-run text styles) — testing
found that combining a paragraph-style update with a text-style update over
the same range, or applying them in the reverse order, silently clears the
run formatting. `move` is best-effort for plain paragraphs of styled text
runs; it doesn't handle ranges containing tables or images. For anything more
exotic, use `batch` with a hand-built request list.

## Notes

- Uses `google-auth` / `google-api-python-client` / `jwcrypto` — already
  installed and used elsewhere in this repo for the same keyring-decrypt
  pattern (see `lib/google_api.py`, `bin/herald-relay.py`).
- No delete capability beyond in-doc content ranges — this never touches
  Drive-level file deletion/trashing.
- If `replace` reports 0 occurrences, the match text is wrong — check exact
  whitespace and case (`--case` toggles case sensitivity).
- Also available as the `google_docs` MCP tool (`mcp/amos-tools-server.py`)
  for direct use from an agent session — same backend, no shell-out needed.

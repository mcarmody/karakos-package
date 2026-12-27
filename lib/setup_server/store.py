"""The draft answers: kept in one 0600 file so a restart resumes where it was."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

import settings_schema as schema
import setup_answers as sa

MAX_VALUE = 8192
AGENT_NAME_KEYS = ("primary_agent_name", "system_name")


def write_private(path: Path, text: str) -> None:
    """Replace ``path`` with ``text``, never readable by anyone else."""
    fd, tmp = tempfile.mkstemp(prefix=".tmp.", dir=str(path.parent))  # mkstemp is 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def plain_error(field: schema.Field, message: str) -> str:
    """A validator message as one sentence a person can act on. The validator's
    own text names settings and repeats values; neither belongs on the page."""
    if "is larger than" in message:
        return "The daily limit cannot be more than the monthly limit."
    if "is reserved" in message:
        return "Karakos uses that name itself. Choose another."
    if "must differ" in message:
        return "The monitor needs a different name from your assistant."
    if "is a duplicate" in message:
        return "That agent name is already used. Choose another."
    if "leaves nothing usable" in message:
        return "Use letters or digits in the agent name."
    if "needs a job" in message:
        return "Describe what this agent should do."
    if "needs a name" in message:
        return "Give this agent a name."
    if "at most" in message and "characters" in message:
        return f"Keep this to {schema.FREE_TEXT_MAX} characters or fewer."
    if "'|'" in message:
        return "The character | cannot be used here."
    if "control character" in message:
        return "This has a character that cannot be saved. Type or paste it again."
    if field.type == "snowflake":
        return "A Discord ID is 15 to 25 digits."
    if field.type == "money":
        return "Type an amount above 0."
    if field.type == "int":
        if field.key.endswith("port"):
            return "A port is a number from 1 to 65535."
        return "Type a whole number."
    if field.type == "email":
        return "Type a full address, such as alex@example.com."
    if field.type == "url":
        return "Start the address with http:// or https://."
    if field.type == "timezone":
        return "Choose a time zone from the list."
    if field.type in ("choice", "bool"):
        return "Choose one of the listed values."
    if field.key == "cost_warning_threshold":
        return "Type a number from 0 to 1, such as 0.75."
    if field.key == "memory_decay_rate":
        return "Type a number, 0 or more."
    return "Check this value."


def install_errors(messages) -> dict:
    """Problems from a full validation, keyed by the setting they belong to."""
    out = {}
    for message in messages:
        for name in re.findall(r"'([a-z0-9_]+)'", message):
            field = schema.field_by_key(name)
            if field is None:
                continue
            missing = "is required" in message or "missing required" in message
            out.setdefault(name, "Fill this in." if missing else plain_error(field, message))
            break
    return out


class Store:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.path = self.directory / "answers.json"
        self.values: dict[str, str] = self._load()

    def _load(self) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            # Keep the unreadable file for a person to look at; start empty.
            try:
                os.replace(self.path, self.path.with_suffix(".bad"))
            except OSError:
                pass
            return {}
        if not isinstance(raw, dict):
            return {}
        return {k: v for k, v in raw.items()
                if isinstance(v, str) and v and schema.field_by_key(k)}

    def _save(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.directory, 0o700)
        write_private(self.path, json.dumps(self.values, indent=1))

    def filled(self) -> dict:
        """Saved answers over the schema defaults."""
        out = {f.key: f.default for f in schema.iter_all_fields() if f.default}
        out.update(self.values)
        return out

    def public(self) -> dict:
        """What the page may see: a secret is only ever reported as set."""
        return {k: ({"set": True} if schema.is_secret(schema.field_by_key(k)) else v)
                for k, v in self.values.items()}

    def secrets(self) -> list:
        return [v for k, v in self.values.items() if schema.is_secret(schema.field_by_key(k))]

    def update(self, partial: dict) -> dict:
        """Save what is valid and return ``{key: message}`` for what is not.
        An empty string clears a value."""
        errors, accepted = {}, {}
        for key, value in partial.items():
            field = schema.field_by_key(key)
            if field is None:
                errors[key] = "Unknown setting."
                continue
            if field.type == "chips" and isinstance(value, list):
                if not all(isinstance(x, str) for x in value):
                    errors[key] = "Choose from the listed options."
                    continue
                value = "\n".join(x.strip() for x in value if x.strip())
            elif field.type == "agents" and isinstance(value, list):
                value = json.dumps(value) if value else ""
            if isinstance(value, bool) and field.type == "bool":
                value = "true" if value else "false"
            if not isinstance(value, str):
                errors[key] = "This value must be text."
                continue
            value = value.replace("\r\n", "\n")
            if field.type in ("multiline", "chips"):
                value = value.strip("\n")
            else:
                value = value.strip()
            max_len = schema.FREE_TEXT_MAX if key in sa.FREE_TEXT_FIELDS else MAX_VALUE
            if len(value) > max_len:
                errors[key] = (
                    f"Keep this to {schema.FREE_TEXT_MAX} characters or fewer."
                    if key in sa.FREE_TEXT_FIELDS else "This is too long."
                )
                continue
            accepted[key] = value

        candidate = self.filled()
        for key, value in accepted.items():
            if value:
                candidate[key] = value
            else:
                candidate[key] = schema.field_by_key(key).default
        given = {k for k, v in accepted.items() if v}
        for message in sa.validate(candidate):
            # What is still missing is for the install step, not for one save.
            if "is required" in message:
                continue
            names = re.findall(r"'([a-z0-9_]+)'", message)
            if names[:1] == ["monitor_agent_name"] and "monitor_agent_name" not in given:
                names = list(AGENT_NAME_KEYS)
            hit = next((n for n in names if n in given), None)
            if hit:
                errors.setdefault(hit, plain_error(schema.field_by_key(hit), message))

        changed = False
        for key, value in accepted.items():
            if key in errors:
                continue
            if value and self.values.get(key) != value:
                self.values[key] = value
                changed = True
            elif not value and self.values.pop(key, None) is not None:
                changed = True
        if changed:
            self._save()
        return errors

    def delete(self) -> None:
        self.values = {}
        self.path.unlink(missing_ok=True)
        try:
            self.directory.rmdir()
        except OSError:
            pass

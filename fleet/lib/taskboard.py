"""Taskboard — CRUD operations for Obsidian vault task board."""

import hashlib
import os
import re
import sys
from pathlib import Path
from typing import Optional

_LIB_DIR = str(Path(os.path.abspath(__file__)).parent)
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import principals as _principals  # noqa: E402

VAULT_TASKS = Path.home() / ".karakos" / "vault" / "Tasks"
DEFAULT_FILE = "Agent Infrastructure.md"

PRIORITY_EMOJI = {
    "critical": "🔥 Critical",
    "high": "🔴 High",
    "medium": "🟡 Medium",
    "low": "🟢 Low",
}

# "telchar" added 2026-09-02, removed 2026-09-26 after Telchar was torn down;
# see lib/build_queue.py.
_PRIMARY_IDS = _principals.principal_discord_ids()
_PRIMARY_ACCOUNT = (_principals.principal_for(_PRIMARY_IDS[0]) or {}).get("account", "") if _PRIMARY_IDS else ""
VALID_ASSIGNEES = ["amos", "herald", "kothar", *([_PRIMARY_ACCOUNT] if _PRIMARY_ACCOUNT else []), "cc", "attercop"]
VALID_STATUSES = ["ready", "pending", "in-progress", "in-review", "blocked", "done", "cancelled"]


FINISHED_STATUSES = ("done", "completed")


class FinishedRowCancelError(ValueError):
    """Refusal: a finished row is not rewritten as cancelled (NIENNA N-2026-10-31-015)."""


def _task_id(title: str) -> str:
    return hashlib.md5(title.lower().strip().encode()).hexdigest()[:8]


def _parse_task_block(block: str) -> Optional[dict]:
    lines = block.strip().split("\n")
    if not lines or not lines[0].startswith("### "):
        return None

    title = lines[0].lstrip("#").strip()
    task = {
        "id": _task_id(title),
        "title": title,
        "assigned": None,
        "status": None,
        "priority": None,
        "workflow": None,
        "model": None,
        "repo": None,
        "build": None,
        "items": [],
    }

    for line in lines[1:]:
        line = line.strip()
        if not line:
            continue
        if line.startswith("- **Assigned:**"):
            task["assigned"] = line.split(":**", 1)[1].strip()
        elif line.startswith("- **Status:**"):
            task["status"] = line.split(":**", 1)[1].strip()
        elif line.startswith("- **Priority:**"):
            task["priority"] = line.split(":**", 1)[1].strip()
        elif line.startswith("- **Workflow:**"):
            task["workflow"] = line.split(":**", 1)[1].strip()
        elif line.startswith("- **Model:**"):
            task["model"] = line.split(":**", 1)[1].strip()
        elif line.startswith("- **Repo:**"):
            task["repo"] = line.split(":**", 1)[1].strip()
        elif line.startswith("- **Build:**"):
            task["build"] = line.split(":**", 1)[1].strip()
        elif line.startswith("- ⏳"):
            task["items"].append({"status": "pending", "text": line[4:].strip()})
        elif line.startswith("- ✅"):
            task["items"].append({"status": "done", "text": line[4:].strip()})
        elif line.startswith("- ") and not line.startswith("- **"):
            task["items"].append({"status": "none", "text": line[2:].strip()})

    return task


def _render_task(task: dict) -> str:
    lines = [f"### {task['title']}"]
    if task.get("assigned"):
        lines.append(f"- **Assigned:** {task['assigned']}")
    if task.get("status"):
        lines.append(f"- **Status:** {task['status']}")
    if task.get("priority"):
        lines.append(f"- **Priority:** {task['priority']}")
    if task.get("workflow"):
        lines.append(f"- **Workflow:** {task['workflow']}")
    if task.get("model"):
        lines.append(f"- **Model:** {task['model']}")
    if task.get("repo"):
        lines.append(f"- **Repo:** {task['repo']}")
    if task.get("build"):
        lines.append(f"- **Build:** {task['build']}")
    for item in task.get("items", []):
        s = item.get("status", "none")
        t = item.get("text", "")
        if s == "done":
            lines.append(f"- ✅ {t}")
        elif s == "pending":
            lines.append(f"- ⏳ {t}")
        else:
            lines.append(f"- {t}")
    return "\n".join(lines)


def list_tasks(file: str = None, assigned: str = None, status: str = None) -> list:
    """List all tasks, optionally filtered."""
    tasks = []
    files = [VAULT_TASKS / file] if file else list(VAULT_TASKS.glob("*.md"))
    for md_file in files:
        if not md_file.exists():
            continue
        content = md_file.read_text()
        blocks = re.split(r"(?=^### )", content, flags=re.MULTILINE)
        for block in blocks:
            task = _parse_task_block(block)
            if not task:
                continue
            task["file"] = md_file.name
            if assigned and (task.get("assigned") or "").lower() != assigned.lower():
                continue
            if status and (task.get("status") or "").lower() != status.lower():
                continue
            tasks.append(task)
    return tasks


def get_task(task_id: str = None, title: str = None) -> Optional[dict]:
    """Get a specific task by ID or title."""
    if title:
        task_id = _task_id(title)
    for task in list_tasks():
        if task["id"] == task_id:
            return task
    return None


def create_task(
    title: str,
    assigned: str = None,
    status: str = "pending",
    priority: str = "medium",
    workflow: str = None,
    model: str = None,
    items: list = None,
    file: str = DEFAULT_FILE,
) -> dict:
    """Create a new task in the task board."""
    prio_display = PRIORITY_EMOJI.get(priority.lower(), f"🟡 {priority.capitalize()}")
    task = {
        "id": _task_id(title),
        "title": title,
        "assigned": assigned.capitalize() if assigned else None,
        "status": status.capitalize(),
        "priority": prio_display,
        "workflow": workflow,
        "model": model,
        "items": [{"status": "pending", "text": i} for i in (items or [])],
        "file": file,
    }
    filepath = VAULT_TASKS / file
    content = filepath.read_text() if filepath.exists() else ""
    if content and not content.endswith("\n\n"):
        content = content.rstrip() + "\n\n"
    content += "---\n\n" + _render_task(task) + "\n"
    filepath.write_text(content)
    return task


def update_task(
    task_id: str = None,
    title: str = None,
    assigned: str = None,
    status: str = None,
    priority: str = None,
    model: str = None,
    repo: str = None,
    build: str = None,
    items: list = None,
    commit_hash: str = None,
    summary: str = None,
    note: str = None,
) -> Optional[dict]:
    """Update an existing task.

    `items` REPLACES the checklist wholesale (same string-list format as
    create_task) — that is what rewriting a task's scope needs. commit_hash,
    summary, and note still append, and are applied after the replacement so a
    combined call behaves sensibly.

    `summary` appends a CHECKED (done) item — use for a genuine success note.
    `note` appends an UNCHECKED (pending) item prefixed "❌ FAILED:" — use for
    a failure outcome, so it can never misread as a completed checkbox on the
    card. Distinct params rather than a flag, so a call site can't flip the
    rendering by accident.
    """
    task = get_task(task_id=task_id, title=title)
    if not task:
        return None
    if (status or "").lower() == "cancelled" and (task.get("status") or "").lower() in FINISHED_STATUSES:
        raise FinishedRowCancelError(
            f"refused: [{task.get('id')}] is {task.get('status')}; finished work is not rewritten "
            "as Cancelled. Leave it, or ask the principal to cancel it by name.")
    if assigned is not None:
        task["assigned"] = assigned.capitalize() if assigned else None
    if status is not None:
        task["status"] = status.capitalize()
    if priority is not None:
        task["priority"] = PRIORITY_EMOJI.get(priority.lower(), priority)
    if model is not None:
        task["model"] = model or None
    if repo is not None:
        task["repo"] = repo or None
    if build is not None:
        task["build"] = build or None
    if items is not None:
        task["items"] = [{"status": "pending", "text": i} for i in items]
    # Add completion info to items if provided
    if commit_hash:
        task["items"].append({"status": "done", "text": f"Commit: {commit_hash}"})
    if summary:
        task["items"].append({"status": "done", "text": f"Summary: {summary}"})
    if note:
        task["items"].append({"status": "pending", "text": f"❌ FAILED: {note}"})

    # Rewrite file
    filepath = VAULT_TASKS / task["file"]
    content = filepath.read_text()
    blocks = re.split(r"(^### )", content, flags=re.MULTILINE)
    new_blocks = []
    i = 0
    while i < len(blocks):
        if blocks[i] == "### " and i + 1 < len(blocks):
            block_content = "### " + blocks[i + 1]
            existing = _parse_task_block(block_content)
            if existing and existing["id"] == task["id"]:
                new_blocks.append(_render_task(task) + "\n")
            else:
                new_blocks.append(block_content)
            i += 2
        else:
            new_blocks.append(blocks[i])
            i += 1
    filepath.write_text("".join(new_blocks))
    return task

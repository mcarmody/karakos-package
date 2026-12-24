#!/usr/bin/env python3
"""
Self-Mod Tools MCP Server

Standalone process for self_mod_install / self_mod_register / self_mod_status
/ self_mod_rollback — split out of the monolithic amos-tools-server.py
because these are the highest write-blast-radius tools
in the household: they can install packages and register other MCP servers.

Splitting them into their own process gives this domain its own credential
boundary (it holds only what lib/self_mod.py itself needs — no Pi-wide
secrets, no household DB access) separate from the rest of amos-tools. It
does not change the tool contract: same tool names, same input schemas, same
underlying lib/self_mod.py with its existing protected-path checks, budget
ceiling, and audit log. Follow skills/self-mod-governance/SKILL.md before
calling any of these — this server only relocates the process boundary, it
is not the governance procedure.

home_assistant and finance are the other two domains flagged for the same
split (see the taskboard spec); they are not touched by this file.
"""

import json
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
sys.path.insert(0, os.path.expanduser("~/.karakos/workspace/lib"))

import self_mod  # noqa: E402

DEBUG_LOG = os.path.expanduser("~/.local/share/amos/self-mod-mcp-debug.log")
AUDIT_DB_PATH = os.path.expanduser("~/.karakos/data/self-mod-tools-audit.db")


def debug(msg):
    try:
        os.makedirs(os.path.dirname(DEBUG_LOG), exist_ok=True)
        with open(DEBUG_LOG, "a") as f:
            f.write(f"[{datetime.now().isoformat()}] {msg}\n")
    except OSError:
        pass


debug("self-mod-tools MCP server starting")

# --- Audit trail (own DB — separate from mcp-tools-audit.db so this
# process's audit history doesn't depend on amos-tools-server.py at all) ---
import sqlite3  # noqa: E402


def _init_audit_db():
    os.makedirs(os.path.dirname(AUDIT_DB_PATH), exist_ok=True)
    conn = sqlite3.connect(AUDIT_DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tool_calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            tool_name TEXT NOT NULL,
            args_json TEXT,
            result_size_bytes INTEGER,
            duration_ms REAL,
            success INTEGER NOT NULL DEFAULT 1,
            error_msg TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tool_calls_timestamp ON tool_calls(timestamp)")
    conn.commit()
    conn.close()


def _cleanup_audit_db():
    try:
        conn = sqlite3.connect(AUDIT_DB_PATH, timeout=5)
        conn.execute("DELETE FROM tool_calls WHERE timestamp < datetime('now', '-7 days')")
        conn.commit()
        conn.close()
    except sqlite3.Error as e:
        debug(f"Audit cleanup failed: {e}")


_init_audit_db()
_cleanup_audit_db()


def _truncate_json(obj, max_len=1024):
    try:
        s = json.dumps(obj, default=str)
        if len(s) > max_len:
            return s[:max_len - 3] + "..."
        return s
    except (TypeError, ValueError):
        return "<serialization error>"


def _audit_tool_call(tool_name, args, result, duration_ms, error=None):
    try:
        conn = sqlite3.connect(AUDIT_DB_PATH, timeout=5)
        conn.execute(
            "INSERT INTO tool_calls (tool_name, args_json, result_size_bytes, duration_ms, success, error_msg) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                tool_name,
                _truncate_json(args),
                len(result.encode("utf-8")) if result else 0,
                round(duration_ms, 2),
                0 if error else 1,
                str(error)[:500] if error else None,
            ),
        )
        conn.commit()
        conn.close()
    except sqlite3.Error as e:
        debug(f"Audit logging failed: {e}")


# ============================================================================
# MCP Protocol Helpers
# ============================================================================

_STDOUT_LOCK = threading.Lock()


def _emit(payload):
    line = json.dumps(payload) + "\n"
    with _STDOUT_LOCK:
        sys.stdout.write(line)
        sys.stdout.flush()


def send_response(id, result):
    _emit({"jsonrpc": "2.0", "id": id, "result": result})


def send_error(id, code, message):
    _emit({"jsonrpc": "2.0", "id": id, "error": {"code": code, "message": message}})


# ============================================================================
# Tool Implementations
# ============================================================================

def tool_self_mod_install(action, package, manager, justification, context=None):
    """Install or uninstall a package with budget enforcement and audit logging."""
    result = self_mod.install_package(action, package, manager, justification, context)
    return json.dumps(result, indent=2)


def tool_self_mod_register(action, name, justification, command=None, args=None, env=None, context=None):
    """Register or unregister an MCP server with budget enforcement and audit logging."""
    result = self_mod.register_mcp(action, name, justification, command, args, env, context)
    return json.dumps(result, indent=2)


def tool_self_mod_status(query=None, filter=None):
    """Query self-modification audit log, budget, or available managers."""
    if query is None:
        query = "budget"
    result = self_mod.status(query, filter)
    return json.dumps(result, indent=2, default=str)


def tool_self_mod_rollback(operation_id, justification):
    """Roll back a previous self-modification operation."""
    result = self_mod.rollback(operation_id, justification)
    return json.dumps(result, indent=2)


# ============================================================================
# Tool Registry
# ============================================================================

TOOLS = [
    {
        "name": "self_mod_install",
        "description": "Install or uninstall packages (npm, pip, apt) with budget enforcement and audit logging. All operations are logged and reversible. Protected packages are blocked.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["install", "uninstall"],
                    "description": "Whether to install or uninstall the package"
                },
                "package": {
                    "type": "string",
                    "description": "Package name, optionally with version (e.g., 'jq', 'pandas==2.1.0', '@scope/pkg')"
                },
                "manager": {
                    "type": "string",
                    "enum": ["npm", "pip", "apt"],
                    "description": "Package manager to use"
                },
                "justification": {
                    "type": "string",
                    "description": "Why this package is needed"
                },
                "context": {
                    "type": "string",
                    "description": "What task triggered this (e.g., 'calendar sync', 'API parsing')"
                }
            },
            "required": ["action", "package", "manager", "justification"]
        }
    },
    {
        "name": "self_mod_register",
        "description": "Register or unregister MCP servers. Validates server liveness, merges into .mcp.json atomically. Servers become available on next session restart.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["register", "unregister"],
                    "description": "Whether to register or unregister the server"
                },
                "name": {
                    "type": "string",
                    "description": "Server identifier (alphanumeric, dots, hyphens, underscores)"
                },
                "command": {
                    "type": "string",
                    "description": "Command to start the server (required for register)"
                },
                "args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Command arguments"
                },
                "env": {
                    "type": "object",
                    "description": "Environment variables for the server process"
                },
                "justification": {
                    "type": "string",
                    "description": "Why this server is needed"
                },
                "context": {
                    "type": "string",
                    "description": "What task triggered this"
                }
            },
            "required": ["action", "name", "justification"]
        }
    },
    {
        "name": "self_mod_status",
        "description": "Query self-modification audit log and budget. query types: budget (remaining capacity), recent (last 20 ops), search (filtered results), managers (available package managers).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "enum": ["budget", "recent", "search", "managers"],
                    "description": "What to query (default: budget)"
                },
                "filter": {
                    "type": "string",
                    "description": "Filter for search: '7d' (days), 'success'/'failed'/'blocked' (status), 'install_package'/'register_mcp' (operation type)"
                }
            },
            "required": []
        }
    },
    {
        "name": "self_mod_rollback",
        "description": "Roll back a previous self-modification operation by its operation ID. Only works on reversible operations with recorded rollback commands.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operation_id": {
                    "type": "string",
                    "description": "ULID of the operation to roll back"
                },
                "justification": {
                    "type": "string",
                    "description": "Why this operation should be rolled back"
                }
            },
            "required": ["operation_id", "justification"]
        }
    },
]


def handle_tool_call(name, args):
    if name == "self_mod_install":
        return tool_self_mod_install(args.get("action"), args.get("package"),
                                      args.get("manager"), args.get("justification"),
                                      args.get("context"))
    elif name == "self_mod_register":
        return tool_self_mod_register(args.get("action"), args.get("name"),
                                       args.get("justification"), args.get("command"),
                                       args.get("args"), args.get("env"),
                                       args.get("context"))
    elif name == "self_mod_status":
        return tool_self_mod_status(args.get("query"), args.get("filter"))
    elif name == "self_mod_rollback":
        return tool_self_mod_rollback(args.get("operation_id"), args.get("justification"))
    else:
        return f"Error: unknown tool '{name}'"


def handle_request(request):
    method = request.get("method")
    id = request.get("id")
    params = request.get("params", {})

    if method == "initialize":
        send_response(id, {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "self-mod-tools", "version": "1.0.0"}
        })
    elif method == "notifications/initialized":
        pass
    elif method == "tools/list":
        send_response(id, {"tools": TOOLS})
    elif method == "tools/call":
        tool_name = params.get("name")
        args = params.get("arguments", {})
        t0 = time.monotonic()
        error = None
        try:
            result = handle_tool_call(tool_name, args)
            if isinstance(result, str) and result.startswith("Error:"):
                error = result
        except Exception as e:
            error = str(e)
            result = f"Error: {e}"
        duration_ms = (time.monotonic() - t0) * 1000
        _audit_tool_call(tool_name, args, result, duration_ms, error)
        send_response(id, {"content": [{"type": "text", "text": result}]})
    else:
        if id:
            send_error(id, -32601, f"Method not found: {method}")


# ============================================================================
# Main Loop
# ============================================================================

def main():
    debug("Entering main loop")
    while True:
        try:
            line = sys.stdin.readline()
            if not line:
                debug("EOF received, exiting")
                break
            line = line.strip()
            if not line:
                continue
            request = json.loads(line)
            if request.get("method") == "tools/call":
                threading.Thread(
                    target=handle_request, args=(request,),
                    name=f"tool-{request.get('id')}", daemon=True,
                ).start()
            else:
                handle_request(request)
        except json.JSONDecodeError as e:
            debug(f"JSON parse error: {e}")
        except Exception as e:
            debug(f"Error in main loop: {e}")
            sys.stderr.write(f"Error: {e}\n")
            sys.stderr.flush()


if __name__ == "__main__":
    main()

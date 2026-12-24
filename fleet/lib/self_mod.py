"""
Self-modification runtime — enforced capability expansion for Amos.

Provides package installation, MCP server registration, audit logging,
budget enforcement, and rollback. All operations are audit-logged to SQLite.
Protected paths and blocked packages are hard-coded invariants.

See: specs/self-modification-runtime.md
"""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths as _paths  # noqa: E402


# =============================================================================
# Constants — Hard Floor
# =============================================================================

PROTECTED_PATHS = frozenset([
    # Services
    "/etc/systemd/",
    # Credentials
    os.path.expanduser("~/.aws"),
    os.path.expanduser("~/.ssh"),
    os.path.expanduser("~/.config/gcloud"),
    os.path.expanduser("~/.karakos/workspace/.env"),
    # Agent constitutions
    # NOTE: amos and herald were moved to the pty-supervisor REPLACE-position
    # tree on 2026-08-06/07 (system_prompt_file wiring in {amos,herald}_supervisor.py).
    # The paths below under agents/amos/ and agents/herald/ are the pre-migration
    # copies — orphaned, not read by the running sessions. Both live and orphaned
    # paths are protected here so the guardrail covers the actual constitution
    # either way. kothar and nakir are retired (nakir's directory was removed in
    # #611); their entries below are inert and kept as a harmless guard.
    str(_paths.home() / "agents" / "amos" / "SYSTEM_PROMPT.md"),
    str(_paths.home() / "agents" / "amos" / "persona") + "/",
    str(_paths.home() / "agents" / "herald" / "SYSTEM_PROMPT.md"),
    str(_paths.home() / "agents" / "herald" / "persona") + "/",
    str(_paths.home() / "agents" / "kothar" / "SYSTEM_PROMPT.md"),
    str(_paths.home() / "agents" / "nakir" / "SYSTEM_PROMPT.md"),
    os.path.expanduser("~/.karakos/workspace/projects/pty-supervisor/agents/amos/SYSTEM_PROMPT.md"),
    os.path.expanduser("~/.karakos/workspace/projects/pty-supervisor/agents/herald/SYSTEM_PROMPT.md"),
    os.path.expanduser("~/.karakos/workspace/projects/pty-supervisor/agents/herald/persona/"),
    # MCP config (only writable through self_mod_register)
    os.path.expanduser("~/.karakos/workspace/.mcp.json"),
    # System auth
    "/etc/passwd",
    "/etc/shadow",
    "/etc/sudoers",
])

BLOCKED_PACKAGES = frozenset([
    # Privilege escalation / credential tools
    "sudo", "doas", "polkit", "keyring", "secretstorage",
    # Network reconfiguration
    "iptables", "nftables", "ufw",
])

SAFE_PACKAGE_RE = re.compile(
    r'^(@[a-zA-Z0-9\-]+/)?[a-zA-Z0-9._\-]+(==?[a-zA-Z0-9._\-*]+)?$'
)

SAFE_SERVER_NAME_RE = re.compile(r'^[a-zA-Z0-9._\-]+$')

# Budget limits
BUDGET_DAILY_INSTALLS = 5
BUDGET_DAILY_REGISTRATIONS = 3
BUDGET_DISK_BYTES_7D = 5 * 1024 * 1024 * 1024  # 5 GB
BUDGET_HOURLY_OPS = 5

# Audit database
AUDIT_DB_DIR = os.path.expanduser("~/.karakos/data")
AUDIT_DB_PATH = os.path.join(AUDIT_DB_DIR, "self-mod-audit.db")

# MCP config
MCP_CONFIG_PATH = os.path.expanduser("~/.karakos/workspace/.mcp.json")


# =============================================================================
# ULID generation (no external dependency)
# =============================================================================

_ENCODING = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

def _ulid():
    """Generate a ULID (Universally Unique Lexicographically Sortable Identifier)."""
    import random
    t = int(time.time() * 1000)
    # 10-char timestamp
    ts_chars = []
    for _ in range(10):
        ts_chars.append(_ENCODING[t & 0x1F])
        t >>= 5
    ts_chars.reverse()
    # 16-char randomness
    rand_chars = [_ENCODING[random.randint(0, 31)] for _ in range(16)]
    return "".join(ts_chars) + "".join(rand_chars)


# =============================================================================
# Database init
# =============================================================================

def _init_db():
    """Create audit database and tables if they don't exist."""
    os.makedirs(AUDIT_DB_DIR, exist_ok=True)
    conn = sqlite3.connect(AUDIT_DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS operations (
            id TEXT PRIMARY KEY,
            timestamp TEXT NOT NULL,
            operation TEXT NOT NULL,
            target TEXT NOT NULL,
            status TEXT NOT NULL,
            justification TEXT NOT NULL,
            context TEXT,
            command TEXT,
            size_bytes INTEGER,
            reversible INTEGER DEFAULT 1,
            rollback_command TEXT,
            error_msg TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_ops_timestamp ON operations(timestamp);
        CREATE INDEX IF NOT EXISTS idx_ops_operation ON operations(operation);
        CREATE INDEX IF NOT EXISTS idx_ops_status ON operations(status);
    """)
    conn.commit()
    conn.close()

# Initialize on import
_init_db()


# =============================================================================
# Sudo check
# =============================================================================

def _check_sudo():
    """Check if passwordless sudo is available."""
    try:
        result = subprocess.run(
            ["sudo", "-n", "true"],
            capture_output=True, timeout=5
        )
        return result.returncode == 0
    except Exception:
        return False

_SUDO_AVAILABLE = _check_sudo()


# =============================================================================
# Path validation
# =============================================================================

def _is_protected_path(path):
    """Check if a path resolves to a protected location."""
    try:
        resolved = os.path.realpath(path)
    except OSError:
        return True  # Can't resolve → reject

    for protected in PROTECTED_PATHS:
        if protected.endswith("/"):
            # Directory prefix match
            if resolved.startswith(protected) or resolved + "/" == protected:
                return True
        else:
            if resolved == protected or resolved.startswith(protected + "/"):
                return True
    return False


# =============================================================================
# Budget checking
# =============================================================================

def _check_budget(conn, operation_type):
    """
    Check budget limits. Returns (ok, error_detail) tuple.
    Must be called within an active transaction on conn.
    """
    now = datetime.now(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    hour_ago = (now - timedelta(hours=1)).isoformat()
    week_ago = (now - timedelta(days=7)).isoformat()

    # Hourly circuit breaker (all operation types)
    row = conn.execute(
        "SELECT COUNT(*) FROM operations WHERE timestamp >= ? AND status = 'success'",
        (hour_ago,)
    ).fetchone()
    hourly_count = row[0]
    if hourly_count >= BUDGET_HOURLY_OPS:
        return False, {
            "reason": "hourly_circuit_breaker",
            "limit": BUDGET_HOURLY_OPS,
            "used": hourly_count,
            "window": "60 minutes",
            "resets_after": hour_ago,
        }

    # Daily install budget
    if operation_type == "install_package":
        row = conn.execute(
            "SELECT COUNT(*) FROM operations WHERE timestamp >= ? "
            "AND operation = 'install_package' AND status = 'success'",
            (today_start,)
        ).fetchone()
        daily_installs = row[0]
        if daily_installs >= BUDGET_DAILY_INSTALLS:
            return False, {
                "reason": "daily_install_limit",
                "limit": BUDGET_DAILY_INSTALLS,
                "used": daily_installs,
                "window": "calendar day UTC",
            }

    # Daily registration budget
    if operation_type == "register_mcp":
        row = conn.execute(
            "SELECT COUNT(*) FROM operations WHERE timestamp >= ? "
            "AND operation = 'register_mcp' AND status = 'success'",
            (today_start,)
        ).fetchone()
        daily_regs = row[0]
        if daily_regs >= BUDGET_DAILY_REGISTRATIONS:
            return False, {
                "reason": "daily_registration_limit",
                "limit": BUDGET_DAILY_REGISTRATIONS,
                "used": daily_regs,
                "window": "calendar day UTC",
            }

    # 7-day disk budget (installs only)
    if operation_type == "install_package":
        row = conn.execute(
            "SELECT COALESCE(SUM(size_bytes), 0) FROM operations "
            "WHERE timestamp >= ? AND status = 'success' AND size_bytes > 0",
            (week_ago,)
        ).fetchone()
        disk_used = row[0]
        if disk_used >= BUDGET_DISK_BYTES_7D:
            return False, {
                "reason": "disk_budget_7d",
                "limit_bytes": BUDGET_DISK_BYTES_7D,
                "used_bytes": disk_used,
                "window": "rolling 7 days",
            }

    return True, None


def _get_budget_state():
    """Get current budget status for status queries."""
    now = datetime.now(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    hour_ago = (now - timedelta(hours=1)).isoformat()
    week_ago = (now - timedelta(days=7)).isoformat()

    conn = sqlite3.connect(AUDIT_DB_PATH, timeout=10)
    try:
        hourly = conn.execute(
            "SELECT COUNT(*) FROM operations WHERE timestamp >= ? AND status = 'success'",
            (hour_ago,)
        ).fetchone()[0]

        daily_installs = conn.execute(
            "SELECT COUNT(*) FROM operations WHERE timestamp >= ? "
            "AND operation = 'install_package' AND status = 'success'",
            (today_start,)
        ).fetchone()[0]

        daily_regs = conn.execute(
            "SELECT COUNT(*) FROM operations WHERE timestamp >= ? "
            "AND operation = 'register_mcp' AND status = 'success'",
            (today_start,)
        ).fetchone()[0]

        disk_7d = conn.execute(
            "SELECT COALESCE(SUM(size_bytes), 0) FROM operations "
            "WHERE timestamp >= ? AND status = 'success' AND size_bytes > 0",
            (week_ago,)
        ).fetchone()[0]
    finally:
        conn.close()

    return {
        "hourly_ops": {"used": hourly, "limit": BUDGET_HOURLY_OPS, "remaining": max(0, BUDGET_HOURLY_OPS - hourly)},
        "daily_installs": {"used": daily_installs, "limit": BUDGET_DAILY_INSTALLS, "remaining": max(0, BUDGET_DAILY_INSTALLS - daily_installs)},
        "daily_registrations": {"used": daily_regs, "limit": BUDGET_DAILY_REGISTRATIONS, "remaining": max(0, BUDGET_DAILY_REGISTRATIONS - daily_regs)},
        "disk_7d": {
            "used_bytes": disk_7d,
            "limit_bytes": BUDGET_DISK_BYTES_7D,
            "remaining_bytes": max(0, BUDGET_DISK_BYTES_7D - disk_7d),
            "used_mb": round(disk_7d / (1024 * 1024), 1),
            "limit_mb": round(BUDGET_DISK_BYTES_7D / (1024 * 1024), 1),
        },
    }


# =============================================================================
# Size estimation
# =============================================================================

def _estimate_size(package, manager):
    """Estimate disk impact of a package install. Returns bytes or 0 on failure."""
    try:
        if manager == "npm":
            result = subprocess.run(
                ["npm", "pack", "--dry-run", package],
                capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                # Parse last line for size, e.g. "package size: 1.2 kB"
                for line in result.stderr.split("\n"):
                    if "package size" in line.lower():
                        # Extract number and unit
                        parts = line.split(":")[-1].strip().split()
                        if len(parts) >= 2:
                            num = float(parts[0])
                            unit = parts[1].lower()
                            multiplier = {"b": 1, "kb": 1024, "mb": 1024**2, "gb": 1024**3}
                            size = int(num * multiplier.get(unit, 1))
                            return size * 3  # 3x for node_modules overhead
            return 0

        elif manager == "pip":
            tmpdir = tempfile.mkdtemp(prefix="self_mod_check_")
            try:
                result = subprocess.run(
                    ["pip3", "download", "--no-deps", "--dest", tmpdir, package],
                    capture_output=True, text=True, timeout=60
                )
                if result.returncode == 0:
                    total = sum(
                        os.path.getsize(os.path.join(tmpdir, f))
                        for f in os.listdir(tmpdir)
                        if os.path.isfile(os.path.join(tmpdir, f))
                    )
                    return int(total * 2.5)
            finally:
                shutil.rmtree(tmpdir, ignore_errors=True)
            return 0

        elif manager == "apt":
            result = subprocess.run(
                ["apt-get", "install", "--dry-run", package],
                capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                for line in result.stdout.split("\n"):
                    if "additional disk space" in line.lower():
                        # Parse "After this operation, X MB of additional disk space"
                        m = re.search(r'([\d,.]+)\s*(B|kB|MB|GB)', line)
                        if m:
                            num = float(m.group(1).replace(",", ""))
                            unit = m.group(2)
                            multiplier = {"B": 1, "kB": 1024, "MB": 1024**2, "GB": 1024**3}
                            return int(num * multiplier.get(unit, 1))
            return 0

    except Exception:
        pass
    return 0


# =============================================================================
# Core operations
# =============================================================================

def install_package(action, package, manager, justification, context=None):
    """Install or uninstall a package. Returns dict with result."""
    # Validate manager
    if manager not in ("npm", "pip", "apt"):
        return {"status": "error", "message": f"Unknown package manager: {manager}"}

    # Validate package name format
    if not SAFE_PACKAGE_RE.match(package):
        return {"status": "error", "message": f"Invalid package name format: {package}"}

    # Validate action
    if action not in ("install", "uninstall"):
        return {"status": "error", "message": f"Invalid action: {action}. Must be 'install' or 'uninstall'."}

    # Check blocked packages (strip version specifier for check)
    base_name = re.split(r'[=@]', package)[0].split("/")[-1]
    if base_name.lower() in BLOCKED_PACKAGES:
        # Log the blocked attempt
        op_id = _ulid()
        try:
            conn = sqlite3.connect(AUDIT_DB_PATH, timeout=10)
            conn.execute(
                "INSERT INTO operations (id, timestamp, operation, target, status, "
                "justification, context, error_msg) "
                "VALUES (?, ?, ?, ?, 'blocked', ?, ?, ?)",
                (op_id, datetime.now(timezone.utc).isoformat(),
                 f"{action}_package", package, justification, context,
                 f"Package '{base_name}' is in the blocked list")
            )
            conn.commit()
            conn.close()
        except Exception:
            pass  # Don't let audit failure block the rejection
        return {"status": "blocked", "message": f"Package '{base_name}' is blocked by policy.", "operation_id": op_id}

    # Check apt availability
    if manager == "apt" and not _SUDO_AVAILABLE:
        return {
            "status": "error",
            "message": "apt requires passwordless sudo, which is not available on this system.",
        }

    # Build command
    npm_prefix = os.path.expanduser("~/.npm-global")
    if action == "install":
        if manager == "npm":
            cmd = ["npm", "install", "--prefix", npm_prefix, package]
            rollback = f"npm uninstall --prefix ~/.npm-global {base_name}"
        elif manager == "pip":
            cmd = ["pip3", "install", "--user", package]
            rollback = f"pip3 uninstall -y {base_name}"
        elif manager == "apt":
            cmd = ["sudo", "apt-get", "install", "-y", package]
            rollback = f"sudo apt-get remove -y {base_name}"
    else:  # uninstall
        if manager == "npm":
            cmd = ["npm", "uninstall", "--prefix", npm_prefix, package]
            rollback = None
        elif manager == "pip":
            cmd = ["pip3", "uninstall", "-y", package]
            rollback = None
        elif manager == "apt":
            cmd = ["sudo", "apt-get", "remove", "-y", package]
            rollback = None

    operation_type = f"{action}_package"

    # Estimate size (install only)
    estimated_size = 0
    if action == "install":
        estimated_size = _estimate_size(package, manager)

    # Transaction: budget check + execute + audit
    conn = sqlite3.connect(AUDIT_DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        conn.execute("BEGIN IMMEDIATE")

        # Budget check
        if action == "install":
            ok, detail = _check_budget(conn, "install_package")
        else:
            # Uninstalls only check hourly circuit breaker
            ok, detail = _check_budget(conn, "uninstall_package")

        if not ok:
            op_id = _ulid()
            conn.execute(
                "INSERT INTO operations (id, timestamp, operation, target, status, "
                "justification, context, command, error_msg) "
                "VALUES (?, ?, ?, ?, 'budget_exhausted', ?, ?, ?, ?)",
                (op_id, datetime.now(timezone.utc).isoformat(), operation_type,
                 package, justification, context, " ".join(cmd),
                 json.dumps(detail))
            )
            conn.commit()
            return {
                "status": "budget_exhausted",
                "message": f"Budget limit reached: {detail.get('reason')}",
                "budget": detail,
                "operation_id": op_id,
            }

        # Execute
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=120
            )
        except subprocess.TimeoutExpired:
            op_id = _ulid()
            conn.execute(
                "INSERT INTO operations (id, timestamp, operation, target, status, "
                "justification, context, command, error_msg) "
                "VALUES (?, ?, ?, ?, 'failed', ?, ?, ?, ?)",
                (op_id, datetime.now(timezone.utc).isoformat(), operation_type,
                 package, justification, context, " ".join(cmd),
                 "Command timed out (120s)")
            )
            conn.commit()
            return {"status": "failed", "message": "Command timed out", "operation_id": op_id}

        if result.returncode != 0:
            op_id = _ulid()
            error_msg = (result.stderr or result.stdout or "Unknown error")[:500]
            conn.execute(
                "INSERT INTO operations (id, timestamp, operation, target, status, "
                "justification, context, command, error_msg) "
                "VALUES (?, ?, ?, ?, 'failed', ?, ?, ?, ?)",
                (op_id, datetime.now(timezone.utc).isoformat(), operation_type,
                 package, justification, context, " ".join(cmd), error_msg)
            )
            conn.commit()
            return {"status": "failed", "message": error_msg, "operation_id": op_id}

        # Success — write audit
        op_id = _ulid()
        conn.execute(
            "INSERT INTO operations (id, timestamp, operation, target, status, "
            "justification, context, command, size_bytes, reversible, rollback_command) "
            "VALUES (?, ?, ?, ?, 'success', ?, ?, ?, ?, ?, ?)",
            (op_id, datetime.now(timezone.utc).isoformat(), operation_type,
             package, justification, context, " ".join(cmd),
             estimated_size, 1 if rollback else 0, rollback)
        )
        conn.commit()

        note = None
        if manager == "npm" and action == "install":
            note = ("npm binaries install to ~/.npm-global/bin, which is not on "
                    "the service PATH — invoke by full path or flag for a PATH fix.")

        return {
            "status": "success",
            "operation_id": op_id,
            "package": package,
            "manager": manager,
            "action": action,
            "size_bytes": estimated_size,
            "rollback_command": rollback,
            "output": (result.stdout or "")[:500],
            "note": note,
        }

    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return {"status": "error", "message": f"Internal error: {e}"}
    finally:
        conn.close()


def register_mcp(action, name, justification, command=None, args=None, env=None, context=None):
    """Register or unregister an MCP server. Returns dict with result."""
    if action not in ("register", "unregister"):
        return {"status": "error", "message": f"Invalid action: {action}. Must be 'register' or 'unregister'."}

    if not SAFE_SERVER_NAME_RE.match(name):
        return {"status": "error", "message": f"Invalid server name format: {name}"}

    if action == "register" and not command:
        return {"status": "error", "message": "command is required for register action"}

    # Validate env vars don't reference protected paths
    if env:
        for key, val in env.items():
            if isinstance(val, str):
                for protected in PROTECTED_PATHS:
                    if protected in val:
                        return {
                            "status": "blocked",
                            "message": f"Env var '{key}' references protected path: {protected}",
                        }

    operation_type = f"{action}_mcp"

    if action == "register":
        # Validate command exists on PATH
        cmd_path = shutil.which(command)
        if not cmd_path:
            return {"status": "error", "message": f"Command not found on PATH: {command}"}

        # Test server: launch, wait 5s, check if alive
        test_cmd = [command] + (args or [])
        test_env = os.environ.copy()
        if env:
            test_env.update(env)

        try:
            proc = subprocess.Popen(
                test_cmd, env=test_env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )
            time.sleep(5)
            if proc.poll() is not None:
                stderr_out = proc.stderr.read().decode("utf-8", errors="replace")[:500]
                return {
                    "status": "failed",
                    "message": f"Server process exited within 5s. stderr: {stderr_out}",
                }
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        except Exception as e:
            return {"status": "failed", "message": f"Failed to test server: {e}"}

    # Transaction
    conn = sqlite3.connect(AUDIT_DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        conn.execute("BEGIN IMMEDIATE")

        # Budget check
        if action == "register":
            ok, detail = _check_budget(conn, "register_mcp")
        else:
            ok, detail = _check_budget(conn, "unregister_mcp")

        if not ok:
            op_id = _ulid()
            conn.execute(
                "INSERT INTO operations (id, timestamp, operation, target, status, "
                "justification, context, error_msg) "
                "VALUES (?, ?, ?, ?, 'budget_exhausted', ?, ?, ?)",
                (op_id, datetime.now(timezone.utc).isoformat(), operation_type,
                 name, justification, context, json.dumps(detail))
            )
            conn.commit()
            return {
                "status": "budget_exhausted",
                "message": f"Budget limit reached: {detail.get('reason')}",
                "budget": detail,
                "operation_id": op_id,
            }

        # Read existing .mcp.json
        try:
            with open(MCP_CONFIG_PATH, "r") as f:
                mcp_config = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            mcp_config = {"mcpServers": {}}

        if "mcpServers" not in mcp_config:
            mcp_config["mcpServers"] = {}

        if action == "register":
            # Build server entry
            server_entry = {"command": command}
            if args:
                server_entry["args"] = args
            if env:
                server_entry["env"] = env
            else:
                server_entry["env"] = {}

            mcp_config["mcpServers"][name] = server_entry
            rollback_info = f"Unregister server '{name}' from .mcp.json"
        else:
            # Unregister
            if name not in mcp_config["mcpServers"]:
                conn.rollback()
                return {"status": "error", "message": f"Server '{name}' not found in .mcp.json"}
            del mcp_config["mcpServers"][name]
            rollback_info = None

        # Write atomically
        tmp_path = MCP_CONFIG_PATH + ".tmp"
        try:
            with open(tmp_path, "w") as f:
                json.dump(mcp_config, f, indent=2)
                f.write("\n")
            os.rename(tmp_path, MCP_CONFIG_PATH)
        except Exception as e:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            conn.rollback()
            return {"status": "failed", "message": f"Failed to write .mcp.json: {e}"}

        # Audit
        op_id = _ulid()
        conn.execute(
            "INSERT INTO operations (id, timestamp, operation, target, status, "
            "justification, context, command, reversible, rollback_command) "
            "VALUES (?, ?, ?, ?, 'success', ?, ?, ?, ?, ?)",
            (op_id, datetime.now(timezone.utc).isoformat(), operation_type,
             name, justification, context, command or "(unregister)",
             1 if action == "register" else 0,
             rollback_info)
        )
        conn.commit()

        msg = f"Server '{name}' {'registered' if action == 'register' else 'unregistered'}."
        if action == "register":
            msg += " Available after next session restart."

        return {
            "status": "success",
            "operation_id": op_id,
            "name": name,
            "action": action,
            "message": msg,
        }

    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return {"status": "error", "message": f"Internal error: {e}"}
    finally:
        conn.close()


def status(query=None, filter_str=None):
    """Query audit log, budget, or available managers."""
    query = query or "budget"

    if query == "budget":
        return _get_budget_state()

    elif query == "managers":
        return {
            "npm": {"available": bool(shutil.which("npm"))},
            "pip": {"available": bool(shutil.which("pip3"))},
            "apt": {
                "available": _SUDO_AVAILABLE,
                "note": None if _SUDO_AVAILABLE else "apt requires passwordless sudo, which is not available",
            },
        }

    elif query == "recent":
        conn = sqlite3.connect(AUDIT_DB_PATH, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT * FROM operations ORDER BY timestamp DESC LIMIT 20"
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    elif query == "search":
        conn = sqlite3.connect(AUDIT_DB_PATH, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            # Parse filter
            conditions = []
            params = []

            if filter_str:
                # Support: "7d", "install_package", "success", "failed", "blocked"
                if filter_str.endswith("d") and filter_str[:-1].isdigit():
                    days = int(filter_str[:-1])
                    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
                    conditions.append("timestamp >= ?")
                    params.append(cutoff)
                elif filter_str in ("success", "failed", "blocked", "budget_exhausted"):
                    conditions.append("status = ?")
                    params.append(filter_str)
                elif filter_str in ("install_package", "uninstall_package", "register_mcp", "unregister_mcp"):
                    conditions.append("operation = ?")
                    params.append(filter_str)

            where = " WHERE " + " AND ".join(conditions) if conditions else ""
            rows = conn.execute(
                f"SELECT * FROM operations{where} ORDER BY timestamp DESC LIMIT 100",
                params
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    else:
        return {"error": f"Unknown query type: {query}. Valid: budget, recent, search, managers"}


def rollback(operation_id, justification):
    """Roll back a previous operation by its ID."""
    conn = sqlite3.connect(AUDIT_DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        conn.execute("BEGIN IMMEDIATE")

        # Look up operation
        row = conn.execute(
            "SELECT * FROM operations WHERE id = ?", (operation_id,)
        ).fetchone()

        if not row:
            conn.rollback()
            return {"status": "error", "message": f"Operation not found: {operation_id}"}

        op = dict(row)

        if not op.get("reversible"):
            conn.rollback()
            return {"status": "error", "message": f"Operation {operation_id} is not reversible."}

        rollback_cmd = op.get("rollback_command")
        if not rollback_cmd:
            conn.rollback()
            return {"status": "error", "message": f"Operation {operation_id} has no rollback command."}

        # Budget check (hourly circuit breaker)
        ok, detail = _check_budget(conn, "rollback")
        if not ok:
            op_id = _ulid()
            conn.execute(
                "INSERT INTO operations (id, timestamp, operation, target, status, "
                "justification, context, error_msg) "
                "VALUES (?, ?, 'rollback', ?, 'budget_exhausted', ?, ?, ?)",
                (op_id, datetime.now(timezone.utc).isoformat(),
                 op["target"], justification, f"rollback of {operation_id}",
                 json.dumps(detail))
            )
            conn.commit()
            return {
                "status": "budget_exhausted",
                "message": f"Budget limit reached: {detail.get('reason')}",
                "budget": detail,
                "operation_id": op_id,
            }

        # Determine rollback operation type
        original_op = op["operation"]
        if original_op == "install_package":
            rollback_op = "uninstall_package"
        elif original_op == "register_mcp":
            rollback_op = "unregister_mcp"
        else:
            rollback_op = f"rollback_{original_op}"

        # For MCP unregister rollback, handle the .mcp.json update
        if original_op == "register_mcp":
            # Remove the server from .mcp.json
            try:
                with open(MCP_CONFIG_PATH, "r") as f:
                    mcp_config = json.load(f)
                if op["target"] in mcp_config.get("mcpServers", {}):
                    del mcp_config["mcpServers"][op["target"]]
                    tmp_path = MCP_CONFIG_PATH + ".tmp"
                    with open(tmp_path, "w") as f:
                        json.dump(mcp_config, f, indent=2)
                        f.write("\n")
                    os.rename(tmp_path, MCP_CONFIG_PATH)
            except Exception as e:
                conn.rollback()
                return {"status": "failed", "message": f"Failed to update .mcp.json: {e}"}

            # Write audit for MCP rollback (no shell command to run)
            op_id = _ulid()
            conn.execute(
                "INSERT INTO operations (id, timestamp, operation, target, status, "
                "justification, context, command) "
                "VALUES (?, ?, ?, ?, 'success', ?, ?, ?)",
                (op_id, datetime.now(timezone.utc).isoformat(), rollback_op,
                 op["target"], justification, f"rollback of {operation_id}",
                 rollback_cmd)
            )
            conn.commit()
            return {
                "status": "success",
                "operation_id": op_id,
                "rolled_back": operation_id,
                "message": f"Server '{op['target']}' unregistered from .mcp.json.",
            }

        # For package rollbacks, execute the command
        try:
            # Parse rollback command into args list
            import shlex
            cmd_parts = shlex.split(rollback_cmd)
            result = subprocess.run(
                cmd_parts, capture_output=True, text=True, timeout=120
            )
        except Exception as e:
            op_id = _ulid()
            conn.execute(
                "INSERT INTO operations (id, timestamp, operation, target, status, "
                "justification, context, command, error_msg) "
                "VALUES (?, ?, ?, ?, 'failed', ?, ?, ?, ?)",
                (op_id, datetime.now(timezone.utc).isoformat(), rollback_op,
                 op["target"], justification, f"rollback of {operation_id}",
                 rollback_cmd, str(e))
            )
            conn.commit()
            return {"status": "failed", "message": f"Rollback command failed: {e}", "operation_id": op_id}

        if result.returncode != 0:
            error_msg = (result.stderr or result.stdout or "Unknown error")[:500]
            op_id = _ulid()
            conn.execute(
                "INSERT INTO operations (id, timestamp, operation, target, status, "
                "justification, context, command, error_msg) "
                "VALUES (?, ?, ?, ?, 'failed', ?, ?, ?, ?)",
                (op_id, datetime.now(timezone.utc).isoformat(), rollback_op,
                 op["target"], justification, f"rollback of {operation_id}",
                 rollback_cmd, error_msg)
            )
            conn.commit()
            return {"status": "failed", "message": error_msg, "operation_id": op_id}

        # Success
        op_id = _ulid()
        conn.execute(
            "INSERT INTO operations (id, timestamp, operation, target, status, "
            "justification, context, command) "
            "VALUES (?, ?, ?, ?, 'success', ?, ?, ?)",
            (op_id, datetime.now(timezone.utc).isoformat(), rollback_op,
             op["target"], justification, f"rollback of {operation_id}",
             rollback_cmd)
        )
        conn.commit()

        return {
            "status": "success",
            "operation_id": op_id,
            "rolled_back": operation_id,
            "message": f"Rolled back {original_op} of '{op['target']}'.",
            "output": (result.stdout or "")[:500],
        }

    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return {"status": "error", "message": f"Internal error: {e}"}
    finally:
        conn.close()

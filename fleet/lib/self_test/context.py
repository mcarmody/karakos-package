"""Shared run context: paths, lazy imports of the sirannon / heartbeat modules, cached live
reads, and the one place subprocesses are launched (always sandboxed)."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
import threading

from . import inventory as inv_mod
from . import sandbox

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1])
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

TAIL = 600


def tail(text, n=TAIL):
    text = (text or "").strip()
    return text if len(text) <= n else "..." + text[-n:]


class Result(dict):
    def __init__(self, entry, probe, status, detail="", output="", ms=0):
        super().__init__(id=str(entry.get("id")), feature=str(entry.get("feature", "")), area=str(entry.get("area", "")),
                         home=str(entry.get("sirannon_home", "")), probe=probe, status=status,
                         detail=detail, output_tail=tail(output), duration_ms=ms)


class Ctx:
    def __init__(self, root, workspace=None, quick=False, proxy=None, tmp=None, user_settings=None):
        self.root = os.path.abspath(root)
        self.workspace = workspace or os.environ.get("KARAKOS_WORKSPACE") or str(_paths.home())
        self.quick = quick
        self.proxy = proxy
        self.tmp = tmp or tempfile.mkdtemp(prefix="self-test-")
        self.user_settings = user_settings or os.path.expanduser("~/.claude/settings.json")
        self._cache = {}
        self._locks = {}
        self._glock = threading.Lock()
        self.sendlogs = {}            # token -> path

    # -- cached, once-per-run values -------------------------------------
    def cached(self, key, fn):
        with self._glock:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            if key not in self._cache:
                self._cache[key] = fn()
            return self._cache[key]

    @property
    def chk(self):
        return self.cached("chk", lambda: inv_mod.load_script(self.root, "bin/sirannon-inventory-check.py", "sirannon_inventory_check"))

    @property
    def hb(self):
        return self.cached("hb", lambda: inv_mod.load_script(self.root, "bin/check-cron-heartbeats.py", "check_cron_heartbeats"))

    # -- paths ------------------------------------------------------------
    def resolve(self, rel):
        """Existing absolute path for a repo-relative or ~/ path (root first, then the live workspace)."""
        rel = rel.split("#", 1)[0]
        if rel.startswith("~"):
            p = os.path.expanduser(rel)
            return p if os.path.exists(p) else None
        for base in (self.root, self.workspace):
            p = os.path.join(base, rel)
            if os.path.exists(p):
                return p
        return None

    # -- subprocesses -----------------------------------------------------
    def env(self, token="0", extra=None):
        log = os.path.join(self.tmp, "send-%s.log" % token)
        self.sendlogs[str(token)] = log
        return sandbox.probe_env(os.environ, log, self.proxy, token, extra)

    def run(self, argv, token="0", timeout=20, cwd=None, extra_env=None, stdin=None):
        """Run argv sandboxed. Returns (rc, combined output, timed_out). rc None = could not start."""
        try:
            p = subprocess.run(argv, input=stdin if stdin is not None else "", capture_output=True, text=True,
                               timeout=timeout, cwd=cwd or self.root, env=self.env(token, extra_env), errors="replace")
            return p.returncode, (p.stdout or "") + (p.stderr or ""), False
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b"")
            out = out.decode("utf-8", "replace") if isinstance(out, bytes) else out
            return None, out, True
        except OSError as e:
            return None, str(e), False

    def sendlog_lines(self, token):
        try:
            with open(self.sendlogs.get(str(token), "")) as fh:
                return [l.rstrip("\n") for l in fh if l.strip()]
        except OSError:
            return []

    def unsandboxed(self, argv, timeout=20):
        """Read-only system queries only (crontab -l, systemctl, ssh pi ...): no kill-switch env needed,
        nothing here can send."""
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, errors="replace")
            return p.returncode, (p.stdout or "") + (p.stderr or "") if p.returncode else p.stdout
        except (subprocess.SubprocessError, OSError) as e:
            return None, str(e)

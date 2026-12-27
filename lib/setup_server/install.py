"""Run ``setup.sh --native --answers`` and tell the page how it goes.

Each event is ``{step, status, text}``. The step names and their words are
ours; the program's own output is only sent when a step fails, as the last
lines before it, and only after every secret has been taken out.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import signal
import urllib.parse
from collections import deque
from pathlib import Path

import aiohttp

import connectors
import redact
import setup_env

MASK = redact.MASK
TAIL_LINES = 25
MAX_LINE = 64 * 1024
TIMEOUT = 45 * 60
HEALTH_TIMEOUT = 180

STEPS = (
    ("check", "Checking your answers", "The first check did not pass."),
    ("config", "Writing the settings", "The settings could not be written."),
    ("python", "Preparing the agents", "The agents could not be prepared."),
    ("dashboard", "Building the dashboard", "The dashboard could not be built."),
    ("services", "Starting Karakos", "Karakos could not be started."),
    ("health", "Waiting for the first health check",
     "Karakos was installed but did not answer."),
)
# A line of setup.sh or bin/native-install.sh that begins a step.
MARKERS = (
    ("==> Prerequisites OK", "config"),
    ("==> Native install", "python"),
    ("==> Python environment", "python"),
    ("==> Dashboard build", "dashboard"),
    ("==> systemd user units", "services"),
)
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)?")
_SHELL_SPECIAL = re.compile(r"[^A-Za-z0-9_./:=,@%+-]")
_QUOTING = re.compile(r"""[\s'"\\$`]+""")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def scrubber(values):
    """A function that removes every given value, in each form a program could
    print it, and then anything shaped like a secret."""
    forms = set()
    for value in values:
        if not value:
            continue
        lines = [ln.strip() for ln in value.split("\n") if ln.strip()]
        for item in [value, "|".join(lines), *lines]:
            forms.update((item, item.strip(), json.dumps(item)[1:-1], repr(item)[1:-1],
                          urllib.parse.quote(item, safe=""), shlex.quote(item),
                          _SHELL_SPECIAL.sub(r"\\\g<0>", item)))     # bash printf %q
            try:
                forms.add(setup_env.quote_env_value(item))
            except ValueError:
                pass
            # A quoting not listed here still leaves the long pieces whole.
            forms.update(p for p in _QUOTING.split(item) if len(p) >= 8)
    ordered = sorted((f for f in forms if f), key=len, reverse=True)
    pattern = re.compile("|".join(map(re.escape, ordered))) if ordered else None

    def scrub(text: str) -> str:
        if pattern:
            text = pattern.sub(MASK, text)
        return redact.redact_text(text)

    return scrub


def env_values(env_file: Path) -> dict:
    return connectors._env_file_values(Path(env_file))


async def wait_for_health(env: dict, timeout: float = HEALTH_TIMEOUT) -> bool:
    """Both the agent server and the dashboard answer on this computer."""
    wanted = [
        (f"http://127.0.0.1:{env.get('AGENT_SERVER_PORT') or 18791}/health",
         {"Authorization": f"Bearer {env.get('AGENT_SERVER_TOKEN', '')}"}),
        (f"http://127.0.0.1:{env.get('DASHBOARD_PORT') or 3000}/login", {}),
    ]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
        while True:
            left = []
            for url, headers in wanted:
                try:
                    async with session.get(url, headers=headers, allow_redirects=False) as r:
                        if r.status >= 500:
                            left.append((url, headers))
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                    left.append((url, headers))
            wanted = left
            if not wanted:
                return True
            if loop.time() >= deadline:
                return False
            await asyncio.sleep(2)


class Run:
    """One installation. A new attempt is a new Run. With ``setup=False`` the
    program already succeeded and only the health check is tried again."""

    def __init__(self, command: list, answers_file: Path, app_dir: Path, secrets: list,
                 health=wait_for_health, on_end=None, timeout: float = TIMEOUT,
                 setup: bool = True):
        self.command = [*command, "--answers", str(answers_file)]
        self.answers_file = Path(answers_file)
        self.answers = self.answers_file.read_text(encoding="utf-8")
        self.setup = setup
        self.installed = False      # setup.sh finished, whatever health says
        self.app_dir = Path(app_dir)
        self.env_file = self.app_dir / "config" / ".env"
        self.secrets = list(secrets)
        self.health = health
        self.on_end = on_end
        self.timeout = timeout
        self.events: list[dict] = []
        self.status = "running"
        self.shown = False
        self.changed = asyncio.Event()
        self._step = 0
        self._proc = None
        self._tail: deque = deque(maxlen=TAIL_LINES)
        self.task = asyncio.get_running_loop().create_task(self._run())

    def _emit(self, step: str, status: str, text: str) -> None:
        self.events.append({"step": step, "status": status, "text": text})
        self.changed.set()
        self.changed = asyncio.Event()

    def _advance(self, to: int) -> None:
        while self._step < to:
            name, label, _ = STEPS[self._step]
            self._emit(name, "done", label)
            self._step += 1
            if self._step < len(STEPS):
                name, label, _ = STEPS[self._step]
                self._emit(name, "running", label)

    def _line(self, raw: bytes) -> None:
        line = _CONTROL.sub("", _ANSI.sub("", raw.decode("utf-8", "replace"))).rstrip()
        if not line:
            return
        self._tail.append(line)
        for marker, step in MARKERS:
            if line.startswith(marker):
                self._advance(next(i for i, s in enumerate(STEPS) if s[0] == step))

    async def _read(self, stream) -> None:
        buffer, dropping = b"", False
        while True:
            chunk = await stream.read(4096)
            if not chunk:
                break
            *lines, buffer = re.split(rb"[\r\n]", buffer + chunk)
            for line in lines:
                if dropping:
                    dropping = False
                else:
                    self._line(line)
            # Cutting a huge line in two could cut a secret in two, so drop it.
            if len(buffer) > MAX_LINE:
                if not dropping:
                    self._tail.append("(a very long line was left out)")
                buffer, dropping = b"", True
        if not dropping:
            self._line(buffer)

    async def _setup(self) -> bool:
        env = dict(os.environ)
        env.pop("KARAKOS_ANSWERS", None)
        env["WORKSPACE_ROOT"] = env["KARAKOS_HOME"] = str(self.app_dir)
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self.command, cwd=str(self.app_dir), env=env, start_new_session=True,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT)
        except OSError:
            self._tail.append("The setup program could not be started.")
            return False
        try:
            return await asyncio.wait_for(self._follow(self._proc), self.timeout) == 0
        except asyncio.TimeoutError:
            self._tail.append("The installation took too long and was stopped.")
            return False
        finally:
            self.kill()

    async def _follow(self, proc) -> int:
        """Read the output until the program ends. Something it left running may
        keep the pipe open, so the end of the output is not waited for."""
        reader = asyncio.get_running_loop().create_task(self._read(proc.stdout))
        try:
            while proc.returncode is None and not reader.done():
                await asyncio.wait({reader}, timeout=0.2)
            done, _ = await asyncio.wait({reader}, timeout=2)
            if done:
                reader.result()
            return proc.returncode if proc.returncode is not None else await proc.wait()
        finally:
            reader.cancel()

    async def _run(self) -> None:
        name, label, _ = STEPS[0]
        self._emit(name, "running", label)
        had_env = self.env_file.exists()
        agents_file = self.env_file.with_name("agents.yaml")
        had_agents = agents_file.exists()
        written = []                # secrets setup.sh made up and put in .env
        ok = False
        try:
            try:
                ok = self.installed = await self._setup() if self.setup else True
            finally:
                # Both hold every secret; setup.sh keeps its copy when it fails.
                self.answers_file.unlink(missing_ok=True)
                (self.app_dir / ".setup-state.json").unlink(missing_ok=True)
                written = [v for k, v in env_values(self.env_file).items()
                           if redact.NAME_RE.search(k)]
                # config/.env means "set up": the setup service does not start
                # while it exists, so a failed first install must not leave it.
                if not self.installed and not had_env:
                    self.env_file.unlink(missing_ok=True)
                    # setup.sh keeps an agents file it finds, so other names or
                    # models chosen before the next try would be ignored.
                    if not had_agents:
                        agents_file.unlink(missing_ok=True)
            if ok:
                self._advance(len(STEPS) - 1)
                self._tail.clear()
                ok = await self.health(env_values(self.env_file))
                if ok:
                    self._advance(len(STEPS))
        except Exception as exc:  # the text of an unknown error may hold a secret
            self._tail.append(f"Setup failed inside ({type(exc).__name__}).")
            ok = False
        self._finish(ok, written)

    def _finish(self, ok: bool, written: list) -> None:
        if ok:
            self.status = "done"
            self._emit("install", "done", "Karakos is installed")
        else:
            name, _, failed = STEPS[min(self._step, len(STEPS) - 1)]
            scrub = scrubber(self.secrets + written)
            for line in self._tail:
                self._emit(name, "running", scrub(line))
            self.status = "failed"
            self._emit(name, "failed", failed)
            self._emit("install", "failed", "The installation stopped")
        self.secrets = []
        self._tail.clear()
        if self.on_end:
            self.on_end(ok)

    def kill(self) -> None:
        """Stop setup.sh and whatever it started in its own process group."""
        proc = self._proc
        if proc and proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass

    def result(self) -> dict:
        env = env_values(self.env_file)
        failures: list[str] = []
        fail_file = self.env_file.with_name("extra-agent-failures.json")
        if fail_file.exists():
            try:
                raw = json.loads(fail_file.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    failures = [str(x) for x in raw]
            except (OSError, ValueError):
                pass
        return {
            "dashboard_url": f"http://127.0.0.1:{env.get('DASHBOARD_PORT') or 3000}",
            "dashboard_password": env.get("DASHBOARD_PASSWORD", ""),
            "extra_agent_failures": failures,
        }

"""The Claude sign-in: ``claude setup-token`` in a pseudo-terminal.

The command is a full-screen terminal program. It places words with cursor
moves and redraws only the characters that changed, so its output is replayed
on a small virtual screen and read from there; stripping the escape codes would
lose characters, and a token with a character missing is worse than no token.

Nothing read from the terminal is logged or kept: the token goes to the caller's
``save_token`` and the output is dropped.
"""
from __future__ import annotations

import asyncio
import fcntl
import os
import re
import shutil
import signal
import struct
import subprocess
import termios

LIFETIME = 300          # one sign-in attempt, from start to token
STEP_TIMEOUT = 60       # one answer from the command
ROWS, COLUMNS = 200, 4000   # wide enough that no address or token wraps
MAX_OUTPUT = 4 * 1024 * 1024

_OSC_LINK = re.compile(rb"\x1b\]8;[^;\x07\x1b]*;([^\x07\x1b]+)(?:\x07|\x1b\\)")
_TOKEN = re.compile(r"(?<![A-Za-z0-9_-])sk-ant-[A-Za-z0-9_-]{20,}")
_TEXT_URL = re.compile(r"https://[^\s]+")
_SEQUENCE = re.compile(
    r"\x1b\[(?P<args>[0-?]*)[ -/]*(?P<cmd>[@-~])"      # CSI
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"              # OSC
    r"|\x1b[()#][A-Za-z0-9]"
    r"|\x1b(?P<esc>[^\[\]()#])"
    r"|(?P<ctl>[\x00-\x1a\x1c-\x1f\x7f])"
    r"|(?P<text>[^\x00-\x1f\x7f]+)"
)
_PARTIAL = re.compile(r"\x1b(?:\[[0-?]*[ -/]*|\][^\x07\x1b]*\x1b?|[()#])?\Z")

EXPIRED = "The sign-in took too long. Start it again."
RESTART = "Start the sign-in again."
REFUSED = "Claude did not accept that code. Copy it again, all of it."


class SignInError(Exception):
    """A plain message for the person, and the HTTP status that carries it
    (200: try again in this step; 410: the attempt is over)."""

    def __init__(self, message: str, status: int = 200):
        super().__init__(message)
        self.status = status


class Screen:
    """Enough of a terminal to read what setup-token shows."""

    def __init__(self):
        self.lines: list[list[str]] = [[]]
        self.row = self.col = self.top = 0
        self.saved = (0, 0)
        self._pending = ""

    def text(self) -> str:
        return "\n".join("".join(line).rstrip() for line in self.lines)

    def _goto(self, row: int, col: int) -> None:
        self.row, self.col = max(0, row), max(0, min(col, COLUMNS - 1))
        while len(self.lines) <= self.row:
            self.lines.append([])

    def _write(self, text: str) -> None:
        line = self.lines[self.row]
        if len(line) < self.col:
            line.extend(" " * (self.col - len(line)))
        line[self.col:self.col + len(text)] = text
        self.col += len(text)

    def feed(self, chunk: str) -> None:
        data = self._pending + chunk
        partial = _PARTIAL.search(data)
        self._pending = partial.group(0) if partial else ""
        if partial:
            data = data[:partial.start()]
        for m in _SEQUENCE.finditer(data):
            if m["text"] is not None:
                self._write(m["text"])
            elif m["ctl"] == "\r":
                self.col = 0
            elif m["ctl"] == "\n":
                self._goto(self.row + 1, self.col)
            elif m["ctl"] == "\b":
                self.col = max(0, self.col - 1)
            elif m["esc"] == "7":
                self.saved = (self.row, self.col)
            elif m["esc"] == "8":
                self._goto(*self.saved)
            elif m["cmd"] is not None:
                self._csi(m["args"], m["cmd"])

    def _csi(self, args: str, cmd: str) -> None:
        if args[:1] in ("?", ">", "<", "="):
            return
        nums = [min(int(p), COLUMNS) if p.isdigit() else 0 for p in args.split(";")]
        n = nums[0] or 1
        if cmd == "A":
            self._goto(self.row - n, self.col)
        elif cmd == "B":
            self._goto(self.row + n, self.col)
        elif cmd == "C":
            self._goto(self.row, self.col + n)
        elif cmd == "D":
            self._goto(self.row, self.col - n)
        elif cmd == "E":
            self._goto(self.row + n, 0)
        elif cmd == "F":
            self._goto(self.row - n, 0)
        elif cmd == "G":
            self._goto(self.row, n - 1)
        elif cmd in ("H", "f"):
            col = (nums[1] if len(nums) > 1 else 0) or 1
            self._goto(self.top + n - 1, col - 1)
        elif cmd == "K":
            line = self.lines[self.row]
            if nums[0] == 0:
                del line[self.col:]
            elif nums[0] == 1:
                line[:self.col + 1] = " " * min(len(line), self.col + 1)
            else:
                line.clear()
        elif cmd == "J":
            if nums[0] == 0:
                del self.lines[self.row][self.col:]
                del self.lines[self.row + 1:]
            elif nums[0] in (2, 3):
                # A cleared screen: earlier lines are history, not what is shown.
                self.lines = [[]]
                self.row = self.col = self.top = 0


def _take_terminal():  # runs in the child, after setsid
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


class Terminal:
    def __init__(self, command: list, env: dict, cwd: str):
        master, slave = os.openpty()
        try:
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLUMNS, 0, 0))
            self.proc = subprocess.Popen(
                command, stdin=slave, stdout=slave, stderr=slave, env=env, cwd=cwd,
                start_new_session=True, preexec_fn=_take_terminal)
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        self.fd = master
        os.set_blocking(master, False)
        self.screen = Screen()
        self.link = ""
        self._raw = b""
        self._decoded = 0
        self.ended = False
        self._more = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        self._loop.add_reader(master, self._read)

    def _read(self) -> None:
        try:
            data = os.read(self.fd, 65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data or len(self._raw) > MAX_OUTPUT:
            self.ended = True
            self._loop.remove_reader(self.fd)
        else:
            self._raw += data
            # The end of what has arrived: a link can span two reads.
            links = _OSC_LINK.findall(self._raw[-16384:])
            if links:
                self.link = links[-1].decode("utf-8", "replace")
            # Decode up to the last whole character.
            chunk = self._raw[self._decoded:]
            try:
                text, used = chunk.decode("utf-8"), len(chunk)
            except UnicodeDecodeError as exc:
                if exc.start >= len(chunk) - 3:
                    text, used = chunk[:exc.start].decode("utf-8", "replace"), exc.start
                else:
                    text, used = chunk.decode("utf-8", "replace"), len(chunk)
            self._decoded += used
            self.screen.feed(text)
        self._more.set()

    def address(self, screen: str) -> str:
        """The sign-in address: the hyperlink, else the last one in the text."""
        found = _TEXT_URL.findall(screen)
        return self.link or (found[-1] if found else "")

    def send(self, data: bytes) -> None:
        try:
            os.write(self.fd, data)
        except OSError:
            raise SignInError(RESTART, 410) from None

    async def wait_for(self, look, timeout: float):
        """The first truthy ``look(screen_text)``; None when the command ended
        or the time ran out without one."""
        deadline = self._loop.time() + timeout
        while True:
            self._more.clear()
            found = look(self.screen.text())
            if found:
                return found
            left = deadline - self._loop.time()
            if self.ended or left <= 0:
                return None
            try:
                await asyncio.wait_for(self._more.wait(), left)
            except asyncio.TimeoutError:
                pass

    def close(self) -> None:
        if self.fd < 0:
            return
        self._loop.remove_reader(self.fd)
        self.ended = True
        self._more.set()
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        os.close(self.fd)
        self.fd = -1
        self._raw = b""
        self.screen = Screen()


def _child_env() -> dict:
    env = dict(os.environ)
    for name in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(name, None)
    env["TERM"] = "xterm-256color"
    env.setdefault("LANG", "C.UTF-8")
    # The setup page opens the address itself; the command must not open one too.
    env["BROWSER"] = shutil.which("true") or "/bin/true"
    return env


def _is_openable(url: str) -> bool:
    return url.startswith("https://") or url.startswith("http://127.0.0.1:")


def _refused(screen: str) -> bool:
    return "OAuth error" in screen


class ClaudeSignIn:
    def __init__(self, command: list, save_token, *, lifetime: float = LIFETIME,
                 step_timeout: float = STEP_TIMEOUT):
        self.command = list(command)
        self.save_token = save_token
        self.lifetime = lifetime
        self.step_timeout = step_timeout
        self.state, self.message, self.url = "idle", "", ""
        self._term: Terminal | None = None
        self._timer = None
        self._lock = asyncio.Lock()

    def status(self) -> dict:
        return {"state": self.state, "message": self.message}

    def close(self, state: str = "idle", message: str = "") -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if self._term:
            self._term.close()
            self._term = None
        self.state, self.message, self.url = state, message, ""

    def _fail(self, message: str, status: int = 410):
        self.close("failed", message)
        return SignInError(message, status)

    def _expire(self) -> None:
        self._timer = None
        self.close("failed", EXPIRED)

    async def start(self) -> str:
        # A second click replaces the running attempt, also one that is waiting.
        self.close()
        async with self._lock:
            self.close("starting")
            home = os.path.expanduser("~")
            try:
                term = self._term = Terminal(self.command, _child_env(), home)
            except OSError:
                raise self._fail("The Claude program is not installed on this computer.",
                                 200) from None
            self._timer = asyncio.get_running_loop().call_later(self.lifetime, self._expire)

            url = await term.wait_for(
                lambda s: "Paste code here" in s and term.address(s), self.step_timeout)
            if self._term is not term:
                raise SignInError(self.message or RESTART, 410)
            if not url or not _is_openable(url):
                raise self._fail("Claude did not start the sign-in. Try again.", 200)
            self.state, self.url = "waiting", url
            return url

    async def submit(self, code) -> None:
        code = code.strip() if isinstance(code, str) else ""
        if not code or len(code) > 2048 or not code.isprintable():
            raise SignInError(REFUSED)
        async with self._lock:
            term = self._term
            if term is None or self.state != "waiting":
                raise SignInError(self.message or RESTART, 410)
            self.state, self.message = "checking", ""
            term.send(code.encode("utf-8"))
            # Typed, then Enter: sent together they read as one paste.
            await asyncio.sleep(0.3)
            term.send(b"\r")

            def answer(screen):
                token = _TOKEN.search(screen)
                if token and ("Store this token" in screen or "Use this token" in screen
                              or term.ended):
                    return ("token", token.group(0))
                if _refused(screen):
                    return ("refused", "")
                return None

            got = await term.wait_for(answer, self.step_timeout)
            if self._term is not term:
                raise SignInError(self.message or RESTART, 410)
            if got and got[0] == "token":
                errors = self.save_token(got[1])
                if errors:
                    raise self._fail("The token could not be saved. Start again.")
                self.close("done")
                return
            if not got:
                raise self._fail("Claude did not answer. Start the sign-in again.")
            # "Press Enter to retry." The same address stays good, so the person
            # can paste again. A different address needs a fresh attempt.
            term.send(b"\r")
            url = self.url
            again = await term.wait_for(
                lambda s: "Paste code here" in s and not _refused(s), self.step_timeout)
            if self._term is not term:
                raise SignInError(self.message or RESTART, 410)
            if not again or term.address(term.screen.text()) != url:
                raise self._fail("Claude did not accept that code. Sign in again to get a "
                                 "new one.")
            self.state, self.message = "waiting", REFUSED
            raise SignInError(REFUSED)

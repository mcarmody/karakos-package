#!/usr/bin/env python3
"""A stand-in for `claude setup-token`, drawing the way the real one does.

Copied from what CLI 2.1.346 printed in a pseudo-terminal: words placed with
cursor-column moves instead of spaces, the sign-in address as a terminal
hyperlink, a masked code prompt, "Press Enter to retry" after a refused code,
and a screen that is redrawn over itself, so characters already on screen are
jumped over and never sent again.

Any code starting with "wrong" is refused. Environment:
  FAKE_CLAUDE_URL      the address to print
  FAKE_CLAUDE_EXPIRE   seconds until the command gives up on its own
  FAKE_CLAUDE_NEW_URL  print a different address on retry
  FAKE_CLAUDE_SEEN     a file to record the environment and arguments in
"""
import json
import os
import select
import sys
import time
import tty

# Assembled so that no file here holds anything shaped like a real token.
TOKEN = "sk-" + "ant-oat01-" + "FaKe0123456789_-" * 5 + "AA"
URL = os.environ.get("FAKE_CLAUDE_URL", "https://claude.ai/oauth/authorize?request=fake")
ESC = "\x1b"


def out(text):
    os.write(1, text.encode())


def words(line):
    """The real program moves the cursor between words; it sends no spaces."""
    col, parts = 2, []
    for word in line.split(" "):
        parts.append(f"{ESC}[{col}G{word}")
        col += len(word) + 1
    return "".join(parts)


def prompt(url):
    out(words("Browser didn't open? Use the URL below to sign in (c to copy)") + "\r\r\n\r\r\n")
    out(f"{ESC}]8;id=fake;{url}\x07{ESC}[38;5;246m{url}{ESC}[39m{ESC}]8;;\x07\r\r\n\r\r\n")
    out(words("Paste code here if prompted") + f"\r\r\n{ESC}[2G>{ESC}[4G{ESC}[7m {ESC}[27m\r\r\n")
    out(f"{ESC}[3C{ESC}[1A")


def read_line(deadline):
    typed = b""
    while True:
        left = None if deadline is None else max(0, deadline - time.monotonic())
        if not select.select([0], [], [], left)[0]:
            out(f"\r\r\n{words('OAuth error: sign-in timed out.')}\r\r\n")
            sys.exit(1)
        data = os.read(0, 1024)
        if not data:
            sys.exit(1)
        for byte in data:
            if byte in (13, 10):
                return typed.decode()
            typed += bytes([byte])
            out("*")


def success():
    # A first frame leaves some of the token's characters where the final line
    # has them; the redraw jumps over those columns.
    out(f"\r\r\n\r\r\n{ESC}[11G{TOKEN[10:18]}{ESC}[40G{TOKEN[39:47]}\r")
    out(f"{TOKEN[:10]}{ESC}[19G{TOKEN[18:39]}{ESC}[48G{TOKEN[47:]}")
    out(f"{ESC}[1A\r{words('Your OAuth token (valid for 1 year):')}{ESC}[K\r\r\n\r\r\n\r\r\n")
    out(words("Store this token securely. You won't be able to see it again.") + "\r\r\n")


def main():
    seen = os.environ.get("FAKE_CLAUDE_SEEN")
    if seen:
        with open(seen, "w") as fh:
            json.dump({"argv": sys.argv[1:], "env": dict(os.environ), "pid": os.getpid(),
                       "tty": os.isatty(0) and os.isatty(1)}, fh)
    tty.setraw(0)
    expire = os.environ.get("FAKE_CLAUDE_EXPIRE")
    deadline = time.monotonic() + float(expire) if expire else None
    out(f"{ESC}[?2004h{ESC}[?25l{ESC}[38;5;174mWelcome{ESC}[9Gto{ESC}[12GClaude{ESC}[19GCode"
        f"{ESC}[39m\r\r\n\r\r\n")
    out(f"{ESC}[2G{ESC}[38;5;231m.{ESC}[4G{ESC}[39mOpening{ESC}[12Gbrowser{ESC}[20Gto"
        f"{ESC}[23Gsign{ESC}[28Gin\r\r\n\r{ESC}[1A{ESC}[K")
    url = URL
    prompt(url)
    while True:
        code = read_line(deadline)
        # The code line is wiped, as the real screen does, before the answer.
        out(f"\r{ESC}[2K{ESC}[1A{ESC}[2K{ESC}[G{words('* Finishing sign-in')}")
        if not code.startswith("wrong"):
            out(f"\r{ESC}[2K")
            success()
            return 0
        out(f"\r{ESC}[2K{words('OAuth error: That code was not accepted.')}\r\r\n\r\r\n"
            f"{words('Press Enter to retry')}\r\r\n")
        read_line(deadline)
        out(f"{ESC}[2K{ESC}[1A{ESC}[2K{ESC}[1A{ESC}[2K{ESC}[1A{ESC}[2K{ESC}[G")
        if os.environ.get("FAKE_CLAUDE_NEW_URL"):
            url = URL + "-again"
        prompt(url)


if __name__ == "__main__":
    sys.exit(main())

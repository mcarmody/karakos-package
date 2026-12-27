#!/usr/bin/env python3
"""The local web server behind the setup pages in wizard/.

    python3 bin/setup-server.py

Listens on 127.0.0.1:8790 only. The address to open, with a token that works
once, is written to $XDG_RUNTIME_DIR/karakos-setup.url (mode 0600); a running
server hands out a new one over $XDG_RUNTIME_DIR/karakos-setup.sock
(bin/vm/guest-setup-url.sh asks for it). Stops itself ten minutes after a
finished installation.
"""
import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))

import paths  # noqa: E402
from setup_server.app import Config, SetupServer  # noqa: E402


def config_from_environment() -> Config:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    # The terminal wizard (bin/setup-cli.py) resumes from the same file.
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Config(app_dir=paths.workspace_path(),
                  config_dir=Path(base) / "karakos-setup",
                  runtime_dir=Path(runtime))


async def serve(config: Config) -> int:
    if not config.runtime_dir.is_dir():
        print(f"The folder {config.runtime_dir} does not exist. Run setup as a signed-in "
              "user with systemd, or set XDG_RUNTIME_DIR.", file=sys.stderr)
        return 1
    server = SetupServer(config)
    try:
        await server.start()
    except OSError as exc:
        print(f"Setup could not start on 127.0.0.1:{config.port}: {exc.strerror}.",
              file=sys.stderr)
        return 1
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, server.request_stop)
    print(f"Setup is ready. Its address is in {server.url_file}", flush=True)
    await server.stopped.wait()
    return 0


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        print(__doc__, file=sys.stderr)
        return 0 if argv[0] in ("-h", "--help") else 2
    # A launchd job has no "only while not set up" condition of its own
    # (vm/karakos-setup.service has ConditionPathExists).
    if (os.environ.get("KARAKOS_SETUP_ONCE") == "1"
            and (paths.workspace_path() / "config" / ".env").exists()):
        return 0
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    # aiohttp's own messages can quote a request line, which holds the start token.
    logging.getLogger("aiohttp").setLevel(logging.CRITICAL)
    return asyncio.run(serve(config_from_environment()))


if __name__ == "__main__":
    sys.exit(main())

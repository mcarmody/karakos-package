# discord-witness

Read-only gateway listener that records every message the Amos bot posts to
`logs/discord-witness.jsonl`, with the sender nonce, so a double-post can be
attributed by grep instead of investigation. Script: `bin/discord-witness.py`.

Installed 2026-09-03 as a user unit. Until then it only ever ran as a
`nohup … &` from a session (the docstring's own instruction), died with that
session on 2026-08-30, and Herald reported `discord-witness.service` missing
for three days because no unit had ever existed.

    cp services/discord-witness/discord-witness.service ~/.config/systemd/user/
    XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus \
      systemctl --user daemon-reload && systemctl --user enable --now discord-witness.service

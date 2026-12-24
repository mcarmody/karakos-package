---
name: host-changes
description: "Risky host actions: no --help on unread scripts, no network changes on the host you reach through, look inside containers first. Use before any of these."
---

# Host changes

Never run an unread script with `--help`, `-h` or another probe flag; many run the real job. Read the source first (`head`, `rg 'argv|argparse'`) and use `--dry-run` if present. Run a script that posts, sends, writes or deletes only when you mean its real effect. Run it only where you are already allowed to.

Never change the network config of the host you reach a machine through (WiFi pin, IP, DNS, route, firewall, `nmcli`). Not to fix an unproven cause. Never change it without a wired or console path back that you tested that turn. While the cause is unproven, diagnosis stays read-only. If the change is still wanted, first schedule an automatic revert (`systemd-run --on-active=5m`) and say so.

Before you recreate or `docker rm` a container, or reset another agent's environment, look for work held nowhere else. Check `/tmp`, `git log @{u}..` and running sessions. Copy it out or have the owner push, else hold and report. Backing up only the config is not enough; a recreate wipes `/tmp`.

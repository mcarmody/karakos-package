# core/config

Core defaults for config files. Code reads config through `paths.config_file(name)`
(Python, `core/lib/paths.py`) or `karakos_config_file name` (bash, `core/bin/lib/paths.sh`).
Both read the household overlay `<home>/config/<name>` first and fall back to the file here.

This directory holds no defaults yet. A household value never goes here: it goes in the
overlay. HELCARAXE-D2d, specs/2026-12-18-helcaraxe-d2d-config-flip.md.

`asks.example.json` lists the keys `core/lib/ask_config.py` reads from `config/asks.json` (the household overlay).

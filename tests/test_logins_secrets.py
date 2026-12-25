"""The website login key and release token stay out of agent environments and out of backups."""
import logging
import sqlite3
import sys

import pytest

from conftest import PACKAGE_ROOT, import_script

sys.path.insert(0, str(PACKAGE_ROOT / "lib"))

import spawn_env  # noqa: E402

MARKER = "logins-fixture-7f3a"
NAMES = ("logins-key", "logins-release-token")


def _install(tmp_path):
    folder = tmp_path / "config" / "secrets"
    folder.mkdir(parents=True)
    for name in NAMES:
        (folder / name).write_text(MARKER + "\n")
    return folder


@pytest.mark.parametrize("name", NAMES)
def test_secret_reference_is_refused(tmp_path, name, caplog):
    folder = _install(tmp_path)
    (folder / "alias").symlink_to(folder / name)
    with caplog.at_level(logging.WARNING, logger="spawn_env"):
        env = spawn_env.build_subprocess_env(
            {"WORKSPACE_ROOT": str(tmp_path)},
            {"DIRECT": "${secret:%s}" % name, "ALIASED": "${secret:alias}"}, {})
    assert "DIRECT" not in env and "ALIASED" not in env
    assert "website login store" in caplog.text
    assert MARKER not in caplog.text


def test_backup_holds_the_database_and_not_the_key(tmp_path):
    _install(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    db = sqlite3.connect(data / "logins.db")
    db.execute("CREATE TABLE login (id TEXT)")
    db.commit()
    db.close()

    backups = import_script("backup-databases")
    dest = tmp_path / "backups"
    backups.run_backup(data, dest, keep=7, today="2026-01-02")

    copied = [p for p in dest.rglob("*") if p.is_file()]
    assert any(p.name.startswith("logins") for p in copied)
    assert not any(p.name in NAMES for p in copied)
    assert not any(MARKER.encode() in p.read_bytes() for p in copied)

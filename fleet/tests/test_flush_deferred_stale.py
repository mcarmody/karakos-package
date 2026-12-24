#!/usr/bin/env python3
"""flush-deferred-pokes.sh: the stale alarm's "Saved at:" file must survive the same run's prune.

A spooled poke whose body header is >MAX_AGE_HOURS old and whose mtime is >7 days old is moved
to processed-stale-<name> (mv keeps the old mtime). The prune at the end of the run used to
delete it seconds after the #admin alarm named its path.

No live services: WORKSPACE is a temp dir with a stub discord-notify.sh that copies the alarm.
"""

import os
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(os.path.abspath(__file__)).parent.parent
FLUSH = REPO / "bin" / "flush-deferred-pokes.sh"

STALE_BODY = """# Deferred poke

- **Deferred at:** {deferred_at}
- **Source:** test-source
- **Reply channel:** admin

## Message

hello from the past
"""


def run_flush(ws):
    env = {
        "HOME": str(ws),
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "WORKSPACE": str(ws),
    }
    return subprocess.run(
        [str(FLUSH)], env=env, capture_output=True, text=True, timeout=30
    )


class StaleAlarmSurvivesPrune(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        (self.ws / "bin").mkdir()
        self.captured = self.ws / "alarm-captured.txt"
        stub = self.ws / "bin" / "discord-notify.sh"
        stub.write_text(
            '#!/usr/bin/env bash\ncat "$3" > "%s"\n' % self.captured
        )
        stub.chmod(0o755)
        self.ddir = self.ws / "inbox" / "x" / "deferred-pokes"
        self.ddir.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _spool(self, name, age_days):
        deferred_at = time.strftime(
            "%Y-%m-%dT%H:%M:%S%z", time.localtime(time.time() - 2 * 86400)
        )
        f = self.ddir / name
        f.write_text(STALE_BODY.format(deferred_at=deferred_at))
        old = time.time() - age_days * 86400
        os.utime(f, (old, old))
        return f

    def test_stale_file_with_old_mtime_survives_alarm_run(self):
        self._spool("a.md", age_days=10)
        r = run_flush(self.ws)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.captured.exists(), "alarm was not posted")
        alarm = self.captured.read_text()
        m = re.search(r"^Saved at: (.+)$", alarm, re.M)
        self.assertIsNotNone(m, alarm)
        saved = Path(m.group(1))
        self.assertTrue(saved.is_file(), f"alarm points at a missing file: {saved}")
        self.assertIn("hello from the past", saved.read_text())

    def test_old_processed_file_still_pruned(self):
        old = self.ddir / "processed-old.md"
        old.write_text("x")
        t = time.time() - 10 * 86400
        os.utime(old, (t, t))
        r = run_flush(self.ws)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(old.exists())


if __name__ == "__main__":
    unittest.main()

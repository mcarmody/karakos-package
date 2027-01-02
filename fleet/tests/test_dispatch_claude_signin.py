"""A dispatcher started without the workspace bin in PATH still runs bin/claude."""
import os
import subprocess
from pathlib import Path

LIB = Path(__file__).parents[1] / "bin" / "lib" / "dispatch-common.sh"


def resolved(path: str) -> tuple[str, str]:
    out = subprocess.run(
        ["/bin/bash", "-c", f'source "{LIB}" >/dev/null 2>&1; command -v claude; echo "$WORKSPACE"'],
        env={"HOME": os.environ["HOME"], "PATH": path}, capture_output=True, text=True, timeout=30)
    found, workspace = out.stdout.splitlines()[-2:]
    return found, workspace


def test_service_path_gets_the_wrapper():
    found, workspace = resolved("/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin")
    assert found == f"{workspace}/bin/claude"


def test_another_claude_in_front_is_left_alone(tmp_path):
    stub = tmp_path / "claude"
    stub.write_text("#!/bin/sh\n")
    stub.chmod(0o755)
    assert resolved(f"{tmp_path}:/usr/bin:/bin")[0] == str(stub)

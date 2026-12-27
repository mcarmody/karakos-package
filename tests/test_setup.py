"""
Tests for setup.sh — Installation wizard validation.

These tests verify the setup script's structure and behavior without
running the interactive wizard. They catch issues like missing function
definitions, broken prerequisite checks, and template errors.
"""

import os
import re
import socket
import subprocess
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).parent.parent
SETUP_SCRIPT = PACKAGE_ROOT / "setup.sh"


class TestSetupScriptStructure:
    """Validate setup.sh has required components."""

    @pytest.fixture(autouse=True)
    def load_script(self):
        self.content = SETUP_SCRIPT.read_text()

    def test_has_shebang(self):
        assert self.content.startswith("#!/"), "Missing shebang line"

    def test_has_set_e(self):
        """Script should fail fast on errors."""
        assert "set -e" in self.content or "set -eo" in self.content, (
            "setup.sh should use 'set -e' for fail-fast behavior"
        )

    def test_has_prerequisites_check(self):
        """Must verify Docker, jq, etc. are installed."""
        assert "docker" in self.content.lower()
        # Check for some form of prerequisite validation
        assert any(
            term in self.content
            for term in ["check_prerequisites", "command -v docker", "which docker"]
        ), "No Docker prerequisite check found"

    def test_has_state_persistence(self):
        """Wizard should save/resume state."""
        assert ".setup-state.json" in self.content or "STATE_FILE" in self.content, (
            "No state persistence mechanism found"
        )

    def test_has_env_file_creation(self):
        """Must create .env with proper permissions."""
        assert ".env" in self.content
        assert "chmod" in self.content, "No chmod call for .env security"

    def test_has_error_trap(self):
        """Should trap errors for debugging."""
        assert "trap" in self.content, "No error trap found"

    def test_no_hardcoded_api_keys(self):
        """No API keys should be hardcoded in the script."""
        # Look for patterns like sk-ant-, sk_test_, etc.
        key_patterns = [
            r'sk-ant-[a-zA-Z0-9]+',
            r'sk_test_[a-zA-Z0-9]+',
            r'xoxb-[0-9]+-[a-zA-Z0-9]+',
        ]
        for pattern in key_patterns:
            matches = re.findall(pattern, self.content)
            assert not matches, f"Hardcoded key found: {matches[0][:20]}..."


class TestEnvTemplate:
    """Validate .env.template has required variables."""

    @pytest.fixture(autouse=True)
    def load_template(self):
        self.content = (PACKAGE_ROOT / "config" / ".env.template").read_text()

    def test_has_required_vars(self):
        required = [
            "AGENT_SERVER_TOKEN",
            "OWNER_DISCORD_ID",
        ]
        for var in required:
            assert var in self.content, f"Missing required env var: {var}"

    def test_has_cost_limits(self):
        assert "COST_DAILY_LIMIT" in self.content
        assert "COST_MONTHLY_LIMIT" in self.content

    def test_no_filled_secrets(self):
        """Template should have placeholder values, not real secrets."""
        lines = self.content.strip().split("\n")
        for line in lines:
            if "=" in line and not line.startswith("#"):
                key, _, value = line.partition("=")
                # Strip inline comments
                if "#" in value:
                    value = value[:value.index("#")]
                value = value.strip().strip('"').strip("'")
                # Values should be empty, placeholders, or example-looking
                if key.strip() in ("AGENT_SERVER_TOKEN", "SESSION_SECRET"):
                    assert not value or "..." in value or value.startswith("$") or value.startswith("<"), (
                        f"Template has non-placeholder value for {key.strip()}"
                    )


class TestShellSyntax:
    """Verify shell scripts have valid syntax."""

    @pytest.mark.parametrize("script", [
        "setup.sh",
        "install.sh",
        "bin/entrypoint.sh",
        "bin/poke.sh",
        "bin/heartbeat.sh",
        "bin/create-agent.sh",
        "bin/preflight.sh",
    ])
    def test_shell_syntax_valid(self, script):
        """bash -n checks syntax without executing."""
        script_path = PACKAGE_ROOT / script
        if not script_path.exists():
            pytest.skip(f"{script} not found")

        result = subprocess.run(
            ["bash", "-n", str(script_path)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, (
            f"{script} has syntax errors:\n{result.stderr}"
        )


class TestPythonSyntax:
    """Verify Python scripts have valid syntax."""

    @pytest.mark.parametrize("script", [
        "bin/agent-server.py",
        "bin/relay.py",
        "bin/scheduler.py",
        "bin/capture.py",
        "bin/health-monitor.py",
        "bin/purge-data.py",
        "bin/summarize-session.py",
        "mcp/tools-server.py",
        "system/check-protected-paths.py",
    ])
    def test_python_syntax_valid(self, script):
        """py_compile checks syntax without executing."""
        script_path = PACKAGE_ROOT / script
        if not script_path.exists():
            pytest.skip(f"{script} not found")

        result = subprocess.run(
            ["python3", "-m", "py_compile", str(script_path)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, (
            f"{script} has syntax errors:\n{result.stderr}"
        )


class TestSetupPrimaryTemplate:
    """Step 3.1: registry written by `registry.py init`, raw template copy, onboarding."""

    @pytest.fixture(autouse=True)
    def load_script(self):
        self.content = SETUP_SCRIPT.read_text()

    def test_no_agents_yaml_heredoc(self):
        assert not re.search(r"cat\s*>\s*\"?\$AGENTS_CONFIG", self.content)
        assert "system_prompt:" not in self.content

    def test_calls_registry_init(self):
        assert "registry.py" in self.content and " init " in self.content

    def test_no_sed_over_templates(self):
        assert not re.search(r"sed .*agents/templates", self.content)
        assert not re.search(r"sed [^\n]*\{\{AGENT_NAME\}\}", self.content)

    def test_onboarding_for_primary_only(self):
        lines = [l for l in self.content.splitlines() if "onboarding.md" in l and not l.strip().startswith("#")]
        assert len(lines) == 1 and "agents/${agent}/onboarding.md" in lines[0]
        block = self.content[self.content.index('if [ "$agent" = "${PRIMARY_AGENT_ID}" ]'):]
        assert block.index("onboarding.md") < block.index("else")

    def test_display_name_not_lowercased(self):
        assert "tr 'A-Z' 'a-z'" not in self.content


def test_setup_checks_pyyaml_before_using_the_registry():
    """setup.sh imports lib/registry.py on the host (step 3.1), which needs PyYAML."""
    text = (Path(__file__).resolve().parents[1] / "setup.sh").read_text()
    assert text.index("import yaml") < text.index("registry.slugify_id")


@pytest.mark.parametrize("address", ["127.0.0.1", "::"])
def test_port_in_use_sees_a_listener_lsof_cannot_name(tmp_path, address):
    """lsof shows nothing for another user's program; taking the port still tells."""
    text = SETUP_SCRIPT.read_text()
    body = text[text.index("port_in_use() {"):text.index("# Prerequisites check\n")]
    lsof = tmp_path / "lsof"
    lsof.write_text("#!/bin/sh\nexit 1\n")
    lsof.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"}
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    with socket.socket(family) as listener:
        listener.bind((address, 0))
        listener.listen()
        port = listener.getsockname()[1]
        run = ["bash", "-c", body + f"\nport_in_use {port}"]
        assert subprocess.run(run, env=env).returncode == 0
    assert subprocess.run(run, env=env).returncode != 0


def test_setup_checks_the_chosen_ports():
    text = SETUP_SCRIPT.read_text()
    assert 'port_in_use "$dash_port"' in text and 'port_in_use "$agent_port"' in text
    assert "get_state dashboard_port" in text and "get_state agent_server_port" in text
    assert "local dashboard_bind=127.0.0.1\n" in text
    assert "\nDASHBOARD_BIND=$dashboard_bind\n" in text


def test_last_lines_name_the_chosen_dashboard_port(tmp_path):
    text = (Path(__file__).resolve().parent.parent / "setup.sh").read_text(encoding="utf-8")
    assert "Dashboard: http://localhost:3000" not in text
    body = text[text.index("chosen_dashboard_port() {"):]
    body = body[:body.index("\n}\n") + 3]
    env_file = tmp_path / ".env"
    for content, want in (("DASHBOARD_PORT=3000\nDASHBOARD_PORT=3010\n", "3010"), ("DASHBOARD_PORT='3011'\n", "3011"), ("", "3000")):
        env_file.write_text(content)
        r = subprocess.run(["bash", "-c", f'ENV_FILE="{env_file}"\n{body}\nchosen_dashboard_port'], capture_output=True, text=True)
        assert r.stdout.strip() == want, r.stderr

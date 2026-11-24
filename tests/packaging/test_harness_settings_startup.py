"""Exercise the launcher's data export across a real Python/Bash boundary."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from agent_rocko.harness_settings import HarnessSettingsStore, STATUS_ENV, startup_environment


@pytest.mark.skipif(sys.platform != "linux", reason="Installed launcher uses Bash on Linux")
@pytest.mark.parametrize("transport", ["codex_cli", "claude_agent_sdk"])
def test_startup_exports_literal_values_without_shell_evaluation(tmp_path, transport):
    root = Path(__file__).resolve().parents[2]
    marker = tmp_path / "must-not-exist"
    literal = f"model-$(touch {marker})-`touch {marker}`"
    role = {"transport": transport, "model": literal, "reasoning_effort": "medium", "context_tokens": 8192, "capacity": 1}
    settings = {"schema_version": 1, "provider_limits": {"openrouter": 2}, "background_slots": 1, "cli": {"worker": role, "reviewer": role}}
    snapshot = HarnessSettingsStore(tmp_path / "state").save(settings, expected_revision=0, command_id="startup", actor_id="operator")
    environment = {k: v for k, v in os.environ.items() if not k.startswith("AR_")}
    code = "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_path(sys.argv.pop(1),run_name='__main__')"
    result = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(root / "src"),
        str(root / "packaging/linux/read_harness_settings.py"), "--state-root", str(tmp_path / "state")],
        env=environment, capture_output=True, timeout=15, check=True)
    expected = startup_environment(snapshot, environment)
    parts = result.stdout.decode().split("\0")
    assert parts.pop() == ""
    assert dict(zip(parts[::2], parts[1::2])) == expected
    # The production shell's same read/export loop accepts data without eval.
    shell = '''while IFS= read -r -d '' setting_name && IFS= read -r -d '' setting_value; do
  export "$setting_name=$setting_value"
done
exec "$1" -I -B -c 'import os,json; print(json.dumps({k:v for k,v in os.environ.items() if k.startswith("AR_")}))'
'''
    received = subprocess.run(["bash", "-c", shell, "harness-data-test", sys.executable], input=result.stdout,
        capture_output=True, env=environment, timeout=15, check=True)
    assert json.loads(received.stdout) == expected
    assert json.loads(expected[STATUS_ENV])["revision"] == 1
    assert not marker.exists()


@pytest.mark.skipif(sys.platform != "linux", reason="Installed launcher uses Bash on Linux")
@pytest.mark.parametrize("transport,provider", [
    ("codex_cli", "openai.codex-cli"), ("grok_cli", "xai.grok-cli"),
    ("claude_agent_sdk", "anthropic.claude-sdk"),
])
def test_launcher_maps_both_cli_roles_to_shared_provider(transport, provider):
    root = Path(__file__).resolve().parents[2]
    script = (root / "packaging/linux/start.sh").read_text()
    start = script.index('    worker_transport="')
    end = script.index('    resource_configuration_arguments+=(', start)
    shell = script[start:end] + '\nprintf "%s\\n" "$worker_provider_id" "$reviewer_provider_id"\n'
    environment = {k: v for k, v in os.environ.items() if not k.startswith("AR_")}
    environment.update(AR_HARNESS_WORKER_TRANSPORT=transport, AR_HARNESS_REVIEWER_TRANSPORT=transport)
    result = subprocess.run(["bash", "-c", shell], env=environment,
                            capture_output=True, text=True, timeout=5, check=True)
    assert result.stdout.splitlines() == [provider, provider]

"""Repository-root imports must not create duplicate contract classes."""

from __future__ import annotations

from pathlib import Path
import re
import shlex
import subprocess
import sys


def test_repository_root_shim_loads_one_canonical_package() -> None:
    repository = Path(__file__).resolve().parents[2]
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
                (
                    "import sys, agent_rocko; "
                    "from agent_rocko.legacy_api import ListenerLease as exported; "
                    "from agent_rocko.contract_spine import ListenerLease as direct; "
                    "assert agent_rocko.__all__ == ['__version__']; "
                    "assert exported is direct; "
                "assert 'src.agent_rocko' not in sys.modules"
            ),
        ],
        cwd=repository,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr


def test_stored_verification_commands_are_canonical_and_runnable() -> None:
    repository = Path(__file__).resolve().parents[2]
    configuration = (repository / "pyproject.toml").read_text(encoding="utf-8")
    focused_match = re.search(r'^focused = "([^"]+)"$', configuration, re.MULTILINE)
    full_match = re.search(r'^full = "([^"]+)"$', configuration, re.MULTILINE)

    assert focused_match is not None
    assert full_match is not None
    assert full_match.group(1) == "python -m pytest"

    focused_parts = shlex.split(focused_match.group(1))
    focused_paths = focused_parts[3:]
    expected_paths = (
        "tests/foundation/test_tts_job_lifecycle.py",
        "tests/adapters/test_tts_submission_adapter.py",
        "tests/adapters/test_tts_job_status_adapter.py",
        "tests/foundation/test_shared_ingress_tts_submission.py",
        "tests/foundation/test_shared_ingress_tts_job_status.py",
        "tests/foundation/test_tts_artifact_workflow.py",
        "tests/foundation/test_repository_import_coherence.py",
    )

    assert focused_parts[:3] == ["python", "-m", "pytest"]
    assert tuple(focused_paths) == expected_paths
    assert all((repository / test_path).is_file() for test_path in focused_paths)
    assert focused_paths.count("tests/foundation/test_tts_job_lifecycle.py") == 1
    assert focused_paths.count("tests/foundation/test_repository_import_coherence.py") == 1

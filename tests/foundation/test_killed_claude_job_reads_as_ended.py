"""Source329a (fix 3, baby step 5): a Claude job whose CLI process was killed reads as the process ending.

The records of the step-5 proofs: all seven killed Claude worker jobs (Runs 1, 6A, 7A) ended "provider_failed",
stop word "provider_failed", "Claude reported unknown", return code -15. The Claude CLI runs under AR's worker
(claude_sdk_worker); when the CLI's process ended, the SDK raised its ProcessError ("Command failed with exit code
-9"), and the worker's job mode took every exception for a failed turn: a failure line of kind "unknown", which the
job's watch reads as "its provider reported a failed turn", then stopped the worker (-15). A Codex or Grok job killed
the same way ends "cli_exit_error", no stop word, 137. Now the worker ends with the CLI's own exit status, and says
nothing more, when the SDK's ProcessError is all it got (not its ResultError: the CLI reported a failed turn first).

What is a stand-in, and only that: the claude_agent_sdk package (its query, messages and its two process errors, as
the managed runtime's SDK 0.2.176 has them), in a runtime laid out as AR's installer lays it out, and the bundled CLI
it starts: a real child process that kills itself with signal 9, or exits 1 after a failed turn. The worker, the job
runner, the sandbox and the watch are AR's own. No login of any kind is read or written here.
"""
from __future__ import annotations

import sys
import types
from types import SimpleNamespace

import pytest

from agent_rocko import claude_sdk_worker as worker
from agent_rocko import model_route_cooling as cooling
from .test_cli_job_live_checks import _claude_runtime, area  # noqa: F401  (area: a fixture, used by name)
from .test_job_vouched_limit import SANDBOX

SDK = r'''"""A stand-in for claude_agent_sdk whose bundled CLI is a real child process. The prompt says how it ends:
"dies" (killed by signal 9 in the middle of the job) or "error_result" (it reports a failed turn, then exits 1).
The two errors are the real SDK's: ProcessError for a CLI that exited non-zero, ResultError (a ProcessError) when it
reported an error result first."""
import asyncio
import sys
from dataclasses import dataclass, field


class ClaudeSDKError(Exception):
    pass


class ProcessError(ClaudeSDKError):
    def __init__(self, message, exit_code=None, stderr=None):
        self.exit_code = exit_code
        self.stderr = stderr
        if exit_code is not None:
            message = f"{message} (exit code: {exit_code})"
        super().__init__(message)


class ResultError(ProcessError):
    def __init__(self, message, *, data=None, exit_code=None):
        super().__init__(message, exit_code=exit_code)
        self.data = data


class ClaudeAgentOptions:
    def __init__(self, **options):
        self.__dict__.update(options)


@dataclass
class ToolUseBlock:
    id: str
    name: str
    input: dict


@dataclass
class ToolResultBlock:
    tool_use_id: str
    content: object
    is_error: bool = False


@dataclass
class AssistantMessage:
    content: list
    error: object = None


@dataclass
class UserMessage:
    content: list


@dataclass
class SystemMessage:
    subtype: str = ""


@dataclass
class ResultMessage:
    result: str
    subtype: str = "success"
    is_error: bool = False
    terminal_reason: str = "completed"
    num_turns: int = 1
    usage: dict = field(default_factory=dict)


CLI = {"dies": "import os, time\ntime.sleep(1)\nos.kill(os.getpid(), 9)", "error_result": "import sys\nsys.exit(1)"}


async def query(*, prompt, options):
    yield AssistantMessage([ToolUseBlock("a", "Read", {"file_path": "README.md"})])
    yield UserMessage([ToolResultBlock("a", "project")])
    scenario = prompt.strip()
    cli = await asyncio.create_subprocess_exec(sys.executable, "-I", "-c", CLI[scenario])
    returncode = await cli.wait()
    if scenario == "dies":  # As the SDK's transport raises it when its CLI's process ended.
        raise ProcessError(f"Command failed with exit code {returncode}", exit_code=returncode,
                           stderr="Check stderr output for details")
    yield ResultMessage("the turn failed", subtype="error_during_execution", is_error=True, terminal_reason="api_error")
    raise ResultError("Claude Code returned an error result: the turn failed", data={}, exit_code=returncode)
'''


def _run(area, prompt):
    from agent_rocko.cli_job_runner import JobSettings, make_job_copy, run_cli_job
    from agent_rocko.cli_job_watch import JobLimits
    release = _claude_runtime(area.root / "state")
    inside = f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages/claude_agent_sdk"
    (release / inside / "__init__.py").write_text(SDK)
    claude = SimpleNamespace(provider_name="claude-sdk", login_environment_name=None, reasoning_effort="medium",
                             process_group_recovery_supported=True, service_tier=None, environment={},
                             executable="/nonexistent/python", managed_sdk_state_root=area.root / "state",
                             route=SimpleNamespace(model="stand-in", provider_id="test.fake-claude"))
    copy = make_job_copy(area.project, area.root / "claude" / "copy")
    return run_cli_job(claude, copy=copy, prompt=prompt, job_root=area.root / "claude" / "job",
                       settings=JobSettings(limits=JobLimits(no_progress_seconds=60.0)))


@pytest.fixture
def fresh_cooling(monkeypatch):
    for name in ("_rows", "_last_failure", "_ceilings"):
        monkeypatch.setattr(cooling, name, {})
    monkeypatch.setattr(cooling, "_path", None)


def _counts_as_one_failure(outcome, login):
    """What the login's cooling record does with this job's end: once nothing, twice in a row cooling."""
    cooling.note_job(login, outcome)
    first = cooling.left(login)
    cooling.note_job(login, outcome)
    return first == 0 and cooling.left(login) > 0


@SANDBOX
def test_real_child_a_claude_job_whose_cli_was_killed_ends_as_its_process_ending(area, fresh_cooling):
    outcome = _run(area, "dies")
    seen = (outcome.code, outcome.stopped_by, outcome.message, outcome.returncode)
    # Before Source329a: ("provider_failed", "provider_failed", "Claude reported unknown", -15).
    assert seen == ("cli_exit_error", None, None, 137), seen
    assert outcome.ok is False and outcome.role == "worker"
    # The same end, code and number a Codex or Grok job killed by signal 9 has; so the same retry (died_unnamed) and
    # the same count toward the login's cooling (one kill is no cooling, a second in a row is).
    from agent_rocko.cli_job_fabric import died_unnamed
    assert died_unnamed(None, outcome.code, spec={}, workflow_context={}, original_by_id={}, operation_id="o",
                        attempt=1) is True
    assert _counts_as_one_failure(outcome, "test.fake-claude")


@SANDBOX
def test_real_child_a_claude_job_whose_cli_reported_a_failed_turn_keeps_its_end(area, fresh_cooling):
    outcome = _run(area, "error_result")
    seen = (outcome.code, outcome.stopped_by, outcome.message)
    # The CLI said it failed (a ResultError carries what it reported): still its provider's failed turn, as before.
    assert seen == ("provider_failed", "provider_failed", "Claude reported unknown"), seen
    assert _counts_as_one_failure(outcome, "test.fake-claude"), "the cooling of a real provider failure is unchanged"


def _sdk(monkeypatch):
    sdk = types.ModuleType("claude_agent_sdk")
    exec(SDK.split("class ClaudeAgentOptions")[0], sdk.__dict__)
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", sdk)
    return sdk


def test_only_the_sdk_s_bare_process_error_is_taken_for_the_process_ending(monkeypatch):
    sdk = _sdk(monkeypatch)
    ended = worker.cli_process_ended
    assert ended(sdk.ProcessError("Command failed with exit code -9", exit_code=-9)) == 137
    assert ended(sdk.ProcessError("Command failed with exit code -15", exit_code=-15)) == 143
    assert ended(sdk.ProcessError("Command failed with exit code 2", exit_code=2)) == 2
    assert ended(sdk.ProcessError("Command failed with exit code 300", exit_code=300)) == 1
    for other in (sdk.ResultError("the turn failed", exit_code=1), sdk.ProcessError("no code"),
                  sdk.ProcessError("zero", exit_code=0), sdk.ProcessError("odd", exit_code="9"),
                  RuntimeError("Command failed with exit code -9"), sdk.ClaudeSDKError("x")):
        assert ended(other) is None, other
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", None)  # No SDK to ask: nothing is taken for it.
    assert ended(sdk.ProcessError("x", exit_code=-9)) is None

"""Fixed host-owned behavioral tests, executed only in the qualification sandbox."""
from __future__ import annotations

import hashlib
import inspect
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

EXPECTED_HOST_TESTS = 6
ROCKO_ALONE = "ROCKO_BEHAVIOR_ALONE="
_COUNT_KEYS = ("tests", "failures", "errors", "skipped", "unexpected_successes", "expected_failures")


def _test_name(name):
    return (isinstance(name, str) and Path(name).name == name and name.startswith("test_") and name.endswith(".py")
            and Path(name).stem.isidentifier())


ALONE_SECONDS = 40  # Shared by every child, inside qualification's own 90 s, with room left for the parent's run.


def _alone_names(arguments):
    """Source164: the names the host says run alone. More than 32 fails closed: never run extras together."""
    if len(arguments) > 32:
        raise ValueError(f"this candidate changes {len(arguments)} self_build_tests files; at most 32 can be checked "
                         "alone, so split the change into smaller self-builds")
    if len(set(arguments)) != len(arguments) or not all(_test_name(name) for name in arguments):
        raise ValueError("tests to run alone must be distinct direct test_*.py names")
    return list(arguments)


def _run_alone(names, root=None, ran=None):
    """Source164: each new or changed candidate test file in its own fresh interpreter, one at a time.

    Called before this process loads anything from the candidate, so a file can't patch what the unchanged tests check.
    The children share ALONE_SECONDS; a child that times out or never gets its turn is named and counts as an error.
    Source166: `ran` (a list) gets `[name, tests]` per child, or `[name, None]` when it did not finish or did not run.
    """
    import subprocess
    import time
    totals = dict.fromkeys(_COUNT_KEYS, 0)
    deadline = time.monotonic() + ALONE_SECONDS
    for name in names:
        left = deadline - time.monotonic()
        if left < 1:
            totals["errors"] += 1
            sys.stderr.write(f"candidate test {name} was not run alone: the {ALONE_SECONDS} s for changed tests "
                             "is spent\n")
            if ran is not None:
                ran.append([name, None])
            continue
        command = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--only", name]
        try:
            done = subprocess.run(command + ([] if root is None else [str(root)]), stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=left, cwd=tempfile.gettempdir())
            output, code = done.stdout, done.returncode
            sys.stderr.write(done.stderr[-20000:])
        except subprocess.TimeoutExpired:
            output, code = "", f"timed out after {round(left)} s"
        lines = [line for line in output.splitlines() if line.startswith(ROCKO_ALONE)]
        try:
            counts = json.loads(lines[-1][len(ROCKO_ALONE):]) if code == 0 and lines else None
        except ValueError:
            counts = None
        if (not isinstance(counts, dict) or set(counts) != set(_COUNT_KEYS)
                or any(type(value) is not int or value < 0 for value in counts.values())):
            totals["errors"] += 1
            sys.stderr.write(f"candidate test {name} did not finish alone "
                             f"({code if isinstance(code, str) else f'exit {code}'})\n")
            if ran is not None:
                ran.append([name, None])
            continue
        if counts["tests"] == 0:
            # Source168: a changed test file that runs nothing is a broken test, never a pass.
            totals["errors"] += 1
            sys.stderr.write(f"candidate test {name} ran no tests alone\n")
            if ran is not None:
                ran.append([name, 0])
            continue
        if ran is not None:
            ran.append([name, counts["tests"]])
        for key in _COUNT_KEYS:
            totals[key] += counts[key]
    return totals


def _alone(arguments):
    """Source164: `--only NAME [TESTS_ROOT]`, one candidate test file in this fresh interpreter."""
    if not 2 <= len(arguments) <= 3 or not _test_name(arguments[1]):
        raise ValueError("--only takes one direct test_*.py name")
    root = Path(arguments[2]) if len(arguments) == 3 else Path("/candidate/src/agent_rocko/self_build_tests")
    sys.path.insert(0, str(root.parent.parent))
    print(ROCKO_ALONE + json.dumps(_run(_candidate_suite(root, include={arguments[1]}))), flush=True)
    return 0


class FakeExecutor:
    def __init__(self, provider_id, outputs, port):
        self.route = ModelRoute(provider_id=provider_id, endpoint=f"http://127.0.0.1:{port}/v1", model="fixture-model")
        self.outputs = list(outputs)
        self.requests = []

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.requests.append(request)
        if not self.outputs:
            raise AssertionError("unexpected model dispatch")
        output = self.outputs.pop(0)
        return ModelExecutionResult(
            request_id=request.request_id, provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin, requested_model=self.route.model,
            observed_model=self.route.model, privacy=self.route.privacy, content=output,
            finish_reason="stop", usage=None, started_at_ns=1, completed_at_ns=2,
            latency_ms=1, time_to_first_token_ms=None, stream_event_count=0,
            response_sha256=hashlib.sha256(output.encode()).hexdigest(),
        )


class HarnessRegressions(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.session = SessionIdentity(SESSION_IDENTITY_SCHEMA_VERSION, "agent_rocko", "build-1", "instance-1", "capsule-auto-fixture")

    def runtime(self, outputs):
        worker = FakeExecutor("worker.test", outputs, 18001)
        reviewer = FakeExecutor("reviewer.test", [], 18002)
        runtime = ModelHarnessRuntime(HarnessEventStore(self.root / "harness.sqlite3"), worker, reviewer=reviewer, artifact_root=self.root / "artifacts")
        return runtime, worker

    def test_excessive_reviewer_nesting(self):
        with self.assertRaises(ValueError):
            parse_strict_reviewer_verdict("[" * 10000 + "0" + "]" * 10000, ())
        with patch("agent_rocko.reviewer_contract.json.loads", side_effect=RecursionError) as mocked_loads:
            with self.assertRaises(ValueError):
                parse_strict_reviewer_verdict("{}", ())
            mocked_loads.assert_called_once()

    def test_context_failure_terminalizes_and_recovers(self):
        runtime, worker = self.runtime(["Recovered reply"])
        runtime.context_projector = lambda events: project_harness_context(events, max_bytes=1024)
        with self.assertRaises((ValueError, ModelHarnessRuntimeError)):
            runtime.chat(self.session, request_id="overflow", prompt="x" * 1500)
        self.assertEqual(worker.requests, [])
        events = runtime.store.read_correlation(session_stream_id(self.session), "overflow")
        kinds = [event.event_type for event in events]
        self.assertEqual(kinds.count("model.execution.failed"), 1)
        self.assertEqual(kinds.count("chat.turn.failed"), 1)
        runtime.context_projector = project_harness_context
        outcome = runtime.chat(self.session, request_id="recovered", prompt="Continue")
        self.assertEqual(outcome.result.content, "Recovered reply")
        self.assertEqual(len(worker.requests), 1)
        with self.assertRaises(ModelHarnessRuntimeError):
            runtime.chat(self.session, request_id="overflow", prompt="x" * 1500)

    def test_paused_routing_mismatch_preserves_pause(self):
        runtime, worker = self.runtime([])
        def pause(request, binding, **kwargs):
            raise HarnessChatExecutionPaused("approval-1", "Approval pending", {})
        with self.assertRaises(HarnessChatExecutionPaused):
            runtime.chat(self.session, request_id="paused", prompt="Hello", model_execution=pause)
        original = runtime.context_projector
        def changed(events):
            projection = original(events)
            return replace(projection, messages=projection.messages + (ModelMessage("user", "New context"),))
        runtime.context_projector = changed
        with self.assertRaises(IndeterminateModelAttempt):
            runtime.chat(self.session, request_id="paused", prompt="Hello", model_execution=pause)
        kinds = [event.event_type for event in runtime.store.read_correlation(session_stream_id(self.session), "paused")]
        self.assertEqual(kinds.count("model.execution.paused"), 1)
        self.assertNotIn("model.execution.failed", kinds)
        self.assertNotIn("chat.turn.failed", kinds)
        self.assertEqual(worker.requests, [])

    def test_precancelled_chat_never_dispatches(self):
        runtime, worker = self.runtime([])
        cancellation = threading.Event()
        cancellation.set()
        with self.assertRaises(ModelExecutionCancelled):
            runtime.chat(self.session, request_id="cancelled", prompt="Hello", cancellation=cancellation)
        self.assertEqual(worker.requests, [])
        events = runtime.store.read_stream(session_stream_id(self.session))
        self.assertEqual(sum(event.event_type == "model.execution.cancelled" for event in events), 1)
        self.assertFalse(any(event.event_type == "context.checkpoint.committed" for event in events))

    def test_automatic_checkpoints_preserve_exact_history(self):
        runtime, worker = self.runtime(["ok"] * 6)
        runtime.context_projector = CheckpointAwareContextProjector(runtime.context_checkpoint_store, max_bytes=8192)
        prompts = [f"Exact request {index}: " + "x" * 2000 for index in range(6)]
        for index, prompt in enumerate(prompts):
            outcome = runtime.chat(self.session, request_id=f"auto-{index}", prompt=prompt)
            self.assertEqual(outcome.status, "completed")
            self.assertIn(prompt, [message.content for message in worker.requests[-1].messages])
            self.assertLessEqual(outcome.context.projected_bytes, 8192)
        stream = session_stream_id(self.session)
        events = runtime.store.read_stream(stream)
        commits = [event for event in events if event.event_type == "context.checkpoint.committed"]
        self.assertGreaterEqual(len(commits), 1)
        self.assertLess(len(commits), 6)
        self.assertEqual([event.payload["content"] for event in events if event.event_type == "chat.user.message"], prompts)
        self.assertEqual(sum(event.event_type == "chat.assistant.message" for event in events), 6)
        last = commits[-1]
        checkpoint = runtime.context_checkpoint_store.load(ContextCheckpointArtifact.from_dict({
            "checkpoint_id": last.payload["checkpoint_id"], "checkpoint_sha256": last.payload["checkpoint_sha256"], "artifact": last.payload["artifact"],
        }))
        self.assertEqual(checkpoint.capsule_id, "auto-fixture")
        self.assertEqual(checkpoint.trigger, "high_watermark")
        self.assertTrue(checkpoint.omitted_event_ids)
        chat_ids = {event.event_id for event in events if event.event_type == "chat.user.message"}
        self.assertFalse(chat_ids.intersection(checkpoint.required_event_ids))
        replay = runtime.chat(self.session, request_id="auto-5", prompt=prompts[-1])
        self.assertTrue(replay.replayed)
        self.assertEqual(len(worker.requests), 6)
        self.assertEqual(len(runtime.store.read_stream(stream)), len(events))

    def test_source_descriptor_identity_and_closure(self):
        repository = self.root / "repository"
        (repository / "src/app").mkdir(parents=True)
        target = repository / "src/app/main.py"
        payload = b"VALUE = 'old'\n"
        target.write_bytes(payload)
        policy = SelfBuildEffectPolicy(SELF_BUILD_SCHEMA_VERSION, "policy-self-build", ("src",), ("artifact.write", "candidate.read", "candidate.write"), (), False, 100, 1000000, 100000)
        assembler = SelfBuildWorkspaceAssembler(repository, self.root / "state", policy=policy)
        original = os.fstat
        target_identity = (target.stat().st_dev, target.stat().st_ino)
        for invalid_kind in ("identity", "kind"):
            with self.subTest(invalid_kind=invalid_kind):
                checked = []
                def invalid_status(descriptor):
                    observed = original(descriptor)
                    if (observed.st_dev, observed.st_ino) != target_identity:
                        return observed
                    checked.append(descriptor)
                    return SimpleNamespace(st_dev=observed.st_dev, st_ino=observed.st_ino + (invalid_kind == "identity"), st_mode=stat.S_IFIFO if invalid_kind == "kind" else observed.st_mode, st_size=observed.st_size)
                with patch("os.fstat", side_effect=invalid_status):
                    with self.assertRaises(SelfBuildWorkspaceError):
                        assembler.read_source_file("src/app/main.py", expected_sha256=hashlib.sha256(payload).hexdigest())
                self.assertTrue(checked)
                for descriptor in checked:
                    with self.assertRaises(OSError):
                        original(descriptor)
        self.assertEqual(assembler.read_source_file("src/app/main.py", expected_sha256=hashlib.sha256(payload).hexdigest()), payload)


def _plain_test_functions(module_name, file_name):
    """Module-level no-argument test_ functions, as unittest cases (Source143). Propose accepts this pytest style."""
    module = sys.modules.get(module_name)
    cases = []
    for name, value in sorted(vars(module).items()) if module is not None else ():
        if (inspect.isclass(value) and name.startswith("Test") and value.__module__ == module_name
                and not issubclass(value, unittest.TestCase)):
            methods = sorted(key for key in vars(value) if key.startswith("test_"))
            if methods:  # A plain pytest-style class: unittest never collects it.
                raise ValueError(f"{file_name}: {name}.{methods[0]} is in a class that is not a unittest.TestCase; "
                                 "qualification runs tests with unittest, so subclass unittest.TestCase")
            continue
        if not name.startswith("test_") or not inspect.isfunction(value) or value.__module__ != module_name:
            continue
        if inspect.iscoroutinefunction(value) or inspect.isgeneratorfunction(value):
            # Called by unittest, either one returns without running its body: it would pass untested.
            raise ValueError(f"{file_name}: {name} is "
                             + ("async" if inspect.iscoroutinefunction(value) else "a generator")
                             + "; qualification runs tests with unittest, so write a plain test_ function or a "
                             "unittest.TestCase method")
        required = [parameter.name for parameter in inspect.signature(value).parameters.values()
                    if parameter.default is parameter.empty
                    and parameter.kind not in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD)]
        if required:
            raise ValueError(f"{file_name}: {name} takes arguments ({', '.join(required)[:200]}); qualification runs "
                             "tests with unittest, so pytest fixtures are not available. Write a no-argument test_ "
                             "function or a unittest.TestCase method")
        cases.append(unittest.FunctionTestCase(value, description=f"{module_name}.{name}"))
    return cases


def _candidate_suite(root=Path("/candidate/src/agent_rocko/self_build_tests"), include=None, exclude=()):
    for directory in (root.parent.parent, root.parent, root):
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("candidate regression directory must be a real directory")
    files = []
    total = 0
    with os.scandir(root) as entries:
        for index, entry in enumerate(entries, 1):
            if index > 256:
                raise ValueError("candidate regression directory exceeds entry bound")
            path = root / entry.name
            status = entry.stat(follow_symlinks=False)
            if stat.S_ISLNK(status.st_mode):
                raise ValueError("candidate regression symlinks are forbidden")
            if stat.S_ISDIR(status.st_mode):
                raise ValueError("nested candidate regression directories are unsupported; use direct test_*.py files")
            if not stat.S_ISREG(status.st_mode):
                raise ValueError("candidate regressions must contain only regular files")
            if path.name.startswith("test_") and path.suffix == ".py":
                if not path.stem.isidentifier():
                    raise ValueError("candidate regression filenames must be importable test_*.py module names")
                if status.st_size > 64 * 1024:
                    raise ValueError("candidate regression file exceeds its bound")
                files.append(path)
                total += status.st_size
                # Source164: 30 of 32 were used and every self-build adds one; the 90 s run is the real bound.
                if len(files) > 96 or total > 1024 * 1024:
                    raise ValueError("candidate regressions exceed aggregate bounds")
    if not files:
        raise ValueError("candidate requires a direct src/agent_rocko/self_build_tests/test_*.py regression file")
    suite = unittest.TestSuite()
    for path in sorted(files):
        if (include is not None and path.name not in include) or path.name in exclude:
            continue  # Source164: a file that runs alone isn't loaded here.
        loader = unittest.TestLoader()
        module_suite = loader.discover(str(root), pattern=path.name, top_level_dir=str(root))
        if loader.errors:
            raise ValueError("candidate regression discovery failed for " + path.name + ": " + str(loader.errors)[:2000])
        module_suite.addTests(_plain_test_functions(path.stem, path.name))
        if module_suite.countTestCases() < 1:
            raise ValueError("candidate regression module contributes no tests: " + path.name)
        suite.addTests(module_suite)
    return suite


def _run(suite):
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)
    return {
        "tests": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
        "skipped": len(result.skipped), "unexpected_successes": len(result.unexpectedSuccesses),
        "expected_failures": len(result.expectedFailures),
    }


def _passed(counts, minimum):
    return counts["tests"] >= minimum and all(counts[key] == 0 for key in counts if key != "tests")


def main():
    source = Path("/candidate/src").resolve(strict=True)
    if source != Path("/candidate/src"):
        raise ValueError("candidate src must not redirect outside its mount")
    sys.path.insert(0, str(source))
    import agent_rocko
    locations = list(getattr(agent_rocko, "__path__", ()))
    if not locations or any(not Path(location).resolve(strict=True).is_relative_to(source) for location in locations):
        raise ValueError("agent_rocko did not resolve under /candidate/src")
    if agent_rocko.__file__ is not None and not Path(agent_rocko.__file__).resolve(strict=True).is_relative_to(source):
        raise ValueError("agent_rocko file is outside candidate src")
    alone_names = _alone_names(sys.argv[1:])
    import time
    ran, started = [], time.monotonic()
    alone = _run_alone(alone_names, ran=ran)
    alone_seconds_used = round(time.monotonic() - started, 1)
    global SessionIdentity, SESSION_IDENTITY_SCHEMA_VERSION, ModelRoute, ModelMessage, ModelExecutionResult, ModelExecutionCancelled
    global ModelHarnessRuntime, ModelHarnessRuntimeError, HarnessChatExecutionPaused, IndeterminateModelAttempt
    global HarnessEventStore, session_stream_id, CheckpointAwareContextProjector, ContextCheckpointArtifact
    global project_harness_context, parse_strict_reviewer_verdict
    global SelfBuildEffectPolicy, SelfBuildWorkspaceAssembler, SelfBuildWorkspaceError, SELF_BUILD_SCHEMA_VERSION
    from agent_rocko.contract_spine import SessionIdentity, SESSION_IDENTITY_SCHEMA_VERSION
    from agent_rocko.model_provider import ModelRoute, ModelMessage, ModelExecutionResult, ModelExecutionCancelled
    from agent_rocko.model_harness_runtime import ModelHarnessRuntime, ModelHarnessRuntimeError, HarnessChatExecutionPaused, IndeterminateModelAttempt
    from agent_rocko.harness_event_store import HarnessEventStore, session_stream_id
    from agent_rocko.context_checkpoint import CheckpointAwareContextProjector, ContextCheckpointArtifact
    from agent_rocko.harness_context import project_harness_context
    from agent_rocko.reviewer_contract import parse_strict_reviewer_verdict
    from agent_rocko.self_build_workspace import SelfBuildEffectPolicy, SelfBuildWorkspaceAssembler, SelfBuildWorkspaceError, SELF_BUILD_SCHEMA_VERSION
    host = _run(unittest.defaultTestLoader.loadTestsFromTestCase(HarnessRegressions))
    together = _run(_candidate_suite(exclude=set(alone_names)))
    candidate = {key: together[key] + alone[key] for key in _COUNT_KEYS}
    passed = _passed(host, EXPECTED_HOST_TESTS) and _passed(candidate, 1)
    print("ROCKO_BEHAVIOR_RESULT=" + json.dumps({"schema_version": 1, "host": host, "candidate": candidate, "alone": ran, "alone_seconds_used": alone_seconds_used, "outcome": "passed" if passed else "failed"}), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(_alone(sys.argv[1:]) if sys.argv[1:2] == ["--only"] else main())

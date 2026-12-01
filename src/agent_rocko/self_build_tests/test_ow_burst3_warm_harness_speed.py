"""Regression tests for Direct-Fix Burst #3 (warmed-up harness speed, OW20, F5, tool friction)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko import cli_job_runner
from agent_rocko import self_build_behavioral_qualification as sb_qual
from agent_rocko import self_build_regression_checks as sb_reg
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import (
    MediatedToolContext,
    MediatedToolDefinition,
)
from agent_rocko.model_provider import (
    MAX_MODEL_RESPONSE_BYTES,
    MAX_STREAM_RESPONSE_BYTES,
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    ModelResponseObservation,
    ModelRoute,
    OpenAICompatibleModelAdapter,
)
from agent_rocko.self_build_workspace import (
    SELF_BUILD_SCHEMA_VERSION,
    SelfBuildCandidatePlan,
    SelfBuildEffectPolicy,
    SelfBuildFileChange,
    SelfBuildSbom,
    SelfBuildWorkspaceAssembler,
    SelfBuildWorkspaceIntegrityError,
)


class _DummyResponse:
    def __init__(self, chunks: list[bytes]):
        self._buf = io.BytesIO(b"".join(chunks))

    def readline(self, limit: int = -1) -> bytes:
        return self._buf.readline(limit)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TestOwBurst3WarmHarnessSpeed(unittest.TestCase):
    def test_burst3_regression_checks_shard_partition_and_parallel_run(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "src" / "agent_rocko" / "self_build_tests"
            root.mkdir(parents=True)
            (root.parent / "__init__.py").write_text("", encoding="utf-8")
            for idx in range(10):
                body = f"# {'x' * (idx * 200)}\ndef test_case_{idx}():\n    assert {idx} >= 0\n"
                (root / f"test_mod_{idx:02d}.py").write_text(body, encoding="utf-8")

            files = sb_reg._candidate_test_files(root)
            self.assertEqual(len(files), 10)
            shards = sb_reg._partition_shards(files, 4)
            self.assertEqual(len(shards), 4)
            self.assertEqual(sorted(name for shard in shards for name in shard), sorted(p.name for p in files))

            with mock.patch.object(sb_reg, "_shard_worker_count", return_value=2):
                counts = sb_reg._run_together(root, exclude=set(), timeout_seconds=30.0)
            self.assertEqual(counts["tests"], 10)
            self.assertEqual(counts["failures"], 0)
            self.assertEqual(counts["errors"], 0)

            # Fail closed when a shard contains a failing test.
            import shutil

            shutil.rmtree(root / "__pycache__", ignore_errors=True)
            sys.modules.pop("test_mod_09", None)
            (root / "test_mod_09.py").write_text("def test_boom():\n    assert False\n", encoding="utf-8")
            with mock.patch.object(sb_reg, "_shard_worker_count", return_value=2):
                bad_counts = sb_reg._run_together(root, exclude=set(), timeout_seconds=30.0)
            self.assertEqual(bad_counts["tests"], 10)
            self.assertEqual(bad_counts["failures"], 1)

            # On POSIX (where sharded child processes run), fail closed when a test forges stdout markers + os._exit(0).
            if os.name == "posix":
                marker = sb_reg.ROCKO_ALONE
                (root / "test_mod_09.py").write_text(
                    "import os\n"
                    "def test_forge():\n"
                    f"    print({marker!r} + '{{\"tests\": 5, \"failures\": 0, \"errors\": 0, \"skipped\": 0, "
                    "\"unexpected_successes\": 0, \"expected_failures\": 0}}', flush=True)\n"
                    "    os._exit(0)\n",
                    encoding="utf-8",
                )
                with mock.patch.object(sb_reg, "_shard_worker_count", return_value=2):
                    forged = sb_reg._run_together(root, exclude=set(), timeout_seconds=30.0)
                self.assertGreaterEqual(forged["errors"], 1)

    def test_burst3_aggregate_limits_updated_for_sharded_qualification(self) -> None:
        self.assertGreaterEqual(sb_qual.AGGREGATE_LIMITS["cpu_quota_us"], 400_000)
        self.assertGreaterEqual(sb_qual.AGGREGATE_LIMITS["memory_bytes"], 1024 * 1024 * 1024)
        self.assertGreaterEqual(sb_qual.AGGREGATE_LIMITS["pids"], 128)

    def test_burst3_workspace_parallel_seal_fast_load_and_closest_paths(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            base = Path(tmp)
            repo = base / "repo"
            (repo / "src" / "agent_rocko").mkdir(parents=True)
            (repo / "src" / "agent_rocko" / "obsolete").mkdir(parents=True)
            # Create 40 files to exercise >=32 parallel inventory and parallel streaming copy+hash.
            for idx in range(38):
                (repo / "src" / "agent_rocko" / f"mod_{idx:02d}.py").write_bytes(
                    f"VALUE = {idx}\n".encode("utf-8")
                )
            prod_path = repo / "src" / "agent_rocko" / "production_self_build.py"
            prod_orig = b"MODE = 'old'\n"
            prod_path.write_bytes(prod_orig)
            del_path = repo / "src" / "agent_rocko" / "obsolete" / "old_helper.py"
            del_orig = b"GONE = True\n"
            del_path.write_bytes(del_orig)

            policy = SelfBuildEffectPolicy(
                SELF_BUILD_SCHEMA_VERSION,
                "policy-burst3",
                ("src",),
                ("artifact.write", "candidate.read", "candidate.write"),
                (),
                False,
                200,
                4 * 1024 * 1024,
                256 * 1024,
            )
            assembler = SelfBuildWorkspaceAssembler(repo, base / "state", policy=policy)
            snap = assembler.inspect_base()
            self.assertEqual(snap.file_count, 40)

            prod_new = b"MODE = 'new'\n"
            added_new = b"ADDED = 1\n"
            plan = SelfBuildCandidatePlan(
                SELF_BUILD_SCHEMA_VERSION,
                "candidate-burst3-01",
                "op-burst3-01",
                "proposer-1",
                "build-base",
                snap.tree_sha256,
                policy.sha256(),
                "a" * 64,
                "b" * 64,
                (
                    SelfBuildFileChange(
                        "replace",
                        "src/agent_rocko/production_self_build.py",
                        _sha(prod_orig),
                        _sha(prod_new),
                        len(prod_new),
                    ),
                    SelfBuildFileChange(
                        "add",
                        "src/agent_rocko/new_feature.py",
                        None,
                        _sha(added_new),
                        len(added_new),
                    ),
                    SelfBuildFileChange(
                        "delete",
                        "src/agent_rocko/obsolete/old_helper.py",
                        _sha(del_orig),
                        None,
                        0,
                    ),
                ),
                ("check-python-static",),
                1_000_000_000,
            )
            sbom = SelfBuildSbom(SELF_BUILD_SCHEMA_VERSION, "sbom-burst3", "b" * 64, ())
            build = assembler.assemble_and_seal(
                plan,
                content_by_path={
                    "src/agent_rocko/production_self_build.py": prod_new,
                    "src/agent_rocko/new_feature.py": added_new,
                },
                sbom=sbom,
                sealed_at_ns=2_000_000_000,
            )
            # Zero leftover duplicate workspace/ directory inside candidates/<token>/.
            cand_dirs = [p for p in assembler.candidate_root.iterdir() if p.is_dir()]
            self.assertEqual(len(cand_dirs), 1)
            self.assertFalse((cand_dirs[0] / "workspace").exists())
            self.assertFalse((Path(build.immutable_path) / "src" / "agent_rocko" / "obsolete").exists())
            self.assertEqual(assembler.verify_build(build), build.tree)

            # Fast load_candidate(verify_tree=False) skips full-tree verify_build but still verifies single files.
            with mock.patch.object(assembler, "verify_build", side_effect=AssertionError("should not rehash whole tree")):
                fast_build = assembler.load_candidate("candidate-burst3-01", verify_tree=False)
            self.assertEqual(fast_build, build)
            self.assertEqual(
                assembler.read_candidate_file(fast_build, "src/agent_rocko/production_self_build.py"),
                prod_new,
            )

            # Closest-file suggestion on slightly wrong module name (still preserves repository-relative wording).
            with self.assertRaises(ValueError) as missed:
                assembler.read_candidate_file(fast_build, "src/agent_rocko/self_build_promotion.py")
            msg = str(missed.exception)
            self.assertIn("outside the sealed candidate manifest; paths are repository-relative", msg)
            self.assertIn("src/agent_rocko/production_self_build.py", msg)

            # Fast load rejects a receipt tampered together with a context file (manifest/tree hash check).
            receipt_path = cand_dirs[0] / "candidate-build.json"
            original_receipt = receipt_path.read_bytes()
            try:
                tampered_doc = json.loads(original_receipt.decode("utf-8"))
                for row in tampered_doc["tree"]["files"]:
                    if row["path"] == "src/agent_rocko/mod_00.py":
                        row["sha256"] = "0" * 64
                receipt_path.write_bytes(json.dumps(tampered_doc).encode("utf-8"))
                with self.assertRaises(SelfBuildWorkspaceIntegrityError):
                    assembler.load_candidate("candidate-burst3-01", verify_tree=False)
            finally:
                receipt_path.write_bytes(original_receipt)

            # Fast load still fails closed if source boundary grew.
            assembler.policy = SelfBuildEffectPolicy(
                SELF_BUILD_SCHEMA_VERSION,
                "policy-burst3-grown",
                ("src", "contracts/missing.json"),
                ("artifact.write", "candidate.read", "candidate.write"),
                (),
                False,
                200,
                4 * 1024 * 1024,
                256 * 1024,
            )
            with self.assertRaises(SelfBuildWorkspaceIntegrityError) as grown:
                assembler.load_candidate("candidate-burst3-01", verify_tree=False)
            self.assertIn(
                "this candidate was sealed before the self-build source boundary included contracts/missing.json",
                str(grown.exception),
            )

            # Deleting the last file under a declared source directory preserves the declared directory itself.
            (repo / "extras").mkdir()
            only_extra = repo / "extras" / "sole.txt"
            only_extra_bytes = b"only\n"
            only_extra.write_bytes(only_extra_bytes)
            extra_policy = SelfBuildEffectPolicy(
                SELF_BUILD_SCHEMA_VERSION,
                "policy-burst3-extra",
                ("src", "extras"),
                ("artifact.write", "candidate.read", "candidate.write"),
                (),
                False,
                200,
                4 * 1024 * 1024,
                256 * 1024,
            )
            extra_asm = SelfBuildWorkspaceAssembler(repo, base / "state-extra", policy=extra_policy)
            extra_snap = extra_asm.inspect_base()
            extra_plan = SelfBuildCandidatePlan(
                SELF_BUILD_SCHEMA_VERSION,
                "candidate-burst3-delete-last",
                "op-burst3-delete-last",
                "proposer-1",
                "build-base",
                extra_snap.tree_sha256,
                extra_policy.sha256(),
                "a" * 64,
                "b" * 64,
                (
                    SelfBuildFileChange(
                        "delete",
                        "extras/sole.txt",
                        _sha(only_extra_bytes),
                        None,
                        0,
                    ),
                ),
                ("check-python-static",),
                1_000_000_000,
            )
            extra_build = extra_asm.assemble_and_seal(
                extra_plan,
                content_by_path={},
                sbom=SelfBuildSbom(SELF_BUILD_SCHEMA_VERSION, "sbom-burst3", "b" * 64, ()),
                sealed_at_ns=2_000_000_000,
            )
            self.assertTrue((Path(extra_build.immutable_path) / "extras").is_dir())
            self.assertEqual(extra_asm.verify_build(extra_build), extra_build.tree)
            # Fast loader also accepts valid candidates with an empty preserved declared source directory.
            self.assertEqual(
                extra_asm.load_candidate("candidate-burst3-delete-last", verify_tree=False),
                extra_build,
            )

    def test_burst3_ow20_sse_stream_allows_long_thinking_above_8mib_within_32mib(self) -> None:
        self.assertGreater(MAX_STREAM_RESPONSE_BYTES, MAX_MODEL_RESPONSE_BYTES)
        # Build ~8.6 MiB of SSE reasoning deltas (>8 MiB old cap, <32 MiB new cap) plus final content.
        frame = (
            b"data: "
            + json.dumps(
                {
                    "id": "chatcmpl-ow20-" + ("0" * 400),
                    "object": "chat.completion.chunk",
                    "created": 1796100000,
                    "model": "deepseek-reasoner",
                    "choices": [{"index": 0, "delta": {"content": None, "reasoning_content": "step " * 40}, "finish_reason": None}],
                }
            ).encode("utf-8")
            + b"\n\n"
        )
        count = (MAX_MODEL_RESPONSE_BYTES // len(frame)) + 300
        chunks = [frame] * count
        chunks.append(
            b"data: "
            + json.dumps(
                {
                    "id": "chatcmpl-ow20",
                    "choices": [{"index": 0, "delta": {"content": "done"}, "finish_reason": "stop"}],
                }
            ).encode("utf-8")
            + b"\n\n"
        )
        chunks.append(b"data: [DONE]\n\n")
        req = ModelRequest(
            request_id="req-ow20-stream",
            messages=(ModelMessage("user", "think long"),),
            max_output_tokens=1024,
        )
        result = OpenAICompatibleModelAdapter._read_stream(
            _DummyResponse(chunks),
            request=req,
            cancellation=None,
            on_stream_event=None,
            started_monotonic_ns=time.monotonic_ns(),
        )
        self.assertEqual(result["content"], "done")
        self.assertEqual(result["finish_reason"], "stop")
        self.assertGreater(result["reasoning"]["chars"], 1_000_000)

        # ModelResponseObservation accepts stream bytes between 8 MiB and 32 MiB, and rejects >32 MiB.
        obs = ModelResponseObservation(
            request_id="req-ow20-obs",
            finish_reason="length",
            usage=None,
            response_sha256="a" * 64,
            response_bytes=MAX_MODEL_RESPONSE_BYTES + 1024,
            content_chars=4,
        )
        self.assertEqual(obs.response_bytes, MAX_MODEL_RESPONSE_BYTES + 1024)
        with self.assertRaises(ValueError):
            ModelResponseObservation(
                request_id="req-ow20-too-big",
                finish_reason="length",
                usage=None,
                response_sha256="a" * 64,
                response_bytes=MAX_STREAM_RESPONSE_BYTES + 1,
                content_chars=4,
            )

    def test_burst3_tool_schema_normalizes_visible_mcp_and_underscore_aliases_only(self) -> None:
        visible_def = MediatedToolDefinition(
            tool_id="application.self_build.review_file",
            version="1.0.0",
            description="Read a sealed candidate file.",
            category="self_build",
            effect="read_only",
            required_authorities=("tool.invoke",),
            required_skill_ids=(),
            argument_schema={"type": "object", "properties": {}, "required": [], "additionalProperties": False},
            approval_required=False,
        )
        hidden_def = MediatedToolDefinition(
            tool_id="application.self_build.propose",
            version="1.0.0",
            description="Propose a self-build.",
            category="self_build",
            effect="external_effect",
            required_authorities=("self_build.propose",),
            required_skill_ids=(),
            argument_schema={"type": "object", "properties": {}, "required": [], "additionalProperties": False},
            approval_required=True,
        )

        class _StubCatalog:
            def register_into(self, reg) -> None:
                reg.register(visible_def, lambda _c, _a: {})
                reg.register(hidden_def, lambda _c, _a: {})

        registry = default_mediated_tool_registry(
            application_tool_catalog=_StubCatalog(),
            include_model_discovery=True,
            discovery_version=124,
        )

        policy = default_harness_routing_policy()
        route = ModelRoute(provider_id="test.reviewer", endpoint="http://127.0.0.1:18080/v1", model="fixture")
        binding = policy.bind(
            "operation.repository-analysis.reviewer",
            route,
            core_system_prompt="Review sealed candidate.",
        )
        ctx = MediatedToolContext(
            workspace_root=Path.cwd(),
            operation_id="op-alias",
            workload_id="wl-alias",
            invocation_id="inv-alias",
            lease_id="lease-alias",
            fencing_token=1,
            started_at_ns=1_000_000,
            routing_binding=binding,
        )
        schema_version = next(
            row["version"] for row in registry.manifest(binding)["tools"] if row["tool_id"] == "tool.schema"
        )
        handler = registry.resolve("tool.schema", schema_version).handler

        # Visible tool resolves via dotted, underscored, and mcp__ar__-prefixed aliases.
        for alias in (
            "application.self_build.review_file",
            "application_self_build_review_file",
            "mcp__ar__application_self_build_review_file",
        ):
            out = handler(ctx, {"tool_id": alias})
            self.assertEqual(out["tool"]["tool_id"], "application.self_build.review_file")

        # Hidden or unknown tools fail identically with LookupError regardless of alias form.
        for forbidden in (
            "application.self_build.propose",
            "application_self_build_propose",
            "mcp__ar__application_self_build_propose",
            "mcp__ar__nonexistent_tool",
        ):
            with self.assertRaises(LookupError):
                handler(ctx, {"tool_id": forbidden})

    def test_burst3_f5_cli_job_runner_resolves_activated_release_for_managed_non_sdk(self) -> None:
        from contextlib import contextmanager
        from agent_rocko import native_cli_runtime

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            copy = root / "copy"
            copy.mkdir()
            job_root = root / "job"
            job_root.mkdir()
            activated = root / "releases" / "bin" / "grok"
            activated.parent.mkdir(parents=True)
            activated.write_text("#!/bin/sh\n", encoding="utf-8")

            seen: dict[str, object] = {}

            class _FakeStore:
                def __init__(self, state_root):
                    seen["state_root"] = state_root

                @contextmanager
                def execution(self, name, fallback):
                    seen["exec_args"] = (name, fallback)
                    yield str(activated)

            class _StopHere(RuntimeError):
                pass

            class _FakeSandbox:
                @staticmethod
                def available() -> bool:
                    return True

                def __init__(self, **kwargs):
                    seen["program_paths"] = kwargs["program_paths"]
                    raise _StopHere("stop after release resolution")

            adapter = types.SimpleNamespace(
                provider_name="grok",
                process_group_recovery_supported=True,
                login_environment_name=None,
                environment={},
                executable="/usr/local/bin/grok",
                managed_cli_state_root=root / "cli-state",
            )
            with (
                mock.patch.object(native_cli_runtime, "NativeCliRuntimeStore", _FakeStore),
                mock.patch.object(cli_job_runner, "JobSandbox", _FakeSandbox),
                self.assertRaises(_StopHere),
            ):
                cli_job_runner.run_cli_job(
                    adapter,
                    copy=copy,
                    prompt="check",
                    job_root=job_root,
                )
            self.assertEqual(seen["exec_args"], ("cli.grok", "/usr/local/bin/grok"))
            self.assertIn(activated.resolve().parent.parent, seen["program_paths"])


if __name__ == "__main__":
    unittest.main()

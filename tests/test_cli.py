"""Tests for the foundation validation command."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.cli import _build_generic_omni_manager, _load_review_verdict, main
from agent_rocko.bounded_json import DEFAULT_DURABLE_JSON_MAX_BYTES
from agent_rocko.component_packs import QualifiedComponentPackManager
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.private_worker_lifecycle import PrivateWorkerLifecycleAuthority
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.product_registry import (
    DEFAULT_AGENT_ROCKO_PORT,
    DEFAULT_PRODUCT_MANIFEST_PATH,
    ProductManifestValidationError,
    ValidationIssue,
)
from agent_rocko.review_authority import ReviewVerdict
from agent_rocko.repository_vertical_slice import RepositoryVerticalSliceOperation
from agent_rocko.repository_operation_runner import run_repository_operation


# The serve block checks the type of what it is given (artifact store, containment, worker lifecycle, pack manager),
# so its stand-ins are specs of the real classes: isinstance passes, nothing real is built.
def _containment_stand_in():
    return Mock(spec=DistroProcessContainment, active=Mock(return_value=()))


def _pack_manager_class_stand_in():
    # The scoped-release factory requires the real class; the serve block reads these two attributes.
    return Mock(return_value=Mock(spec=QualifiedComponentPackManager,
        python_assembler=Mock(), state_authority=Mock()))


def _native_service_class_stand_in():
    return Mock(**{"from_environment.return_value.install_root": Path("state/native"),
        "from_environment.return_value.catalog": {"components": []}})


# Python 3.11 allows at most 20 statically nested blocks per function, so the serve tests
# enter these four plain patches as one context manager.
@contextlib.contextmanager
def _patched_media_runtimes():
    with (
        patch("agent_rocko.cli.DurableJobDocumentStore"),
        patch("agent_rocko.cli.PrivateWorkerComfyInstanceProvider"),
        patch("agent_rocko.cli.ComfyWorkflowRuntime"),
        patch("agent_rocko.cli.FinishedMediaRuntime"),
    ):
        yield


class CliTests(unittest.TestCase):
    def _verdict(self, checkpoint_path: Path) -> ReviewVerdict:
        state = RepositoryVerticalSliceOperation.reconstruct(checkpoint_path).state
        claim = next(iter(state.path.assignment.claims.values()))
        return ReviewVerdict(
            reviewer_identity="reviewer:independent-1",
            worker_identity=state.path.worker_identity,
            assignment_id=claim.assignment_id,
            verification_receipt_id=state.path.verification.receipt.receipt_id,
            verdict="approved",
            evidence_ids=tuple(state.path.evidence.evidence_records),
        )

    def test_review_verdict_file_is_bounded_and_rejects_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            duplicate = directory / "duplicate.json"
            duplicate.write_text(
                '{"verdict":"approved","verdict":"rejected"}',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "duplicate JSON object key"):
                _load_review_verdict(duplicate)

            oversized = directory / "oversized.json"
            oversized.write_bytes(b"{" + (b" " * DEFAULT_DURABLE_JSON_MAX_BYTES))
            with self.assertRaisesRegex(ValueError, "exceeds max_bytes"):
                _load_review_verdict(oversized)

    def test_generic_omni_manager_joins_one_direct_python_h1_h2_composition(self):
        composition = Mock()
        composition.resource_broker = object()
        composition.state_root = Path("E:/state")
        composition.run_root = Path("E:/run")
        composition.log_root = Path("E:/logs")
        composition.containment = object()
        composition.private_workers = object()
        composition.instance_id = "instance-one"
        composition.operation_log = object()
        manager = object()
        with (
            patch.dict(os.environ, {"AR_CACHE_ROOT": "E:/cache"}),
            patch(
                "agent_rocko.cli.OmniPrivateWorkerManager", return_value=manager
            ) as builder,
        ):
            result = _build_generic_omni_manager(
                composition,
                Path("E:/AgentRocko"),
            )

        self.assertIs(result, manager)
        builder.assert_called_once_with(
            source_root=Path("E:/AgentRocko"),
            state_root=Path("E:/state"),
            cache_root=Path("E:/cache"),
            run_root=Path("E:/run"),
            log_root=Path("E:/logs"),
            containment=composition.containment,
            worker_lifecycle=composition.private_workers,
            resource_broker=composition.resource_broker,
            resource_owner_instance_id="instance-one",
            python_executable=sys.executable,
            operation_log=composition.operation_log,
        )

        composition.resource_broker = None
        with patch("agent_rocko.cli.OmniPrivateWorkerManager") as disabled:
            self.assertIsNone(
                _build_generic_omni_manager(
                    composition,
                    Path("E:/AgentRocko"),
                )
            )
        disabled.assert_not_called()

    def test_resume_resumable_checkpoint_uses_repository_runner(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            checkpoint_path = Path(temporary_directory) / "checkpoint.json"
            with self.assertRaises(InterruptedError):
                run_repository_operation(
                    checkpoint_path,
                    interrupt_after="independent_review",
                    allow_synthetic_demo=True,
                )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = main(
                    ["operation", "resume", "--checkpoint", str(checkpoint_path)]
                )
            self.assertEqual(result, 0)
            self.assertEqual(json.loads(output.getvalue())["status"], "completed")

    def test_resume_completed_checkpoint_fails_closed(self):
        """Completed checkpoint returns nonzero without changing checkpoint bytes."""
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            checkpoint_path = directory / "checkpoint.json"
            run_repository_operation(checkpoint_path, allow_synthetic_demo=True)
            original_content = checkpoint_path.read_text(encoding="utf-8")
            original_hash = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
            output = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(stderr):
                result = main(
                    ["operation", "resume", "--checkpoint", str(checkpoint_path)]
                )
            self.assertNotEqual(result, 0)
            self.assertIn("cannot resume completed", stderr.getvalue())
            final_content = checkpoint_path.read_text(encoding="utf-8")
            final_hash = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
            self.assertEqual(original_content, final_content)
            self.assertEqual(original_hash, final_hash)

    def test_resume_review_blocked_requires_verdict(self):
        """Repository review checkpoint fails closed, then accepts inline review."""
        with tempfile.TemporaryDirectory() as temporary_directory:
            checkpoint_path = Path(temporary_directory) / "checkpoint.json"
            with self.assertRaises(InterruptedError):
                run_repository_operation(
                    checkpoint_path,
                    interrupt_after="verification",
                    allow_synthetic_demo=True,
                )
            original_content = checkpoint_path.read_text(encoding="utf-8")
            original_hash = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
            output = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(stderr):
                result = main(
                    ["operation", "resume", "--checkpoint", str(checkpoint_path)]
                )
            self.assertNotEqual(result, 0)
            self.assertIn("review verdict is required", stderr.getvalue())
            final_content = checkpoint_path.read_text(encoding="utf-8")
            final_hash = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
            self.assertEqual(original_content, final_content)
            self.assertEqual(original_hash, final_hash)

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = main(
                    [
                        "operation",
                        "resume",
                        "--checkpoint",
                        str(checkpoint_path),
                        "--review-verdict",
                        json.dumps(self._verdict(checkpoint_path).as_dict()),
                    ]
                )
            self.assertEqual(result, 0)
            self.assertEqual(json.loads(output.getvalue())["status"], "completed")

    def test_resume_worker_result_checkpoint_accepts_inline_verdict(self):
        """A real worker-result interruption resumes to completed through the CLI."""
        with tempfile.TemporaryDirectory() as temporary_directory:
            checkpoint_path = Path(temporary_directory) / "checkpoint.json"
            with self.assertRaises(InterruptedError):
                run_repository_operation(
                    checkpoint_path,
                    interrupt_after="worker_result",
                    allow_synthetic_demo=True,
                )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = main(
                    [
                        "operation",
                        "resume",
                        "--checkpoint",
                        str(checkpoint_path),
                        "--allow-synthetic-demo",
                    ]
                )
            self.assertEqual(result, 0)
            self.assertEqual(json.loads(output.getvalue())["status"], "completed")

    def test_operation_run_remains_backward_compatible(self):
        with patch(
            "agent_rocko.cli.run_repository_operation",
            return_value={"status": "completed"},
        ) as run:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = main(["operation", "run", "--checkpoint", "checkpoint.json"])
        self.assertEqual(result, 0)
        run.assert_called_once()

    def test_validate_returns_zero_for_default_product_manifest(self):
        output = io.StringIO()
        with patch("agent_rocko.cli.load_product_manifest") as load_manifest:
            with contextlib.redirect_stdout(output):
                result = main(["validate"])
        load_manifest.assert_called_once_with(DEFAULT_PRODUCT_MANIFEST_PATH)
        self.assertEqual(result, 0)
        self.assertIn("product manifest valid", output.getvalue())

    def test_product_validate_uses_default_manifest(self):
        output = io.StringIO()
        with patch("agent_rocko.cli.load_product_manifest") as load_manifest:
            with contextlib.redirect_stdout(output):
                result = main(["product", "validate"])
        load_manifest.assert_called_once_with(DEFAULT_PRODUCT_MANIFEST_PATH)
        self.assertEqual(result, 0)
        self.assertIn("product manifest valid", output.getvalue())

    def test_foundation_validate_is_a_compatibility_alias(self):
        with patch("agent_rocko.cli.load_product_manifest") as load_manifest:
            result = main(["foundation", "validate"])
        self.assertEqual(result, 0)
        load_manifest.assert_called_once_with(DEFAULT_PRODUCT_MANIFEST_PATH)

    def test_module_entrypoint_uses_same_main_function(self):
        from agent_rocko.__main__ import main as module_main

        self.assertIs(module_main, main)

    def test_module_entrypoint_returns_nonzero_for_invalid_input(self):
        repository_root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "agent_rocko",
                "foundation",
                "validate",
                "/tmp/missing-agent-rocko-product.json",
            ],
            cwd=repository_root,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("product manifest not found", result.stderr)

    def test_ui_serve_reconstructs_checkpoint_and_owns_server_lifecycle(self):
        server = Mock()
        server.server_address = ("127.0.0.1", 43123)
        output = io.StringIO()
        with (
            patch(
                "agent_rocko.cli.make_server_from_checkpoint", return_value=server
            ) as make_server,
            contextlib.redirect_stdout(output),
        ):
            result = main(
                [
                    "ui",
                    "serve",
                    "--checkpoint",
                    "repository.json",
                    "--port",
                    "0",
                ]
            )

        self.assertEqual(result, 0)
        make_server.assert_called_once_with(
            Path("repository.json"), host="127.0.0.1", port=0
        )
        server.serve_forever.assert_called_once_with()
        server.server_close.assert_called_once_with()
        self.assertIn("http://127.0.0.1:43123", output.getvalue())

    def test_ui_serve_rejects_invalid_port_before_checkpoint_read(self):
        stderr = io.StringIO()
        with patch("agent_rocko.cli.make_server_from_checkpoint") as make_server:
            with contextlib.redirect_stderr(stderr):
                result = main(
                    [
                        "ui",
                        "serve",
                        "--checkpoint",
                        "repository.json",
                        "--port",
                        "65536",
                    ]
                )

        self.assertNotEqual(result, 0)
        make_server.assert_not_called()
        self.assertIn("port must be between", stderr.getvalue())

    def test_ui_serve_defaults_to_the_agent_rocko_port(self):
        server = Mock()
        server.server_address = ("127.0.0.1", DEFAULT_AGENT_ROCKO_PORT)
        with patch(
            "agent_rocko.cli.make_server_from_checkpoint", return_value=server
        ) as make_server:
            result = main(["ui", "serve", "--checkpoint", "repository.json"])
        self.assertEqual(result, 0)
        make_server.assert_called_once_with(
            Path("repository.json"),
            host="127.0.0.1",
            port=DEFAULT_AGENT_ROCKO_PORT,
        )

    def _isolated_serve_state(self):
        """Serve builds real stores under relative paths ("state", "logs", "cache"): run it inside a scratch folder."""
        scratch = tempfile.TemporaryDirectory(prefix="ar-serve-cwd-", ignore_cleanup_errors=True)
        self.addCleanup(scratch.cleanup)
        previous = os.getcwd()
        os.chdir(scratch.name)
        self.addCleanup(os.chdir, previous)
        root = Path(scratch.name)
        environment = patch.dict(os.environ, {
            "AR_STATE_ROOT": str(root / "state"), "AR_LOG_ROOT": str(root / "logs"),
            "AR_CACHE_ROOT": str(root / "cache"),
        })
        environment.start()
        self.addCleanup(environment.stop)

    def test_top_level_serve_is_the_canonical_ingress_command(self):
        self._isolated_serve_state()
        # Model the installed Linux source layout separately from the test checkout.
        installed_source = Path.cwd() / "installed-source"
        (installed_source / "src/agent_rocko").mkdir(parents=True)
        (installed_source / "config/product").mkdir(parents=True)
        (installed_source / "config/product/agent-rocko.json").touch()
        for key in ("AR_SOURCE_ROOT", "AR_INSTALLED_SOURCE", "AR_HARNESS_REPOSITORY_ROOT", "AR_ENABLE_MODEL_HARNESS"):
            os.environ.pop(key, None)  # Restored by _isolated_serve_state.
        server = Mock()
        server.server_address = ("127.0.0.1", DEFAULT_AGENT_ROCKO_PORT)
        vme_runtime = Mock()
        from agent_rocko.operation_debug_log import OperationDebugLog
        composition = Mock(operation_log=Mock(spec=OperationDebugLog, log_root=Path("logs")), containment=_containment_stand_in())
        composition.state_root = Path("state")
        composition.log_root = Path("logs")
        composition.instance_id = "instance-test"
        composition.resource_broker = None
        composition.resource_configuration = None
        # The runtime supervisor requires the workers' lifecycle authority to share the composition's containment.
        composition.private_workers = Mock(spec=PrivateWorkerLifecycleAuthority, containment=composition.containment)
        composition.private_workers.list.return_value = ()
        product_store = Mock(spec=ProductArtifactStore)
        application_services = Mock()
        ingress_authority = Mock()
        product_state_projection_builder = Mock()
        orchestrator_state_provider_builder = Mock()
        optional_component_state_provider_builder = Mock()
        private_worker_state_provider_builder = Mock()
        global_resource_state_provider_builder = Mock()
        vme_project_state_provider_builder = Mock()
        self_build_state_provider_builder = Mock()
        observability_state_provider_builder = Mock()
        model_route_state_provider_builder = Mock()
        settings_authority_builder = Mock()
        settings_bindings_builder = Mock(return_value=())
        canvas_authority_builder = Mock()
        canvas_bindings_builder = Mock(return_value=())
        vme_render_runtime_builder = Mock()
        vme_render_shutdown_builder = Mock()
        output = io.StringIO()
        with (
            patch("agent_rocko.product_source.DEFAULT_INSTALLED_SOURCE_ROOT", installed_source),
            patch.dict(os.environ, AR_ENABLE_GLOBAL_RESOURCE_BROKER="0"),
            patch(
                "agent_rocko.cli.make_server_from_checkpoint", return_value=server
            ) as make_server,
            patch(
                "agent_rocko.cli.AgentRockoVmeProjectStore.from_environment",
                return_value=vme_runtime,
            ),
            patch(
                "agent_rocko.cli.DistroRuntimeComposition.from_environment",
                return_value=composition,
            ),
            patch(
                "agent_rocko.cli.build_core_product_application_services",
                return_value=application_services,
            ),
            patch("agent_rocko.cli.ProductArtifactStore", return_value=product_store),
            patch("agent_rocko.cli.VmeApplicationAuthority"),
            patch(
                "agent_rocko.cli.build_vme_application_service_bindings",
                return_value=(Mock(capability_id="vme.timeline"),),
            ),
            _patched_media_runtimes(),
            patch(
                "agent_rocko.cli.build_finished_media_application_service_bindings",
                return_value=(Mock(capability_id="media.finish"),),
            ),
            patch(
                "agent_rocko.cli.build_tts_application_service_bindings",
                return_value=(
                    Mock(capability_id="tts.synthesize"),
                    Mock(capability_id="tts.transcribe"),
                    Mock(capability_id="tts.manage"),
                ),
            ),
            patch(
                "agent_rocko.cli.build_comfy_application_service_bindings",
                return_value=(Mock(capability_id="comfy.workflows"),),
            ) as comfy_bindings_builder,
            patch(
                "agent_rocko.cli.build_omni_management_application_service_binding",
                return_value=Mock(),
            ) as omni_management_builder,
            patch(
                "agent_rocko.cli.build_omni_generation_application_service_binding",
                return_value=Mock(capability_id="omni.generate"),
            ),
            patch.multiple(
                "agent_rocko.cli",
                open_observability_authority=Mock(),
                ComfyWorkflowCatalog=Mock(),
                default_resource_counter_source=Mock(),
                load_first_party_ui_owner=Mock(return_value="first-party-ui:owner-" + "a" * 32),
                record_product_observability_collector_states=Mock(),
                build_observability_application_service_bindings=Mock(return_value=()),
                build_log_application_service_binding=Mock(return_value=Mock()),
                NativeComponentProductService=_native_service_class_stand_in(),
                NativeCliStartupUpdates=Mock(),
                QualifiedComponentPackManager=_pack_manager_class_stand_in(),
                QualifiedPackCacheProvider=Mock(),
                load_component_pack_locks=Mock(return_value={}),
                InferenceTeamAdoptionAuthority=Mock(),
                build_component_application_service_bindings=Mock(return_value=()),
                application_service_cancel_adapter=Mock(return_value=Mock()),
                build_control_application_service_bindings=Mock(return_value=()),
                DurableControlReceiptStore=Mock(),
                SettingsAuthority=settings_authority_builder,
                build_settings_application_service_bindings=settings_bindings_builder,
                open_canvas_authority=canvas_authority_builder,
                build_canvas_application_service_bindings=canvas_bindings_builder,
                BrowserControlRuntime=Mock(),
                BrowserControlShutdownParticipant=Mock(),
                build_browser_control_application_service_binding=Mock(
                    return_value=Mock()
                ),
                VmeProjectRenderRuntime=vme_render_runtime_builder,
                VmeRenderShutdownParticipant=vme_render_shutdown_builder,
                build_vme_render_application_service_binding=Mock(return_value=Mock()),
                VmeBeatAnalysisRuntime=Mock(),
                VmeBeatShutdownParticipant=Mock(),
                build_vme_beat_analysis_application_service_binding=Mock(
                    return_value=Mock()
                ),
                build_vme_transcription_application_service_binding=Mock(
                    return_value=Mock(capability_id="vme.transcription")
                ),
                OrchestratorFabric=Mock(),
                build_orchestrator_application_service_bindings=Mock(return_value=()),
                BoundedScheduleDispatchService=Mock(),
                ScheduleDispatchShutdownParticipant=Mock(),
                VmeAudioGenerationRuntime=Mock(),
                build_vme_audio_application_service_binding=Mock(return_value=Mock()),
                MediaAudioRuntime=Mock(),
                build_media_audio_application_service_binding=Mock(return_value=Mock()),
                ProductStateProjection=product_state_projection_builder,
                ProductOperationDirectoryStateProvider=Mock(),
                ProductArtifactStoreStateProvider=Mock(),
                OrchestratorGraphStateProvider=orchestrator_state_provider_builder,
                OptionalComponentStateProvider=optional_component_state_provider_builder,
                PrivateWorkerStateProvider=private_worker_state_provider_builder,
                GlobalResourceStateProvider=global_resource_state_provider_builder,
                VmeProjectInventoryStateProvider=vme_project_state_provider_builder,
                SelfBuildStatusStateProvider=self_build_state_provider_builder,
                ObservabilityTelemetryStateProvider=observability_state_provider_builder,
                ModelRouteStateProvider=model_route_state_provider_builder,
                WorkspaceExperimentAuthority=Mock(),
                build_workspace_experiment_application_service_bindings=Mock(
                    return_value=()
                ),
                ReviewedGitPublicationAuthority=Mock(),
                build_git_publication_application_service_bindings=Mock(
                    return_value=()
                ),
                build_published_skill_route_application_service_bindings=Mock(
                    return_value=()
                ),
            ),
            patch(
                "agent_rocko.cli.RemoteIngressAuthority",
                return_value=ingress_authority,
            ),
            contextlib.redirect_stdout(output),
        ):
            result = main(["serve", "--checkpoint", "repository.json"])
        self.assertEqual(result, 0)
        # Before the first selection the server already shares the empty runtime with its services.
        self.assertIsNone(make_server.call_args.kwargs["harness_runtime"].worker)
        make_server.assert_called_once_with(
            Path("repository.json"),
            host="127.0.0.1",
            port=DEFAULT_AGENT_ROCKO_PORT,
            shutdown_callback=make_server.call_args.kwargs["shutdown_callback"],
            vme_runtime=vme_runtime,
            application_services=application_services,
            artifact_store=product_store,
            harness_runtime=make_server.call_args.kwargs["harness_runtime"],
            harness_repository_root=installed_source,
            remote_ingress_authority=ingress_authority,
            remote_ingress_policy=make_server.call_args.kwargs["remote_ingress_policy"],
            ui_owner_principal_id="first-party-ui:owner-" + "a" * 32,
            ui_session_audit_sink=make_server.call_args.kwargs["ui_session_audit_sink"],
            tls_context=None,
            connector_oauth_callback=make_server.call_args.kwargs["connector_oauth_callback"],
            rocko_apps_host=make_server.call_args.kwargs["rocko_apps_host"],
            tts_runtime=make_server.call_args.kwargs["tts_runtime"],
            omni_runtime=make_server.call_args.kwargs["tts_runtime"],
        )
        self.assertTrue(callable(make_server.call_args.kwargs["connector_oauth_callback"]))
        composition.shutdown_with_retry.assert_called_once()
        vme_render_shutdown_builder.assert_called_once_with(
            vme_render_runtime_builder.return_value
        )
        self.assertIn(
            vme_render_shutdown_builder.return_value,
            composition.shutdown_with_retry.call_args.args[0],
        )
        self.assertIn("catalog", comfy_bindings_builder.call_args.kwargs)
        settings_authority_builder.assert_called_once_with(Path("state"))
        settings_bindings_builder.assert_called_once()
        canvas_authority_builder.assert_called_once()
        assert canvas_authority_builder.call_args.args[0] == Path(
            "state/canvases/canvases.sqlite3"
        )
        canvas_bindings_builder.assert_called_once()
        self.assertEqual(
            canvas_bindings_builder.call_args.args,
            (canvas_authority_builder.return_value,),
        )
        # The canvas bindings also take the workspace authority, the orchestrator fabric and the preview runtime.
        self.assertEqual(
            set(canvas_bindings_builder.call_args.kwargs),
            {"workspace", "fabric", "previews"},
        )
        product_state_projection_builder.assert_called_once()
        self.assertEqual(
            product_state_projection_builder.call_args.kwargs["supplemental_providers"],
            (
                orchestrator_state_provider_builder.return_value,
                optional_component_state_provider_builder.return_value,
                private_worker_state_provider_builder.return_value,
                global_resource_state_provider_builder.return_value,
                vme_project_state_provider_builder.return_value,
                self_build_state_provider_builder.return_value,
                observability_state_provider_builder.return_value,
                model_route_state_provider_builder.return_value,
            ),
        )
        self.assertTrue(
            callable(
                product_state_projection_builder.call_args.kwargs[
                    "provider_failure_sink"
                ]
            )
        )
        private_error = "PRIVATE prompt /workspace/secret token-without-label"
        product_state_projection_builder.call_args.kwargs["provider_failure_sink"](
            "private-workers", RuntimeError(private_error), 123
        )
        emitted = composition.operation_log.emit.call_args.kwargs
        self.assertNotIn(private_error, str(emitted))
        self.assertEqual(
            emitted["details"]["exception_message_sha256"],
            hashlib.sha256(private_error.encode("utf-8")).hexdigest(),
        )
        self.assertEqual(
            emitted["details"]["exception_message_bytes"],
            len(private_error.encode("utf-8")),
        )
        self.assertIn("Agent Rocko ingress", output.getvalue())
        self.assertIsNone(omni_management_builder.call_args.kwargs["generic_manager"])

    def test_top_level_serve_wires_explicitly_enabled_model_harness(self):
        self._check_serve_model_harness_resources(None)

    def test_top_level_serve_gives_offline_builds_host_resources_only(self):
        from agent_rocko.resource_contracts import ResourceVector
        worker = ResourceVector(500, 512 * 1024 * 1024, 1, 32000, 16000,
            {'gpu': 100}, 1000, 1000, {'openai.codex-cli': 1})
        self._check_serve_model_harness_resources(worker)

    def _check_serve_model_harness_resources(self, worker):
        self._isolated_serve_state()
        fleet = Mock()
        fleet.reconcile.return_value = dict(failed_instance_ids=[],
            adopted_instance_ids=[], cleaned_instance_ids=[])
        server = Mock()
        server.server_address = ("127.0.0.1", DEFAULT_AGENT_ROCKO_PORT)
        vme_runtime = Mock()
        harness_runtime = Mock()
        bootstrap = Mock(
            runtime=harness_runtime,
            repository_root=Path("E:/AgentRocko"),
        )
        route_resolver = Mock()
        route_resolver_builder = Mock(return_value=route_resolver)
        orchestrator_fabric_builder = Mock()
        if worker is not None:
            # This wiring regression ends at the fabric boundary; no product
            # runtime needs to be started to inspect its actual resource input.
            orchestrator_fabric_builder.side_effect = RuntimeError('fixture: fabric arguments captured')
        harness_runtime.stop_active.return_value = 0
        from agent_rocko.operation_debug_log import OperationDebugLog
        composition = Mock(operation_log=Mock(spec=OperationDebugLog, log_root=Path("logs")), containment=_containment_stand_in())
        composition.state_root = Path("state")
        composition.log_root = Path("logs")
        composition.instance_id = "instance-test"
        composition.resource_broker = None
        composition.resource_configuration = None
        if worker is not None:
            from agent_rocko.global_resource_broker import GlobalResourceBroker
            from agent_rocko.operation_debug_log import OperationDebugLog
            from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
            # ignore_cleanup_errors: a store opened by serve before the fixture's deliberate failure keeps a lock file open on Windows.
            temporary = tempfile.TemporaryDirectory(prefix='ar-serve-resources-', ignore_cleanup_errors=True)
            self.addCleanup(temporary.cleanup)
            composition.state_root = Path(temporary.name)
            composition.containment = _containment_stand_in()
            composition.log_root = composition.state_root / 'logs'
            composition.operation_log = OperationDebugLog(composition.log_root)
            zero = ResourceVector(0, 0, 0, 0, 0, {})
            composition.resource_broker = GlobalResourceBroker(
                composition.state_root / 'resources.sqlite3', ResourceBudget(worker, zero, zero))
            composition.resource_configuration = Mock(
                phase_resources={'worker': worker}, activity_resources={})
        composition.private_workers = Mock(spec=PrivateWorkerLifecycleAuthority, containment=composition.containment)
        composition.private_workers.list.return_value = ()
        product_store = Mock(spec=ProductArtifactStore)

        def shutdown_participants(participants, *, started_at_ns):
            del started_at_ns
            for participant in participants:
                participant.stop()
            receipt = Mock()
            receipt.as_dict.return_value = {"status": "completed"}
            return receipt

        composition.shutdown_with_retry.side_effect = shutdown_participants
        with (
            patch(
                "agent_rocko.cli.make_server_from_checkpoint", return_value=server
            ) as make_server,
            patch(
                "agent_rocko.cli.AgentRockoVmeProjectStore.from_environment",
                return_value=vme_runtime,
            ),
            patch("agent_rocko.cli.model_harness_enabled", return_value=True),
            patch(
                "agent_rocko.cli.model_harness_from_environment",
                return_value=bootstrap,
            ) as harness_from_environment,
            patch(
                "agent_rocko.cli.DistroRuntimeComposition.from_environment",
                return_value=composition,
            ),
            patch("agent_rocko.cli.ProductArtifactStore", return_value=product_store),
            patch("agent_rocko.cli.VmeApplicationAuthority"),
            patch(
                "agent_rocko.cli.build_vme_application_service_bindings",
                return_value=(Mock(capability_id="vme.timeline"),),
            ),
            _patched_media_runtimes(),
            patch(
                "agent_rocko.cli.build_finished_media_application_service_bindings",
                return_value=(Mock(capability_id="media.finish"),),
            ),
            patch(
                "agent_rocko.cli.build_tts_application_service_bindings",
                return_value=(
                    Mock(capability_id="tts.synthesize"),
                    Mock(capability_id="tts.transcribe"),
                    Mock(capability_id="tts.manage"),
                ),
            ),
            patch(
                "agent_rocko.cli.build_comfy_application_service_bindings",
                return_value=(Mock(capability_id="comfy.workflows"),),
            ),
            patch(
                "agent_rocko.cli.build_omni_management_application_service_binding",
                return_value=Mock(),
            ),
            patch(
                "agent_rocko.cli.build_omni_generation_application_service_binding",
                return_value=Mock(capability_id="omni.generate"),
            ),
            patch.multiple(
                "agent_rocko.cli",
                open_observability_authority=Mock(),
                ComfyWorkflowCatalog=Mock(),
                default_resource_counter_source=Mock(),
                load_first_party_ui_owner=Mock(return_value="first-party-ui:owner-" + "a" * 32),
                record_product_observability_collector_states=Mock(),
                build_observability_application_service_bindings=Mock(return_value=()),
                build_log_application_service_binding=Mock(return_value=Mock()),
                NativeComponentProductService=_native_service_class_stand_in(),
                NativeCliStartupUpdates=Mock(),
                QualifiedComponentPackManager=_pack_manager_class_stand_in(),
                QualifiedPackCacheProvider=Mock(),
                load_component_pack_locks=Mock(return_value={}),
                build_model_route_execution_resolver=route_resolver_builder,
                InferenceRuntimeResolver=Mock(),
                InferenceModelResolver=Mock(),
                InferenceModelFleetManager=Mock(return_value=fleet),
                InferenceModelFleetShutdownParticipant=Mock(),
                _build_generic_omni_manager=Mock(return_value=None),
                InferenceTeamAdoptionAuthority=Mock(),
                build_component_application_service_bindings=Mock(return_value=()),
                application_service_cancel_adapter=Mock(return_value=Mock()),
                build_control_application_service_bindings=Mock(return_value=()),
                DurableControlReceiptStore=Mock(),
                SettingsAuthority=Mock(),
                build_settings_application_service_bindings=Mock(return_value=()),
                open_canvas_authority=Mock(),
                build_canvas_application_service_bindings=Mock(return_value=()),
                BrowserControlRuntime=Mock(),
                BrowserControlShutdownParticipant=Mock(),
                build_browser_control_application_service_binding=Mock(
                    return_value=Mock()
                ),
                VmeProjectRenderRuntime=Mock(),
                VmeRenderShutdownParticipant=Mock(),
                build_vme_render_application_service_binding=Mock(return_value=Mock()),
                VmeBeatAnalysisRuntime=Mock(),
                VmeBeatShutdownParticipant=Mock(),
                build_vme_beat_analysis_application_service_binding=Mock(
                    return_value=Mock()
                ),
                build_vme_transcription_application_service_binding=Mock(
                    return_value=Mock(capability_id="vme.transcription")
                ),
                OrchestratorFabric=orchestrator_fabric_builder,
                build_orchestrator_application_service_bindings=Mock(return_value=()),
                BoundedScheduleDispatchService=Mock(),
                ScheduleDispatchShutdownParticipant=Mock(),
                VmeAudioGenerationRuntime=Mock(),
                build_vme_audio_application_service_binding=Mock(return_value=Mock()),
                MediaAudioRuntime=Mock(),
                build_media_audio_application_service_binding=Mock(return_value=Mock()),
                ProductStateProjection=Mock(),
                ProductOperationDirectoryStateProvider=Mock(),
                ProductArtifactStoreStateProvider=Mock(),
                OrchestratorGraphStateProvider=Mock(),
                OptionalComponentStateProvider=Mock(),
                PrivateWorkerStateProvider=Mock(),
                GlobalResourceStateProvider=Mock(),
                VmeProjectInventoryStateProvider=Mock(),
                SelfBuildStatusStateProvider=Mock(),
                ObservabilityTelemetryStateProvider=Mock(),
                ModelRouteStateProvider=Mock(),
                WorkspaceExperimentAuthority=Mock(),
                build_workspace_experiment_application_service_bindings=Mock(
                    return_value=()
                ),
                ReviewedGitPublicationAuthority=Mock(),
                build_git_publication_application_service_bindings=Mock(
                    return_value=()
                ),
                build_published_skill_route_application_service_bindings=Mock(
                    return_value=()
                ),
            ),
            patch(
                "agent_rocko.cli.build_core_product_application_services",
                return_value=Mock(),
            ),
            patch(
                "agent_rocko.cli.build_harness_application_service_bindings",
                return_value=(),
            ),
            patch("agent_rocko.cli.RemoteIngressAuthority"),
        ):
            result = main(["serve", "--checkpoint", "repository.json"])

        self.assertEqual(result, 0 if worker is None else 1)
        orchestrator_fabric_builder.assert_called_once()
        qualification = orchestrator_fabric_builder.call_args.kwargs['qualification_resources']
        if worker is None:
            self.assertIsNone(qualification)
        else:
            from agent_rocko.resource_contracts import ResourceVector
            self.assertEqual(qualification, ResourceVector(worker.cpu_millicores,
                worker.ram_bytes, worker.process_slots, worker.io_read_bytes_per_second,
                worker.io_write_bytes_per_second, {}))
            return
        kwargs = make_server.call_args.kwargs
        self.assertEqual(kwargs["ui_owner_principal_id"], "first-party-ui:owner-" + "a" * 32)
        self.assertIs(kwargs["harness_runtime"], harness_runtime)
        self.assertEqual(kwargs["harness_repository_root"], Path("E:/AgentRocko"))
        self.assertTrue(callable(kwargs["shutdown_callback"]))
        route_resolver_builder.assert_called_once_with(bootstrap, None if worker is None else fleet, allow_empty=True)
        self.assertIs(
            orchestrator_fabric_builder.call_args.kwargs[
                "model_route_execution_resolver"
            ],
            route_resolver,
        )
        harness_runtime.stop_active.assert_called_once_with()
        harness_from_environment.assert_called_once_with(
            worker_executor=None,
            containment=composition.containment,
            resource_broker=composition.resource_broker,
            model_observation_sink=harness_from_environment.call_args.kwargs[
                "model_observation_sink"
            ],
            context_observation_sink=harness_from_environment.call_args.kwargs[
                "context_observation_sink"
            ],
        )
        self.assertTrue(
            callable(
                harness_from_environment.call_args.kwargs["model_observation_sink"]
            )
        )

    def test_remote_client_issue_list_and_revoke_are_explicit_and_secret_safe(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            state_root = Path(temporary_directory) / "state"
            with patch.dict(
                "os.environ", {"AR_STATE_ROOT": str(state_root)}, clear=False
            ):
                issued_output = io.StringIO()
                with contextlib.redirect_stdout(issued_output):
                    issued_result = main(
                        [
                            "remote-client",
                            "issue",
                            "--credential-id",
                            "client.one",
                            "--principal-id",
                            "operator-one",
                            "--scope",
                            "capabilities:read",
                        ]
                    )
                issued = json.loads(issued_output.getvalue())
                token = issued["bearer_token"]
                self.assertEqual(issued_result, 0)
                self.assertTrue(token.startswith("ar1.client.one."))

                list_output = io.StringIO()
                with contextlib.redirect_stdout(list_output):
                    list_result = main(["remote-client", "list"])
                listed = json.loads(list_output.getvalue())
                self.assertEqual(list_result, 0)
                self.assertEqual(
                    listed["credentials"][0]["credential_id"], "client.one"
                )
                self.assertNotIn(token, list_output.getvalue())

                revoke_output = io.StringIO()
                with contextlib.redirect_stdout(revoke_output):
                    revoke_result = main(["remote-client", "revoke", "client.one"])
                revoked = json.loads(revoke_output.getvalue())
                self.assertEqual(revoke_result, 0)
                self.assertIsNotNone(revoked["revoked_at_ns"])

    def test_validate_reports_missing_manifest(self):
        stderr = io.StringIO()
        with patch(
            "agent_rocko.cli.load_product_manifest",
            side_effect=FileNotFoundError,
        ):
            with contextlib.redirect_stderr(stderr):
                result = main(["validate"])
        self.assertNotEqual(result, 0)
        self.assertIn("product manifest not found", stderr.getvalue())

    def test_product_validate_reports_missing_manifest(self):
        stderr = io.StringIO()
        missing_path = "/tmp/missing-agent-rocko-product.json"
        with patch(
            "agent_rocko.cli.load_product_manifest",
            side_effect=FileNotFoundError,
        ):
            with contextlib.redirect_stderr(stderr):
                result = main(["product", "validate", missing_path])
        self.assertNotEqual(result, 0)
        self.assertIn(f"product manifest not found: {missing_path}", stderr.getvalue())

    def test_validate_reports_invalid_json(self):
        stderr = io.StringIO()
        with patch(
            "agent_rocko.cli.load_product_manifest",
            side_effect=ValueError("invalid product payload"),
        ):
            with contextlib.redirect_stderr(stderr):
                result = main(["validate"])
        self.assertNotEqual(result, 0)
        self.assertIn("invalid product payload", stderr.getvalue())

    def test_validate_reports_manifest_failure(self):
        error = ProductManifestValidationError(
            [ValidationIssue("$.product", "INVALID", "must be an object")]
        )
        stderr = io.StringIO()
        with patch("agent_rocko.cli.load_product_manifest", side_effect=error):
            with contextlib.redirect_stderr(stderr):
                result = main(["validate"])
        self.assertNotEqual(result, 0)
        self.assertIn("$.product: must be an object", stderr.getvalue())

    def test_product_doctor_projects_bounded_json_without_mutating_source_tree(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            output = io.StringIO()
            with patch.dict(
                "os.environ",
                {
                    "AR_STATE_ROOT": str(root / "state"),
                    "AR_LOG_ROOT": str(root / "logs"),
                },
                clear=False,
            ):
                with contextlib.redirect_stdout(output):
                    result = main(
                        ["product", "doctor", "--mode", "source", "--format", "json"]
                    )
            report = json.loads(output.getvalue())
            self.assertEqual(result, 0)
            self.assertIn(report["status"], {"pass", "warn"})
            self.assertEqual(report["mode"], "source")
            self.assertEqual(len(report["report_sha256"]), 64)
            self.assertFalse((root / "state").exists())
            self.assertFalse((root / "logs").exists())

    def test_product_updates_fresh_state_includes_builtin_cores_and_remains_read_only(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            state_root = root / "state"
            output = io.StringIO()
            with patch.dict(
                "os.environ",
                {
                    "AR_STATE_ROOT": str(state_root),
                    "AR_LOG_ROOT": str(root / "logs"),
                },
                clear=False,
            ):
                with contextlib.redirect_stdout(output):
                    result = main(["product", "updates"])
            plan = json.loads(output.getvalue())
            self.assertEqual(result, 0)
            self.assertEqual(plan["selected_components"], ["omni.core", "tts.core"])
            self.assertTrue(plan["execution_ready"])
            self.assertFalse(
                (state_root / "components" / "installed-state.json").exists()
            )
            self.assertFalse((root / "logs").exists())

    def test_product_updates_selected_projection_remains_read_only(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            state_root = root / "state"
            output = io.StringIO()
            with patch.dict(
                "os.environ",
                {
                    "AR_STATE_ROOT": str(state_root),
                    "AR_LOG_ROOT": str(root / "logs"),
                },
                clear=False,
            ):
                with contextlib.redirect_stdout(output):
                    # cli.codex is an unpinned account agent (pending AR qualification, installed by its own
                    # check), so the H4 planner blocks it; a qualified optional component shows a ready plan.
                    result = main(["product", "updates", "tts.edge"])
            plan = json.loads(output.getvalue())
            self.assertEqual(result, 0)
            self.assertEqual(plan["selected_components"], ["tts.edge"])
            self.assertTrue(plan["execution_ready"])
            self.assertFalse(state_root.exists())

    def test_product_component_plan_is_non_executing_and_exact(self):
        output = io.StringIO()
        service = Mock()
        service.plan.return_value = {
            "schema_version": 1,
            "component_id": "cli.codex",
            "qualified_lock_sha256": "a" * 64,
            "executes_commands": False,
        }
        with patch(
            "agent_rocko.cli.NativeComponentProductService.from_environment",
            return_value=service,
        ):
            with contextlib.redirect_stdout(output):
                result = main(["product", "component", "plan", "cli.codex"])
        self.assertEqual(result, 0)
        self.assertFalse(json.loads(output.getvalue())["executes_commands"])
        service.plan.assert_called_once_with("cli.codex")
        service.install.assert_not_called()

    def test_product_component_install_requires_saved_bundle_and_confirmation(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            plan_path = Path(temporary_directory) / "reviewed-plan.json"
            plan = {
                "schema_version": 1,
                "component_id": "cli.codex",
                "qualified_lock_sha256": "a" * 64,
                "executes_commands": False,
                "reviewed_plan": {"plan_digest": "sha256:" + "b" * 64},
            }
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            service = Mock()
            receipt = Mock()
            receipt.as_dict.return_value = {
                "schema_version": 1,
                "status": "installed",
            }
            service.install.return_value = receipt
            output = io.StringIO()
            with patch(
                "agent_rocko.cli.NativeComponentProductService.from_environment",
                return_value=service,
            ):
                with contextlib.redirect_stdout(output):
                    result = main(
                        [
                            "product",
                            "component",
                            "install",
                            "cli.codex",
                            "--plan",
                            str(plan_path),
                            "--operation-id",
                            "operation-install-1",
                            "--confirm",
                            "--timeout-seconds",
                            "120",
                        ]
                    )
            self.assertEqual(result, 0)
            self.assertEqual(json.loads(output.getvalue())["status"], "installed")
            service.install.assert_called_once_with(
                "cli.codex",
                plan,
                confirmed=True,
                operation_id="operation-install-1",
                timeout_seconds=120,
            )

    def test_product_component_release_plan_and_execution_are_explicit(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            plan_path = Path(temporary_directory) / "reviewed-release.json"
            plan = {
                "schema_version": 1,
                "component_id": "cli.codex",
                "action": "no_changes",
                "plan_digest": "sha256:" + "b" * 64,
                "executes_commands": False,
            }
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            service = Mock()
            service.plan_release.return_value = plan
            receipt = Mock()
            receipt.as_dict.return_value = {
                "schema_version": 1,
                "status": "released",
            }
            service.release.return_value = receipt
            with patch(
                "agent_rocko.cli.NativeComponentProductService.from_environment",
                return_value=service,
            ):
                plan_output = io.StringIO()
                with contextlib.redirect_stdout(plan_output):
                    plan_result = main(
                        ["product", "component", "release-plan", "cli.codex"]
                    )
                release_output = io.StringIO()
                with contextlib.redirect_stdout(release_output):
                    release_result = main(
                        [
                            "product",
                            "component",
                            "release",
                            "cli.codex",
                            "--plan",
                            str(plan_path),
                            "--operation-id",
                            "operation-release-1",
                            "--confirm",
                        ]
                    )
            self.assertEqual(plan_result, 0)
            self.assertFalse(json.loads(plan_output.getvalue())["executes_commands"])
            self.assertEqual(release_result, 0)
            self.assertEqual(
                json.loads(release_output.getvalue())["status"], "released"
            )
            service.plan_release.assert_called_once_with("cli.codex")
            service.release.assert_called_once_with(
                "cli.codex",
                plan,
                confirmed=True,
                operation_id="operation-release-1",
            )

    def test_product_diagnostics_writes_manifested_bundle_to_explicit_path(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            bundle = root / "agent-rocko-diagnostics.zip"
            output = io.StringIO()
            with patch.dict(
                "os.environ",
                {
                    "AR_STATE_ROOT": str(root / "state"),
                    "AR_LOG_ROOT": str(root / "logs"),
                },
                clear=False,
            ):
                with contextlib.redirect_stdout(output):
                    result = main(
                        [
                            "product",
                            "diagnostics",
                            "--mode",
                            "source",
                            "--output",
                            str(bundle),
                        ]
                    )
            receipt = json.loads(output.getvalue())
            self.assertEqual(result, 0)
            self.assertTrue(bundle.is_file())
            self.assertEqual(Path(receipt["path"]), bundle.resolve())
            self.assertEqual(len(receipt["bundle_sha256"]), 64)

    def test_resume_malformed_checkpoint_concise_error(self):
        """Malformed resume checkpoint returns nonzero with concise error, no traceback."""
        with tempfile.TemporaryDirectory() as temporary_directory:
            checkpoint_path = Path(temporary_directory) / "checkpoint.json"
            checkpoint_path.write_text("{ invalid json }")

            output = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(stderr):
                result = main(
                    ["operation", "resume", "--checkpoint", str(checkpoint_path)]
                )

            self.assertNotEqual(result, 0)
            error_output = stderr.getvalue()
            self.assertTrue(
                any(
                    keyword in error_output.lower()
                    for keyword in ["error", "invalid", "malformed", "parse"]
                )
            )
            self.assertNotIn("Traceback", error_output)
            self.assertNotIn("File ", error_output)


if __name__ == "__main__":
    unittest.main()

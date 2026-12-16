"""Prepare, review, install and select an exact isolated optional runtime."""
import platform
import threading
import time

from .component_packs import MappingPackArtifactProvider, QualifiedComponentPackManager, component_pack_artifact_stores
from .component_transaction import ComponentExecutionLockBusy
from .job_document_store import DurableJobDocumentStore
from .native_cli_runtime import write_document
from .native_component_usage import NativeComponentInUse
from .optional_native_releases import OptionalNativeReleases
from .optional_native_installation import ParentOwnedPreparationRunner
from .optional_pack_releases import ParentOwnedPythonAssembler, ScopedPackReleaseFactory
from .optional_pack_reviews import save_pack_review, validate_pack_approval, public_pack_review
from .optional_release_scopes import OptionalReleaseScopes
from .log_failure_note import note_failure
from .python_release_preparation import OptionalRuntimePreparer


def current_python_services(manager, resource, parent_receipt, jobs_root):
    runner = ParentOwnedPreparationRunner(parent_receipt, manager.log_root / "components/current-releases")
    assembler = ParentOwnedPythonAssembler(runner, resource.broker)
    # The factory shares the pack CAS and ordinary installer. It never
    # installs through this base authority or mutates the app's Python graph.
    pack_artifacts, legacy_artifacts = component_pack_artifact_stores(manager.state_root)
    base = QualifiedComponentPackManager(state_authority=manager.state_authority,
        artifact_store=pack_artifacts, legacy_artifact_store=legacy_artifacts,
        install_root=manager.state_root / "component-pack-views", locks={},
        artifact_provider=MappingPackArtifactProvider({}), operation_log=manager.operation_log,
        python_assembler=assembler)
    scopes = OptionalReleaseScopes(manager.state_root, manager.install_root,
        catalog=manager.catalog, pack_manager_factory=ScopedPackReleaseFactory(base, python_assembler=assembler))
    architecture = {"amd64": "x86_64", "x86_64": "x86_64", "aarch64": "aarch64"}[platform.machine().lower()]
    releases = OptionalNativeReleases(store=DurableJobDocumentStore(jobs_root / "jobs.sqlite3"),
        scopes=scopes, architecture=architecture,
        preparer=OptionalRuntimePreparer(runner=runner, request_factory=lambda phase, timeout: phase))
    return releases, architecture


def install_current_python(value, *, manager, resource, parent_receipt, jobs_root):
    releases, architecture = current_python_services(manager, resource, parent_receipt, jobs_root)
    review = releases.validate_bundle(value["reviewed_bundle"], value["component_id"], owner_id="user")
    reference = value["reviewed_bundle"]["upstream_review"]["review_reference"]
    operation = value["operation_id"]
    last = [None, 0.0]
    def progress(**fields):
        now = time.monotonic()
        if fields.get("phase") == last[0] and now - last[1] < 2.0:
            return
        last[:] = [fields.get("phase"), now]
        write_document(jobs_root / (operation + ".progress.json"), {"schema_version": 1,
            "operation_id": operation, "component_id": value["component_id"], "updated_at_ns": time.time_ns(), **fields})

    progress(phase="preparing", message="Preparing the exact isolated runtime without changing app dependencies")
    scope = releases.prepared(reference, owner_id="user")
    if scope is None:
        working = jobs_root / (operation + ".preparing")
        resources = parent_receipt.request.requested
        build_jobs = max(1, min(resources.cpu_millicores // 1000,
            (resources.ram_bytes - 512 * 1024**2) // (3 * 1024**3))) if review["preparation"]["may_compile"] else 1
        prepared = releases.preparer.prepare(review["preparation"], working, architecture=architecture,
            max_build_jobs=build_jobs, cancellation=threading.Event(), timeout_seconds=value["timeout_seconds"], progress=progress)
        scope = releases.scopes.prepare(review["preparation"]["release"], prepared["lock"])
        releases.scopes.retain_pack_artifacts(scope, prepared["paths_by_sha256"])
        releases.retain_prepared(reference, scope, owner_id="user")
    scopes = releases.scopes
    source = review["preparation"]["release"]
    authority = scopes.authority(scope)
    pack = scopes.pack_manager(scope)
    pack.recover()
    entry = authority.observe()["components"].get(value["component_id"], {})
    installed = (entry.get("status") == "installed" and entry.get("installed_version") == source["version"]
        and entry.get("installed_ref") == source["revision"])
    repair = False
    if installed:
        from .component_packs import ComponentPackError
        from .component_transaction import ComponentDriverError
        try:
            pack.verify(value["component_id"])
        except (ComponentPackError, ComponentDriverError, FileNotFoundError) as error:
            note_failure("optional_python.verify_failed",
                         "The installed isolated Python runtime failed its check, so the update runs as a "
                         "repair install.",
                         component="optional_python_installation", error=error,
                         code="optional_python.installed_runtime_damaged",
                         correlation={"operation_id": operation, "component_id": value["component_id"]},
                         log=getattr(manager, "operation_log", None))
            repair, installed = True, False
    pack_review, receipt = None, None
    if not installed:
        if value.get("prepared_review_sha256") is None:
            progress(phase="prepared", message="Exact dependencies prepared; review licenses before installation")
            current = pack.review([value["component_id"]], confirm_expensive=True,
                repair_components=[value["component_id"]] if repair else ())
            saved = save_pack_review(releases, reference, scope, current, owner_id="user")
            pack_review = public_pack_review(releases, saved)
            phase = "review_required"
        else:
            saved = validate_pack_approval(releases, reference, value["prepared_review_sha256"],
                value.get("accepted_license_sha256"), owner_id="user")
            progress(phase="installing", message="Assembling and verifying the exact offline dependency closure")
            receipt = pack.install(saved["review"], accepted_license_sha256=value["accepted_license_sha256"],
                confirmed=True, operation_id=operation)
            installed = True
    if installed:
        progress(phase="activating", message="Selecting the verified isolated runtime when active routes are idle")
        current = scopes.selected(value["component_id"])
        if current is not None and current["scope_id"] == scope:
            scopes._verify(scope)
            phase = "current"
        else:
            if review["preparation"]["recipe"] == "strata-release-components":
                from .strata_release_preparation import probe_installed_components
                progress(phase="verifying", message="Checking the paired Strata native engine and Python control before selection")
                _, directory = scopes.read(scope)
                runner = ParentOwnedPreparationRunner(parent_receipt, manager.log_root / "components/current-releases")
                probes = probe_installed_components(directory / "runtime/components" / value["component_id"] / "runtime",
                    runner, timeout_seconds=value["timeout_seconds"])
                write_document(jobs_root / (operation + ".compatibility.json"), {"schema_version": 1,
                    "scope_id": scope, "component_id": value["component_id"], "process_evidence": probes})
            try:
                scopes.activate(scope, expected_revision=review["selection_revision"])
                phase = "updated"
            except (NativeComponentInUse, ComponentExecutionLockBusy):
                phase = "deferred"
    progress(phase=phase, message="Prepared dependencies require exact license review" if phase == "review_required"
        else "Verified runtime is waiting for idle activation" if phase == "deferred" else "Current isolated runtime is selected")
    # Retained scope inputs own their hard links; staging is no longer needed
    # after a fully prepared review, installation or deferred activation.
    from .component_transaction import remove_managed_directory
    working = jobs_root / (operation + ".preparing")
    if working.is_symlink():
        raise ValueError("Optional Python preparation cleanup is unsafe")
    remove_managed_directory(working, jobs_root)
    return {"schema_version": 3, "operation_id": operation, "component_id": value["component_id"],
        "installation_receipt": receipt, "prepared_pack_review": pack_review,
        "selected_release": {"scope_id": scope, "component_id": value["component_id"], "version": source["version"],
            "revision": source["revision"], "activated": phase in {"updated", "current"}},
        "components": [{"component_id": value["component_id"], "update_phase": phase}]}


def validate_current_python_result(value, *, releases, reviewed, reference, operation_id, request):
    """Check the worker result against saved review, installed state and selection."""
    from .optional_pack_reviews import read_pack_review
    fields = {"schema_version", "operation_id", "component_id", "installation_receipt", "prepared_pack_review",
        "selected_release", "components"}
    source = reviewed["preparation"]["release"]
    if (not isinstance(value, dict) or set(value) != fields or value["schema_version"] != 3
            or value["operation_id"] != operation_id or value["component_id"] != source["component_id"]):
        raise ValueError("Isolated runtime result differs from its request")
    selection = value["selected_release"]
    if (not isinstance(selection, dict) or set(selection) != {"scope_id", "component_id", "version", "revision", "activated"}
            or type(selection["activated"]) is not bool or selection["component_id"] != source["component_id"]
            or selection["version"] != source["version"] or selection["revision"] != source["revision"]
            or releases.prepared(reference, owner_id="user") != selection["scope_id"]):
        raise ValueError("Isolated runtime selection differs from its exact prepared source")
    scope = selection["scope_id"]
    current = releases.scopes.selected(source["component_id"])
    activated = current is not None and current["scope_id"] == scope
    components = value["components"]
    if (not isinstance(components, list) or len(components) != 1
            or set(components[0]) != {"component_id", "update_phase"} or components[0]["component_id"] != source["component_id"]):
        raise ValueError("Isolated runtime result has invalid phase records")
    phase = components[0]["update_phase"]
    if not isinstance(phase, str):
        raise ValueError("Isolated runtime phase must be text")
    if phase == "review_required":
        saved = read_pack_review(releases, reference, owner_id="user")
        if (selection["activated"] or request.get("prepared_review_sha256") is not None or value["installation_receipt"] is not None
                or value["prepared_pack_review"] != public_pack_review(releases, saved)):
            raise ValueError("Prepared license review differs from its durable record")
    else:
        if activated != selection["activated"]:
            raise ValueError("Isolated runtime activation differs from its current selection")
        if phase not in ({"updated", "current"} if activated else {"deferred"}) or value["prepared_pack_review"] is not None:
            raise ValueError("Isolated runtime completion phase is invalid")
        entry = releases.scopes.authority(scope).observe()["components"].get(source["component_id"], {})
        if (entry.get("status") != "installed" or entry.get("installed_version") != source["version"]
                or entry.get("installed_ref") != source["revision"]):
            raise ValueError("Isolated runtime has no completed installation transaction")
        receipt = value["installation_receipt"]
        if receipt is not None:
            saved = validate_pack_approval(releases, reference, request.get("prepared_review_sha256"),
                request.get("accepted_license_sha256"), owner_id="user")
            if (not isinstance(receipt, dict) or receipt.get("status") not in {"installed", "no_changes"}
                    or receipt.get("review_sha256") != saved["review"]["review_sha256"]
                    or receipt.get("license_acceptance_sha256") != request.get("accepted_license_sha256")
                    or receipt.get("live_python_mutation") is not False or receipt.get("gpu_execution_performed") is not False):
                raise ValueError("Isolated installation receipt differs from its approved review")
    return value

from __future__ import annotations

import copy
import gzip
import hashlib
import io
import json
import sys
import tarfile
import time
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.component_transaction import (
    ComponentTransactionError,
    ComponentTransactionExecutor,
    MAX_MANAGED_TREE_BYTES,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    AdmissionClass,
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import (
    OptionalComponentPlanner,
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
    validate_optional_component_catalog,
)
from agent_rocko.qualified_native_component import (
    QualifiedNativeArchiveInstallDriver,
    QualifiedNativeComponentError,
    ResourceGovernedNativeComponentProbe,
    load_qualified_native_component_lock,
    resolve_qualified_native_component_lock,
    validate_qualified_native_component_lock,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_native_process import (
    ResourceGovernedNativeProcessRunner,
)


ROOT = Path(__file__).resolve().parents[2]
LOCK_PATH = ROOT / "config/product/component-locks/cli.codex-linux-x86_64.json"
GROK_LOCK_PATH = ROOT / "config/product/component-locks/cli.grok-linux-x86_64.json"
LLAMA_LOCK_PATH = (
    ROOT
    / "config/product/component-locks/inference.llama-cpp.stock-linux-x86_64.json"
)
SCHEMA_PATH = ROOT / "contracts/product/qualified-native-component-lock.schema.json"


class _Probe:
    def __init__(self, payload: bytes, *, fail_phase: str | None = None) -> None:
        self.payload = payload
        self.fail_phase = fail_phase
        self.phases: list[str] = []

    def verify(
        self,
        executable: Path,
        arguments: tuple[str, ...],
        *,
        expected_stdout_utf8: bytes,
        timeout_seconds: float,
        phase: str,
    ) -> dict:
        self.phases.append(phase)
        assert executable.read_bytes() == self.payload
        assert arguments == ("--version",)
        assert expected_stdout_utf8 == b"fixture-cli 1.2.3\n"
        assert timeout_seconds == 5
        return {
            "status": "failed" if phase == self.fail_phase else "passed",
            "phase": phase,
            "executable_sha256": hashlib.sha256(self.payload).hexdigest(),
            "stdout_sha256": hashlib.sha256(expected_stdout_utf8).hexdigest(),
        }


def _archive(tmp_path: Path, payload: bytes, *, extra: bool = False) -> Path:
    path = tmp_path / "fixture-linux-x86_64.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        info = tarfile.TarInfo("fixture-linux-x86_64")
        info.size = len(payload)
        info.mode = 0o755
        archive.addfile(info, io.BytesIO(payload))
        if extra:
            extra_info = tarfile.TarInfo("undeclared.txt")
            extra_info.size = 1
            extra_info.mode = 0o644
            archive.addfile(extra_info, io.BytesIO(b"x"))
    return path


def _lock(archive: Path, payload: bytes) -> dict:
    return {
        "schema_version": "1.0.0",
        "component_id": "cli.codex",
        "platform": "linux",
        "architecture": "x86_64",
        "target": {"version": "1.2.3", "ref": "fixture-v1.2.3"},
        "artifact": {
            "file_name": archive.name,
            "url": "https://example.invalid/fixture-linux-x86_64.tar.gz",
            "bytes": archive.stat().st_size,
            "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
            "format": "tar.gz",
            "member_policy": "exact_members",
        },
        "payloads": [
            {
                "archive_path": "fixture-linux-x86_64",
                "install_path": "bin/fixture",
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "mode": 0o755,
            }
        ],
        "probe": {
            "executable": "bin/fixture",
            "arguments": ["--version"],
            "expected_stdout_utf8": "fixture-cli 1.2.3\n",
            "timeout_seconds": 5,
        },
        "qualification": {
            "status": "qualified",
            "qualified_at": "2026-08-28T00:00:00Z",
            "source_authority": "fixture",
            "evidence": ["fixture evidence"],
        },
    }


def _catalog() -> dict:
    catalog = copy.deepcopy(load_optional_component_catalog())
    component = next(item for item in catalog["components"] if item["id"] == "cli.codex")
    component["target"].update(
        {
            "version": "1.2.3",
            "ref": "fixture-v1.2.3",
            "source": "fixture-lock.json",
            "qualification_status": "qualified",
        }
    )
    return validate_optional_component_catalog(catalog)


def _executor(
    tmp_path: Path,
    archive: Path,
    lock: dict,
    probe: _Probe,
) -> tuple[ComponentTransactionExecutor, OptionalComponentStateAuthority, Path]:
    install_root = tmp_path / "installed"
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    operation_log = OperationDebugLog(tmp_path / "logs")
    driver = QualifiedNativeArchiveInstallDriver(
        lock=validate_qualified_native_component_lock(lock),
        archive_path=archive,
        install_root=install_root,
        probe=probe,
    )
    return (
        ComponentTransactionExecutor(
            state_authority=authority,
            operation_log=operation_log,
            drivers={driver.driver_key: driver},
        ),
        authority,
        install_root,
    )


def test_published_codex_lock_schema_catalog_and_exact_target_cohere():
    raw_lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(raw_lock)
    lock = load_qualified_native_component_lock(LOCK_PATH)
    assert lock.component_id == "cli.codex"
    assert lock.target_version == "0.153.2"
    assert lock.target_ref == "rust-v0.153.2"
    assert lock.artifact_sha256 == (
        "e10fa0cee78e9f0bd395880f03fd4fd227d903ca7af649bbc08d1649101e9225"
    )
    assert lock.payloads[0].sha256 == (
        "f8786262ebc0fa1337448a2977332beadec66c8d0cda0ce973c7849766d7943c"
    )
    assert {item.install_path for item in lock.payloads} == {
        "bin/codex", "bin/codex-code-mode-host", "codex-package.json",
        "codex-path/rg", "codex-resources/bwrap", "codex-resources/zsh/bin/zsh",
    }
    assert all(item.archive_path == item.install_path for item in lock.payloads)
    assert lock.artifact_member_policy == "exact_members"
    assert sum(item.bytes for item in lock.payloads) <= MAX_MANAGED_TREE_BYTES
    catalog = load_optional_component_catalog()
    component = next(item for item in catalog["components"] if item["id"] == "cli.codex")
    assert component['estimate']['download_bytes'] == lock.artifact_bytes
    assert component["target"] == {
        "version": lock.target_version,
        "ref": lock.target_ref,
        "source": "config/product/component-locks/cli.codex-linux-x86_64.json",
        "qualification_status": "qualified",
        "update_policy": "explicit_check",
    }


@pytest.mark.parametrize('extra_byte', [0, 1])
def test_native_lock_checks_aggregate_payload_budget_before_acquisition(tmp_path: Path, extra_byte: int):
    payload = b'fixture'
    archive = _archive(tmp_path, payload)
    raw = _lock(archive, payload)
    first = raw['payloads'][0]
    from agent_rocko.qualified_native_component import MAX_NATIVE_COMPONENT_TREE_BYTES
    first['bytes'] = MAX_NATIVE_COMPONENT_TREE_BYTES // 2
    raw['payloads'].append({**first, 'archive_path':'second', 'install_path':'bin/second', 'bytes':MAX_NATIVE_COMPONENT_TREE_BYTES-first['bytes']+extra_byte})
    if extra_byte:
        with pytest.raises(QualifiedNativeComponentError, match='payload.*(limit|bound|byte)'):
            validate_qualified_native_component_lock(raw)
    else:
        assert sum(item.bytes for item in validate_qualified_native_component_lock(raw).payloads) == MAX_NATIVE_COMPONENT_TREE_BYTES


def test_published_grok_lock_schema_catalog_and_exact_target_cohere():
    raw_lock = json.loads(GROK_LOCK_PATH.read_text(encoding="utf-8"))
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(raw_lock)
    lock = load_qualified_native_component_lock(GROK_LOCK_PATH)

    assert lock.component_id == "cli.grok"
    assert lock.target_version == "1.0.13"
    assert lock.target_ref == "stable-1.0.13"
    assert lock.artifact_format == "gzip"
    assert lock.artifact_sha256 == (
        "1ce35694ecd8c9af4af7d89431bd3db4efbf5a6645391095a018c18a5c7710a4"
    )
    assert lock.payloads[0].sha256 == (
        "edf79521581bb5e6b95abef848491a6a742e860da3e237ebe86a280d30dce4c1"
    )
    catalog = load_optional_component_catalog()
    component = next(item for item in catalog["components"] if item["id"] == "cli.grok")
    assert component["target"] == {
        "version": lock.target_version,
        "ref": lock.target_ref,
        "source": "config/product/component-locks/cli.grok-linux-x86_64.json",
        "qualification_status": "qualified",
        "update_policy": "explicit_check",
    }


def test_published_llama_stock_lock_schema_catalog_and_runtime_payload_cohere():
    raw_lock = json.loads(LLAMA_LOCK_PATH.read_text(encoding="utf-8"))
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(raw_lock)
    lock = load_qualified_native_component_lock(LLAMA_LOCK_PATH)

    assert lock.component_id == "inference.llama-cpp.stock"
    assert lock.target_version == "0.3.0-dev+b10621"
    assert lock.target_ref == "c1d0e7a004015f23bc0233470b747b596f29b264"
    assert lock.artifact_bytes == 16_291_771
    assert lock.artifact_sha256 == (
        "91d7b03ddae498a39f28fdb85d84d2b4a0fd3838d10b4f897e0ef8975bb9b583"
    )
    assert len(lock.payloads) == 21
    assert lock.probe_executable == "bin/llama-server"
    assert lock.probe_arguments == ("--version",)

    catalog = load_optional_component_catalog()
    component = next(
        item
        for item in catalog["components"]
        if item["id"] == "inference.llama-cpp.stock"
    )
    assert component["install_method"] == "native_archive"
    assert component["requires_build"] is False
    assert component["shared_dependency_groups"] == []
    assert component["target"] == {
        "version": lock.target_version,
        "ref": lock.target_ref,
        "source": (
            "config/product/component-locks/"
            "inference.llama-cpp.stock-linux-x86_64.json"
        ),
        "qualification_status": "qualified",
        "update_policy": "explicit_check",
    }


def test_catalog_lock_source_resolves_without_cwd_or_arbitrary_path_authority():
    path, lock = resolve_qualified_native_component_lock(
        "config/product/component-locks/cli.codex-linux-x86_64.json"
    )
    assert path == LOCK_PATH.resolve()
    assert lock.component_id == "cli.codex"
    with pytest.raises(QualifiedNativeComponentError, match="outside"):
        resolve_qualified_native_component_lock("C:/unreviewed/lock.json")
    with pytest.raises(QualifiedNativeComponentError, match="unsafe"):
        resolve_qualified_native_component_lock(
            "config/product/component-locks/../unreviewed.json"
        )


def test_production_probe_runs_only_through_h2_and_binds_exact_stdout(tmp_path: Path):
    capacity = ResourceVector(1000, 64 * 1024 * 1024, 2, 0, 0, {})
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "resources.sqlite3", ResourceBudget(capacity, zero, zero)
    )
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / "process-logs")
    sequence = 0

    def request_factory(
        _executable: Path, *, phase: str, timeout_seconds: float
    ) -> GlobalResourceRequest:
        nonlocal sequence
        sequence += 1
        now_ns = time.time_ns()
        return GlobalResourceRequest(
            GLOBAL_RESOURCE_SCHEMA_VERSION,
            f"resource/component-probe/{phase}-{sequence}",
            "operation/component-probe",
            f"component-probe/{phase}-{sequence}",
            "verification",
            "instance-test",
            AdmissionClass("batch"),
            ResourceVector(100, 16 * 1024 * 1024, 1, 0, 0, {}),
            now_ns,
            int((timeout_seconds + 10) * 1_000_000_000),
            1000,
            False,
        )

    probe = ResourceGovernedNativeComponentProbe(runner, request_factory)
    receipt = probe.verify(
        Path(sys.executable).resolve(),
        ("-c", "import sys; sys.stdout.buffer.write(b'native-component-probe-ok\\n')"),
        expected_stdout_utf8=b"native-component-probe-ok\n",
        timeout_seconds=5,
        phase="prepared",
    )
    assert receipt["status"] == "passed"
    assert receipt["phase"] == "prepared"
    assert receipt["output_sha256"] == hashlib.sha256(
        b"native-component-probe-ok\n"
    ).hexdigest()
    assert broker.snapshot()["active_count"] == 0


def test_exact_archive_installs_transactionally_and_probes_before_and_after_commit(
    tmp_path: Path,
):
    payload = b"#!/bin/sh\nprintf 'fixture-cli 1.2.3\\n'\n"
    archive = _archive(tmp_path, payload)
    probe = _Probe(payload)
    executor, authority, install_root = _executor(
        tmp_path, archive, _lock(archive, payload), probe
    )
    plan = OptionalComponentPlanner(authority.catalog).plan(["cli.codex"])
    result = executor.execute(plan, operation_id="op-native-fixture")
    assert result["status"] == "installed"
    # The executor verifies once before state commit and once again before it
    # removes rollback material. Both observations must still be exact.
    assert probe.phases == ["prepared", "committed", "committed"]
    installed = install_root / "components/cli.codex/bin/fixture"
    assert installed.read_bytes() == payload
    assert authority.load()["components"]["cli.codex"]["installed_version"] == "1.2.3"
    journal = executor.journals.load(result["transaction_id"])
    assert journal["phase"] == "completed"
    assert journal["steps"][0]["receipt"]["prepared_probe"]["status"] == "passed"
    assert (install_root / ".qualified-component-sources").is_dir()
    assert not (tmp_path / "state" / ".venv").exists()


@pytest.mark.parametrize("failure", ["artifact_tamper", "extra_member"])
def test_archive_digest_and_member_set_fail_closed_before_install(
    tmp_path: Path, failure: str
):
    payload = b"fixture"
    archive = _archive(tmp_path, payload, extra=failure == "extra_member")
    raw_lock = _lock(archive, payload)
    if failure == "artifact_tamper":
        archive.write_bytes(archive.read_bytes() + b"tamper")
    executor, authority, install_root = _executor(
        tmp_path, archive, raw_lock, _Probe(payload)
    )
    plan = OptionalComponentPlanner(authority.catalog).plan(["cli.codex"])
    with pytest.raises(ComponentTransactionError, match="rolled back"):
        executor.execute(plan, operation_id=f"op-{failure}")
    assert authority.load()["revision"] == 0
    assert not (install_root / "components/cli.codex").exists()


@pytest.mark.parametrize('kind', ['parents', 'unrelated', 'link', 'special', 'duplicate', 'traversal', 'missing', 'extra_file'])
def test_exact_package_structural_directories_remain_bounded(tmp_path: Path, kind: str):
    payload = b'fixture'
    archive = tmp_path / 'fixture-package.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        parent = tarfile.TarInfo('package')
        parent.type = tarfile.DIRTYPE
        tar.addfile(parent)
        nested = tarfile.TarInfo('package/bin')
        nested.type = tarfile.SYMTYPE if kind == 'link' else tarfile.FIFOTYPE if kind == 'special' else tarfile.DIRTYPE
        nested.linkname = '/outside' if kind == 'link' else ''
        tar.addfile(nested)
        if kind in {'unrelated', 'traversal', 'duplicate'}:
            extra = tarfile.TarInfo({'unrelated':'unused', 'traversal':'package/../outside', 'duplicate':'package'}[kind])
            extra.type = tarfile.DIRTYPE
            tar.addfile(extra)
        if kind != 'missing':
            info = tarfile.TarInfo('package/bin/fixture')
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
        if kind == 'extra_file':
            extra = tarfile.TarInfo('package/bin/unlocked')
            extra.size = 1
            tar.addfile(extra, io.BytesIO(b'x'))
    raw_lock = _lock(archive, payload)
    raw_lock['payloads'][0]['archive_path'] = 'package/bin/fixture'
    executor, authority, install_root = _executor(tmp_path, archive, raw_lock, _Probe(payload))
    plan = OptionalComponentPlanner(authority.catalog).plan(['cli.codex'])
    if kind == 'parents':
        result = executor.execute(plan, operation_id='op-structural-parents')
        assert result['status'] == 'installed'
        assert (install_root/'components/cli.codex/bin/fixture').read_bytes() == payload
    else:
        with pytest.raises(ComponentTransactionError, match='rolled back'):
            executor.execute(plan, operation_id=f'op-structural-{kind}')
        assert authority.load()['revision'] == 0
        assert not (install_root/'components/cli.codex').exists()


def test_selected_member_policy_ignores_bounded_immutable_vendor_extras(
    tmp_path: Path,
):
    payload = b"#!/bin/sh\nprintf 'fixture-cli 1.2.3\\n'\n"
    archive = _archive(tmp_path, payload, extra=True)
    raw_lock = _lock(archive, payload)
    raw_lock["artifact"]["member_policy"] = "selected_members"
    executor, authority, install_root = _executor(
        tmp_path, archive, raw_lock, _Probe(payload)
    )

    plan = OptionalComponentPlanner(authority.catalog).plan(["cli.codex"])
    result = executor.execute(plan, operation_id="op-selected-vendor-members")

    assert result["status"] == "installed"
    assert (install_root / "components/cli.codex/bin/fixture").read_bytes() == payload
    assert not (install_root / "components/cli.codex/undeclared.txt").exists()


def test_exact_gzip_payload_installs_through_the_same_transactional_driver(
    tmp_path: Path,
):
    payload = b"#!/bin/sh\nprintf 'fixture-cli 1.2.3\\n'\n"
    archive = tmp_path / "fixture-linux-x86_64.gz"
    with gzip.GzipFile(filename=str(archive), mode="wb", mtime=0) as stream:
        stream.write(payload)
    raw_lock = _lock(archive, payload)
    raw_lock["artifact"]["format"] = "gzip"
    raw_lock["payloads"][0]["archive_path"] = "fixture-linux-x86_64"
    executor, authority, install_root = _executor(
        tmp_path, archive, raw_lock, _Probe(payload)
    )

    plan = OptionalComponentPlanner(authority.catalog).plan(["cli.codex"])
    result = executor.execute(plan, operation_id="op-gzip-fixture")

    assert result["status"] == "installed"
    assert (install_root / "components/cli.codex/bin/fixture").read_bytes() == payload


def test_committed_probe_failure_restores_previous_target_and_does_not_commit_state(
    tmp_path: Path,
):
    payload = b"fixture"
    archive = _archive(tmp_path, payload)
    executor, authority, install_root = _executor(
        tmp_path, archive, _lock(archive, payload), _Probe(payload, fail_phase="committed")
    )
    previous = install_root / "components/cli.codex"
    previous.mkdir(parents=True)
    (previous / "old.txt").write_text("old", encoding="utf-8")
    plan = OptionalComponentPlanner(authority.catalog).plan(["cli.codex"])
    with pytest.raises(ComponentTransactionError, match="rolled back"):
        executor.execute(plan, operation_id="op-probe-failure")
    assert (previous / "old.txt").read_text(encoding="utf-8") == "old"
    assert not (previous / "bin/fixture").exists()
    assert authority.load()["revision"] == 0


def test_lock_rejects_traversal_unlocked_probe_and_non_https_source(tmp_path: Path):
    payload = b"fixture"
    archive = _archive(tmp_path, payload)
    base = _lock(archive, payload)
    for mutation, message in (
        (("payloads", 0, "install_path", "../escape"), "unsafe segment"),
        (("probe", "executable", "bin/other"), "not a locked payload"),
        (("artifact", "url", "http://example.invalid/file"), "absolute HTTPS"),
    ):
        value = copy.deepcopy(base)
        if len(mutation) == 4:
            collection, index, field, replacement = mutation
            value[collection][index][field] = replacement
        else:
            collection, field, replacement = mutation
            value[collection][field] = replacement
        with pytest.raises(QualifiedNativeComponentError, match=message):
            validate_qualified_native_component_lock(value)

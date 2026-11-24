"""Mixed dependency reviews preserve lifecycle ownership and exact inputs."""

import copy
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.rootfs_component_replacement import (
    RootfsComponentReplacementApproval,
    RootfsComponentReplacementAuthority,
    RootfsComponentReplacementError,
    RootfsComponentReplacementStale,
    _review_digest,
    validate_rootfs_component_replacement_request,
    validate_rootfs_component_replacement_review,
)
from agent_rocko.shared_dependency_graph import SharedPythonGraph


ROOT = Path(__file__).resolve().parents[2]
WHISPER_GROUPS = [
    "python.accelerated-inference",
    "python.media-core",
    "python.service-core",
    "python.speech-transcription",
]
IDENTITIES = {
    "system.media-core": "native_lock",
    "tts.core": "bundled_source",
    "tts.whisper": "managed_content_lock",
}


def _authority(tmp_path, repository_root=ROOT):
    state = OptionalComponentStateAuthority(tmp_path / "state")
    authority = RootfsComponentReplacementAuthority(
        state,
        shared_python_graph=SharedPythonGraph(),
        active_build_id_provider=lambda: "build-current",
        journal_root=tmp_path / "requests",
        repository_root=repository_root,
    )
    return state, authority


def _review(authority, selected=None, *, confirmed=True, operation="mixed-review", legacy=False):
    method = authority.review if legacy else authority.review_dependencies
    return method(
        ["tts.whisper"] if selected is None else selected,
        expected_active_build_id="build-current",
        operation_id=operation,
        confirmed=confirmed,
        created_at_ns=10,
    )


def _approval(review):
    return RootfsComponentReplacementApproval(
        "approval", review["review_sha256"], "user", 11, 100
    )


def _prepare(authority, review):
    return authority.prepare(review, _approval(review), observed_at_ns=12)


def _no_effects(value, fields):
    for field in fields:
        assert value[field] is False, field


def _assert_locks(review, repository_root=ROOT):
    shared = review["shared_python"]
    locks = shared["exact_lock_hashes"]
    assert len(locks) == len(shared["selected_group_ids"]) + 1
    assert {row["owner_id"] for row in locks} == {
        "shared-python.constraints", *shared["selected_group_ids"]
    }
    for row in locks:
        assert row["sha256"] == hashlib.sha256(
            (repository_root / row["relative_path"]).read_bytes()
        ).hexdigest()


def test_whisper_review_and_prepare_preserve_absent_installed_state(tmp_path):
    state, authority = _authority(tmp_path)
    initial = copy.deepcopy(state.observe())
    assert "tts.whisper" not in initial["components"]
    review = _review(authority)
    assert list(tmp_path.iterdir()) == []
    assert review["schema_version"] == 2
    assert review["selected_component_ids"] == ["tts.whisper"]
    assert review["resolved_component_ids"] == ["tts.core", "tts.whisper"]
    assert review["rootfs_component_ids"] == []
    assert review["shared_python"]["selected_group_ids"] == WHISPER_GROUPS
    actual_plan = authority.graph.plan(WHISPER_GROUPS)
    assert review["shared_python"]["plan_digest"] == actual_plan["plan_digest"]
    assert actual_plan["execution_ready"] is True
    identities = review["dependency_identities"]
    assert len(identities) == 3
    assert {row["entry_id"]: row["kind"] for row in identities} == IDENTITIES
    catalog = {row["id"]: row for row in state.catalog["components"]}
    for row in review["components"]:
        assert row["runtime_root_group_id"] is None
        assert row["runtime_root_requirement"] is None
        identity = next(item for item in identities if item["entry_id"] == row["id"])
        assert identity["source"] == catalog[row["id"]]["target"]["source"]
    _assert_locks(review)
    _no_effects(review, (
        "executes_commands", "automatic_execution", "live_python_mutation",
        "virtual_environment_created", "portable_envelope_built", "promotion_performed",
    ))
    _no_effects(review["shared_python"], (
        "executes_commands", "live_runtime_mutation", "automatic_download",
    ))
    assert validate_rootfs_component_replacement_review(review) == review
    prepared = _prepare(authority, review)
    request = prepared["request"]
    assert request["schema_version"] == 2
    assert request["rootfs_component_ids"] == []
    assert request["dependency_identities"] == identities
    assert request["resolved_component_ids"] == review["resolved_component_ids"]
    assert request["shared_python_plan_digest"] == review["shared_python"]["plan_digest"]
    assert validate_rootfs_component_replacement_request(request) == request
    for value in (prepared, request):
        _no_effects(value, (
            "executes_commands", "portable_envelope_built",
            "replacement_prepared", "promotion_performed",
        ))
    assert prepared["replayed"] is False
    journal = tmp_path / "requests" / (hashlib.sha256(review["operation_id"].encode()).hexdigest() + ".json")
    original = journal.read_bytes()
    assert json.loads(original) == request
    replay = _prepare(authority, review)
    assert replay == {**prepared, "replayed": True}
    assert journal.read_bytes() == original
    assert not state.path.exists()
    assert state.observe() == initial
    assert {path.name for path in tmp_path.iterdir()} == {"requests"}


def test_mixed_selection_and_confirmation(tmp_path):
    state, authority = _authority(tmp_path)
    whisper = _review(authority)
    mixed = _review(authority, ["tts.whisper", "inference.vllm"], operation="mixed")
    assert mixed["rootfs_component_ids"] == ["inference.vllm"]
    assert mixed["shared_python"]["selected_group_ids"] == sorted(
        WHISPER_GROUPS + ["python.vllm-runtime"]
    )
    assert [row for row in mixed["components"] if row["id"] != "inference.vllm"] == whisper["components"]
    assert mixed["dependency_identities"] == whisper["dependency_identities"]
    _assert_locks(mixed)
    blocked = _review(authority, ["tts.whisper", "inference.vllm"], confirmed=False)
    assert blocked["confirmation"]["required"] is True
    assert blocked["confirmation"]["confirmed"] is False
    assert blocked["selection_ready"] is False
    with pytest.raises(RootfsComponentReplacementError, match="requires confirmation"):
        _prepare(authority, blocked)
    assert not state.path.exists()
    assert not (tmp_path / "requests").exists()
    assert _prepare(authority, mixed)["request"]["rootfs_component_ids"] == ["inference.vllm"]


def test_lean_v2_and_legacy_v1_remain_distinct(tmp_path):
    state, authority = _authority(tmp_path)
    lean = _review(authority, [])
    for field in ("selected_component_ids", "resolved_component_ids", "rootfs_component_ids", "dependency_identities", "components"):
        assert lean[field] == []
    assert lean["shared_python"]["selected_group_ids"] == []
    _assert_locks(lean)
    assert _prepare(authority, lean)["request"]["schema_version"] == 2
    with pytest.raises((ValueError, RootfsComponentReplacementError)):
        _review(authority, ["tts.whisper"], legacy=True)
    for selected, operation in (([], "legacy-lean"), (["inference.vllm"], "legacy-vllm")):
        review = _review(authority, selected, operation=operation, legacy=True)
        request = _prepare(authority, review)["request"]
        for value in (review, request):
            assert value["schema_version"] == 1
            assert "rootfs_component_ids" not in value
            assert "dependency_identities" not in value
    assert not state.path.exists()


def _identity(value, entry_id):
    return next(row for row in value["dependency_identities"] if row["entry_id"] == entry_id)


@pytest.mark.parametrize("entry_id", list(IDENTITIES))
def test_review_requires_every_dependency_identity(tmp_path, entry_id):
    _, authority = _authority(tmp_path)
    review = _review(authority)
    review["dependency_identities"] = [row for row in review["dependency_identities"] if row["entry_id"] != entry_id]
    review["review_sha256"] = _review_digest(review)
    with pytest.raises((ValueError, TypeError)):
        validate_rootfs_component_replacement_review(review)


@pytest.mark.parametrize("request_form", [False, True])
@pytest.mark.parametrize("defect", [
    "duplicate_id", "duplicate_source", "bad_sha", "extra_identity_field",
    "native_component_overlap", "native_python_overlap", "unresolved_rootfs", "extra_field",
])
def test_structurally_invalid_identities_and_subsets(tmp_path, request_form, defect):
    _, authority = _authority(tmp_path)
    review = _review(authority)
    value = _prepare(authority, review)["request"] if request_form else review
    identities = value["dependency_identities"]
    if defect == "duplicate_id":
        identities.append(copy.deepcopy(identities[0]))
    elif defect == "duplicate_source":
        identities[1]["source"] = identities[0]["source"]
    elif defect == "bad_sha":
        identities[0]["sha256"] = "not-a-sha256"
    elif defect == "extra_identity_field":
        identities[0]["unexpected"] = False
    elif defect == "native_component_overlap":
        _identity(value, "system.media-core")["entry_id"] = "tts.core"
    elif defect == "native_python_overlap":
        _identity(value, "system.media-core")["entry_id"] = WHISPER_GROUPS[0]
    elif defect == "unresolved_rootfs":
        value["rootfs_component_ids"] = ["inference.vllm"]
    else:
        value["unexpected"] = False
    if not request_form:
        value["review_sha256"] = _review_digest(value)
    validator = validate_rootfs_component_replacement_request if request_form else validate_rootfs_component_replacement_review
    with pytest.raises((ValueError, TypeError)):
        validator(value)


@pytest.mark.parametrize("request_form", [False, True])
@pytest.mark.parametrize("source", ["../escape", "/absolute", "a\\b", "a:b", "", ".", "..", "a/./b", "a/../b", "a/", "a\nb"])
def test_dependency_sources_reject_unsafe_paths(tmp_path, request_form, source):
    _, authority = _authority(tmp_path)
    review = _review(authority)
    value = _prepare(authority, review)["request"] if request_form else review
    _identity(value, "system.media-core")["source"] = source
    if not request_form:
        value["review_sha256"] = _review_digest(value)
    validator = validate_rootfs_component_replacement_request if request_form else validate_rootfs_component_replacement_review
    with pytest.raises((ValueError, TypeError)):
        validator(value)


@pytest.mark.parametrize("defect", ["kind", "source", "rootfs_subset", "builtin_root"])
def test_review_cross_checks_component_ownership(tmp_path, defect):
    _, authority = _authority(tmp_path)
    review = _review(authority)
    if defect == "kind":
        _identity(review, "tts.core")["kind"] = "managed_content_lock"
    elif defect == "source":
        _identity(review, "tts.core")["source"] = "unrelated/source"
    elif defect == "rootfs_subset":
        review["rootfs_component_ids"] = ["tts.whisper"]
    else:
        row = next(row for row in review["components"] if row["id"] == "tts.core")
        row["runtime_root_group_id"] = "python.service-core"
        row["runtime_root_requirement"] = "fixture==1"
    review["review_sha256"] = _review_digest(review)
    with pytest.raises((ValueError, TypeError)):
        validate_rootfs_component_replacement_review(review)


def test_request_missing_component_identity_order_and_version(tmp_path):
    _, authority = _authority(tmp_path)
    request = _prepare(authority, _review(authority))["request"]
    for entry_id in ("tts.core", "tts.whisper"):
        value = copy.deepcopy(request)
        value["dependency_identities"] = [row for row in value["dependency_identities"] if row["entry_id"] != entry_id]
        with pytest.raises((ValueError, TypeError)):
            validate_rootfs_component_replacement_request(value)
    value = copy.deepcopy(request)
    value["rootfs_component_ids"] = list(reversed(value["resolved_component_ids"]))
    value["dependency_identities"] = [row for row in value["dependency_identities"] if row["kind"] == "native_lock"]
    with pytest.raises(ValueError, match="order"):
        validate_rootfs_component_replacement_request(value)
    value = copy.deepcopy(request)
    value.pop("rootfs_component_ids")
    value.pop("dependency_identities")
    value["schema_version"] = 999
    with pytest.raises(ValueError, match="unsupported"):
        validate_rootfs_component_replacement_request(value)


def test_rehashed_false_byte_identity_is_rederived_before_writing(tmp_path):
    state, authority = _authority(tmp_path)
    review = _review(authority)
    identity = _identity(review, "tts.whisper")
    identity["sha256"] = "0" * 64 if identity["sha256"] != "0" * 64 else "1" * 64
    review["review_sha256"] = _review_digest(review)
    assert validate_rootfs_component_replacement_review(review) == review
    with pytest.raises(RootfsComponentReplacementStale):
        _prepare(authority, review)
    assert not state.path.exists()
    assert not (tmp_path / "requests").exists()


@pytest.mark.parametrize("change", ["modify_source", "add_source", "delete_source", "content_lock"])
def test_changed_repository_bytes_invalidate_review(tmp_path, change):
    _, baseline_authority = _authority(tmp_path / "baseline")
    baseline = _review(baseline_authority)
    repository = tmp_path / "repository"
    source = Path("engines/tts_server/server")
    shutil.copytree(ROOT / source, repository / source, ignore=shutil.ignore_patterns("__pycache__"))
    paths = {
        "config/product/component-packs/tts.whisper.json",
        "config/product/vme-ffmpeg-runtime-lock.json",
        *(row["relative_path"] for row in baseline["shared_python"]["exact_lock_hashes"]),
    }
    for relative in paths:
        destination = repository / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, destination)
    state, authority = _authority(tmp_path / "isolated", repository)
    review = _review(authority)
    assert review["dependency_identities"] == baseline["dependency_identities"]
    if change == "content_lock":
        target = repository / "config/product/component-packs/tts.whisper.json"
        target.write_bytes(target.read_bytes() + b"\n")
    elif change == "add_source":
        (repository / source / "regression_added.py").write_text("# fixture input\n", encoding="utf-8")
    else:
        target = next(path for path in sorted((repository / source).rglob("*.py")) if path.is_file())
        if change == "delete_source":
            target.unlink()
        else:
            target.write_bytes(target.read_bytes() + b"\n# changed fixture input\n")
    with pytest.raises(RootfsComponentReplacementStale):
        _prepare(authority, review)
    assert not state.path.exists()
    assert not (tmp_path / "isolated" / "requests").exists()

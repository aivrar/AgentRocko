"""Source283: the storage cleanup preview reads only registered places, changes nothing, never reads credentials or
CLI homes, and never shows a partial count as a total."""
import hashlib
import sqlite3
import threading
from pathlib import Path

import pytest

from agent_rocko import harness_retention_preview as preview
from agent_rocko.harness_retention_preview import DISPOSITIONS, FOLDERS, NEVER, preview_status, retention_preview


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


A, B, C, D, E = (_digest(name) for name in "abcde")


def _blob(root: Path, digest: str, content: bytes) -> None:
    folder = root / "harness/artifacts/blobs/sha256" / digest[:2]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / digest).write_bytes(content)


def _state(root: Path) -> Path:
    """A: named by a bare token in events. B: named by nothing. C: named only inside A. D: an inline row named only
    inside A. E: named only by a credentials file, a CLI home and a retired copy, none of which count."""
    artifacts = root / "harness/artifacts"
    _blob(root, A, b'{"child": "' + C.encode() + b'", "row": "' + D.encode() + b'"}')
    _blob(root, B, b"unnamed" * 10)
    _blob(root, C, b"child content")
    _blob(root, E, b"only named where the preview must not look")
    with sqlite3.connect(artifacts / "capacity.sqlite3") as db:
        db.execute("CREATE TABLE allocations (digest TEXT PRIMARY KEY, size INTEGER NOT NULL)")
        db.executemany("INSERT INTO allocations VALUES (?,?)", [(A, 1), (C, 1), (E, 1)])  # B has none
    with sqlite3.connect(artifacts / "inline.sqlite3") as db:
        db.execute("CREATE TABLE inline_blobs (id INTEGER PRIMARY KEY, digest TEXT UNIQUE, size INTEGER, "
                   "created_ns INTEGER, data BLOB)")
        db.execute("INSERT INTO inline_blobs (digest, size, created_ns, data) VALUES (?,?,?,?)",
                   (D, 4, 1_790_000_000_000_000_000, b"row!"))
    (root / "harness/events.sqlite3").write_bytes(b"\x00payload " + A.encode() + b" end\x00")  # a bare token
    for place in ("credentials/provider-vault.key", "secrets/tts/key.db", "harness/native-cli/reviewer/home/s.sqlite3",
                  "harness/native-cli/state.sqlite3"):  # the last is within the scan's two levels
        (root / place).parent.mkdir(parents=True, exist_ok=True)
        (root / place).write_bytes(E.encode())
    (root / "resources").mkdir()
    (root / "resources/global.sqlite3").write_bytes(b"live")
    (root / "resources/global.sqlite3.before-cold236").write_bytes(E.encode())
    (root / "resources/global.sqlite3.retired-1788-abc").write_bytes(b"x" * 10)
    (root / "backups").mkdir()
    (root / "backups/observability202-before.sqlite3").write_bytes(b"y" * 20)
    return artifacts


def _orphans(result):
    return {row["digest"] for row in result["orphans"]["sample"]}


def test_only_what_no_checked_place_names_is_counted(tmp_path):
    result = retention_preview(tmp_path, _state(tmp_path))
    assert result["status"] == "complete" and result["incomplete_reasons"] == []
    assert result["orphans"]["scope"] == "every folder"  # nothing registered as not read exists here
    # A by a bare token, C and D through A's content (a file and a side row): kept. E's only names don't count.
    assert _orphans(result) == {B, E}
    assert result["orphans"]["count"] == 2 and result["orphans"]["bytes"] == 70 + 42
    assert result["orphans"]["unallocated_files"] == 1  # B
    assert result["named"] == 3 and result["blobs"] == 5


def test_the_copies_are_listed_with_size_and_transaction_and_name_nothing(tmp_path):
    result = retention_preview(tmp_path, _state(tmp_path))
    copies = {row["path"]: row for row in result["copies"]}
    assert set(copies) == {"backups/observability202-before.sqlite3", "resources/global.sqlite3.before-cold236",
                           "resources/global.sqlite3.retired-1788-abc"}
    assert copies["resources/global.sqlite3.before-cold236"]["transaction"] == "cold236"
    assert copies["backups/observability202-before.sqlite3"]["transaction"] == "observability202"
    assert copies["resources/global.sqlite3.retired-1788-abc"]["transaction"] is None
    assert result["copies_bytes"] == 64 + 10 + 20
    assert "resources/global.sqlite3" not in copies  # the live store is not a copy


def test_credentials_secrets_and_cli_homes_are_never_opened(tmp_path, monkeypatch):
    artifacts = _state(tmp_path)
    opened = []
    real = open
    monkeypatch.setattr(preview, "open", lambda path, *a, **k: (opened.append(Path(path)), real(path, *a, **k))[1],
                        raising=False)
    result = retention_preview(tmp_path, artifacts)
    assert opened, "the hook must see the scan's opens"
    for path in opened:
        relative = path.relative_to(tmp_path).as_posix()
        assert not relative.startswith(("credentials", "secrets", "harness/native-cli")), relative
    assert {row["folder"] for row in result["never_read"]} == {"credentials", "secrets", "harness/native-cli"}
    assert all(FOLDERS[name][0] == NEVER for name in ("credentials", "secrets"))


def test_the_last_check_refuses_a_forbidden_path_even_if_a_caller_passes_one(tmp_path):
    (tmp_path / "credentials").mkdir()
    (tmp_path / "credentials/x.sqlite3").write_bytes(b"secret")
    with pytest.raises(PermissionError):
        preview._tokens(tmp_path / "credentials/x.sqlite3", "credentials/x.sqlite3", set(), lambda: None, {})


@pytest.mark.parametrize("make, name", [
    (lambda root: (root / "brand-new-store").mkdir(), "brand-new-store"),
    (lambda root: (root / "loose.sqlite3").write_bytes(b""), "loose.sqlite3"),
    (lambda root: ((root / "workflows").mkdir(), (root / "workflows/now-used.json").write_text("{}")), "workflows"),
])
def test_an_unregistered_place_is_listed_and_makes_the_totals_partial(tmp_path, make, name):
    # storage1: an unknown place no longer stops the run; it is listed as not recognised and never read.
    artifacts = _state(tmp_path)
    make(tmp_path)
    result = retention_preview(tmp_path, artifacts)
    assert result["status"] == "complete" and result["incomplete_reasons"] == []
    assert result["orphans"]["scope"] == "partial" and result["blobs"] is not None
    assert [row["name"] for row in result["not_recognised"]] == [name]


def test_the_deadline_gives_incomplete_never_a_partial_total(tmp_path):
    artifacts = _state(tmp_path)
    ticks = iter(range(0, 10_000, 7))
    result = retention_preview(tmp_path, artifacts, deadline_seconds=20, clock=lambda: next(ticks))
    assert result["status"] == "incomplete" and "deadline" in result["incomplete_reasons"][0]
    assert result["orphans"] is None


def test_the_preview_changes_no_byte_and_adds_no_file(tmp_path):
    artifacts = _state(tmp_path)

    def snapshot():
        return {path.relative_to(tmp_path).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns)
                for path in sorted(tmp_path.rglob("*")) if path.is_file()}

    before = snapshot()
    retention_preview(tmp_path, artifacts)
    assert snapshot() == before


def test_only_inventory_digests_are_kept_from_what_it_reads(tmp_path):
    artifacts = _state(tmp_path)
    noise = "".join(_digest(str(n)) + " " for n in range(2000))
    (tmp_path / "harness/events.sqlite3").write_bytes(noise.encode() + A.encode())
    seen = set()
    preview._tokens(tmp_path / "harness/events.sqlite3", "harness/events.sqlite3", seen, lambda: None,
                    {A: (1, 1, "file")})
    assert seen == {A}
    assert retention_preview(tmp_path, artifacts)["named"] == 3


def test_a_token_split_across_chunks_is_still_found(tmp_path, monkeypatch):
    monkeypatch.setattr(preview, "CHUNK", 50)
    path = tmp_path / "x.sqlite3"
    path.write_bytes(b"z" * 30 + A.encode() + b"z" * 30)
    seen = set()
    preview._tokens(path, "x.sqlite3", seen, lambda: None, {A: None})
    assert seen == {A}


def test_one_background_run_at_a_time_and_its_result_stays(tmp_path, monkeypatch):
    gate, calls = threading.Event(), []

    def slow(state_root, artifact_root, **options):
        calls.append(state_root)
        gate.wait(10)
        return {"schema_version": 1, "status": "complete", "orphans": {"count": 0}, "copies": [], "seconds": 0.1}

    monkeypatch.setattr(preview, "retention_preview", slow)
    monkeypatch.setattr(preview, "_RUNNERS", {})
    rows = []

    class Log:
        def emit(self, **row):
            rows.append(row)

    first = preview_status(tmp_path, tmp_path, start=True, log=Log())
    second = preview_status(tmp_path, tmp_path, start=True, log=Log())
    assert first["running"] and second["running"] and len(calls) == 1
    gate.set()
    preview._RUNNERS[str(tmp_path)].thread.join(10)
    done = preview_status(tmp_path, tmp_path)
    assert done["running"] is False and done["last"]["status"] == "complete" and done["error"] is None
    assert rows[0]["event_type"] == "harness.retention_preview" and rows[0]["details"]["orphan_count"] == 0


def test_a_failed_run_keeps_the_previous_result_and_says_why(tmp_path, monkeypatch):
    monkeypatch.setattr(preview, "_RUNNERS", {})
    monkeypatch.setattr(preview, "retention_preview", lambda *a, **k: {"status": "complete"})
    preview_status(tmp_path, tmp_path, start=True, log=None)
    preview._RUNNERS[str(tmp_path)].thread.join(10)

    def broken(*a, **k):
        raise OSError("disk")

    monkeypatch.setattr(preview, "retention_preview", broken)
    preview_status(tmp_path, tmp_path, start=True, log=None)
    preview._RUNNERS[str(tmp_path)].thread.join(10)
    status = preview_status(tmp_path, tmp_path)
    assert status["error"] == "OSError" and status["last"] == {"status": "complete"}
    assert isinstance(status["failed_at_ms"], int)


def test_every_disposition_is_one_of_the_registered_kinds():
    assert {kind for kind, _reason in FOLDERS.values()} <= DISPOSITIONS


def test_a_folder_that_is_not_read_makes_the_count_partial_and_is_listed(tmp_path):
    artifacts = _state(tmp_path)
    (tmp_path / "self-build/candidates").mkdir(parents=True)
    (tmp_path / "self-build/candidates/journal.json").write_text(B)  # would name B, but is not read
    result = retention_preview(tmp_path, artifacts)
    assert result["status"] == "complete" and result["orphans"]["scope"] == "partial"
    assert B in _orphans(result)
    assert [row["folder"] for row in result["not_read"]] == ["self-build"]


def test_a_walk_folder_is_read_at_any_depth(tmp_path):
    artifacts = _state(tmp_path)
    deep = tmp_path / "projects/vme/one/two/manifest.json"
    deep.parent.mkdir(parents=True)
    deep.write_text('{"evidence": "' + B + '"}')
    assert B not in _orphans(retention_preview(tmp_path, artifacts))


@pytest.mark.parametrize("link", ["harness-copy", "jobs"])
def test_a_symbolic_link_at_the_top_is_never_followed(tmp_path, link):
    artifacts = _state(tmp_path)
    (tmp_path / "credentials/names.sqlite3").write_bytes(B.encode())
    (tmp_path / link).symlink_to(tmp_path / "credentials", target_is_directory=True)
    result = retention_preview(tmp_path, artifacts)
    assert result["status"] == "incomplete" and "symbolic link" in result["incomplete_reasons"][0]
    assert result["orphans"] is None and result["copies"] == []


def test_a_symbolic_link_inside_a_folder_is_never_followed(tmp_path, monkeypatch):
    artifacts = _state(tmp_path)
    (tmp_path / "projects").mkdir()
    (tmp_path / "projects/into-secrets").symlink_to(tmp_path / "secrets", target_is_directory=True)
    (tmp_path / "jobs").mkdir()
    (tmp_path / "jobs/vault.sqlite3").symlink_to(tmp_path / "credentials/provider-vault.key")
    opened = []
    real = open
    monkeypatch.setattr(preview, "open", lambda path, *a, **k: (opened.append(str(path)), real(path, *a, **k))[1],
                        raising=False)
    result = retention_preview(tmp_path, artifacts)
    assert result["status"] == "complete" and E in _orphans(result)
    assert not any("into-secrets" in path or "vault" in path for path in opened)


def test_inline_rows_keep_only_inventory_digests(tmp_path):
    artifacts = _state(tmp_path)
    with sqlite3.connect(artifacts / "inline.sqlite3") as db:
        db.execute("UPDATE inline_blobs SET data=? WHERE digest=?",
                   ((" ".join(_digest(str(n)) for n in range(500)) + " " + C).encode(), D))
    (tmp_path / "harness/events.sqlite3").write_bytes(D.encode())  # D named; through D's row, C
    _blob(tmp_path, A, b"no longer names anything")
    result = retention_preview(tmp_path, artifacts)
    assert C not in _orphans(result) and A in _orphans(result)
    assert result["named"] == 2  # D and C: none of the 500 other tokens in the row is kept


def test_the_http_query_carries_start_as_one_boolean(tmp_path):
    from agent_rocko.application_service_http import ApplicationServiceHttpAdapter
    from agent_rocko.application_services import (ApplicationCapabilityStatus, ApplicationServiceDefinition,
                                                  ApplicationServiceRegistry, ApplicationServiceRoute)
    from agent_rocko.remote_ingress import RemoteIngressAuthority, RemoteIngressBindPolicy

    from .test_application_service_http import _headers, _request

    authority = RemoteIngressAuthority(tmp_path / "ingress.sqlite3")
    issued = authority.issue_credential("client.one", "operator-one", ("orchestrators:read",))
    observed = []
    registry = ApplicationServiceRegistry()
    registry.register(
        ApplicationServiceDefinition("orchestrators.read", "Read typed query input.",
                                     routes=(ApplicationServiceRoute("GET", "/api/v1/orchestrators"),),
                                     required_scopes=("orchestrators:read",)),
        lambda _context, payload: observed.append(dict(payload)) or dict(payload),
        lambda: ApplicationCapabilityStatus("orchestrators.read", "available", "ready", "verified", True))
    registry.freeze()
    adapter = ApplicationServiceHttpAdapter(registry, authority, RemoteIngressBindPolicy())
    for n, query in enumerate(("action=retention_preview&start=true", "action=retention_preview&start=yes")):
        response = adapter.handle(_request(issued.bearer_token, path="/api/v1/orchestrators", query=query,
                                           headers=_headers(issued.bearer_token, f"preview-{n}")))
        assert response.status == (200, 400)[n]
    assert observed == [{"action": "retention_preview", "start": True}]


def test_the_real_read_action_starts_a_run_and_reports_it(tmp_path):
    from agent_rocko.application_services import (ApplicationPrincipal, ApplicationServiceContext,
                                                  build_application_service_registry)
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings

    from .test_orchestrator_chat_activity import _fabric

    fabric, _worker = _fabric(tmp_path, enabled=False)
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))

    def invoke(request_id, payload):
        return services.invoke("orchestrators.read", ApplicationServiceContext(
            request_id, ApplicationPrincipal.internal("user", ("orchestrators:read",))), payload)

    preview._RUNNERS.pop(str(fabric.state_root), None)
    assert invoke("p-0", {"action": "retention_preview"}).as_dict()["result"]["last"] is None
    assert invoke("p-1", {"action": "retention_preview", "start": True}).ok
    preview._RUNNERS[str(fabric.state_root)].thread.join(60)
    result = invoke("p-2", {"action": "retention_preview"}).as_dict()["result"]
    # Every folder a fresh AR creates is registered, so a fresh install's preview finishes complete.
    assert result["running"] is False and result["error"] is None
    assert result["last"]["status"] == "complete", result["last"]["incomplete_reasons"]
    assert result["last"]["mutates"] is False
    assert invoke("p-3", {"action": "retention_preview", "start": "true"}).status == 400
    preview._RUNNERS.pop(str(fabric.state_root), None)

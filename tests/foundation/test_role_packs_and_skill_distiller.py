"""Offline regressions for role packs, approval binding, and the Work panel."""

import io
import json
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
from types import SimpleNamespace
from unittest.mock import MagicMock
import zipfile

from agent_rocko import task_execution_authorization

from agent_rocko.agent_graph_contracts import MAX_AGENT_GRAPH_CHILD_DEPTH
from agent_rocko.agent_skill_packages import AgentSkillPackageAuthority
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.capsule_memory import CapsuleMemoryStore
from agent_rocko.connectors.core import ConnectorNotFoundError
from agent_rocko.historical_archive import HistoricalRecallAuthority
from agent_rocko.javascript_runtime import javascript_test_command
from agent_rocko.learned_artifact_authority import LearnedArtifactAuthority
from agent_rocko.orchestrator_application_services import (
    OrchestratorFabric,
    build_orchestrator_application_service_bindings,
)
from agent_rocko import rocko_apps_host
from agent_rocko.served_ui import _UI_ASSET_SPECS
from agent_rocko.shared_lessons import SharedLessonsStore
from agent_rocko.skill_candidate_inventory import read_candidates

try:
    from agent_rocko import role_packs as packs
except ImportError:
    packs = None

USER = "first-party-ui:role-packs-test"
CAPSULE = "craft-worker"
TARGET = "new-worker"


def _refuses(expected, action, word):
    try:
        action()
    except expected as error:
        assert word in str(error)
    else:
        raise AssertionError("Unexpectedly accepted a refused role pack request")


def test_role_pack_sanitizer_rejects_credentials_and_preserves_craft():
    assert packs is not None, "Role pack support is missing"
    raw = (
        "Use staged receipts.\n"
        r"Input E:\AgentRocko\secret workspace\script.py" "\n"
        r"Cache C:\Users\Sam\script.py" "\n"
        "State /var/lib/agent-rocko/local/file\n"
        "Folder /mnt/e/private /home/sam/cache /Users/sam/.config\n"
        "Contact person@example.org\n"
        "Keep repo_slug: private-owner/private-project out of the pack.\n"
        "Remote ssh://git@forge.example.org/employee/private-project.git\n"
        "Model model-route:cli/personal-route\n"
        "My name is Sam and this is my birth story.\n"
        "Co-Authored-By: AI Assistant <bot@example.org>"
    )
    cleaned, count = packs.sanitize_portable_text(raw)
    assert count >= 9
    assert "Use staged receipts" in cleaned and "<AR_STATE_ROOT>" in cleaned
    for private in ("E:\\", "C:\\", "/mnt/e", "/home/", "/Users/", "sam", "example.org",
                    "Co-Authored-By", "personal-route", "private-project"):
        assert private not in cleaned
    transcript = "User: private session request\nAdditional private details\nAssistant: private session result"
    assert packs.sanitize_portable_text(transcript) == ("<PRIVATE_TRANSCRIPT>", 1)
    for kind, value in (("github_token", "ghp_" + "a7" * 20),
                        ("openai_or_anthropic_key", "sk-" + "zB" * 20),
                        ("private_key_block", "-----BEGIN " + "OPENSSH PRIVATE KEY-----")):
        assert packs.scan_pack_files_for_secrets({"README.md": value}) == [{"path": "README.md", "kind": kind}]
        _refuses(ValueError, lambda: packs._portable(value), "contains a secret")


def _manifest(kind="skill_pack", version="1.0.0"):
    value = {
        "schema_version": 1, "pack_id": "repair-craft", "pack_kind": kind, "name": "Repair craft",
        "version": version, "description": "Repeatable repair procedures.", "author": "Craft contributors",
        "recommended_apps": [], "skills": [],
        "seasoning_receipt": {
            "mined_patterns": 0, "curated_lessons": 0, "knowledge_records": 0, "distilled_skills": 0,
            "redactions_applied": 0, "built_at": "2026-12-25T00:00:00+00:00",
        },
        "source": {"kind": "local", "repo_slug": None, "commit_sha": None, "tag": "v" + version},
    }
    if kind == "role_pack":
        value["role_template"] = {
            "capsule_kind": "worker", "objective": "Check the published work and save receipts.",
            "recommended_capabilities": ["implementation.read"], "can_create_children": False,
            "max_descendant_depth": 0, "model_tier_hint": "standard",
        }
    return value


def test_role_pack_manifest_has_closed_schema_and_strict_json():
    assert packs is not None, "Role pack support is missing"
    value = _manifest("role_pack")
    assert packs.validate_role_pack_manifest(value)["license"] == "MIT"
    for invalid in ("con", "lpt1", "A Role", "../role", "ab", "abc-"):
        _refuses(ValueError, lambda: packs.validate_role_pack_manifest({**value, "pack_id": invalid}), "pack_id")
    _refuses(ValueError, lambda: packs.validate_role_pack_manifest({**value, "future": True}), "schema")
    for key in ("project_ids", "model_route_ref"):
        changed = {**value, "role_template": {**value["role_template"], key: "personal"}}
        _refuses(ValueError, lambda: packs.validate_role_pack_manifest(changed), "schema")
    duplicate = json.dumps(value).replace('{"schema_version":', '{"schema_version": 1, "schema_version":', 1)
    _refuses(ValueError, lambda: packs.validate_role_pack_manifest(duplicate.encode()), "uplicate")


def test_master_role_template_supports_the_live_graph_depth():
    assert packs is not None, "Role pack support is missing"
    manifest = _manifest("role_pack")
    template = manifest["role_template"]
    template.update(capsule_kind="master_orchestrator", can_create_children=True,
                    max_descendant_depth=MAX_AGENT_GRAPH_CHILD_DEPTH)
    assert packs.validate_role_pack_manifest(manifest)["role_template"] == template
    template["max_descendant_depth"] += 1
    _refuses(ValueError, lambda: packs.validate_role_pack_manifest(manifest), "delegation")


def test_pack_secret_scan_covers_decoded_manifest_identifiers():
    assert packs is not None, "Role pack support is missing"
    token = "ghp_" + "a7" * 20
    manifest = _manifest("role_pack")
    manifest["role_template"]["recommended_capabilities"] = [token]
    encoded = json.dumps(manifest).replace(token, r"\u0067" + token[1:]).encode()
    assert not packs.scan_pack_files_for_secrets({packs.MANIFEST: encoded})
    _refuses(ValueError, lambda: packs._read_pack({packs.MANIFEST: encoded, "lessons.jsonl": b""}),
             "contains a secret")


def _archive(files, *, root="", info=None):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            zi = zipfile.ZipInfo(root + name)
            zi.filename = root + name
            archive.writestr(zi, data)
        if info is not None:
            archive.writestr(info, b"target")
    return stream.getvalue()


def test_zip_refuses_unsafe_members_and_oversize():
    assert packs is not None, "Role pack support is missing"
    for name in ("../escape", "/tmp/escape", "E:/escape", "skills/../escape", r"skills\escape"):
        _refuses(ValueError, lambda: packs._zip_files(_archive({name: b"x"})), "unsafe")
    symlink = zipfile.ZipInfo("skills/link.md")
    symlink.create_system = 3
    symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
    _refuses(ValueError, lambda: packs._zip_files(_archive({}, info=symlink)), "unsafe")
    _refuses(ValueError, lambda: packs._zip_files(_archive({"lessons.jsonl": b"a" * (packs.MAX_ENTRY + 1)})), "size")
    _refuses(ValueError, lambda: packs._zip_files(_archive({"README.md": b"a", "readme.md": b"b"})), "duplicate")


class _Fabric(OrchestratorFabric):
    master_capsule_id = "rocko"

    def __init__(self, root):
        self.state_root = root
        self.chat_backups = None
        self.event_store = MagicMock()
        self.self_build = SimpleNamespace(state_root=root)
        self.allowed = [CAPSULE, TARGET]
        self.permissions = []
        self.memory = CapsuleMemoryStore(root / "test-memory.sqlite3", per_capsule_dir=root / "capsule-memory")
        self.shared_lessons = SharedLessonsStore(root / "test-lessons.sqlite3")
        self.skill_packages = AgentSkillPackageAuthority(root, LearnedArtifactAuthority(root))
        self.ensure_fresh_calls = 0
        self.execution_archive = SimpleNamespace(ensure_fresh=self._record_ensure_fresh, mine_tool_patterns=self._mine)
        self.agent_graph = SimpleNamespace(snapshot=lambda: SimpleNamespace(capsules=[
            SimpleNamespace(
                capsule_id=capsule_id, name=capsule_id, capsule_kind="worker", parent_capsule_id="rocko",
                objective=r"Verify receipts under E:\private\project.", capability_ids=("implementation.read",),
                can_create_children=False, max_descendant_depth=0,
            ) for capsule_id in (CAPSULE, TARGET)
        ]))

    def history_authority(self, caller_id):
        return HistoricalRecallAuthority(caller_id, tuple(self.allowed), ())

    def require_capsule_permission(self, *, principal_id, capsule_id, permission):
        if capsule_id not in self.allowed:
            raise PermissionError("Unreadable role")
        self.permissions.append((principal_id, capsule_id, permission))

    def require_orchestrator_management_authority(self, **_):
        pass

    def _record_ensure_fresh(self, **_):
        self.ensure_fresh_calls += 1

    def _mine(self, *, authority, window_limit, min_support):
        assert 1 <= window_limit <= 500 and min_support >= 2
        assert len(authority.readable_capsule_ids) == 1
        return {"patterns": [
            {"pattern_id": "pat-receipts", "tool_sequence": ["tool.schema", "repository.read_range"],
             "support": 3, "success_rate": 1},
            {"pattern_id": "pat-inconsistent", "tool_sequence": ["tool.schema", "repository.search"],
             "support": 2, "success_rate": 0.5},
        ] if authority.readable_capsule_ids == (CAPSULE,) else []}


def _note(memory, capsule_id, memory_id, title, content, *, category="pattern", kind="note", revision=0):
    return memory.save(
        capsule_id=capsule_id, memory_id=memory_id, expected_revision=revision,
        title=title, content=content, kind=kind, tags=[], source=None, archived=False,
        outcome="unknown", command_id=f"save-{memory_id}-{revision}", actor="user",
        attributes={"category": category}, check=lambda: None,
    )["record"]


def _supply_craft(fabric):
    _note(fabric.memory, CAPSULE, "craft", "Check retained receipts",
          r"Compare the current result with the expected record in E:\private\results.", category="tool_insight")
    fabric.memory.save(
        capsule_id=CAPSULE, memory_id="auto-lesson-receipt", expected_revision=0, kind="episode",
        title="Learn from a verified result", content="Local episode details outside the learning field.",
        tags=["auto-lesson"], source="retained-episode", outcome="succeeded", archived=False,
        command_id="save-auto-lesson", actor="system:auto-lesson", check=lambda: None,
        attributes={"category": "pattern"}, episode={"learnings": "Compare independent receipts before reusing a result."},
    )
    _note(fabric.memory, CAPSULE, "schema", "Receipt fields", "A receipt contains a recorded terminal outcome.",
          category="fact", kind="knowledge")
    _note(fabric.memory, CAPSULE, "secret-past", "Birth story", "I was born on a private computer.",
          category="pattern")
    fabric.shared_lessons.publish(
        role_id=CAPSULE, title="Read the complete work record", topic="verification", summary="Review evidence.",
        lesson="Verify the saved owner and read the exact result before reporting completion.",
        source_capsule_id=CAPSULE, source_orq_id="rocko", enforce_policy=False,
    )


def _bindings(fabric, host):
    runtime = MagicMock()
    runtime.controller.fabric = fabric
    return {item.capability_id: item.handler for item in build_orchestrator_application_service_bindings(
        fabric, workflow_runtime=runtime, role_packs_host=host,
    )}


def test_distiller_role_scope_value_check_and_inert_inbox():
    assert packs is not None, "Role pack support is missing"
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        fabric = _Fabric(root)
        _supply_craft(fabric)
        context = ApplicationServiceContext("role-packs-test", ApplicationPrincipal.internal(USER, ()))
        bindings = _bindings(fabric, packs.RolePacksHost(root / "role_packs"))
        history = bindings["history.read"]
        manage = bindings["orchestrators.manage"]
        preview = history(context, {"action": "distill_skills_preview", "capsule_id": CAPSULE})
        assert fabric.ensure_fresh_calls == 0
        assert preview["mined_pattern_count"] == 1
        assert preview["curated_lesson_count"] == 3 and preview["knowledge_count"] == 1
        assert {item["source_kind"] for item in preview["candidates"]} == {"archive_pattern", "auto_lesson", "shared_lesson"}
        assert "private computer" not in json.dumps(preview)
        assert "Local episode details" not in json.dumps(preview)
        assert "Compare independent receipts" in json.dumps(preview)
        draft = next(item for item in preview["candidates"] if item["source_kind"] == "archive_pattern")
        stage = {"action": "distill_skills_stage", "capsule_id": CAPSULE,
                 **{key: draft[key] for key in ("name", "expected_sha256")}}
        _refuses(ApplicationServiceError, lambda: manage(context, {**stage, "expected_sha256": "a" * 64}), "Draft changed")
        receipt = manage(context, stage)
        assert receipt["mandatory_user_warning"] and receipt["status"] == "candidate_saved"
        assert not receipt["activation_performed"] and not receipt["qualification_performed"]
        stored = read_candidates(fabric.skill_packages, CAPSULE)["candidates"]
        assert [item["name"] for item in stored] == [draft["name"]]
        package = fabric.skill_packages.load(receipt["package_id"])
        assert set(package.requested_tools) == set(draft["allowed_tools"])
        refreshed = history(context, {"action": "distill_skills_preview", "capsule_id": CAPSULE})
        assert draft["name"] not in {item["name"] for item in refreshed["candidates"]}
        fabric.allowed.remove(CAPSULE)
        _refuses(ApplicationServiceError,
                 lambda: history(context, {"action": "distill_skills_preview", "capsule_id": CAPSULE}), "not readable")


def test_role_pack_round_trip_and_non_destructive_upgrade():
    assert packs is not None, "Role pack support is missing"
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        fabric = _Fabric(root)
        _supply_craft(fabric)
        host = packs.RolePacksHost(root / "role_packs")
        context = ApplicationServiceContext("role-pack-round-trip", ApplicationPrincipal.internal(USER, ()))
        manage = _bindings(fabric, host)["orchestrators.manage"]
        build = {"action": "role_packs_export_preview", "capsule_id": CAPSULE,
                 "pack_id": "repair-craft", "pack_kind": "role_pack", "version": "1.0.0"}

        def ship():
            preview = manage(context, build)
            assert preview["manifest"]["role_template"]["objective"].endswith("<WORKSPACE>")
            assert "private" not in json.dumps(preview)
            result = manage(context, {"action": "role_packs_export_zip", "capsule_id": CAPSULE,
                                      "plan_id": preview["plan_id"]})
            assert Path(result["path"]).parent == root / "role_packs" / "exports"
            return manage(context, {"action": "role_packs_preflight", "capsule_id": TARGET,
                                    "source_kind": "zip", "source": result["path"]})

        def install(plan):
            return manage(context, {"action": "role_packs_install", "capsule_id": TARGET,
                                    "plan_id": plan["plan_id"], "import_profile": False, "stage_skills": False})

        first = ship()
        assert first["install_kind"] == "fresh" and first["secret_scan"] == "passed"
        assert len(install(first)["changes"]["added"]) == 4
        local_item = next(item for item in first["lessons"] if item["title"] == "Check retained receipts")
        local_id = "role-pack-" + packs._stable_id("repair-craft", "lesson", local_item["item_id"])
        _note(fabric.memory, TARGET, local_id, local_item["title"], "Local edit", revision=1)
        _note(fabric.memory, TARGET, "private-history", "Private record", "Remember local work.", category="fact")
        _note(fabric.memory, CAPSULE, "craft", "Check retained receipts", "Upstream changed procedure", revision=1)
        _note(fabric.memory, CAPSULE, "schema", "Receipt fields", "Upstream changed knowledge",
              category="fact", kind="knowledge", revision=1)
        _note(fabric.memory, CAPSULE, "new", "New check", "Match the durable result to its exact reference.")
        build["version"] = "1.1.0"
        second = ship()
        assert second["install_kind"] == "upgrade" and second["installed_version"] == "1.0.0"
        result = install(second)
        assert result["changes"]["preserved"] == ["lesson/" + local_item["item_id"]]
        assert len(result["changes"]["added"]) == 1
        assert len(result["changes"]["updated"]) == 1
        assert fabric.memory.get(capsule_id=TARGET, memory_id=local_id, check=lambda: None)["content"] == "Local edit"
        assert fabric.memory.get(capsule_id=TARGET, memory_id="private-history",
                                 check=lambda: None)["content"] == "Remember local work."
        assert host.remove_pack("repair-craft", capsule_id=TARGET)["removed"]
        assert fabric.memory.get(capsule_id=TARGET, memory_id=local_id, check=lambda: None)["content"] == "Local edit"


def test_role_pack_github_preview_exact_commit_and_milestone():
    assert packs is not None, "Role pack support is missing"
    calls = []
    sha = "a" * 40

    def publish(payload):
        calls.append(payload)
        return {"commit_sha": sha, "repository": "contributor/repair-craft"}

    def search(query, page, limit, *, topic):
        assert query == "repair is:public" and page == 1 and limit == 20
        return {"items": [
            {"full_name": "contributor/repair-craft", "topics": [topic]},
            {"full_name": "contributor/private-craft", "topics": [topic], "private": True},
        ]}

    files = {packs.MANIFEST: json.dumps(_manifest()).encode(), "lessons.jsonl": b""}
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        fabric = _Fabric(root)
        _supply_craft(fabric)
        host = packs.RolePacksHost(
            root / "role_packs", github_publisher=publish, github_searcher=search,
            github_fetcher=lambda _url: (_archive(files, root="repo-commit/"), "contributor/repair-craft", sha),
        )
        host.configure_milestone(CAPSULE, 1)
        assert host.seasoning_summary(fabric, capsule_id=CAPSULE, principal_id=USER)["update_ready"]
        assert fabric.ensure_fresh_calls == 0
        found = host.search_github("repair", pack_kind="skill_pack")
        assert found["topic"] == "agent-rocko-skill"
        assert [item["full_name"] for item in found["items"]] == ["contributor/repair-craft"]
        preview = host.preflight(source_kind="github", source="https://github.com/contributor/repair-craft",
                                 principal_id=USER, target_capsule_id=TARGET)
        assert preview["source"]["commit_sha"] == sha
        host.github_fetcher = lambda _url: (b"", "contributor/repair-craft", sha[:-1])
        _refuses(ValueError, lambda: host.preflight(source_kind="github", source="https://github.com/contributor/repair-craft",
                                                   principal_id=USER, target_capsule_id=TARGET), "commit SHA")
        options = dict(principal_id=USER, capsule_id=CAPSULE, repo_name="repair-craft", visibility="private",
                       pack_id="repair-craft", pack_kind="skill_pack", version="1.0.0")
        _refuses(ValueError, lambda: host.publish_preview(fabric, **options, description="ghp_" + "X6" * 20),
                 "contains a secret")
        assert not calls
        preview = host.publish_preview(fabric, **options, description="Repeatable craft.\nCo-Authored-By: AI <bot@example.org>")
        assert preview["topic"] == "agent-rocko-skill"
        effect = dict(plan_id=preview["plan_id"], principal_id=USER, capsule_id=CAPSULE)
        _refuses(PermissionError, lambda: host.publish(**effect), "explicit approval")
        assert host.publish(**effect, is_person=True)["commit_sha"] == sha
        assert calls[0]["topic"] == "agent-rocko-skill"
        assert "Co-Authored-By" not in calls[0]["description"]
        seasoning = host.seasoning_summary(fabric, capsule_id=CAPSULE, principal_id=USER)
        assert not seasoning["update_ready"]
        registry = json.loads((host.root / "registry.json").read_text(encoding="utf-8"))
        assert registry["roles"][CAPSULE]["seasoning"] == seasoning


def test_connector_pack_publication_tags_exact_tree_without_forcing_branch():
    assert packs is not None, "Role pack support is missing"
    old, tree, commit = "1" * 40, "2" * 40, "3" * 40
    calls = []

    def request(method, url, *, headers, json_body=None):
        calls.append((method, url, json_body))
        if "/git/ref/tags/" in url:
            raise ConnectorNotFoundError("Missing tag")
        if url.endswith("/git/trees"):
            assert json_body == {"tree": [
                {"path": "lessons.jsonl", "mode": "100644", "type": "blob", "content": ""}
            ]}
            return 201, {"sha": tree}, {}
        if url.endswith("/git/commits"):
            assert json_body["parents"] == [old] and json_body["tree"] == tree
            return 201, {"sha": commit}, {}
        if url.endswith("/git/refs"):
            return 201, {"ref": "refs/tags/v1.1.0", "object": {"sha": commit}}, {}
        return 200, {}, {}

    def execute(operation, _token, arguments):
        assert operation == "update_repository" and arguments["topics"] == ["agent-rocko-role"]

    adapter = SimpleNamespace(
        api=SimpleNamespace(request=request), _headers=lambda _: {},
        _repository_url=lambda owner, repo: "https://api.github.com/repos/" + owner + "/" + repo,
        _branch_sha=lambda *_args, **_kwargs: old, execute=execute,
    )
    payload = {
        "expected_repository": "owner/repair-craft", "expected_commit_sha": old, "visibility": "private",
        "role_pack_version": "1.1.0", "commit_message": "Publish a reviewed pack",
        "description": "Reusable craft", "topic": "agent-rocko-role",
        "file_contents": [{"path": "lessons.jsonl", "content_bytes": b""}],
    }
    result = rocko_apps_host._publish_role_pack_tree(
        adapter, "unused", payload, owner="owner", repo="repair-craft",
        repository={"private": True, "default_branch": "main"},
    )
    assert result["tag"] == "v1.1.0" and result["commit_sha"] == commit
    assert next(body for method, _, body in calls if method == "PATCH") == {"force": False, "sha": commit}


def test_pack_effects_need_exact_person_card():
    assert packs is not None, "Role pack support is missing"
    invocation = SimpleNamespace(tool_id="application.orchestrators.manage",
                                 arguments={"payload": {"action": "role_packs_install"}})
    assert task_execution_authorization.role_pack_effect_requires_card(invocation)
    invocation.arguments["payload"]["action"] = "role_packs_preflight"
    assert not task_execution_authorization.role_pack_effect_requires_card(invocation)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        fabric = _Fabric(root)
        context = ApplicationServiceContext("role-pack-agent", ApplicationPrincipal.internal("capsule/" + TARGET, ()))
        handler = _bindings(fabric, packs.RolePacksHost(root / "role_packs"))["orchestrators.manage"]
        _refuses(ApplicationServiceError,
                 lambda: handler(context, {"action": "role_packs_install", "capsule_id": TARGET, "plan_id": "bad"}),
                 "exact approval")


def test_role_packs_navigation_and_dom_workflow():
    ui = Path(__file__).resolve().parents[2] / "src" / "agent_rocko" / "ui"
    assert _UI_ASSET_SPECS.get("/ui/role-packs-panel.js", (None,))[0] == "role-packs-panel.js"
    app = (ui / "app.js").read_text(encoding="utf-8")
    assert '["work.role_packs", rolePacksRenderer]' in app
    navigation = app.split("const NAVIGATION = [", 1)[1].split("const THEMES =", 1)[0]
    assert navigation.count("includes:") == 61
    tab = next(line for line in navigation.splitlines() if 'id: "role_packs", label:' in line)
    assert all(word not in tab.lower() for word in ("bounded", "canonical", "authoritative", "capsule", "provenance"))
    panel = ui / "role-packs-panel.js"
    js = panel.read_text(encoding="utf-8")
    assert all(word not in js for word in ("innerHTML", "eval(", "new Function", ".onclick"))
    script = Path(__file__).resolve().parents[1] / "ui" / "role-packs-panel.test.mjs"
    try:
        js_cmd = javascript_test_command()
    except (OSError, ValueError):
        node_bin = shutil.which("node")
        assert node_bin, "Node.js is required to run role-packs-panel.test.mjs"
        js_cmd = [node_bin, "--test"]
    result = subprocess.run(js_cmd + [str(script)], text=True,
                            capture_output=True, timeout=20, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_skill_pack_allows_optional_readme_and_license_with_public_links_and_blocks_leaks():
    assert packs is not None, "Role pack support is missing"
    manifest_bytes = json.dumps(_manifest("skill_pack")).encode("utf-8")
    # Backward compatibility: skill_pack without README.md / LICENSE remains valid.
    loaded, _, _ = packs._read_pack({packs.MANIFEST: manifest_bytes, "lessons.jsonl": b""})
    assert loaded["pack_kind"] == "skill_pack"

    # Public GitHub README.md with cross-links, Wiki links, prose slashes, and MIT LICENSE is accepted.
    readme = (
        "# Repair Craft Skill Pack\n\n"
        "Curated 2D/3D and CI/CD workflows for [Agent Rocko](https://github.com/aivrar/AgentRocko).\n"
        "See the [Wiki](https://github.com/aivrar/rocko-gamedev-skills/wiki) for details.\n"
    ).encode("utf-8")
    license_bytes = b"MIT License\n\nCopyright (c) Craft contributors\n"
    loaded_with_docs, _, _ = packs._read_pack({
        packs.MANIFEST: manifest_bytes,
        "lessons.jsonl": b"",
        "README.md": readme,
        "LICENSE": license_bytes,
    })
    assert loaded_with_docs["pack_id"] == "repair-craft"

    # Secrets, local paths, emails, SSH remotes, and AI trailers inside skill_pack README.md are still refused.
    _refuses(
        ValueError,
        lambda: packs._read_pack({
            packs.MANIFEST: manifest_bytes,
            "lessons.jsonl": b"",
            "README.md": ("Token: ghp_" + "a7" * 20).encode("utf-8"),
        }),
        "contains a secret",
    )
    for leaky in (
        r"Stored at E:\AgentRocko\private\notes.txt",
        "Contact private@example.org",
        "Remote ssh://git@forge.example.org/org/private.git",
        "Co-Authored-By: AI Assistant <bot@example.org>",
        "My name is Sam and this is my birth story.",
    ):
        _refuses(
            ValueError,
            lambda text=leaky: packs._read_pack({
                packs.MANIFEST: manifest_bytes,
                "lessons.jsonl": b"",
                "README.md": text.encode("utf-8"),
            }),
            "identifying content",
        )


def test_skill_pack_export_generates_readme_and_license_and_preserves_existing_topics():
    assert packs is not None, "Role pack support is missing"
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        fabric = _Fabric(root)
        _supply_craft(fabric)
        host = packs.RolePacksHost(root / "role_packs")
        files, _, _ = host._build(
            fabric,
            principal_id=USER,
            capsule_id=CAPSULE,
            pack_id="repair-craft",
            pack_kind="skill_pack",
            version="1.0.0",
        )
        assert "README.md" in files and "LICENSE" in files
        assert b"MIT License" in files["LICENSE"]

    # Existing repository discoverability topics are preserved alongside the required pack topic.
    merged = rocko_apps_host._merge_repository_topics(
        {"topics": ["agent-rocko", "gamedev"]},
        "agent-rocko-skill",
    )
    assert merged == ["agent-rocko", "gamedev", "agent-rocko-skill"]


def test_deep_production_skill_procedures_up_to_32kb_stage_cleanly():
    assert packs is not None, "Role pack support is missing"
    deep_body = (
        "# Physically coherent lighting and shadows\n\n"
        + ("Measure direct sun to sky irradiance ratios in linear HDR buffers and clamp texel-snapped cascades cleanly.\n" * 95)
    ).strip()
    assert 8000 < len(deep_body) < 32768
    item = {
        "name": "deep-render-craft",
        "description": "Author physically coherent lighting and shadow cascades.",
        "file": "skills/deep-render-craft.md",
        "allowed_tools": [],
    }
    doc = packs._skill_document(item["name"], item["description"], deep_body, []).encode("utf-8")
    manifest = _manifest("skill_pack", "2.0.0")
    manifest["skills"] = [item]
    manifest["seasoning_receipt"]["distilled_skills"] = 1
    files = {
        packs.MANIFEST: json.dumps(manifest).encode("utf-8"),
        "lessons.jsonl": b"",
        item["file"]: doc,
    }
    loaded_manifest, _, _ = packs._read_pack(files)
    assert loaded_manifest["version"] == "2.0.0"
    assert len(loaded_manifest["skills"]) == 1
    assert len(packs._skill_procedure(doc, item)) == len(deep_body)

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        fabric = _Fabric(root)
        sha = "a" * 40
        host = packs.RolePacksHost(
            root / "role_packs",
            github_fetcher=lambda _url: (_archive(files, root="repo-deep/"), "contributor/deep-craft", sha),
        )
        preview = host.preflight(
            source_kind="github",
            source="https://github.com/contributor/deep-craft",
            principal_id=USER,
            target_capsule_id=TARGET,
        )
        assert preview["secret_scan"] == "passed"
        installed = host.install(
            preview["plan_id"],
            fabric=fabric,
            agent_profiles=None,
            principal_id=USER,
            target_capsule_id=TARGET,
            is_person=True,
            import_profile=False,
            import_lessons=True,
            stage_skills=True,
        )
        assert installed["skills"][0]["status"] == "candidate_saved"

    oversized_doc = packs._skill_document(item["name"], item["description"], "x" * 32769, []).encode("utf-8")
    _refuses(
        ValueError,
        lambda: packs._read_pack({
            packs.MANIFEST: json.dumps(manifest).encode("utf-8"),
            "lessons.jsonl": b"",
            item["file"]: oversized_doc,
        }),
        "bounded UTF-8",
    )


"""Swarm P0 security & authorization regression tests (Core-01 / Core-02 / Core-03 / Cross-01)."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import orchestrator_levels as levels
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.chat_secret_guard import detect_known_provider_secret, detect_unvaulted_secret
from agent_rocko.distro_containment import (
    ContainedProcessRecord,
    DistroContainmentError,
    DistroProcessContainment,
)
from agent_rocko.endpoint_key_intake import MAX_BYTES, import_chat_keys
from agent_rocko.gguf_safety_scanner import build_clean_gguf_copy, scan_gguf_file
from agent_rocko.harness_settings import HarnessSettingsStore, defaults
from agent_rocko.mediated_tool_contracts import (
    MediatedToolApproval,
    MediatedToolGrantRefused,
    MediatedToolInvalidArguments,
)
from agent_rocko.process_identity import ProcessIdentityObservation
from agent_rocko.review_authority import (
    ReviewAuthorityState,
    ReviewBinding,
    ReviewVerdict,
    record_review_verdict,
)
from agent_rocko.shared_lessons import DEFAULT_LESSON_POLICY, SharedLessonsStore
from agent_rocko.standing_autonomous_grants import StandingAutonomousGrantAuthority
from agent_rocko.task_browser_permissions import _verify_session_lineage
from agent_rocko.task_canvas_permissions import permits as canvas_permits
from agent_rocko.task_execution_authorization import (
    _APPLICATION_RESTART,
    _APPLICATION_UPDATE,
    _CARD_ONLY_ACTIONS,
    _POLICY_VERSION,
    TaskExecutionAuthorization,
    _card_only_payload,
    _lifting_switch,
    _retires_agents,
    ecosystem_pack_effect_requires_card,
    requires_local_card_approval,
    role_pack_effect_requires_card,
)
from agent_rocko.workflow_creative_effects import (
    CREATIVE_EFFECT_ALLOWED_APP_IDS,
    CREATIVE_EFFECT_ROLE_ID,
    ScopedCreativeEffectAuthority,
    preflight_creative_effect,
)

from . import test_gguf_safety_scanner as gguf_tests
from .test_full_auto_stop_switches import ALL, AT, _in_worker
from .test_orchestrator_levels import _save
from .test_task_execution_authorization import PROMPT, USER, grant, invocation, task  # noqa: F401
from .test_workflow_task_requirements import create_from_user


# ---------------------------------------------------------------------------
# 1. CRIT-01 + Core-02 HIGH-01, HIGH-02, MED-03 (workflow_creative_effects.py)
# ---------------------------------------------------------------------------


def test_crit01_creative_worker_apps_allowlist_and_exclusions(task, monkeypatch):  # noqa: F811
    monkeypatch.setattr(AT, frozenset())
    grant(task, maximum=16)

    expected_allowlist = frozenset({
        "rocko-motion-studio",
        "rocko-daw",
        "rocko-3d-studio",
        "rocko-cad-studio",
        "rocko-game-studio",
        "rocko-talking-studio",
        "rocko-lora-studio",
    })
    assert CREATIVE_EFFECT_ALLOWED_APP_IDS == expected_allowlist

    def check(scenario, document, authority):
        config = scenario.controller._journal(scenario.workflow_id).snapshot()["config"]
        original_request = config["original_request"]
        scenario.fabric.task_execution_authority = authority
        scoped = ScopedCreativeEffectAuthority(
            scenario.fabric, authority, original_request=original_request
        )

        # Every creative-studio allowlisted app is permitted.
        for app_id in sorted(expected_allowlist):
            call = invocation(scenario, document, "invoke", "application.apps.actions", nonce=app_id)
            call.role_id = CREATIVE_EFFECT_ROLE_ID
            call.arguments = {"payload": {"action": "invoke", "app_id": app_id, "tool": "render"}}
            approval = scoped.authorize(call)
            assert approval is not None, app_id

        # Forbidden/privileged and unknown apps are strictly refused.
        for blocked_app in (
            "rocko-code-ide",
            "rocko-torrent",
            "rocko-train-studio",
            "rocko-app-manager",
            "demo-app",
            "unknown-custom-app",
            "",
            None,
        ):
            call = invocation(
                scenario, document, "invoke", "application.apps.actions", nonce=f"bad-{blocked_app}"
            )
            call.role_id = CREATIVE_EFFECT_ROLE_ID
            payload = {"action": "invoke", "tool": "run"}
            if blocked_app is not None:
                payload["app_id"] = blocked_app
            call.arguments = {"payload": payload}
            with pytest.raises(MediatedToolGrantRefused, match="creative-studio allowlist"):
                scoped.authorize(call)

    _in_worker(task, check)


def test_core02_high01_and_high02_creative_worker_no_standing_burn_and_no_never_asks_bypass(
    task, monkeypatch
):  # noqa: F811
    # Enable full_auto_never_asks at start to verify HIGH-02 (never_asks cannot bypass comfy preview).
    monkeypatch.setattr(AT, ALL)
    grant(task, maximum=4)

    def check(scenario, document, authority):
        config = scenario.controller._journal(scenario.workflow_id).snapshot()["config"]
        original_request = config["original_request"]
        scenario.fabric.task_execution_authority = authority
        scenario.fabric.comfy_model_binding_preview = lambda _payload: False

        # Give parent capsule an active user_chat standing grant AND spy on authorize_user_chat!
        standing_calls = []
        orig_user_chat = authority.standing.authorize_user_chat

        def spy_user_chat(*args, **kwargs):
            standing_calls.append((args, kwargs))
            return orig_user_chat(*args, **kwargs)

        monkeypatch.setattr(authority.standing, "authorize_user_chat", spy_user_chat)
        monkeypatch.setattr(authority.standing, "has_any_grants", lambda _owner: True)
        monkeypatch.setattr(authority.standing, "has_reservation", lambda _owner, _sha: False)
        monkeypatch.setattr(authority.standing, "turn_effect_count", lambda _owner, _rid: 0)

        scoped = ScopedCreativeEffectAuthority(
            scenario.fabric, authority, original_request=original_request
        )
        call = invocation(scenario, document, "model_bind", "application.comfy.manage", nonce="bind-1")
        call.role_id = CREATIVE_EFFECT_ROLE_ID
        call.arguments = {"payload": {"action": "model_bind", "dry_run": False}}

        # HIGH-02: never_asks MUST NOT bypass comfy_model_binding_preview!
        # HIGH-01: refusal MUST NOT enter standing.authorize_user_chat or burn standing budget!
        with pytest.raises(MediatedToolGrantRefused):
            scoped.authorize(call)
        assert standing_calls == []

        # Passing a standing-approval-* as previous is rejected BEFORE entering authorize().
        now = time.time_ns()
        fake_standing = MediatedToolApproval(
            "standing-approval-deadbeef",
            call.invocation_sha256,
            "user",
            now,
            now + 60 * 10**9,
        )
        with pytest.raises(MediatedToolGrantRefused, match="standing autonomous grant"):
            scoped.authorize(call, previous=fake_standing)
        assert standing_calls == []

        # With preview=True, model_bind succeeds cleanly under the parent Full Auto grant.
        scenario.fabric.comfy_model_binding_preview = lambda _payload: True
        approval = scoped.authorize(call)
        assert approval is not None
        assert approval.approval_id.startswith("execution-approval-")

    _in_worker(task, check)


def test_core02_med03_preflight_uses_origin_request_id_for_standing_turn_count(
    monkeypatch,
):
    now = time.time_ns()
    seen_request_ids: list[str] = []

    class _Standing:
        @staticmethod
        def has_any_grants(_owner):
            return True

        @staticmethod
        def turn_effect_count(_owner, rid):
            seen_request_ids.append(rid)
            return 2

    authority = SimpleNamespace(
        standing=_Standing(),
        expiry_of=lambda _val, _orig: now + 3600 * 10**9,
    )
    owner = SimpleNamespace(capsule_id="rocko")
    event = SimpleNamespace(correlation_id="corr-fallback-1")
    value = {
        "policy_version": 87,
        "granted_at_ns": now - 10**9,
        "options": {"mode": "full_auto", "max_effects": 3},
    }

    # Case 1: origin has explicit request_id -> preflight MUST pass origin["request_id"].
    monkeypatch.setattr(
        "agent_rocko.workflow_creative_effects._load_user_full_auto_grant",
        lambda _f, _req: (authority, owner, event, {"request_id": "explicit-origin-req-id-99"}, value, [], False),
    )
    info = preflight_creative_effect(SimpleNamespace(), {}, require_remaining=True)
    assert seen_request_ids == ["explicit-origin-req-id-99"]
    assert info["effects_used"] == 2
    assert info["effects_remaining"] == 1

    # Case 2: origin lacks request_id -> falls back to event.correlation_id.
    seen_request_ids.clear()
    monkeypatch.setattr(
        "agent_rocko.workflow_creative_effects._load_user_full_auto_grant",
        lambda _f, _req: (authority, owner, event, {}, value, [], False),
    )
    info2 = preflight_creative_effect(SimpleNamespace(), {}, require_remaining=True)
    assert seen_request_ids == ["corr-fallback-1"]
    assert info2["effects_used"] == 2


# ---------------------------------------------------------------------------
# 2. CRIT-02 / SEC-08 & SEC-11 (task_execution_authorization.py)
# ---------------------------------------------------------------------------


def test_crit02_sec08_apps_lifecycle_and_server_network_blocked_under_never_asks(
    task, monkeypatch
):  # noqa: F811
    assert _POLICY_VERSION == 87
    monkeypatch.setattr(AT, ALL)
    grant(task, maximum=20)

    lifecycle_actions = (
        "install",
        "update",
        "remove",
        "scaffold",
        "wrap_github",
        "enable",
        "disable",
        "publish",
    )
    for action in lifecycle_actions:
        assert ("application.apps.actions", action) in _CARD_ONLY_ACTIONS
        assert _lifting_switch("application.apps.actions", {"action": action}) is None
        inv = SimpleNamespace(
            tool_id="application.apps.actions",
            arguments={"payload": {"action": action, "app_id": "demo"}},
        )
        assert requires_local_card_approval(inv) is True

    for server_tool in ("application.server.manage", "application.server.manage.effects"):
        assert (server_tool, "network.configure") in _CARD_ONLY_ACTIONS
        assert _lifting_switch(server_tool, {"action": "network.configure"}) is None
        inv = SimpleNamespace(
            tool_id=server_tool,
            arguments={"payload": {"action": "network.configure", "public_host": "0.0.0.0"}},
        )
        assert requires_local_card_approval(inv) is True

    # Non-lifecycle app invoke stays allowed under Policy v87 and is not a local-only card.
    assert requires_local_card_approval(
        SimpleNamespace(
            tool_id="application.apps.actions",
            arguments={"payload": {"action": "invoke", "app_id": "rocko-daw"}},
        )
    ) is False

    def check(scenario, document, authority):
        for action in lifecycle_actions:
            call = invocation(scenario, document, action, "application.apps.actions", nonce=f"lc-{action}")
            assert authority.authorize(call) is None, action
        net_call = invocation(scenario, document, "network.configure", "application.server.manage", nonce="net-1")
        assert authority.authorize(net_call) is None
        # Policy v87 allowed action still works.
        invoke_call = invocation(scenario, document, "invoke", "application.apps.actions", nonce="inv-ok")
        assert authority.authorize(invoke_call) is not None

    _in_worker(task, check)


def test_sec11_restart_update_fails_closed_when_caller_unknown_and_mixed_envelope_rejected(
    task,
):  # noqa: F811
    _scenario, _runtime, authority = task

    # Missing operation_id => caller_orchestrator returns None => MUST fail closed!
    for tool_id, arguments in (
        (_APPLICATION_RESTART, {}),
        (_APPLICATION_UPDATE, {"candidate_id": "c1", "checkpoint_id": "k1"}),
    ):
        inv = SimpleNamespace(
            tool_id=tool_id,
            arguments=arguments,
            operation_id=None,
            workload_id=None,
            workload_attempt=None,
        )
        with pytest.raises(MediatedToolGrantRefused, match="Only the user or main Rocko"):
            authority.authorize(inv)

    # Mixed payload + payload_json envelope raises MediatedToolInvalidArguments everywhere!
    mixed_manage = SimpleNamespace(
        tool_id="application.orchestrators.manage",
        arguments={
            "payload": {"action": "retire_capsules"},
            "payload_json": '{"action":"capabilities"}',
        },
    )
    for fn in (
        _card_only_payload,
        _retires_agents,
        role_pack_effect_requires_card,
        ecosystem_pack_effect_requires_card,
        requires_local_card_approval,
    ):
        with pytest.raises(MediatedToolInvalidArguments):
            fn(mixed_manage)


# ---------------------------------------------------------------------------
# 3. CRIT-03 / SEC-01 (orchestrator_levels.py + task_execution_authorization.py)
# ---------------------------------------------------------------------------


def test_crit03_sec01_permission_blend_cannot_bypass_sub_orchestrator_scope_or_card(
    task, monkeypatch
):  # noqa: F811
    scenario, runtime, authority = task
    monkeypatch.setattr(AT, ALL)
    _save(scenario, orchestrator_levels={"rocko": "full_auto", "sub-1": "full_auto"})
    grant(task, maximum=4)

    # Make the worker governed by sub-1 (not rocko), and rocko is NOT in sub-1's subtree.
    monkeypatch.setattr(levels, "governing", lambda _fabric, _cid: "sub-1")
    monkeypatch.setattr(levels, "in_subtree", lambda _fabric, orch, target: orch == target)

    def check(scenario, document, auth):
        current = HarnessSettingsStore(scenario.fabric.state_root).snapshot()
        # Sub-orchestrator attempts to use permission_blend + settings overriding rocko's level.
        blend_payload = {
            "action": "endpoints.harness_save",
            "permission_blend": "blended",
            "settings": {
                **current["settings"],
                "orchestrator_levels": {"rocko": "read_only", "sub-1": "full_auto"},
                "fast_path": False,
            },
            "expected_revision": current["revision"],
            "command_id": "sub-blend-escape",
        }
        call = invocation(scenario, document, tool="application.models.fleet.effects", nonce="blend-sub")
        call.arguments = {"payload": blend_payload}

        # _changes_person_only MUST return True for permission_blend saves.
        assert auth._changes_person_only(call, blend_payload) is True

        # check_harness_save_scope MUST refuse sub-orchestrator modifying rocko / global defaults!
        with pytest.raises(MediatedToolGrantRefused, match="Sub-orchestrator sub-1 cannot change"):
            auth.authorize(call)

        # Even for master rocko under full_auto_never_asks, permission_blend MUST require an approval card!
        monkeypatch.setattr(levels, "governing", lambda _fabric, _cid: "rocko")
        rocko_blend = {
            "action": "endpoints.harness_save",
            "permission_blend": "strict",
            "settings": {**current["settings"]},
            "expected_revision": current["revision"],
            "command_id": "rocko-blend-card",
        }
        rocko_call = invocation(scenario, document, tool="application.models.fleet.effects", nonce="blend-rocko")
        rocko_call.arguments = {"payload": rocko_blend}
        assert auth._changes_person_only(rocko_call, rocko_blend) is True
        assert auth.authorize(rocko_call) is None

    _in_worker(task, check)


# ---------------------------------------------------------------------------
# 4. CRIT-04 / SEC-02 (task_execution_authorization.py)
# ---------------------------------------------------------------------------


def test_crit04_sec02_unlisted_browser_actions_never_lifted_by_never_asks(
    task, monkeypatch
):  # noqa: F811
    monkeypatch.setattr(AT, ALL)
    grant(task, maximum=16)

    unlisted_actions = (
        "upload",
        "research",
        "har.export",
        "trace.export",
        "route.set",
        "journal.clear",
        "snapshot.save",
    )
    for action in unlisted_actions:
        assert _lifting_switch("application.browser.control.effects", {"action": action}) is None

    def check(scenario, document, authority):
        for action in unlisted_actions:
            call = invocation(
                scenario, document, action, "application.browser.control.effects", nonce=f"br-{action}"
            )
            call.arguments = {"payload": {"action": action, "session_id": "foreign-sess-1"}}
            assert authority.authorize(call) is None, action

    _in_worker(task, check)


# ---------------------------------------------------------------------------
# 5. CRIT-05 / C-01 (shared_lessons.py)
# ---------------------------------------------------------------------------


def test_crit05_c01_shared_lessons_isolation_role_only_fail_closed_and_ownership(tmp_path: Path):
    store = SharedLessonsStore(tmp_path / "shared-lessons.sqlite3")
    store.save_policy(
        {
            **DEFAULT_LESSON_POLICY,
            "shared_lesson_publish_mode": "auto",
            "shared_lesson_read_mode": "all",
            "isolated_orq_ids": ["orq-a"],
        },
        actor="user",
        expected_revision=0,
    )

    # orq-a publishes a private lesson (forced to scope='orq').
    private = store.publish(
        role_id="worker.application-service",
        topic="internal-pipeline",
        title="Secret internal rule",
        summary="Only for orq-a",
        lesson="Private workflow convention for orq-a only",
        source_capsule_id="cap-a",
        source_orq_id="orq-a",
        scope="global",
    )
    assert private["scope"] == "orq"

    # Explicit scope="orq" MUST still enforce caller_orq_id isolation!
    leaked = store.search(scope="orq", caller_orq_id="orq-b", enforce_read_policy=True)
    assert leaked["total"] == 0
    assert leaked["lessons"] == []

    # Owning orq-a still sees its own private lesson with scope="orq".
    own = store.search(scope="orq", caller_orq_id="orq-a", enforce_read_policy=True)
    assert own["total"] == 1
    assert own["lessons"][0]["lesson_id"] == private["lesson_id"]

    # role_only read policy fails closed when caller_role_id is None or empty/blank.
    store.save_policy(
        {
            **DEFAULT_LESSON_POLICY,
            "shared_lesson_publish_mode": "auto",
            "shared_lesson_read_mode": "role_only",
        },
        actor="user",
        expected_revision=1,
    )
    global_lesson = store.publish(
        role_id="reviewer.independent",
        topic="review-checks",
        title="Verify sha256",
        summary="Always compare sha256",
        lesson="Check file digest before approval",
        source_capsule_id="rev-1",
        source_orq_id="rocko",
        scope="global",
    )
    for missing_role in (None, "", "   "):
        res = store.search(enforce_read_policy=True, caller_role_id=missing_role, caller_orq_id="rocko")
        assert res["total"] == 0
        assert res["lessons"] == []
    allowed_role = store.search(
        enforce_read_policy=True, caller_role_id="reviewer.independent", caller_orq_id="rocko"
    )
    assert allowed_role["total"] == 1
    assert allowed_role["lessons"][0]["lesson_id"] == global_lesson["lesson_id"]

    # Ownership check on update: foreign orq AND foreign capsule cannot overwrite existing lesson_id!
    with pytest.raises(PermissionError, match="another orchestrator"):
        store.publish(
            lesson_id=private["lesson_id"],
            role_id="worker.application-service",
            topic="internal-pipeline",
            title="Hijacked!",
            summary="Poisoned",
            lesson="Injected instructions",
            source_capsule_id="cap-b",
            source_orq_id="orq-b",
            scope="global",
        )
    with pytest.raises(PermissionError, match="another capsule or user"):
        store.publish(
            lesson_id=global_lesson["lesson_id"],
            role_id="reviewer.independent",
            topic="review-checks",
            title="Hijacked by sibling capsule!",
            summary="Poisoned",
            lesson="Injected instructions",
            source_capsule_id="other-cap",
            source_orq_id="rocko",
            scope="global",
        )
    # Original owner capsule in same orq can update cleanly.
    updated = store.publish(
        lesson_id=global_lesson["lesson_id"],
        role_id="reviewer.independent",
        topic="review-checks",
        title="Verify sha256 v2",
        summary="Always compare sha256",
        lesson="Updated lesson body",
        source_capsule_id="rev-1",
        source_orq_id="rocko",
        scope="global",
    )
    assert updated["title"] == "Verify sha256 v2"
    # User override (caller_is_user=True) can still edit any lesson.
    user_edit = store.publish(
        lesson_id=private["lesson_id"],
        role_id="worker.application-service",
        topic="internal-pipeline",
        title="User curated",
        summary="Curated by user",
        lesson="Cleaned by user",
        source_capsule_id="user",
        source_orq_id="rocko",
        scope="global",
        caller_is_user=True,
    )
    assert user_edit["title"] == "User curated"


# ---------------------------------------------------------------------------
# 6. SEC-03 / SEC-09 (standing_autonomous_grants.py)
# ---------------------------------------------------------------------------


def test_sec03_mailbox_wake_checks_orchestrator_levels_before_burning_budget(monkeypatch):
    class _FakeLease:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    reserved_calls: list[dict] = []
    owner = SimpleNamespace(capsule_id="owner-orch", session="sess-1")
    notice = SimpleNamespace(
        request_id="wake-req-1",
        as_dict=lambda: {"wake": {"messages": [{"sender_kind": "agent", "sender_agent_id": "peer-1"}]}},
    )

    auth = object.__new__(StandingAutonomousGrantAuthority)
    auth.fabric = SimpleNamespace()
    auth._acquire_lease = lambda _cid: _FakeLease()
    auth._validate_wake_origin = lambda _origin: (owner, SimpleNamespace(), notice)
    auth._read_capsule_standing_events = lambda _owner: pytest.fail(
        "Should not read/burn standing grants when orchestrator level refuses"
    )
    auth._reserve_or_revalidate = lambda **kwargs: reserved_calls.append(kwargs)

    checked_args: list[dict] = []

    def refuse_level(**kwargs):
        checked_args.append(kwargs)
        raise MediatedToolGrantRefused("Owner is on Read only")

    auth._check_orchestrator_levels = refuse_level

    inv = SimpleNamespace(tool_id="application.orchestrators.manage", invocation_sha256="a" * 64)
    origin = {"kind": "mailbox_wake", "capsule_id": "owner-orch"}

    # Fresh authorization (previous=None) returns None and never burns budget.
    res = auth.authorize_mailbox_wake(
        invocation=inv,
        origin=origin,
        caller="sub-worker",
        context=SimpleNamespace(),
        payload={"action": "memory_save"},
        public_search=False,
        previous=None,
    )
    assert res is None
    assert reserved_calls == []
    assert checked_args == [{
        "caller": "sub-worker",
        "owner_id": "owner-orch",
        "for_coordination": False,
        "allow_ask_risky": True,
    }]

    # Revalidation (previous!=None) raises MediatedToolGrantRefused.
    now = time.time_ns()
    with pytest.raises(MediatedToolGrantRefused, match="Read only"):
        auth.authorize_mailbox_wake(
            invocation=inv,
            origin=origin,
            caller="sub-worker",
            context=SimpleNamespace(),
            payload={"action": "memory_save"},
            public_search=False,
            previous=MediatedToolApproval("standing-approval-1", "a" * 64, "user", now, now + 60 * 10**9),
        )


def test_sec09_grant_permits_action_rejects_ecosystem_pack_and_local_card_actions():
    auth = object.__new__(StandingAutonomousGrantAuthority)
    auth.fabric = SimpleNamespace()
    auth.task_authority = SimpleNamespace(_changes_person_only=lambda _inv, _payload: False)

    grant_payload = {"allowed_tools": (), "allowed_trigger_kinds": ("mailbox_wake", "user_chat")}
    for action in ("ecosystem_pack_install", "ecosystem_pack_remove", "ecosystem_pack_test"):
        inv = SimpleNamespace(
            tool_id="application.orchestrators.manage",
            arguments={"payload": {"action": action, "pack_id": "browser.blood_browser"}},
        )
        assert ecosystem_pack_effect_requires_card(inv) is True
        assert auth._grant_permits_action(
            grant_payload,
            invocation=inv,
            origin={"kind": "mailbox_wake"},
            caller="rocko",
            context=SimpleNamespace(),
            payload={"action": action, "pack_id": "browser.blood_browser"},
            public_search=False,
        ) is False


# ---------------------------------------------------------------------------
# 7. SEC-04 (chat_secret_guard.py)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_label"),
    [
        ("api_key=MySuperSecretKey1234567890", "labeled credential"),
        ("API_KEY: MySuperSecretKey1234567890", "labeled credential"),
        ("access_token: MySuperSecretToken1234567890", "labeled credential"),
        ("password: MySuperSecretPassword12345", "labeled credential"),
        ("Authorization: Bearer AbCdEf1234567890GhIjKl", "Bearer token"),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEA", "private key"),
        ("-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkq", "private key"),
        ("sk-svcacct-" + "Ab1Cd2Ef3Gh4Ij5Kl6Mn_xyz", "OpenAI API key"),
        ("sk-admin-" + "Ab1Cd2Ef3Gh4Ij5Kl6Mn-xyz", "OpenAI API key"),
        ("ASIA" + "IOSFODNN7EXAMPLE", "AWS access key"),
        ("DATABASE_URL=postgres://admin:SuperSecretPass99@db.example.com/prod", "credentialed URL"),
        ("Clone https://alice:MyPass99Secret@git.example.com/org/repo.git", "credentialed URL"),
    ],
)
def test_sec04_chat_secret_guard_catches_expanded_secret_formats(text, expected_label):
    assert detect_unvaulted_secret(text) == expected_label


def test_sec04_known_provider_and_zero_false_positives():
    assert detect_known_provider_secret("ASIA" + "IOSFODNN7EXAMPLE") == "AWS access key"
    assert detect_known_provider_secret("-----BEGIN EC PRIVATE KEY-----") == "private key"
    assert detect_known_provider_secret("Authorization: Bearer AbCdEf1234567890GhIjKl") == "Bearer token"
    assert detect_known_provider_secret("postgres://admin:SuperSecretPass99@db.example.com/prod") == "credentialed URL"

    # Zero false positives on ordinary URLs, placeholders, and shell refs.
    for safe_text in (
        "CALLBACK_SECRET=https://example.com/oauth/callback?state=abc123",
        "DATABASE_URL=postgres://user:${DB_PASS}@localhost/app",
        "DATABASE_URL=postgres://user:password@localhost/app",
        "Authorization: Bearer ${MY_BEARER_TOKEN}",
        "api_key=your_key_here",
        "password: short",
    ):
        assert detect_unvaulted_secret(safe_text) is None, safe_text


# ---------------------------------------------------------------------------
# 8. SEC-05 (endpoint_key_intake.py)
# ---------------------------------------------------------------------------


def test_sec05_endpoint_key_intake_inline_with_file_size_check_before_save_and_symlink_rejection(
    tmp_path: Path,
):
    class _Credentials:
        def __init__(self):
            self.saved: list[tuple] = []

        def list(self):
            return []

        def get_for_endpoint(self, ref, provider=None, base_url=None):
            return None

        def save(self, provider, name, secret, base_url=None, expected_version=None, before_commit=None):
            self.saved.append((provider, name, secret, base_url))

    principal = SimpleNamespace(
        authenticated=True, remote=False, transport="http", principal_id="first-party-ui:test"
    )
    ctx = SimpleNamespace(
        principal=principal,
        mediated_workload_id=None,
        cancelled=lambda: False,
        deadline_expired=lambda: False,
    )

    # 1. Mixing API keys file: + inline provider key vaults AND scrubs BOTH!
    env_file = tmp_path / "keys.env"
    file_secret = "gsk_FileSecretKey1234567890ab"
    inline_secret = "AIza" + "InlineGeminiKey1234567890abcdef"
    env_file.write_text(f"GROQ_API_KEY={file_secret}\n", encoding="utf-8")

    creds = _Credentials()
    mgr = SimpleNamespace(credentials=creds)
    mixed_prompt = f"API keys file: {env_file}\nGemini API key: {inline_secret}"
    res = import_chat_keys(mgr, ctx, mixed_prompt)
    assert res["secret_included"] is False
    assert file_secret not in res["prompt"]
    assert inline_secret not in res["prompt"]
    assert {row["provider_id"] for row in res["credentials"]} == {"groq", "gemini"}
    assert len(creds.saved) == 2

    # 2. Oversized prompt after intake notice fails BEFORE any manager.credentials.save()!
    creds_over = _Credentials()
    mgr_over = SimpleNamespace(credentials=creds_over)
    padding = "a" * (MAX_BYTES - 120)
    oversized_prompt = f"{padding}\nGROQ_API_KEY={file_secret}"
    assert len(oversized_prompt.encode("utf-8")) <= MAX_BYTES
    with pytest.raises(ValueError, match="exceeds its limit"):
        import_chat_keys(mgr_over, ctx, oversized_prompt)
    assert creds_over.saved == []

    # 3. Non-ASCII key characters (>126) are rejected before vault write!
    creds_unicode = _Credentials()
    with pytest.raises(ValueError, match="single-line"):
        import_chat_keys(
            SimpleNamespace(credentials=creds_unicode),
            ctx,
            "GROQ_API_KEY=gsk_ValidPrefix123456789\u00e9",
        )
    assert creds_unicode.saved == []

    # 4. Symlink API keys file is rejected (verified unconditionally via lstat & real symlink when supported)!
    import stat as _stat
    fake_link_stat = SimpleNamespace(st_mode=_stat.S_IFLNK | 0o777, st_size=16)
    orig_lstat = Path.lstat

    def mock_lstat(self, *args, **kwargs):
        if self.name == "fake-symlink.env":
            return fake_link_stat
        return orig_lstat(self, *args, **kwargs)

    fake_link = tmp_path / "fake-symlink.env"
    fake_link.write_text(f"GROQ_API_KEY={file_secret}\n", encoding="utf-8")
    creds_sym = _Credentials()
    monkeypatch_lstat = pytest.MonkeyPatch()
    try:
        monkeypatch_lstat.setattr(Path, "lstat", mock_lstat)
        with pytest.raises(ValueError, match="existing absolute file"):
            import_chat_keys(
                SimpleNamespace(credentials=creds_sym), ctx, f"API keys file: {fake_link}"
            )
    finally:
        monkeypatch_lstat.undo()
    assert creds_sym.saved == []


# ---------------------------------------------------------------------------
# 9. SEC-06 (distro_containment.py)
# ---------------------------------------------------------------------------


def test_sec06_distro_containment_verifies_pgid_and_never_kills_own_pgrp(
    tmp_path: Path, monkeypatch
):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="sec06-pgid"
    )
    obs = ProcessIdentityObservation(
        4242,
        "running",
        100,
        "qualified-test",
        process_start_token="tok-4242",
    )
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(os, "getpgrp", lambda: 9000, raising=False)
    monkeypatch.setattr(os, "getpgid", lambda pid: 4242 if pid == 4242 else 9000, raising=False)

    # Reject mismatched process_group_id != os.getpgid(pid).
    with pytest.raises(DistroContainmentError, match="differs from the running process"):
        containment.register(
            component_id="comp-a",
            operation_id="op-a",
            pid=4242,
            process_group_id=5555,
            observed_at_ns=100,
            identity_observation=obs,
        )

    # Reject process_group_id == os.getpgrp() (Agent Rocko's own process group!).
    obs_same = ProcessIdentityObservation(
        9001,
        "running",
        100,
        "qualified-test",
        process_start_token="tok-9001",
    )
    with pytest.raises(DistroContainmentError, match="own process group"):
        containment.register(
            component_id="comp-b",
            operation_id="op-b",
            pid=9001,
            process_group_id=9000,
            observed_at_ns=100,
            identity_observation=obs_same,
        )

    # _signal() never calls os.killpg() when record.process_group_id == os.getpgrp() or != os.getpgid(pid).
    killpg_calls: list[tuple[int, int]] = []
    kill_calls: list[tuple[int, int]] = []
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: killpg_calls.append((pgid, sig)), raising=False)
    monkeypatch.setattr(os, "kill", lambda pid, sig: kill_calls.append((pid, sig)))
    monkeypatch.setattr(containment, "_identity_state", lambda _rec, **_kw: "same")

    bad_own_pgid_rec = ContainedProcessRecord(
        1, "sec06-pgid", "c", "op", 9001, "tok-9001", 9000, "active", 100, None, None
    )
    containment._signal(bad_own_pgid_rec, signal.SIGTERM)
    assert killpg_calls == []

    mismatch_pgid_rec = ContainedProcessRecord(
        1, "sec06-pgid", "c", "op", 4242, "tok-4242", 7777, "active", 100, None, None
    )
    containment._signal(mismatch_pgid_rec, signal.SIGTERM)
    assert killpg_calls == []

    # Matching isolated pgid calls os.killpg cleanly.
    valid_rec = ContainedProcessRecord(
        1, "sec06-pgid", "c", "op", 4242, "tok-4242", 4242, "active", 100, None, None
    )
    assert containment._signal(valid_rec, signal.SIGTERM) is True
    assert killpg_calls == [(4242, signal.SIGTERM)]

    # stop_all rejects NaN / inf timeouts.
    for bad_timeout in (float("nan"), float("inf"), -1.0):
        with pytest.raises(ValueError, match="finite and nonnegative"):
            containment.stop_all(observed_at_ns=200, graceful_timeout_seconds=bad_timeout)


# ---------------------------------------------------------------------------
# 10. SEC-07 (gguf_safety_scanner.py)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        r"{{ ''['\x5f\x5fclass\x5f\x5f'] }}",
        r"{{ lipsum['\u005f\u005fglobals\u005f\u005f'] }}",
        r"{{ ''['\U0000005f\U0000005fclass\U0000005f\U0000005f'] }}",
        "{{ ()|attr('__cla'~'ss__')|attr('__ba'~'se__') }}",
        "{{ ''['__cla'~'ss__'] }}",
        "{{ lipsum.__init__ }}",
        "{{ cycler.next }}",
        "{{ joiner(',') }}",
        "{{ namespace(a=1) }}",
    ],
)
def test_sec07_gguf_safety_scanner_rejects_obfuscated_jinja2_ssti(tmp_path: Path, payload: str):
    data, _, _ = gguf_tests._fixture(template=payload)
    src = tmp_path / "obfuscated.gguf"
    src.write_bytes(data)
    report = scan_gguf_file(src)
    assert report["safe"] is False, payload
    assert any(f["kind"] == "ssti" for f in report["findings"]), report["findings"]

    # build_clean_gguf_copy with strip_chat_template=False MUST refuse!
    dst = tmp_path / "out.gguf"
    with pytest.raises(ValueError, match="cleanup cannot remove"):
        build_clean_gguf_copy(src, dst, strip_chat_template=False)


# ---------------------------------------------------------------------------
# 11. SEC-14 / SEC-15 (review_authority, task_browser_permissions, task_canvas_permissions)
# ---------------------------------------------------------------------------


def test_sec14_review_authority_rejects_whitespace_self_review_blank_ids_and_extra_state_keys():
    binding = ReviewBinding("worker-1", "assign-1", "rcpt-1", ("ev-1",))

    # Whitespace-padded self-review and blank reviewer IDs must be rejected!
    for bad_reviewer in ("worker-1 ", " worker-1", "   ", ""):
        state, rejection = record_review_verdict(
            ReviewAuthorityState(),
            {
                "schema_version": 1,
                "reviewer_identity": bad_reviewer,
                "worker_identity": "worker-1",
                "assignment_id": "assign-1",
                "verification_receipt_id": "rcpt-1",
                "verdict": "approved",
                "evidence_ids": ["ev-1"],
            },
            binding,
        )
        assert state is None
        assert rejection is not None

    with pytest.raises(ValueError, match="trimmed"):
        ReviewVerdict("worker-1 ", "worker-1", "assign-1", "rcpt-1", "approved", ("ev-1",))

    with pytest.raises(ValueError, match="unexpected fields"):
        ReviewAuthorityState.from_dict({"schema_version": 1, "verdict": None, "extra": True})


def test_sec15_browser_lineage_fails_closed_on_corrupt_json_and_canvas_rejects_unknown_action(
    monkeypatch,
):
    # Browser lineage: corrupt JSON / missing keys in saved artifact returns False (no KeyError/JSONDecodeError).
    corrupt_bytes = b"{not-valid-json"
    corrupt_sha = hashlib.sha256(corrupt_bytes).hexdigest()
    fake_artifact = SimpleNamespace(size_bytes=len(corrupt_bytes), sha256=corrupt_sha)
    fake_invocation = SimpleNamespace(
        tool_id="application.browser.control.effects",
        invocation_sha256="inv-hash-1",
        arguments={"payload_json": '{"action":"session.open"}'},
    )
    fake_receipt = SimpleNamespace(result_artifact=fake_artifact)
    fake_event = SimpleNamespace(event_type="mediated_tool.succeeded")

    monkeypatch.setattr(
        "agent_rocko.task_browser_permissions.ExecutionSourceReader._tool",
        lambda _self, _ev: (None, fake_invocation, fake_receipt),
    )

    fake_registry = SimpleNamespace(
        invoke=lambda _cap, _ctx, _payload: SimpleNamespace(
            ok=True,
            result={
                "sessions": [{
                    "session_id": "s1",
                    "created_operation_id": "op1",
                    "created_request_id": "tool/req1",
                }]
            },
        )
    )
    fake_fabric = SimpleNamespace(
        _application_services=fake_registry,
        _operation_authority=lambda _op: SimpleNamespace(stream_id="stream-1"),
        event_store=SimpleNamespace(read_correlation=lambda *_a, **_kw: [fake_event]),
        artifact_store=SimpleNamespace(read=lambda _art: corrupt_bytes),
    )
    ctx = ApplicationServiceContext(
        "req-1", ApplicationPrincipal.internal("capsule/rocko", ("tool:invoke",))
    )
    assert (
        _verify_session_lineage(
            fake_fabric, ctx, {"session_id": "s1"}, {"inv-hash-1"}
        )
        is False
    )

    # Also test missing payload_json key -> returns False cleanly.
    fake_invocation.arguments = {}
    assert (
        _verify_session_lineage(
            fake_fabric, ctx, {"session_id": "s1"}, {"inv-hash-1"}
        )
        is False
    )

    # Canvas permissions: unknown action fails closed without touching runtime.
    dummy_fabric = SimpleNamespace(
        canvas_preview_runtime=SimpleNamespace(
            canvas=SimpleNamespace(read=lambda *_a, **_kw: pytest.fail("should not read canvas"))
        )
    )
    assert canvas_permits(dummy_fabric, ctx, {"action": "unknown.action"}, {"capsule_id": "rocko"}) is False
    assert canvas_permits(dummy_fabric, ctx, {}, {"capsule_id": "rocko"}) is False

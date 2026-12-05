"""Server-side guard: a raw secret in a new chat message is refused before anything is saved or sent."""
import hashlib
import sqlite3
import time

import pytest

from agent_rocko.chat_secret_guard import detect_unvaulted_secret, plausible_secret

# Built at run time so no complete token-shaped literal sits in the source.
A20 = "Ab1Cd2Ef3Gh4Ij5Kl6Mn"
GITHUB = "ghp_" + A20 + "Op7Qr8"
ANTHROPIC = "sk-ant-" + A20 + "z9"
CUSTOM = "Zq9Wx8Ec7Rv6Tb5Yn4Um"
GIT_SHA = "3f786850e387550fdab836ed7e6dc881de23001b"


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@pytest.mark.parametrize(("token", "label"), [
    (GITHUB, "GitHub token"),
    ("gho_" + A20, "GitHub token"),
    ("github_pat_" + A20 + "_" + A20, "GitHub token"),
    ("sk-or-v1-" + A20 + "abc", "OpenRouter API key"),
    ("sk-ant-api03-" + A20 + "-xyz", "Anthropic API key"),
    ("sk-proj-" + A20 + "_tail", "OpenAI API key"),
    ("sk-" + A20 + A20, "OpenAI API key"),
    ("xai-" + A20 + "zz", "xAI API key"),
    ("gsk_" + A20 + "zz", "Groq API key"),
    ("hf_" + A20 + "zz", "Hugging Face API key"),
    ("AIza" + A20 + "Sy-_0123456789", "Gemini API key"),
    ("xoxb-1234567890-" + A20, "Slack token"),
    ("123456789:" + A20 + "AAEh_xyz-abcdef", "Telegram bot token"),
    ("M" + "TAxMjM0NTY3ODkwMTIzNDU2Nzg" + ".GhIjKl." + A20 + "abcdefgh", "Discord bot token"),
    ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpM", "JWT token"),
])
def test_high_signal_formats_are_named_by_category_only(token, label):
    found = detect_unvaulted_secret(f"Please use this: {token} thanks")
    assert found == label
    assert token not in found and token[-8:] not in found


@pytest.mark.parametrize("prompt", [
    "GITHUB_TOKEN=Zq9Wx8Ec7Rv6Tb5Yn4Um",
    "export MY_SERVICE_SECRET = 'Zq9Wx8Ec7Rv6Tb5Yn4Um'",
    "DB_PASSWORD=Correct-Horse_Battery:Staple",
])
def test_assigned_secret_env_values(prompt):
    assert detect_unvaulted_secret(prompt) == "credential assignment"


def test_assigned_provider_token_reports_the_provider():
    assert detect_unvaulted_secret(f"GITHUB_TOKEN={GITHUB}") == "GitHub token"


@pytest.mark.parametrize("pattern", [
    "github token: {}",
    "myservice token: {}",
    "token: `{}`",
    "my service token is {}",
    "discord bot token = '{}'!",
    'github personal access token is "{}",',
    "CUSTOM_TOKEN=`{}`,",
])
def test_labeled_and_quoted_forms_report_only_a_safe_category(pattern):
    prompt = pattern.format(CUSTOM)
    label = "credential assignment" if pattern.startswith("CUSTOM_TOKEN") else "labeled credential"
    assert detect_unvaulted_secret(prompt) == label
    assert detect_unvaulted_secret(prompt, (_digest(CUSTOM),)) is None


def test_review_scope_consumes_one_occurrence_and_keeps_scanning_other_providers():
    digest = _digest(GITHUB)
    assert detect_unvaulted_secret(f"GITHUB_TOKEN={GITHUB}\n{GITHUB}", (digest,)) == "GitHub token"
    assert detect_unvaulted_secret(f"GITHUB_TOKEN={GITHUB},{ANTHROPIC}", (digest,)) == "Anthropic API key"
    assert detect_unvaulted_secret(
        f"GITHUB_TOKEN={GITHUB},{ANTHROPIC}", (digest, _digest(ANTHROPIC)),
    ) is None
    assert detect_unvaulted_secret(
        f'GITHUB_TOKEN="{GITHUB}","{ANTHROPIC}"', (digest, _digest(ANTHROPIC)),
    ) is None
    assert detect_unvaulted_secret(
        f'GITHUB_TOKEN="{GITHUB},{ANTHROPIC}"', (digest, _digest(ANTHROPIC)),
    ) is None
    assert detect_unvaulted_secret(f"GITHUB_TOKEN={GITHUB},[token vaulted securely]", (digest,)) is None


@pytest.mark.parametrize("prompt", [
    "Commit 3f786850e387550fdab836ed7e6dc881de23001b fixed it.",
    "COMMIT_TOKEN=3f786850e387550fdab836ed7e6dc881de23001b",
    f'COMMIT_TOKEN="{GIT_SHA}",',
    f"commit token: `{GIT_SHA}`.",
    "MY_TOKEN=${GITHUB_TOKEN_FROM_VAULT_2026}",
    'MY_TOKEN="${GITHUB_TOKEN_FROM_VAULT_2026:-UseA12Default}",',
    "token: `$GITHUB_TOKEN_FROM_VAULT_2026`",
    "MY_TOKEN=%GITHUB_TOKEN_FROM_VAULT_2026%",
    "IMAGE_KEY=" + "a" * 64,
    "REQUEST_TOKEN=123e4567-e89b-12d3-a456-426614174000",
    "CALLBACK_SECRET=https://example.com/oauth/callback?state=abc123",
    "CONFIG_KEY=C:\\Users\\someone\\AppData\\config2.json",
    "CONFIG_KEY=/etc/agent-rocko/config2.json",
    "CONFIG_KEY=src/agent_rocko/served_ui2.py",
    "DIGEST_KEY=sha256:" + "0" * 64,
    "API_KEY=your_key_here",
    "SECRET_KEY=short1",
    "I saved it as [token vaulted securely] and [token removed] earlier.",
    "def get_token(self):\n    return os.environ['GITHUB_TOKEN']\n",
    "The tokenizer splits words; my GitHub token is in the vault now.",
    "Use sk-short or ghp_tooShort here.",
    "Run `git log --oneline` and then pytest -q tests/foundation.",
    "",
])
def test_ordinary_text_hashes_paths_and_placeholders_pass(prompt):
    assert detect_unvaulted_secret(prompt) is None


def test_plausible_secret_mirrors_the_page_rules():
    assert plausible_secret("Zq9Wx8Ec7Rv6Tb5Yn4Um.")  # Trailing punctuation is not part of the value.
    assert not plausible_secret("www.example.com/abc123def456")
    assert not plausible_secret("x" * 8193 + "1")


@pytest.mark.parametrize("filler", [
    "a" * 49152,
    "A_" * 24576,
    "-" * 49152,
    ("ghp_" + "a" * 19 + "-") * 2048,
    ("X_TOKEN" + " \t" * 8) * 1500,
    "1" * 49152,
    "M" + "a-" * 24575,
    ("eyJ" + "a" * 9 + ".") * 3800,
    ("K=" + ":" * 30) * 1500,
    ("my service personal access token is " + "\t" * 12) * 1100,
    "token: " + "." * 48_000 + "x",
    "personal" + " " * 48_000 + "access token is",
], ids=["letters", "underscored", "dashes", "near-github", "assign-whitespace", "digits", "discord-ish", "jwt-ish",
        "colons", "many-labels", "punctuation-label", "label-whitespace"])
def test_adversarial_input_scans_in_linear_time(filler):
    prompt = filler[:48 * 1024]
    started = time.perf_counter()
    detect_unvaulted_secret(prompt)
    assert time.perf_counter() - started < 0.05


def _event_rows(fabric):
    connection = sqlite3.connect(fabric.event_store.database_path)
    try:
        return connection.execute("SELECT COUNT(*) FROM harness_events").fetchone()[0]
    finally:
        connection.close()


def test_chat_send_refuses_an_unvaulted_secret_before_saving_or_dispatch(tmp_path):
    from agent_rocko.application_services import ApplicationServiceContext, build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
    from .test_task_execution_authorization import USER

    worker = _ToolExecutor([("Done", ())])
    fabric, _, _ = _mediated_chat_fabric(tmp_path, worker)
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    fabric.reconcile_capabilities(services, refresh_source=False)
    context = ApplicationServiceContext("send", USER)
    secret = f"Please push with GITHUB_TOKEN={GITHUB}"

    def send(request_id, prompt=secret, **extra):
        return services.invoke("orchestrators.chat", context, dict(
            action="send", capsule_id="rocko", request_id=request_id,
            prompt=prompt, stream=False, **extra))

    before = _event_rows(fabric)
    refused = send("stale-tab-secret")
    assert not refused.ok
    assert refused.error_code == "orchestrators.chat.secret_detected"
    assert refused.status == 400
    message = str(refused.error_message)
    assert "unvaulted GitHub token" in message and "Nothing was saved or sent" in message
    assert GITHUB not in repr(refused) and GITHUB[4:12] not in repr(refused)
    assert _event_rows(fabric) == before
    assert worker.requests == []

    invalid = send("bad-flag", reviewed_secret_sha256=[GITHUB])
    assert not invalid.ok and invalid.status == 400 and _event_rows(fabric) == before
    assert GITHUB not in repr(invalid)
    blanket = send("blanket-override", allow_unvaulted_secret=True)
    assert not blanket.ok and blanket.status == 400

    mixed = send("partly-reviewed", f"myservice token: {CUSTOM}\n{secret}", reviewed_secret_sha256=[_digest(CUSTOM)])
    assert mixed.status == 400 and mixed.error_code == "orchestrators.chat.secret_detected"
    assert "GitHub token" in mixed.error_message
    assert _event_rows(fabric) == before and worker.requests == []

    allowed = send("send-anyway", reviewed_secret_sha256=[_digest(GITHUB)])
    assert allowed.ok, allowed
    assert len(worker.requests) == 1
    after = _event_rows(fabric)
    assert after > before

    replay = send("send-anyway")
    assert replay.ok and replay.result["replayed"] is True
    assert replay.result["result"] == allowed.result["result"]
    assert send("send-anyway", f"{secret} now").status == 400
    assert send("different-request").status == 400
    assert _event_rows(fabric) == after and len(worker.requests) == 1


@pytest.mark.parametrize("prompt", [
    "GROQ_API_KEY=gsk_" + A20 + "zz",
    "Endpoint: https://openrouter.ai/api/v1 API key: sk-or-v1-" + A20 + "abc",
])
def test_explicit_api_key_intake_vaults_before_the_chat_guard_sees_the_prompt(prompt):
    # The page sends explicit "API key" forms to endpoints.chat_keys first; Chat receives only its sanitized prompt.
    from types import SimpleNamespace
    from agent_rocko.endpoint_key_intake import import_chat_keys

    class Credentials:
        saved = []

        def list(self):
            return []

        def get_for_endpoint(self, ref, provider=None, base_url=None):
            return None

        def save(self, provider, name, secret, base_url=None, expected_version=None, before_commit=None):
            self.saved.append(secret)

    principal = SimpleNamespace(authenticated=True, remote=False, transport="http", principal_id="first-party-ui:test")
    context = SimpleNamespace(principal=principal, mediated_workload_id=None,
                              cancelled=lambda: False, deadline_expired=lambda: False)
    manager = SimpleNamespace(credentials=Credentials())
    assert detect_unvaulted_secret(prompt) is not None
    sanitized = import_chat_keys(manager, context, prompt)["prompt"]
    assert manager.credentials.saved
    assert detect_unvaulted_secret(sanitized) is None

"""TQ browser extras: cleaned HTML, journal, host blocking and device presets."""

from __future__ import annotations

import collections
from collections.abc import Mapping
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.browser_control import (
    BROWSER_DEVICE_PRESETS,
    MAX_BROWSER_JOURNAL_ENTRIES,
    BrowserControlInvalidRequest,
    BrowserNavigationPolicy,
    BrowserNavigationRejected,
    _PlaywrightSessionDriver,
    build_browser_control_application_service_binding,
)
from agent_rocko.mediated_application_services import MIXED_ACTION_APPLICATION_SERVICE_CAPABILITIES

from .test_browser_control import _context, _FakeDriver, _FakeFactory, _runtime
from agent_rocko.browser_codegen import build_script


class _ExtrasDriver(_FakeDriver):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.blocks: tuple[str, ...] = ()
        self.journal_entries = [{"kind": "console", "level": "log", "text": "hello"}]

    def extract_html(self, *, max_bytes: int, wait_ms: int) -> Mapping[str, object]:
        return {"url": "https://example.com/", "title": "Example", "html": "<main>ok</main>"[:max_bytes],
                "html_truncated": False, "wait_ms": wait_ms}

    def journal(self, *, clear: bool) -> Mapping[str, object]:
        entries = list(self.journal_entries)
        if clear:
            self.journal_entries.clear()
        return {"entries": entries, "dropped": 0, "cleared": clear, "route_blocks": list(self.blocks)}

    def set_route_blocks(self, patterns):
        self.blocks = tuple(patterns)
        return {"route_blocks": list(self.blocks)}


class _ExtrasFactory(_FakeFactory):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.devices: list[str | None] = []

    def open_session(self, *, viewport, navigation_policy, device=None):
        self.devices.append(device)
        driver = _ExtrasDriver()
        self.drivers.append(driver)
        return driver


def test_action_policy_keeps_reads_read_only_and_page_effects_approved():
    policy = MIXED_ACTION_APPLICATION_SERVICE_CAPABILITIES["browser.control"]
    assert {"devices", "journal"} <= policy["read_only"]
    assert {"extract_html", "journal.clear", "route.set"} <= policy["external_effect"]


def test_service_lists_presets_opens_devices_extracts_journals_and_blocks(tmp_path):
    factory = _ExtrasFactory()
    runtime = _runtime(tmp_path, factory)
    binding = build_browser_control_application_service_binding(runtime)
    context = _context()
    assert binding.handler(context, {"action": "devices"})["devices"] == list(BROWSER_DEVICE_PRESETS)
    with pytest.raises(ApplicationServiceError):
        binding.handler(context, {"action": "session.open", "device": "Nokia 3310"})
    assert factory.devices == [], "An unreviewed preset never reaches the driver"
    opened = binding.handler(context, {"action": "session.open", "device": "Pixel 7"})
    session_id = opened["session_id"]
    assert factory.devices == ["Pixel 7"]
    extracted = binding.handler(context, {"action": "extract_html", "session_id": session_id,
                                          "max_bytes": 2048, "wait_ms": 250})
    assert extracted["html"] == "<main>ok</main>" and extracted["wait_ms"] == 250
    with pytest.raises(ApplicationServiceError):
        binding.handler(context, {"action": "extract_html", "session_id": session_id, "wait_ms": 60_000})
    blocked = binding.handler(context, {"action": "route.set", "session_id": session_id,
                                        "block_hosts": ["Ads.Example.com", "*.tracker.test", "ads.example.com"]})
    assert blocked["route_blocks"] == ["ads.example.com", "*.tracker.test"]
    for bad in (["https://x.test/"], ["a b"], ["x.test"] * 33, "x.test"):
        with pytest.raises(ApplicationServiceError):
            binding.handler(context, {"action": "route.set", "session_id": session_id, "block_hosts": bad})
    read = binding.handler(context, {"action": "journal", "session_id": session_id})
    assert read["entries"][0]["text"] == "hello" and read["cleared"] is False
    with pytest.raises(ApplicationServiceError):
        binding.handler(context, {"action": "journal", "session_id": session_id, "clear": True})
    first = binding.handler(context, {"action": "journal.clear", "session_id": session_id})
    assert first["entries"][0]["text"] == "hello" and first["cleared"] is True
    assert binding.handler(context, {"action": "journal", "session_id": session_id})["entries"] == []
    binding.handler(context, {"action": "session.close", "session_id": session_id})


def _driver_without_browser(blocks=()):
    driver = _PlaywrightSessionDriver.__new__(_PlaywrightSessionDriver)
    driver._policy = BrowserNavigationPolicy((), resolver=lambda host, port: ("93.184.216.34",))
    driver._active_policy = "public"
    driver._last_blocked = None
    driver._journal = collections.deque(maxlen=MAX_BROWSER_JOURNAL_ENTRIES)
    driver._journal_dropped = 0
    driver._route_blocks = tuple(blocks)
    return driver


class _Route:
    def __init__(self):
        self.outcome = None

    def continue_(self):
        self.outcome = "continue"

    def abort(self, reason=None):
        self.outcome = f"abort:{reason}"


def test_host_blocks_only_narrow_policy_and_journal_records_origins_only():
    driver = _driver_without_browser(("*.tracker.test", "ads.example.com"))
    for url, expected in (
        ("https://cdn.tracker.test/pixel.gif?user=secret", "abort:blockedbyclient"),
        ("https://ads.example.com/x", "abort:blockedbyclient"),
        ("https://example.com/page?token=abc", "continue"),
    ):
        route = _Route()
        driver._route_request(route, SimpleNamespace(url=url))
        assert route.outcome == expected, url
    kinds = [(entry["kind"], entry["origin"]) for entry in driver._journal]
    assert kinds == [("route_blocked", "https://cdn.tracker.test"), ("route_blocked", "https://ads.example.com")]
    assert "secret" not in repr(list(driver._journal)), "Journal never keeps paths or queries"
    # A blocked host list cannot re-allow something the base policy rejects.
    route = _Route()
    driver._route_request(route, SimpleNamespace(url="http://127.0.0.1:9/admin"))
    assert route.outcome.startswith("abort")
    assert isinstance(driver._last_blocked, BrowserNavigationRejected)


def test_journal_is_bounded_and_counts_dropped_entries():
    driver = _driver_without_browser()
    for index in range(MAX_BROWSER_JOURNAL_ENTRIES + 5):
        driver._record_console(SimpleNamespace(text=f"message {index}" + "x" * 2000, type="warning"))
    report = driver.journal(clear=True)
    assert len(report["entries"]) == MAX_BROWSER_JOURNAL_ENTRIES and report["dropped"] == 5
    assert len(report["entries"][-1]["text"].encode()) <= 512
    assert driver.journal(clear=False)["entries"] == []


def test_extract_html_is_bounded_and_marked_untrusted():
    driver = _driver_without_browser()
    driver._page = SimpleNamespace(
        url="https://example.com/", title=lambda: "Example",
        evaluate=lambda script: "<main>" + "é" * 5000 + "</main>",
        wait_for_timeout=lambda ms: None,
    )
    result = driver.extract_html(max_bytes=1024, wait_ms=0)
    assert result["html_truncated"] is True and len(result["html"].encode("utf-8")) <= 1024
    assert result["untrusted_external_content"] is True and result["scripts_and_styles_removed"] is True


class _FormDriver(_ExtrasDriver):
    """A login form: a textbox, a password input and two same-named buttons."""

    def snapshot(self, *, include_text: bool, max_nodes: int):
        nodes = [
            {"handle_key": "k_0123456789abcdef_1", "role": "textbox", "name": "Email", "kind": "interactive"},
            {"handle_key": "k_0123456789abcdef_2", "role": "textbox", "name": "Passphrase",
             "kind": "interactive", "value_present": False},
            {"handle_key": "k_0123456789abcdef_3", "role": "button", "name": "Continue", "kind": "interactive"},
            {"handle_key": "k_0123456789abcdef_4", "role": "button", "name": "Continue", "kind": "interactive"},
            {"handle_key": "k_0123456789abcdef_5", "role": "textbox", "name": "One-time OTP code",
             "kind": "interactive"},
        ]
        return {"nodes": nodes, "truncated": False, "url": "https://example.com/login",
                "title": "Login", "viewport": {"width": 1280, "height": 800}}


class _FormFactory(_ExtrasFactory):
    def open_session(self, *, viewport, navigation_policy, device=None):
        driver = _FormDriver()
        self.drivers.append(driver)
        return driver


def _artifact_text(runtime, artifact_id: str) -> str:
    return b"".join(runtime.artifact_store.iter_range(artifact_id)).decode("utf-8")


def test_action_journal_records_replayable_redacted_actions_and_exports_codegen(tmp_path):
    runtime = _runtime(tmp_path, _FormFactory())
    binding = build_browser_control_application_service_binding(runtime)
    context = _context()
    session_id = binding.handler(context, {"action": "session.open"})["session_id"]
    with pytest.raises(ApplicationServiceError):
        binding.handler(context, {"action": "codegen.export", "session_id": session_id})

    def act(ref_index: int, interaction: str, **extra):
        refs = binding.handler(context, {"action": "snapshot", "session_id": session_id})["nodes"]
        binding.handler(context, {"action": "interact", "session_id": session_id, "confirm": True,
                                  "ref": refs[ref_index]["ref"], "interaction": interaction, **extra})

    binding.handler(context, {"action": "navigate", "session_id": session_id, "url": "https://example.com/login"})
    act(0, "fill", text="ada@example.com")
    act(1, "fill", text="correct horse battery")
    act(4, "fill", text="123456")
    act(3, "click")
    binding.handler(context, {"action": "screenshot", "session_id": session_id})

    journal = binding.handler(context, {"action": "journal", "session_id": session_id})
    actions = journal["actions"]
    assert [item["action"] for item in actions] == ["browse", "fill", "fill", "fill", "click", "screenshot"]
    assert actions[1]["args"] == {"role": "textbox", "name": "Email", "semantic_index": 0,
                                  "semantic_count": 1, "value": "ada@example.com"}
    assert actions[2]["args"]["value"] == "<redacted>", "password inputs never keep typed values"
    assert actions[3]["args"]["value"] == "<redacted>", "donor secret-label tokens also redact"
    assert actions[4]["args"]["semantic_index"] == 1 and actions[4]["args"]["semantic_count"] == 2
    assert "correct horse" not in repr(journal) and "123456" not in repr(journal)

    exported = {}
    for format_name in ("playwright_python", "playwright_js", "gherkin"):
        result = binding.handler(context, {"action": "codegen.export", "session_id": session_id,
                                           "format": format_name})
        assert result["actions"] == 6 and result["content_exposed_as_path"] is False
        exported[format_name] = _artifact_text(runtime, result["artifact"]["artifact_id"])
    python = exported["playwright_python"]
    assert "page.goto('https://example.com/login')" in python
    assert "page.get_by_role('textbox', name='Email', exact=True).fill('ada@example.com')" in python
    assert "page.get_by_role('button', name='Continue', exact=True).nth(1).click()" in python
    assert python.count("'<redacted>'") == 2 and "correct horse" not in python
    compile(python, "codegen.py", "exec")
    assert 'await page.getByRole("button", { name: "Continue", exact: true }).nth(1).click();' in (
        exported["playwright_js"])
    assert exported["gherkin"].startswith("# Agent Rocko browser codegen")
    assert "When I click \"role 'button' named 'Continue' at index 1\"" in exported["gherkin"]
    with pytest.raises(ApplicationServiceError):
        binding.handler(context, {"action": "codegen.export", "session_id": session_id, "format": "selenium"})

    cleared = binding.handler(context, {"action": "journal.clear", "session_id": session_id})
    assert len(cleared["actions"]) == 6
    assert binding.handler(context, {"action": "journal", "session_id": session_id})["actions"] == []
    binding.handler(context, {"action": "session.close", "session_id": session_id})


def test_codegen_rejects_unknown_formats_and_empty_journals():
    record = {"action": "browse", "args": {"url": "https://a.example/"}, "page_url": "", "at_unix_ms": 1}
    for bad in ({"format": "selenium", "records": [record]}, {"format": "gherkin", "records": []}):
        with pytest.raises(ValueError):
            build_script(bad["records"], format=bad["format"], session_id="s", recorded_at="t")


class _UploadDriver(_FormDriver):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.uploads = []

    def upload(self, handle_key, files, *, timeout_ms):
        self.uploads.append((handle_key, [(f["name"], f["media_type"], f["content"]) for f in files]))
        return {"url": "https://example.com/login", "title": "Login"}


class _UploadFactory(_ExtrasFactory):
    def open_session(self, *, viewport, navigation_policy, device=None):
        driver = _UploadDriver()
        self.drivers.append(driver)
        return driver


def test_upload_sends_exact_artifacts_only_with_confirmation_and_journals_names(tmp_path):
    factory = _UploadFactory()
    runtime = _runtime(tmp_path, factory)
    binding = build_browser_control_application_service_binding(runtime)
    context = ApplicationServiceContext(
        "request-alice",
        ApplicationPrincipal.internal("alice", ("browser:control", "artifacts:content")),
    )
    first = runtime.artifact_store.put_bytes(b"%PDF-1.7 fake", media_type="application/pdf", producer="test")
    second = runtime.artifact_store.put_bytes(b"\x89PNG\r\n\x1a\nimg", media_type="image/png", producer="test")
    session_id = binding.handler(context, {"action": "session.open"})["session_id"]
    ref = binding.handler(context, {"action": "snapshot", "session_id": session_id})["nodes"][0]["ref"]
    request = {"action": "upload", "session_id": session_id, "ref": ref,
               "artifact_ids": [first.artifact_id, second.artifact_id]}
    with pytest.raises(ApplicationServiceError) as missing_confirm:
        binding.handler(context, request)
    assert missing_confirm.value.code == "browser.forbidden"
    for bad in ({"artifact_ids": []}, {"artifact_ids": [first.artifact_id] * 2},
                {"artifact_ids": ["a"] * 5}, {"file_names": ["../x.pdf", "y.png"]},
                {"file_names": ["only-one.pdf"]}):
        with pytest.raises(ApplicationServiceError):
            binding.handler(context, {**request, "confirm": True, **bad})
    with pytest.raises(ApplicationServiceError) as unknown:
        binding.handler(context, {**request, "confirm": True, "artifact_ids": ["0" * 64]})
    assert unknown.value.code == "browser.not_found"
    assert factory.drivers[0].uploads == [], "Nothing reaches the page before validation passes"

    result = binding.handler(context, {**request, "confirm": True, "file_names": ["report.pdf", "chart.png"]})
    assert [item["name"] for item in result["uploaded"]] == ["report.pdf", "chart.png"]
    assert factory.drivers[0].uploads == [("k_0123456789abcdef_1", [
        ("report.pdf", "application/pdf", b"%PDF-1.7 fake"),
        ("chart.png", "image/png", b"\x89PNG\r\n\x1a\nimg"),
    ])]
    assert result["refs_invalidated"] is True
    ref = binding.handler(context, {"action": "snapshot", "session_id": session_id})["nodes"][0]["ref"]
    defaulted = binding.handler(context, {"action": "upload", "session_id": session_id, "ref": ref,
                                          "artifact_ids": [first.artifact_id], "confirm": True})
    assert defaulted["uploaded"][0]["name"] == f"artifact-{first.sha256[:12]}.pdf"
    actions = binding.handler(context, {"action": "journal", "session_id": session_id})["actions"]
    assert actions[0]["args"]["files"] == ["report.pdf", "chart.png"]
    exported = binding.handler(context, {"action": "codegen.export", "session_id": session_id})
    script = _artifact_text(runtime, exported["artifact"]["artifact_id"])
    assert ".set_input_files(['report.pdf', 'chart.png'])" in script
    binding.handler(context, {"action": "session.close", "session_id": session_id})


class _Locator:
    def __init__(self, target):
        self.target = target
        self.files = None

    def count(self):
        return 1

    def evaluate(self, script, *, timeout):
        assert timeout > 0
        return self.target

    def set_input_files(self, files, timeout):
        self.files = files


def test_failed_upload_invalidates_the_reference_before_retry(tmp_path):
    factory = _UploadFactory()
    runtime = _runtime(tmp_path, factory)
    binding = build_browser_control_application_service_binding(runtime)
    context = ApplicationServiceContext(
        "request-alice",
        ApplicationPrincipal.internal("alice", ("browser:control", "artifacts:content")),
    )
    artifact = runtime.artifact_store.put_bytes(b"fixture", media_type="text/plain", producer="test")
    session = binding.handler(context, {"action": "session.open"})["session_id"]
    calls = []
    def failed_upload(*args, **kwargs):
        calls.append(True)
        raise BrowserControlInvalidRequest("Page changed after selecting files")
    factory.drivers[0].upload = failed_upload
    try:
        ref = binding.handler(context, {"action": "snapshot", "session_id": session})["nodes"][0]["ref"]
        body = {"action": "upload", "session_id": session, "ref": ref, "confirm": True, "artifact_ids": [artifact.artifact_id]}
        with pytest.raises(ApplicationServiceError):
            binding.handler(context, body)
        with pytest.raises(ApplicationServiceError) as stale:
            binding.handler(context, body)
        assert stale.value.code == "browser.stale_reference"
        assert calls == [True]
    finally:
        binding.handler(context, {"action": "session.close", "session_id": session})


def test_driver_upload_requires_a_real_file_input_and_respects_multiple(monkeypatch):
    from agent_rocko import browser_modal
    # Live target behavior is covered by native form-boundary fixtures.
    monkeypatch.setattr(browser_modal, "programmatic_target_refusal", lambda *args, **kwargs: None)
    driver = _driver_without_browser()
    driver.backend_id = "playwright"
    files = [{"name": "a.txt", "media_type": "text/plain", "content": b"a"},
             {"name": "b.txt", "media_type": "text/plain", "content": b"b"}]
    for target, expected in (({"file": False, "multiple": True}, "not a file input"),
                             ({"file": True, "multiple": False}, "accepts one file")):
        locator = _Locator(target)
        driver._page = SimpleNamespace(locator=lambda selector, locator=locator: locator,
                                       url="https://example.com/", title=lambda: "Example")
        with pytest.raises(BrowserControlInvalidRequest, match=expected):
            driver.upload("k_0123456789abcdef_1", files, timeout_ms=1000)
        assert locator.files is None
    locator = _Locator({"file": True, "multiple": True})
    driver._page = SimpleNamespace(locator=lambda selector: locator, url="https://example.com/",
                                   title=lambda: "Example")
    driver.upload("k_0123456789abcdef_1", files, timeout_ms=1000)
    assert locator.files == [{"name": "a.txt", "mimeType": "text/plain", "buffer": b"a"},
                             {"name": "b.txt", "mimeType": "text/plain", "buffer": b"b"}]

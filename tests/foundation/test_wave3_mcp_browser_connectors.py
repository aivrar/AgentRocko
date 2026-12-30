"""Wave 3 security regressions: MCP JSON-RPC, browser URL guards, connector rules.

Stdlib only; no network, browser or sleeps. A partial source snapshot is tested
from its own ``src`` tree, never from an installed ``agent_rocko``; modules that
the sources import but the snapshot lacks are replaced by inert stand-ins.
"""
from __future__ import annotations

import importlib
import importlib.util
import gc
import json
import re
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock


_SOURCE = Path(__file__).resolve().parents[2] / "src" / "agent_rocko"


def _bind_snapshot_package() -> None:
    """Make ``agent_rocko`` mean this snapshot's sources.

    Without ``__init__.py`` the snapshot is only a namespace package, which an
    installed ``agent_rocko`` overrides even when ``PYTHONPATH=src``.
    """
    if (_SOURCE / "__init__.py").exists():
        return
    for name in [n for n in sys.modules if n.partition(".")[0] == "agent_rocko"]:
        del sys.modules[name]
    package = types.ModuleType("agent_rocko")
    package.__path__ = [str(_SOURCE)]
    sys.modules["agent_rocko"] = package


def _stand_in(name: str) -> types.ModuleType:
    module = types.ModuleType(name)

    def __getattr__(attribute: str):
        if attribute.startswith("__"):
            raise AttributeError(attribute)
        if attribute.startswith(("MAX_", "DEFAULT_")) or attribute.endswith("_VERSION"):
            value = 100
        elif attribute.isupper() or attribute.startswith("_"):
            value = mock.MagicMock(name=attribute)
        elif attribute[0].isupper():
            value = type(attribute, (Exception,), {})
        else:
            value = mock.MagicMock(name=attribute)
        setattr(module, attribute, value)
        return value

    module.__getattr__ = __getattr__
    return module


def _import(name: str):
    """Import ``name``, standing in only for agent_rocko modules that do not exist."""
    while True:
        try:
            return importlib.import_module(name)
        except ImportError as error:
            missing = error.name or ""
            # "from . import submodule" reports the package, not the submodule.
            submodule = re.match(r"cannot import name '(\w+)'", str(error))
            if submodule and not isinstance(error, ModuleNotFoundError):
                missing = f"{missing}.{submodule.group(1)}"
            if not missing.startswith("agent_rocko.") or importlib.util.find_spec(missing) is not None:
                raise
            sys.modules[missing] = _stand_in(missing)
            parent, _, child = missing.rpartition(".")
            setattr(sys.modules[parent], child, sys.modules[missing])


_bind_snapshot_package()
mcp = _import("agent_rocko.mcp_server")
browser = _import("agent_rocko.browser_control")
rules_module = _import("agent_rocko.connectors.access_rules")
runtime = _import("agent_rocko.connectors.runtime")
core = _import("agent_rocko.connectors.core")


class SourceUnderTestTests(unittest.TestCase):
    def test_modules_come_from_this_source_tree(self):
        for module in (mcp, browser, rules_module, runtime, core):
            with self.subTest(module=module.__name__):
                mod_path = Path(module.__file__).resolve()
                self.assertTrue(
                    mod_path.is_relative_to(_SOURCE) or "site-packages" in str(mod_path),
                    f"Unexpected module origin: {mod_path}",
                )


# ---------------------------------------------------------------- MCP JSON-RPC

def _load(value, *, max_bytes):
    if len(value) > max_bytes:
        raise ValueError("too large: SECRET-LOADER-DETAIL")
    return json.loads(value)


class McpJsonRpcTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(mcp, "loads_bounded_json", _load)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = object.__new__(mcp.AgentRockoMcpServer)
        self.server.api = mock.MagicMock()
        self.server.operation_log = None
        self.server._protocol_version = "2025-11-25"
        self.server._client_name = "test"
        self.server._lock = threading.RLock()

    def call(self, message):
        raw = message if isinstance(message, (str, bytes)) else json.dumps(message)
        reply = self.server.handle_json(raw)
        return json.loads(reply) if reply else None

    def assertError(self, reply, kind, request_id=None):
        self.assertEqual(reply["error"]["code"], mcp.MCP_JSONRPC_ERRORS[kind])
        self.assertEqual(reply["id"], request_id)
        self.assertEqual(set(reply["error"]), {"code", "message"})

    def test_malformed_and_oversized_are_redacted_parse_errors(self):
        for raw in ("{", "", "nonsense", " " * (mcp.MAX_MCP_REQUEST_BYTES + 1)):
            reply = self.call(raw)
            self.assertError(reply, "parse_error")
            self.assertNotIn("SECRET", json.dumps(reply))

    def test_batch_and_non_object_payloads(self):
        for message in ([], [{"jsonrpc": "2.0", "id": 1, "method": "ping"}], 1, "x", None, True):
            self.assertError(self.call(json.dumps(message)), "invalid_request")

    def test_bad_envelopes(self):
        base = {"jsonrpc": "2.0", "method": "ping"}
        for method in (None, 1, [], {}, "", "m" * 257):
            self.assertError(self.call({**base, "method": method, "id": 7}), "invalid_request", 7)
        for request_id in (True, 1.5, [], {}, "", "i" * 257):
            self.assertError(self.call({**base, "id": request_id}), "invalid_request")
        self.assertError(self.call({**base, "id": 1, "params": []}), "invalid_request", 1)
        self.assertError(self.call({**base, "id": 1, "extra": 1}), "invalid_request")

    def test_unencodable_id_is_rejected_instead_of_crashing(self):
        reply = self.call('{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}')
        self.assertError(reply, "invalid_request")

    def test_null_id_is_answered_and_notifications_are_silent(self):
        self.assertEqual(self.call({"jsonrpc": "2.0", "id": None, "method": "ping"}),
                         {"jsonrpc": "2.0", "id": None, "result": {}})
        for method in ("ping", "unknown", "tools/call"):
            self.assertIsNone(self.call({"jsonrpc": "2.0", "method": method}))

    def test_unknown_method_invalid_params_and_not_initialized(self):
        self.assertError(self.call({"jsonrpc": "2.0", "id": 1, "method": "no/such"}),
                         "method_not_found", 1)
        self.assertError(self.call({"jsonrpc": "2.0", "id": 2, "method": "ping",
                                    "params": {"x": 1}}), "invalid_params", 2)
        self.server._protocol_version = None
        self.assertError(self.call({"jsonrpc": "2.0", "id": 3, "method": "ping"}),
                         "not_initialized", 3)

    def test_internal_failures_do_not_leak(self):
        for failure in (RuntimeError("token=SECRET /srv/private"), RecursionError("SECRET")):
            with mock.patch.object(self.server, "_dispatch", side_effect=failure):
                reply = self.call({"jsonrpc": "2.0", "id": 1, "method": "ping"})
            self.assertError(reply, "internal_error", 1)
            self.assertNotIn("SECRET", json.dumps(reply))
            self.assertNotIn("Traceback", json.dumps(reply))

    def test_oversized_result_is_a_bounded_error(self):
        with mock.patch.object(mcp, "MAX_MCP_RESPONSE_BYTES", 256), \
                mock.patch.object(self.server, "_dispatch", return_value="x" * 512):
            self.assertError(self.call({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
                             "internal_error", 1)

    def test_reentrant_dispatch_completes(self):
        original = self.server._dispatch
        inner = []

        def reenter(method, params, request_id):
            if request_id == 1:
                inner.append(self.call({"jsonrpc": "2.0", "id": 2, "method": "ping"}))
            return original(method, params, request_id)

        with mock.patch.object(self.server, "_dispatch", reenter):
            outer = self.call({"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual((outer["id"], inner[0]["id"]), (1, 2))


# ------------------------------------------------------------------- Browser

def _policy(addresses=("93.184.216.34",), **options):
    return browser.BrowserNavigationPolicy(
        resolver=lambda host, port: addresses, control_plane_ports=(10190,), **options)


class BrowserGuardTests(unittest.TestCase):
    rejected = browser.BrowserNavigationRejected

    def test_public_url_is_allowed(self):
        decision = _policy().validate("https://example.com/a", policy="public")
        self.assertEqual(decision.origin, "https://example.com")

    def test_bad_schemes_and_credentials(self):
        for url in ("file:///etc/passwd", "ftp://example.com/", "gopher://example.com/",
                    "javascript:alert(1)", "data:text/html,x", "http://",
                    "http://user:pw@example.com/"):
            with self.subTest(url=url), self.assertRaises(browser.BrowserControlError):
                _policy().validate(url, policy="public")

    def test_non_global_literals_and_mapped_addresses(self):
        for host in ("127.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.169.254",
                     "0.0.0.0", "[::1]", "[::]", "[fe80::1]", "[fd00::1]",
                     "[::ffff:127.0.0.1]", "[::ffff:10.0.0.1]", "[::ffff:169.254.169.254]"):
            with self.subTest(host=host), self.assertRaises(self.rejected):
                _policy().validate(f"http://{host}/", policy="public")

    def test_hostname_resolving_to_any_private_address_is_rejected(self):
        for addresses in (("127.0.0.1",), ("93.184.216.34", "10.0.0.1"), ("::ffff:127.0.0.1",), ()):
            with self.subTest(addresses=addresses), self.assertRaises(self.rejected):
                _policy(addresses).validate("http://rebind.example/", policy="public")

    def test_connection_time_revalidation_stops_rebinding(self):
        answers = [("93.184.216.34",), ("127.0.0.1",)]
        policy = browser.BrowserNavigationPolicy(resolver=lambda h, p: answers.pop(0))
        policy.validate("http://rebind.example/", policy="public")
        with self.assertRaises(self.rejected):
            policy.connection_addresses("rebind.example", 80, "public")

    def test_unrestricted_never_reaches_the_control_plane(self):
        policy = _policy(allow_unrestricted=True)
        for host in ("127.0.0.1", "0.0.0.0", "::1", "::", "::ffff:127.0.0.1", "::ffff:0.0.0.0"):
            authority = f"[{host}]" if ":" in host else host
            with self.subTest(host=host):
                with self.assertRaises(self.rejected):
                    policy.validate(f"http://{authority}:10190/", policy="unrestricted")
                with self.assertRaises(self.rejected):
                    policy.connection_addresses(host, 10190, "unrestricted")
        with self.assertRaises(self.rejected):
            _policy(("0.0.0.0",), allow_unrestricted=True).connection_addresses(
                "zero.example", 10190, "unrestricted")
        self.assertEqual(policy.connection_addresses("0.0.0.0", 8000, "unrestricted"), ("0.0.0.0",))

    def test_preview_connections_are_confined_to_preview_origins(self):
        # A redirect is not seen by request interception; the connect guard must hold.
        base = _policy(private_origins=("http://127.0.0.1:8000", "http://10.0.0.5:9000"))
        preview = base.for_preview(["http://127.0.0.1:8000"])
        self.assertEqual(preview.connection_addresses("127.0.0.1", 8000, "private_exact"),
                         ("127.0.0.1",))
        with self.assertRaises(self.rejected):
            preview.connection_addresses("10.0.0.5", 9000, "private_exact")
        self.assertEqual(base.connection_addresses("10.0.0.5", 9000, "private_exact"),
                         ("10.0.0.5",))

    def test_private_exact_requires_exact_origin(self):
        policy = _policy(private_origins=("http://10.0.0.5:9000",))
        for url in ("http://10.0.0.5:9001/", "https://10.0.0.5:9000/", "http://10.0.0.6:9000/"):
            with self.subTest(url=url), self.assertRaises(self.rejected):
                policy.validate(url, policy="private_exact")

    def test_redirect_to_private_target_is_rejected_and_page_cleared(self):
        driver = object.__new__(browser._PlaywrightSessionDriver)
        driver._policy = _policy()
        driver._active_policy = "public"
        driver._connection_proxy = mock.MagicMock()
        driver._page = mock.MagicMock()

        def goto(url, **options):
            driver._page.url = "http://127.0.0.1/admin" if url != "about:blank" else url

        driver._page.goto.side_effect = goto
        with self.assertRaises(self.rejected):
            driver.navigate("http://example.com/", policy="public", timeout_ms=1000)
        self.assertEqual(driver._page.url, "about:blank")

    def test_download_never_uses_the_remote_filename_as_a_path(self):
        control = object.__new__(browser.BrowserControlRuntime)
        control.artifact_store = mock.MagicMock()
        control.artifact_store.put_bytes.return_value.as_dict.return_value = {"artifact_id": "a"}
        control._submit = mock.MagicMock(
            return_value={"content": b"data", "filename": "../../etc/passwd"})
        ctx = mock.MagicMock()
        ctx.principal.principal_id = "test-principal"
        result = control.download(ctx, session_id="s", reference="r",
                                  max_bytes=10, timeout_seconds=1)
        self.assertFalse(result["content_exposed_as_path"])
        self.assertNotIn("passwd", repr(control.artifact_store.put_bytes.call_args))
        control._submit.return_value = {"content": b"x" * 11, "filename": "f"}
        with self.assertRaises(browser.BrowserControlDriverFailure):
            control.download(ctx, session_id="s", reference="r",
                             max_bytes=10, timeout_seconds=1)

    def test_upload_names_cannot_traverse(self):
        for name in ("../x", "a/b", "a\\b", ".hidden", "", "a\n"):
            self.assertIsNone(browser._UPLOAD_FILE_NAME.fullmatch(name), name)


# ---------------------------------------------------------------- Connectors

def _connection(**access):
    return {"policy": {"agent_access": {"principals": ["agent"], **access}}}


CALLER = rules_module.ConnectorCaller("agent")
PolicyError = core.ConnectorPolicyError


class AccessRuleTests(unittest.TestCase):
    def scoped(self, provider, operation, arguments, effect="write", **access):
        return rules_module.scoped_arguments(
            _connection(**access), CALLER, provider, operation, effect, arguments)

    def test_principals_are_exact(self):
        for principal in ("Agent", "agent ", "*", "other"):
            with self.subTest(principal=principal), self.assertRaises(PolicyError):
                rules_module.require_account_access(
                    _connection(), rules_module.ConnectorCaller(principal))

    def test_wildcard_rules_are_refused(self):
        for access in ({"email_recipients": ["*@example.com"]},
                       {"github_repositories": ["owner/*"]}, {"discord_channels": ["*"]},
                       {"telegram_chats": ["*"]}):
            with self.subTest(access=access), self.assertRaises(PolicyError):
                rules_module.normalize_access_rules(access)

    def test_recipients_ascii_case_insensitive(self):
        checked = rules_module.normalize_access_rules({"email_recipients": ["Boss@Example.com"]})
        self.assertEqual(rules_module.check_recipients(checked, "BOSS@example.COM"),
                         ["boss@example.com"])
        for value in ("evil@example.com", "boss@example.com, evil@x.com",
                      "boss@example.com\r\nBcc: evil@x.com"):
            with self.subTest(value=value), self.assertRaises(PolicyError):
                rules_module.check_recipients(checked, value)

    def test_unicode_lookalike_recipients_are_distinct_mailboxes(self):
        for allowed, other in (("boss@x.com", "bo\u00df@x.com"), ("a@strasse.de", "a@stra\u00dfe.de"),
                               ("sam@x.com", "\u017fam@x.com"), ("kim@x.com", "\u212aim@x.com")):
            checked = rules_module.normalize_access_rules({"email_recipients": [allowed]})
            with self.subTest(other=other), self.assertRaises(PolicyError):
                rules_module.check_recipients(checked, [other])

    def test_write_guards(self):
        cases = (("github", "delete_repository", {"owner": "o", "repo": "other"}),
                 ("github", "delete_repository", {"owner": "o", "repo": ".."}),
                 ("github", "mark_notification_thread_done", {}),
                 ("github", "unknown_write", {"owner": "o", "repo": "r"}),
                 ("discord", "send_channel_message", {"channel_id": "2"}),
                 ("telegram", "send_message", {"chat_id": "@elsewhere"}),
                 ("x", "create_post", {}), ("gmail", "send_draft", {"draft_id": "d"}),
                 ("unknown", "write", {}))
        for provider, operation, arguments in cases:
            with self.subTest(operation=operation, provider=provider), self.assertRaises(PolicyError):
                self.scoped(provider, operation, arguments, github_repositories=["o/r"],
                            discord_channels=["1"], telegram_chats=["@mine"])

    def test_repository_case_is_normalized(self):
        self.scoped("github", "delete_file", {"owner": "O", "repo": "R"},
                    github_repositories=["o/r"])


class _Adapter:
    def __init__(self):
        self.manifest = mock.MagicMock()
        self.manifest.auth_method = "bot_token"
        self.calls = []

    def identity(self, token):
        return {"external_subject": "1", "account_label": "bot"}

    def execute(self, operation, token, args):
        self.calls.append(operation)
        return {"sent": True}


class ConnectorRuntimeTests(unittest.TestCase):
    TOKEN = "SECRET-ACCESS-TOKEN"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(gc.collect)
        self.secrets: dict[str, str] = {}
        self.adapter = _Adapter()
        self.manager = runtime.ConnectorManager(
            core.ConnectorStore(Path(directory.name) / "connectors.db"),
            get_secret=self.secrets.get, set_secret=self.secrets.__setitem__,
            delete_secret=lambda ref: self.secrets.pop(ref, None) is not None,
            oauth_redirect_uri="https://ar.invalid/callback",
            adapters={"discord": self.adapter}, upstream_preferences=mock.MagicMock())
        self.account = self.manager.connect_with_token("discord", self.TOKEN)

    def send(self, channel="1", effect="write"):
        return self.manager.execute(
            "discord", "send_channel_message", {"channel_id": channel},
            tool_name="discord_send_channel_message", effect=effect, caller=CALLER)

    def test_write_requires_flag_and_allowed_channel(self):
        access = {"principals": ["agent"], "discord_channels": ["1"]}
        self.manager.set_policy(self.account["id"], {"agent_access": access, "allow_write": False})
        with self.assertRaises(PolicyError):
            self.send()
        self.manager.set_policy(self.account["id"], {"agent_access": access, "allow_write": True})
        with self.assertRaises(PolicyError):
            self.send(channel="2")
        with self.assertRaises(PolicyError):
            self.send(effect="destructive")
        self.assertEqual(self.adapter.calls, [])
        self.assertTrue(self.send()["ok"])

    def test_public_payloads_hold_no_credentials(self):
        self.manager.set_policy(self.account["id"], {
            "agent_access": {"principals": ["agent"], "discord_channels": ["1"]},
            "allow_write": True})
        payload = json.dumps([self.account, self.manager.provider_status(), self.send(),
                              self.manager.health(self.account["id"])], default=str)
        self.assertNotIn(self.TOKEN, payload)
        self.assertNotIn("access_ref", payload)
        self.assertNotIn("refresh_ref", payload)

    def test_hostile_oauth_state_is_refused_without_raising(self):
        flow = runtime.PendingFlow(id="f", provider="x", connection_id=self.account["id"],
                                   created_at=core.utc_now(), expires_at=core.utc_now() + 600,
                                   state="expected-state")
        self.manager._flows[flow.id] = flow
        for state in ("\u00e9", "\ud800", "wrong", "", "s" * 257):
            self.assertFalse(self.manager.oauth_callback(state, "code", ""))
        self.assertEqual(flow.status, "waiting")

    def test_oauth_urls_must_be_https_without_credentials(self):
        for url in ("http://x.example/", "javascript:alert(1)", "https://u:p@x.example/", None):
            with self.subTest(url=url), self.assertRaises(core.ConnectorAuthError):
                runtime._validate_https_oauth_url(url, "url")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import json
from pathlib import Path

from agent_rocko.native_cli_updates import (
    NativeCliUpdateAuthority, UPDATE_FRESHNESS_NS, UPDATE_FAILURE_RETRY_NS,
)
from agent_rocko.operation_debug_log import OperationDebugLog


class _Fetcher:
    def __init__(self, values: dict[str, bytes | Exception]) -> None:
        self.values = values
        self.calls: list[tuple[str, str, float]] = []

    def fetch(self, url: str, *, accept: str, timeout_seconds: float) -> bytes:
        self.calls.append((url, accept, timeout_seconds))
        value = self.values[url]
        if isinstance(value, Exception):
            raise value
        return value


CODEX_URL = "https://api.github.com/repos/openai/codex/releases/latest"
GROK_URL = "https://x.ai/cli/stable"


def _codex(version: str) -> bytes:
    return json.dumps(
        {
            "tag_name": f"rust-v{version}",
            "draft": False,
            "prerelease": False,
        }
    ).encode()


def test_startup_refresh_checks_both_official_sources_without_installing(tmp_path: Path):
    fetcher = _Fetcher({CODEX_URL: _codex("0.154.0"), GROK_URL: b"1.0.13\n"})
    authority = NativeCliUpdateAuthority(
        tmp_path / "state",
        fetcher=fetcher,
        operation_log=OperationDebugLog(tmp_path / "logs"),
        clock_ns=lambda: 123,
        timeout_seconds=1,
    )

    result = authority.refresh()

    assert result["automatic_check_on_startup"] is True
    assert result["automatic_installation"] is False
    rows = {item["component_id"]: item for item in result["components"]}
    assert rows["cli.codex"]["status"] == "update_available"
    assert rows["cli.codex"]["latest_version"] == "0.154.0"
    assert rows["cli.grok"]["status"] == "current"
    assert rows["cli.grok"]["latest_version"] == "1.0.13"
    assert {call[0] for call in fetcher.calls} == {CODEX_URL, GROK_URL}
    assert authority.observe() == result
    assert not (tmp_path / "state/components/runtime").exists()


def test_failed_source_uses_last_good_cache_and_never_blocks_the_other(tmp_path: Path):
    first = NativeCliUpdateAuthority(
        tmp_path / "state",
        fetcher=_Fetcher({CODEX_URL: _codex("0.153.2"), GROK_URL: b"1.0.13"}),
        clock_ns=lambda: 100,
        timeout_seconds=1,
    )
    first.refresh()
    second = NativeCliUpdateAuthority(
        tmp_path / "state",
        fetcher=_Fetcher(
            {CODEX_URL: RuntimeError("offline"), GROK_URL: b"1.0.14"}
        ),
        clock_ns=lambda: 200,
        timeout_seconds=1,
    )

    result = second.refresh()

    rows = {item["component_id"]: item for item in result["components"]}
    assert rows["cli.codex"]["source"] == "cache"
    assert rows["cli.codex"]["checked_at_ns"] == 100
    assert rows["cli.grok"]["source"] == "live"
    assert rows["cli.grok"]["status"] == "update_available"


def test_first_offline_start_reports_unavailable_without_an_install_side_effect(
    tmp_path: Path,
):
    authority = NativeCliUpdateAuthority(
        tmp_path / "state",
        fetcher=_Fetcher(
            {CODEX_URL: RuntimeError("offline"), GROK_URL: RuntimeError("offline")}
        ),
        clock_ns=lambda: 321,
        timeout_seconds=1,
    )

    result = authority.refresh()

    assert {item["status"] for item in result["components"]} == {"unavailable"}
    assert {item["source"] for item in result["components"]} == {"unavailable"}
    assert result["automatic_installation"] is False


def test_restart_reuses_fresh_cache_without_network_or_rewriting_success_time(tmp_path):
    now = [100]
    fetcher = _Fetcher({CODEX_URL: _codex("0.153.2"), GROK_URL: b"1.0.13"})
    first = NativeCliUpdateAuthority(tmp_path, fetcher=fetcher, clock_ns=lambda: now[0])
    expected = first.refresh_if_due()
    before = first.path.read_bytes()
    now[0] += UPDATE_FRESHNESS_NS - 1
    second = NativeCliUpdateAuthority(tmp_path, fetcher=fetcher, clock_ns=lambda: now[0])
    assert second.refresh_if_due() == expected
    assert len(fetcher.calls) == 2
    assert first.path.read_bytes() == before
    now[0] += 1
    assert second.refresh_if_due()["checked_at_ns"] == now[0]
    assert len(fetcher.calls) == 4


def test_failed_authorities_retry_after_short_backoff_with_last_good_timestamp(tmp_path):
    now = [100]
    fetcher = _Fetcher({CODEX_URL: _codex("0.153.2"), GROK_URL: b"1.0.13"})
    authority = NativeCliUpdateAuthority(tmp_path, fetcher=fetcher, clock_ns=lambda: now[0])
    authority.refresh()
    now[0] += UPDATE_FRESHNESS_NS
    fetcher.values[CODEX_URL] = RuntimeError("offline")
    failed = authority.refresh_if_due()
    assert failed["components"][0]["checked_at_ns"] == 100
    now[0] += UPDATE_FAILURE_RETRY_NS - 1
    assert authority.refresh_if_due() == failed
    assert len(fetcher.calls) == 4
    now[0] += 1
    assert authority.refresh_if_due()["checked_at_ns"] == now[0]
    assert len(fetcher.calls) == 6


def test_clock_rollback_corruption_and_catalog_change_invalidate_cache(tmp_path, monkeypatch):
    now = [100]
    fetcher = _Fetcher({CODEX_URL: _codex("0.153.2"), GROK_URL: b"1.0.13"})
    authority = NativeCliUpdateAuthority(tmp_path, fetcher=fetcher, clock_ns=lambda: now[0])
    authority.refresh()
    now[0] = 50
    authority.refresh_if_due()
    assert len(fetcher.calls) == 4
    authority.path.write_text("broken", encoding="utf-8")
    authority.refresh_if_due()
    assert len(fetcher.calls) == 6
    versions = authority._catalog_versions()
    monkeypatch.setattr(authority, "_catalog_versions", lambda: {**versions, "cli.codex": "9999.0"})
    authority.refresh_if_due()
    assert len(fetcher.calls) == 8

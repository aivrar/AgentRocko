import json
import os
from pathlib import Path

import pytest

from agent_rocko.provider_credentials import (
    ProviderCredentialAuthority,
    ProviderCredentialIntegrityError,
    normalize_base_url,
    parse_credential_ref,
)


def test_encrypted_provider_vault_round_trip_and_metadata_are_secret_free(
    tmp_path: Path,
) -> None:
    authority = ProviderCredentialAuthority(tmp_path / "credentials")
    secret = "openrouter-secret-that-must-never-appear-in-metadata"

    created = authority.save(
        "openrouter",
        "main",
        secret,
        base_url="https://openrouter.ai/api/v1/",
    )

    assert created["credential_ref"] == "openrouter:main"
    assert created["base_url"] == "https://openrouter.ai/api/v1"
    assert created["configured"] is True
    assert secret not in json.dumps(created)
    assert authority.get("openrouter:main") == secret
    listed = authority.list(provider="openrouter")
    assert listed == (created,)
    assert secret not in authority.vault_path.read_text(encoding="utf-8")
    assert authority.delete("openrouter:main") is True
    assert authority.delete("openrouter:main") is False
    assert authority.get("openrouter:main") is None


def test_endpoint_binding_uses_current_vault_state_and_never_changes_it(tmp_path):
    authority = ProviderCredentialAuthority(tmp_path / "credentials")
    binding = {"provider": "openrouter", "base_url": "https://openrouter.ai/api/v1"}
    assert authority.get_for_endpoint("openrouter:main", **binding) is None
    authority.save("openrouter", "main", "first-key", base_url=binding["base_url"])
    restored = ProviderCredentialAuthority(tmp_path / "credentials")
    original = authority.vault_path.read_bytes()
    assert restored.get_for_endpoint("openrouter:main", **binding) == "first-key"
    assert authority.vault_path.read_bytes() == original
    authority.save("openrouter", "main", "rotated-key", base_url="https://other.example/v1")
    changed = authority.vault_path.read_bytes()
    with pytest.raises(ValueError, match="base URL") as rejected:
        restored.get_for_endpoint("openrouter:main", **binding)
    assert "rotated-key" not in str(rejected.value)
    assert authority.vault_path.read_bytes() == changed
    authority.delete("openrouter:main")
    assert restored.get_for_endpoint("openrouter:main", **binding) is None


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode contract")
def test_provider_vault_restricts_directory_key_vault_and_lock(tmp_path: Path) -> None:
    authority = ProviderCredentialAuthority(tmp_path / "credentials")
    authority.save(
        "openrouter",
        "main",
        "secret",
        base_url="https://openrouter.ai/api/v1",
    )

    assert authority.root.stat().st_mode & 0o777 == 0o700
    assert authority.key_path.stat().st_mode & 0o777 == 0o600
    assert authority.vault_path.stat().st_mode & 0o777 == 0o600
    assert authority.lock_path.stat().st_mode & 0o777 == 0o600


def test_provider_vault_fails_closed_for_corrupt_ciphertext(tmp_path: Path) -> None:
    authority = ProviderCredentialAuthority(tmp_path / "credentials")
    authority.save(
        "openrouter",
        "main",
        "secret",
        base_url="https://openrouter.ai/api/v1",
    )
    authority.vault_path.write_text(
        '{"schema_version":1,"nonce":"AA==","ciphertext":"AA=="}',
        encoding="utf-8",
    )

    with pytest.raises(ProviderCredentialIntegrityError):
        authority.get("openrouter:main")


@pytest.mark.parametrize(
    "value",
    ("openrouter", "openrouter:", ":main", "OpenRouter:main", "openrouter:a:b"),
)
def test_provider_reference_validation_is_closed(value: str) -> None:
    with pytest.raises(ValueError):
        parse_credential_ref(value)


@pytest.mark.parametrize(
    "value",
    (
        "http://openrouter.ai/api/v1",
        "https://user:password@openrouter.ai/api/v1",
        "https://openrouter.ai/api/v1?key=secret",
    ),
)
def test_provider_endpoint_rejects_insecure_or_credential_bearing_urls(
    value: str,
) -> None:
    with pytest.raises(ValueError):
        normalize_base_url(value)

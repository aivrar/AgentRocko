"""The Windows gateway firewall rule stays off Public networks unless explicitly requested."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging/windows/configure_network_access.ps1"


def test_firewall_rule_defaults_to_private_and_domain_profiles():
    raw = SCRIPT.read_bytes()
    assert raw.count(b"\r\n") == raw.count(b"\n"), "configure_network_access.ps1 keeps CRLF line endings"
    text = raw.decode("utf-8").replace("\r\n", "\n")
    assert "[switch]$AllowPublicProfile" in text
    assert ("$firewallProfile = if ($AllowPublicProfile) { 'Domain, Private, Public' } "
            "else { 'Domain, Private' }") in text
    assert "-Profile Any" not in text
    profiles = re.findall(r"-Profile (\S+)", text)
    assert profiles == ["$firewallProfile", "$firewallProfile"]

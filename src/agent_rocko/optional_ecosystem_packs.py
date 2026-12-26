"""Opt-in ecosystem pack descriptors and read-only local presence probes.

A local deployment may provide optional_ecosystem_packs/<pack_id>/install.json
in its state root. That record contains schema_version (1), pack_id, and payload
(a relative path to a nonempty regular file inside the pack directory).
Presence is a local inventory signal. The record does not qualify the payload
or establish the license of an upstream release.
"""

from contextlib import ExitStack
from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath

from ._native_model_paths import is_regular_file, local_path, open_directory


_STATE_DIRECTORY = "optional_ecosystem_packs"
_MAX_RECEIPT_BYTES = 4096


@dataclass(frozen=True)
class _Pack:
    repository: str
    license: str
    description: str


_PACKS = {
    "audio.overtone": _Pack(
        "fakerybakery/overtone", "Apache-2.0",
        "48 kHz stereo bandwidth extension and codec restoration for Audio Edit & Finish, VME, and TTS.",
    ),
    "research.agent_reach": _Pack(
        "Panniantong/Agent-Reach", "MIT",
        "Public web and social research CLI for X/Twitter, Reddit, YouTube, and GitHub without API fees.",
    ),
    "research.magic_scraper": _Pack(
        "Abomination81/magic-scraper", "MIT",
        "Local resumable extraction of structured web data to JSON or CSV.",
    ),
    "render.ashen_core": _Pack(
        "nkieswetter/ashen-engine", "Apache-2.0",
        "Lightweight Python 3.14 ModernGL offscreen cinematic 3D renderer (Apache-2.0 code, CC-BY-4.0 sample art; preserve NOTICE).",
    ),
    "render.raea": _Pack(
        "shinyobjectz/raea", "FSL-1.1-ALv2",
        "Opt-in React/TypeScript + Rust/Bevy local GPU renderer for video, motion graphics, 3D, and games (FSL-1.1-ALv2, converts to Apache-2.0 after 2 years).",
    ),
    "video.openmontage": _Pack(
        "OpenMontageInc/OpenMontage", "AGPL-3.0",
        "Opt-in user-installed agentic AI video production pipeline (AGPL-3.0, kept strictly outside MIT core).",
    ),
    "video.bloodshot": _Pack(
        "anomalyco/bloodshot", "MIT",
        "Opt-in code-first film studio runner written in Blood (MIT).",
    ),
    "computer_use.noca": _Pack(
        "NVIDIA/NOCA", "Apache-2.0",
        "Opt-in NVIDIA Open Computer Agent for isolated desktop, browser, and terminal automation (Apache-2.0).",
    ),
    "browser.blood_browser": _Pack(
        "context-dot-dev/blood-browser", "MIT",
        "Opt-in single-file headless browser with MCP/Playwright compatibility (MIT).",
    ),
}


def _payload_parts(receipt: object, pack_id: str) -> tuple[str, ...]:
    if (
        not isinstance(receipt, dict)
        or set(receipt) != {"schema_version", "pack_id", "payload"}
        or type(receipt["schema_version"]) is not int
        or receipt["schema_version"] != 1
        or receipt["pack_id"] != pack_id
    ):
        raise ValueError("Invalid local pack receipt")
    payload = receipt["payload"]
    if not isinstance(payload, str) or any(char in payload for char in "\\:\0"):
        raise ValueError("Invalid local pack payload path")
    path = PurePosixPath(payload)
    if path.is_absolute() or not path.parts or payload != path.as_posix() or any(
        part == ".." or part.endswith((".", " ")) for part in path.parts
    ) or path.parts == ("install.json",):
        raise ValueError("Invalid local pack payload path")
    return path.parts


def _installation_status(pack_id: str, state_root: Path) -> str:
    try:
        with open_directory(state_root / _STATE_DIRECTORY / pack_id) as directory, ExitStack() as stack:
            with directory.regular_file("install.json") as receipt_file:
                raw = receipt_file.read(_MAX_RECEIPT_BYTES + 1)
            if len(raw) > _MAX_RECEIPT_BYTES:
                return "invalid_installation"
            parts = _payload_parts(json.loads(raw.decode("utf-8")), pack_id)
            for part in parts[:-1]:
                directory = stack.enter_context(directory.child(part))
            payload = directory.stat(parts[-1])
            if not is_regular_file(payload) or payload.st_size == 0:
                return "invalid_installation"
    except FileNotFoundError:
        return "not_installed"
    except (OSError, ValueError, RecursionError):
        return "invalid_installation"
    return "unverified_license"


def _probe(pack_id: str, pack: _Pack, state_root: Path) -> dict:
    status = _installation_status(pack_id, state_root)
    return {
        "schema_version": 1,
        "pack_id": pack_id,
        "repository": pack.repository,
        "description": pack.description,
        "opt_in": True,
        "license": pack.license,
        "license_verified": False,
        "license_evidence": None,
        "installed": status == "unverified_license",
        "preflight": {"ready": False, "status": status},
    }


def list_optional_ecosystem_packs(state_root: Path) -> list[dict]:
    """List the opt-in packs and inspect their local presence off C:."""
    root = local_path(state_root, off_c_drive=True)
    return [_probe(pack_id, pack, root) for pack_id, pack in _PACKS.items()]


def probe_optional_ecosystem_pack(pack_id: str, state_root: Path) -> dict:
    """Inspect one known pack. An unknown pack ID raises KeyError."""
    pack = _PACKS[pack_id]
    return _probe(pack_id, pack, local_path(state_root, off_c_drive=True))

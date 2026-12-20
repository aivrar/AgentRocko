"""Prepare the guardian's replacement plan that moves this installation to a finished portable build.

Baby step 8, step 5 (the small base). Run with AR stopped, from Windows:

    python packaging\\windows\\prepare_runtime_replacement.py --build build\\portable\\AgentRocko-0.1.0-<stamp>

By default it only prepares: the authority's own prepare() writes the plan into guardian-state\\requests, the plan is
printed in plain words, and nothing else changes. Run it again for the same builds and it finds that saved plan,
repeats every check and the measurement, and shows it again; with --apply it then runs
AgentRocko.exe --guardian-apply <plan>, which switches the six envelope files (the old ones are kept in
guardian-state\\backups\\<transaction>). The Linux swap itself (archive the data, keep a recovery copy, unregister the
old distro, import the new image, restore the data) is done by the guardian at AR's next start.

It refuses when AR or its runtime is running, when the guardian has an unresolved replacement, recovery or safe
mode, when the build folder fails the authority's checks, when the checkout's pyproject.toml is not the build's, and
when the drive lacks the space the swap needs. The sizes come from one read-only look inside the stopped distro (df and
du, each judged by its own exit status), or from --data-bytes/--used-bytes.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from agent_rocko.installed_product_replacement import (  # noqa: E402
    INSTALLED_PRODUCT_ENVELOPE_PATHS,
    InstalledProductRecoveryHandoff,
    InstalledProductReplacementApproval,
    InstalledProductReplacementAuthority,
    InstalledProductReplacementError,
    InstalledProductReplacementRequest,
    inspect_installed_product_manifest,
    load_installed_product_replacement_request,
    load_native_active_build_id,
)

GUARDIAN_ID = "agent-rocko.windows-guardian/1"
GUARDIAN_NAME = "AgentRocko.exe"
GB = 1000 ** 3
MARGIN = 1.10  # ext4's own overhead in the new disk, and what the measurement can miss.
APPROVAL_SECONDS = 24 * 3600  # A saved plan is applied within a day of its preparing, or prepared again.
DATA_FOLDERS = ("/var/lib/agent-rocko", "/var/cache/agent-rocko", "/var/log/agent-rocko")
PYPROJECT_SENTENCE = "Place the build's pyproject.toml first, then run this again."


class Refused(Exception):
    """A plain sentence for the person; nothing was written."""


@dataclass(frozen=True)
class Sizes:
    data_bytes: int  # what the guardian archives (du -x of the three data folders; the disks' folders are elsewhere)
    used_bytes: int  # the whole distro's used bytes: the size of a full export


@dataclass(frozen=True)
class Space:
    """What the guardian writes on this drive, from its source (native/windows_guardian/src/main.rs)."""
    old_envelope: int  # apply: backups\\<tx> holds the running envelope; a hard link, a full copy when linking fails
    new_envelope: int  # apply: staging\\<tx> holds the new envelope, the same way (materialize_file, 1109-1117; 1142-1159)
    archive: int       # next start: the data archive, wsl-replacement\\state-<n>.tar (2010)
    recovery: int      # next start: the full export, wsl-replacement\\prior-<n>.tar (2044), unless the old image is used
    image: int         # after the unregister (2062): the new distro's disk, the image unpacked (import, 2074)
    restored: int      # the data restored into that disk (2087)

    @property
    def needed(self) -> int:
        # The archives stay until the new build is accepted, so nothing is credited for the old disk file that the
        # unregister deletes; the export branch (the larger) is always assumed.
        return int((self.old_envelope + self.new_envelope + self.archive + self.recovery + self.image + self.restored)
                   * MARGIN)


@dataclass(frozen=True)
class Plan:
    transaction_id: str
    active_build_id: str
    candidate_build_id: str
    candidate_root: Path
    plan_path: Path
    saved: bool
    sizes: Sizes
    rootfs_bytes: int
    old_disk_bytes: int
    space: Space
    free_bytes: int

    @property
    def needed_bytes(self) -> int:
        return self.space.needed

    def text(self) -> str:
        g = lambda value: f"{value / GB:.1f} GB"  # noqa: E731
        s = self.space
        return "\n".join([
            "Replacement plan (" + ("saved earlier; checked again" if self.saved else "prepared") + ", not applied)",
            f"  Running build : {self.active_build_id}",
            f"  New build     : {self.candidate_build_id} (image {g(self.rootfs_bytes)}, unpacked {g(s.image)})",
            f"  From          : {self.candidate_root}",
            f"  Transaction   : {self.transaction_id}",
            f"  Plan file     : {self.plan_path}",
            "When it is applied (AR stopped):",
            "  1. The six envelope files switch to the new build; the old ones stay in "
            f"guardian-state\\backups\\{self.transaction_id} (up to {g(s.old_envelope)}; the new ones are staged, up "
            f"to {g(s.new_envelope)}).",
            "At AR's next start, the guardian:",
            f"  2. Archives the app's data inside the app disk ({', '.join(DATA_FOLDERS)}; not the runtimes or "
            f"models disk): about {g(s.archive)}.",
            "  3. Keeps a recovery copy. If source updates were applied to the running Linux since its image was "
            f"built, it exports the whole distro first (about {g(s.recovery)}, kept until the new build "
            "is accepted); otherwise it uses the old image kept in the backups (no new copy).",
            f"  4. Deletes the current app disk file ({g(self.old_disk_bytes)} on this drive) when it unregisters "
            "the old distro. Anything in the old distro outside those three folders is not kept.",
            f"  5. Imports the new image (about {g(s.image)}) and restores the archive (about {g(s.restored)}). The "
            "runtimes and models disks are not touched.",
            f"  6. Until AR passes its health check: AgentRocko.exe --guardian-rollback {self.transaction_id}",
            f"Space needed on this drive: about {g(self.needed_bytes)} (all of the above, plus 10%; nothing counted "
            f"back for the deleted disk file); free: {g(self.free_bytes)}.",
        ])


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def unpacked_bytes(rootfs: Path) -> int:
    """The image as the import unpacks it. A plain tar's own size bounds its members; a gzip tar's members are read
    once (the build records no unpacked size)."""
    with rootfs.open("rb") as stream:
        if stream.read(2) != b"\x1f\x8b":
            return rootfs.stat().st_size
    total = 0
    with gzip.open(rootfs, "rb") as raw, tarfile.open(fileobj=raw, mode="r|") as archive:
        for member in archive:
            total += max(member.size, 0) + 512  # Each member's header too.
    return total


def _active_health(path: Path) -> dict[str, int]:
    """The running build's health settings, kept as they are (the active state is checked by load_native_active_build_id)."""
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) == 2 and parts[0] in ("health_port", "health_timeout_ms", "max_restart_attempts"):
            values[parts[0]] = int(parts[1])
    return values


def _old_disk_bytes(state_root: Path) -> int:
    generations = state_root / "wsl-generations"
    if not generations.is_dir():
        return 0
    return sum(path.stat().st_size for path in generations.glob("*/ext4.vhdx") if path.is_file())


def _build_inputs(path: Path) -> dict:
    """pyproject.toml as AR's startup source check compares it: the updater's own pyproject_build_inputs, loaded from
    this checkout, so the two rules cannot drift."""
    spec = importlib.util.spec_from_file_location(
        "_prepare_runtime_replacement_source_update", ROOT / "packaging" / "linux" / "update_application_source.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.pyproject_build_inputs(path)


def checked_sizes(data_bytes: int | None, used_bytes: int | None) -> Sizes | None:
    if data_bytes is None and used_bytes is None:
        return None
    if data_bytes is None or used_bytes is None:
        raise Refused("Give both --data-bytes and --used-bytes, or neither.")
    if data_bytes <= 0 or used_bytes <= 0:
        raise Refused("--data-bytes and --used-bytes must be more than zero.")
    return Sizes(data_bytes, used_bytes)


def _saved_request(state_root: Path, transaction_id: str) -> InstalledProductReplacementRequest | None:
    token = hashlib.sha256(transaction_id.encode("utf-8")).hexdigest()
    path = state_root / "requests" / token / "request.json"
    if not path.exists() and not path.is_symlink():
        return None
    try:
        return load_installed_product_replacement_request(path)
    except (OSError, ValueError, InstalledProductReplacementError) as error:
        raise Refused(f"The saved plan for these builds can't be read ({type(error).__name__}). Remove "
                      f"guardian-state\\requests\\{token}, then run this again.") from None


def prepare(installation: Path, build: Path, *, sizes: Sizes, require_stopped: Callable[[Path], None],
            guardian_status: Callable[[Path], dict], free_bytes: Callable[[Path], int],
            now_ns: Callable[[], int] = time.time_ns) -> Plan:
    """Check everything, then write the plan through the authority's prepare() (or find the saved one and check it
    again); nothing else is written."""
    installation, build = installation.resolve(strict=True), build.resolve(strict=True)
    state_root = installation / "guardian-state"
    if build == installation or (installation in build.parents and build.parent != installation / "build" / "portable"):
        raise Refused("The build folder must be a finished build under build\\portable, not the installation.")
    require_stopped(installation)
    status = guardian_status(installation / GUARDIAN_NAME)
    for key in ("pending_replacement", "recovery_required", "safe_mode"):
        if status.get(key) is not False:
            raise Refused(f"The guardian reports {key.replace('_', ' ')}; resolve it before a replacement.")
    for fence in (state_root / "pending.guard", state_root / "wsl-replacement" / "pending.guard"):
        if fence.exists() or fence.is_symlink():
            raise Refused("A replacement is already pending; nothing was prepared.")
    active = load_native_active_build_id(state_root / "active.guard")
    if status.get("active_build_id") != active:
        raise Refused("The guardian and its active state name different builds; nothing was prepared.")
    rootfs = build / "linux" / "rootfs.tar.gz"
    if rootfs.is_symlink() or not rootfs.is_file():
        raise Refused("The build folder has no linux\\rootfs.tar.gz.")
    candidate_build_id = f"build-{_sha256(rootfs)}"
    try:
        manifest = json.loads((build / "artifact-manifest.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise Refused("The build's artifact-manifest.json is missing or unreadable; the build is not finished.") from None
    if not isinstance(manifest, dict) or f"build-{str(manifest.get('rootfs_sha256', '')).lower()}" != candidate_build_id:
        raise Refused("The build's artifact-manifest.json does not name its rootfs; the build is not finished.")
    if candidate_build_id == active:
        raise Refused("This installation already runs that build.")
    # The build's pyproject.toml is <build>\pyproject.toml (build-portable.ps1 stages it, 267, and requires it, 327).
    built_from = build / "pyproject.toml"
    if not built_from.is_file() or _build_inputs(installation / "pyproject.toml") != _build_inputs(built_from):
        raise Refused(PYPROJECT_SENTENCE)
    try:
        candidate = inspect_installed_product_manifest(build, build_id=candidate_build_id)
    except InstalledProductReplacementError as error:
        raise Refused(f"The build folder fails the replacement checks: {error}.") from None
    old_envelope = sum((installation / relative).stat().st_size for relative in INSTALLED_PRODUCT_ENVELOPE_PATHS
                       if (installation / relative).is_file())
    space = Space(old_envelope, sum(item.bytes for item in candidate.files), sizes.data_bytes, sizes.used_bytes,
                  unpacked_bytes(rootfs), sizes.data_bytes)
    free = free_bytes(installation)
    if free < space.needed:
        raise Refused(f"Not enough space: about {space.needed / GB:.1f} GB needed, {free / GB:.1f} GB free.")
    health = _active_health(state_root / "active.guard")
    transaction_id = f"runtime-replacement-{candidate_build_id.removeprefix('build-')[:16]}"
    now = max(now_ns(), 1)
    saved = _saved_request(state_root, transaction_id)
    token = hashlib.sha256(transaction_id.encode("utf-8")).hexdigest()
    if saved is None:
        handoff = InstalledProductRecoveryHandoff(
            1, f"handoff-{transaction_id}", f"operation-{transaction_id}", f"checkpoint-{transaction_id}",
            "Move this installation to a finished portable build (prepare_runtime_replacement).",
            candidate_build_id, active, f"nonce-{transaction_id}-{now}", now)
        request = InstalledProductReplacementRequest(
            1, transaction_id, GUARDIAN_ID, active, str(build), candidate, handoff, "127.0.0.1",
            health.get("health_port", 10190), health.get("health_timeout_ms", 300_000),
            health.get("max_restart_attempts", 3), now + 1)
    else:
        request = saved
        if (request.expected_active_build_id != active or request.candidate.build_id != candidate_build_id
                or Path(request.candidate_root) != build):
            raise Refused(f"A saved plan under this transaction is for other builds or another folder. Remove "
                          f"guardian-state\\requests\\{token}, then run this again.")
        if request.candidate != candidate:
            raise Refused(f"The build folder changed after its plan was saved. Remove guardian-state\\requests\\{token}, "
                          "then run this again.")
        if now >= request.requested_at_ns + APPROVAL_SECONDS * 1_000_000_000:
            raise Refused(f"The saved plan's approval ran out (it is more than a day old). Remove "
                          f"guardian-state\\requests\\{token}, then run this again.")
    approval = InstalledProductReplacementApproval(
        f"approval-{transaction_id}", request.sha256(), "operator", max(now, request.requested_at_ns + 1),
        request.requested_at_ns + APPROVAL_SECONDS * 1_000_000_000)
    authority = InstalledProductReplacementAuthority(installation, guardian_id=GUARDIAN_ID)
    # The authority's own checks; for a saved plan it writes nothing (the same bytes are already there).
    try:
        prepared = authority.prepare(request, approval, observed_at_ns=max(now, request.requested_at_ns + 2))
    except InstalledProductReplacementError as error:
        raise Refused(f"The build folder fails the replacement checks: {error}.") from None
    return Plan(transaction_id, active, candidate_build_id, build, Path(prepared.plan_path), saved is not None,
                sizes, rootfs.stat().st_size, _old_disk_bytes(state_root), space, free)


def apply(installation: Path, plan: Plan, *, require_stopped: Callable[[Path], None],
          free_bytes: Callable[[Path], int], run: Callable[[list[str]], int]) -> int:
    """S5: AR still stopped and the space still there, immediately before the guardian applies the plan."""
    require_stopped(installation)
    free = free_bytes(installation)
    if free < plan.needed_bytes:
        raise Refused(f"Not enough space any more: about {plan.needed_bytes / GB:.1f} GB needed, "
                      f"{free / GB:.1f} GB free.")
    return run([str(installation / GUARDIAN_NAME), "--guardian-apply", str(plan.plan_path)])


# --- the real host (Windows) --------------------------------------------------------------------------------------

def _stopped_guardian_module():
    spec = importlib.util.spec_from_file_location(
        "update_stopped_guardian", Path(__file__).resolve().parent / "update_stopped_guardian.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _distro(installation: Path) -> str:
    instance = installation / "instance.ini"
    if instance.is_file():
        for line in instance.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            if separator and key.strip() == "distro" and value.strip():
                return value.strip()
    return json.loads((installation / "app.json").read_text(encoding="utf-8"))["distro"]


def measure(distro: str, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> Sizes:
    """One read-only look inside the stopped distro. df and du run as separate commands; each one's own exit status
    decides, and a failure refuses with that command's own words."""
    def one(*command: str) -> list[int]:
        result = run(["wsl.exe", "-d", distro, "-u", "root", "--exec", *command],
                     capture_output=True, text=True, timeout=900, check=False)
        if result.returncode != 0:
            words = (result.stderr or result.stdout or "").strip()[-400:] or "no output"
            raise Refused(f"Could not measure the distro ({command[0]} exit {result.returncode}: {words}); pass "
                          "--used-bytes and --data-bytes instead.")
        numbers = []
        for line in result.stdout.splitlines():
            field = line.split("\t")[0].strip()
            if field.isdigit():
                numbers.append(int(field))
        return numbers
    used = one("df", "-B1", "--output=used", "/")
    data = one("du", "-sxB1", "--", *DATA_FOLDERS)
    if len(used) != 1 or len(data) != len(DATA_FOLDERS) or used[0] <= 0:
        raise Refused("The distro's measurement was not the expected numbers; pass --used-bytes and --data-bytes "
                      "instead.")
    return Sizes(data_bytes=sum(data), used_bytes=used[0])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--build", type=Path, required=True, help="a finished build folder under build\\portable")
    parser.add_argument("--installation", type=Path, default=ROOT)
    parser.add_argument("--data-bytes", type=int)
    parser.add_argument("--used-bytes", type=int)
    parser.add_argument("--apply", action="store_true", help="apply the plan (a saved one is checked again first)")
    args = parser.parse_args(argv)
    if os.name != "nt":
        print("Run this on Windows, from the installation.", file=sys.stderr)
        return 2
    stopped = _stopped_guardian_module()
    installation = args.installation.resolve(strict=True)
    free_bytes = lambda path: shutil.disk_usage(path).free  # noqa: E731
    try:
        given = checked_sizes(args.data_bytes, args.used_bytes)
        with stopped.installation_mutex(installation):  # AR cannot start while the plan is written.
            stopped.require_stopped_processes(installation)
            sizes = given or measure(_distro(installation))
            plan = prepare(installation, args.build, sizes=sizes, require_stopped=stopped.require_stopped_processes,
                           guardian_status=stopped.guardian_observation, free_bytes=free_bytes)
        print(plan.text())
        if not args.apply:
            print("Nothing was applied. To apply it, run the same command again with --apply (AR stays stopped).")
            return 0
        # The guardian takes the installation mutex itself, so it is released above; the checks are repeated here.
        code = apply(installation, plan, require_stopped=stopped.require_stopped_processes, free_bytes=free_bytes,
                     run=lambda command: subprocess.run(command, cwd=installation, check=False).returncode)
    except (Refused, ValueError) as refusal:
        print(f"Refused: {refusal}", file=sys.stderr)
        return 1
    if code != 0:
        print(f"The guardian refused the plan (exit {code}); the installation is unchanged or rolled back by the "
              "guardian.", file=sys.stderr)
        return 1
    print("Applied: the new build is active. Start AR to swap the Linux image; the guardian shows its progress.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

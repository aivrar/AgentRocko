"""Slim an AR Linux rootfs tar without changing behaviour, and optionally compress it.

Pass 1 hashes every regular file. Pass 2 (only with --output) writes a new tar in which
byte-identical files with identical ownership and mode become hard links to their first copy
(no file is lost, so nothing that reads a path can break), and paths matched by explicitly
enabled removal rules are left out. Without --output it only reports the saving.

Removal rules are opt-in because they change installed packages; each one must pass the
runtime qualification before it is enabled in a build. Rules live in slim-rules.json.

Usage:
    python rootfs_slim.py ROOTFS.tar --report report.json [--rules slim-rules.json]
                          [--enable RULE ...] [--output slim.tar[.gz|.xz|.zst]]
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import hashlib
import json
import re
import sys
import tarfile
import time
from pathlib import Path

try:  # Python 3.14+
    from compression import zstd  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - depends on interpreter
    zstd = None

DEDUPE_MINIMUM = 4096
CHUNK = 1 << 20


def load_rules(path: Path, enabled: list[str]) -> list[tuple[str, re.Pattern[str]]]:
    rules = json.loads(path.read_text(encoding="utf-8"))["removal_rules"]
    known = {rule["id"] for rule in rules}
    unknown = sorted(set(enabled) - known)
    if unknown:
        raise SystemExit(f"unknown removal rule(s): {', '.join(unknown)}")
    return [(rule["id"], re.compile(rule["pattern"])) for rule in rules if rule["id"] in enabled]


def all_rules(path: Path) -> list[tuple[str, re.Pattern[str]]]:
    rules = json.loads(path.read_text(encoding="utf-8"))["removal_rules"]
    return [(rule["id"], re.compile(rule["pattern"])) for rule in rules]


def removed_by(name: str, rules) -> str | None:
    for rule_id, pattern in rules:
        if pattern.search(name):
            return rule_id
    return None


def scan(source: str, rules_path: Path):
    """Pass 1: content identity of every regular file, plus what each rule would remove."""
    canonical: dict[tuple, str] = {}
    duplicates: dict[str, str] = {}
    duplicate_bytes = 0
    groups = collections.Counter()
    rule_bytes = collections.Counter()
    rule_files = collections.Counter()
    candidates = all_rules(rules_path)
    total = files = 0
    with tarfile.open(source, "r|*") as archive:
        for member in archive:
            if not member.isfile():
                continue
            name = member.name
            total += member.size
            files += 1
            rule = removed_by(name.lstrip("./"), candidates)
            if rule:
                rule_bytes[rule] += member.size
                rule_files[rule] += 1
            if member.size < DEDUPE_MINIMUM:
                continue
            digest = hashlib.sha256()
            stream = archive.extractfile(member)
            while chunk := stream.read(CHUNK):
                digest.update(chunk)
            identity = (digest.hexdigest(), member.size, member.mode, member.uid, member.gid)
            first = canonical.setdefault(identity, name)
            if first != name:
                duplicates[name] = first
                duplicate_bytes += member.size
                groups[first] += 1
    return {
        "files": files, "bytes": total, "duplicates": duplicates,
        "duplicate_bytes": duplicate_bytes, "duplicate_groups": groups,
        "rule_bytes": rule_bytes, "rule_files": rule_files,
    }


@contextlib.contextmanager
def open_output(path: str):
    if path.endswith(".zst"):
        if zstd is None:
            raise SystemExit("zstd output needs Python 3.14+ (compression.zstd)")
        with zstd.ZstdFile(path, "wb", level=19) as zf, tarfile.open(
            fileobj=zf, mode="w|", format=tarfile.PAX_FORMAT
        ) as tf:
            yield tf
        return
    mode = "w|xz" if path.endswith(".xz") else "w|gz" if path.endswith(".gz") else "w|"
    with tarfile.open(path, mode, format=tarfile.PAX_FORMAT) as tf:
        yield tf


def write(source: str, output: str, duplicates: dict[str, str], rules) -> dict:
    """Pass 2: copy the archive, turning duplicates into hard links and applying rules."""
    removed = collections.Counter()
    linked = 0
    with tarfile.open(source, "r|*") as archive, open_output(output) as target:
        for member in archive:
            rule = removed_by(member.name.lstrip("./"), rules) if member.isfile() else None
            if rule:
                removed[rule] += member.size
                continue
            first = duplicates.get(member.name) if member.isfile() else None
            if first is not None and not removed_by(first.lstrip("./"), rules):
                link = tarfile.TarInfo(member.name)
                for attribute in ("mode", "uid", "gid", "uname", "gname", "mtime"):
                    setattr(link, attribute, getattr(member, attribute))
                link.type = tarfile.LNKTYPE
                link.linkname = first
                target.addfile(link)
                linked += member.size
                continue
            target.addfile(member, archive.extractfile(member) if member.isfile() else None)
    return {"removed_bytes": dict(removed), "hardlinked_bytes": linked}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("rootfs")
    parser.add_argument("--report", required=True)
    parser.add_argument("--rules", default=str(Path(__file__).with_name("slim-rules.json")))
    parser.add_argument("--enable", action="append", default=[], help="removal rule id")
    parser.add_argument("--output")
    args = parser.parse_args()
    started = time.time()
    rules_path = Path(args.rules)
    enabled = load_rules(rules_path, args.enable)
    found = scan(args.rootfs, rules_path)
    report = {
        "schema_version": 1,
        "source": {"path": args.rootfs, "files": found["files"], "bytes": found["bytes"]},
        "hardlink_dedupe": {
            "bytes_saved": found["duplicate_bytes"],
            "duplicate_files": len(found["duplicates"]),
            "largest_groups": [[first, count] for first, count in found["duplicate_groups"].most_common(25)],
        },
        "removal_rules_measured": {rule: {"bytes": found["rule_bytes"][rule], "files": found["rule_files"][rule]}
                                   for rule in sorted(found["rule_bytes"])},
        "enabled_rules": args.enable,
        "output": None,
    }
    if args.output:
        report["output"] = {"path": args.output, **write(args.rootfs, args.output, found["duplicates"], enabled)}
        report["output"]["bytes_on_disk"] = Path(args.output).stat().st_size
    report["elapsed_seconds"] = round(time.time() - started)
    Path(args.report).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    saved = found["duplicate_bytes"] + sum(found["rule_bytes"][rule] for rule in args.enable)
    print(f"{found['files']} files, {found['bytes'] / 2**30:.2f} GiB; hard-link dedupe saves "
          f"{found['duplicate_bytes'] / 2**30:.2f} GiB; enabled rules save "
          f"{(saved - found['duplicate_bytes']) / 2**30:.2f} GiB; {report['elapsed_seconds']} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

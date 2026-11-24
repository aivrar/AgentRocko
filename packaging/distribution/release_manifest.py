"""Build and verify an AR portable release: layers split into verified download parts.

A release is a directory of part files plus two descriptions of them:

* ``release.json`` - the authoritative manifest (schema: release-manifest.schema.json).
* ``release.index`` - the same facts as tab-separated lines for the native bootstrapper,
  which deliberately has no JSON parser. Its SHA-256 is recorded in release.json and can be
  compiled into (or passed to) the bootstrapper so a mirror cannot substitute content.

Every layer is split into parts no larger than --part-bytes (default 1900 MiB, under the
2 GiB GitHub release-asset limit). Each part and each whole layer carries its size and
SHA-256, so downloads can resume per part and be verified before use.

Usage:
    python release_manifest.py build --release-id ID --out DIR \
        --layer id=app,kind=app,path=app.tar,requires= \
        --layer id=base,kind=rootfs-base,path=base.tar.zst,requires=app ...
    python release_manifest.py verify DIR
    python release_manifest.py join DIR LAYER_ID OUTPUT
    python release_manifest.py embed --exe AgentRockoSetup.exe --payload app.tar.gz --out OUT.exe
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

SCHEMA_VERSION = 1
INDEX_FORMAT = 1
DEFAULT_PART_BYTES = 1900 * 1024 * 1024
LAYER_ID = re.compile(r"^[a-z][a-z0-9-]{0,47}$")
KINDS = {"app", "rootfs-base", "rootfs-layer", "native-tool", "offline-bundle"}
CHUNK = 1 << 20


def parse_layer(text: str) -> dict:
    fields = dict(item.split("=", 1) for item in text.split(","))
    if set(fields) - {"id", "kind", "path", "requires", "install", "description"}:
        raise ValueError(f"unknown layer field in {text!r}")
    layer_id, kind = fields.get("id", ""), fields.get("kind", "")
    if not LAYER_ID.match(layer_id) or kind not in KINDS:
        raise ValueError(f"invalid layer id or kind in {text!r}")
    requires = [r for r in fields.get("requires", "").split("+") if r]
    install = fields.get("install", "startup")
    if install not in {"startup", "background", "on-demand"}:
        raise ValueError("install must be startup, background or on-demand")
    return {"id": layer_id, "kind": kind, "path": Path(fields["path"]), "requires": requires,
            "install": install, "description": fields.get("description", "")}


def split(source: Path, destination: Path, layer_id: str, part_bytes: int) -> tuple[list[dict], str, int]:
    whole = hashlib.sha256()
    parts: list[dict] = []
    size = 0
    with source.open("rb") as stream:
        index = 0
        while True:
            name = f"{layer_id}.part{index:03d}"
            digest = hashlib.sha256()
            written = 0
            with (destination / name).open("wb") as output:
                while written < part_bytes:
                    chunk = stream.read(min(CHUNK, part_bytes - written))
                    if not chunk:
                        break
                    output.write(chunk)
                    digest.update(chunk)
                    whole.update(chunk)
                    written += len(chunk)
            if written == 0 and index > 0:
                (destination / name).unlink()
                break
            parts.append({"file": name, "bytes": written, "sha256": digest.hexdigest()})
            size += written
            index += 1
            if written < part_bytes:
                break
    return parts, whole.hexdigest(), size


def index_text(manifest: dict) -> str:
    lines = [f"format\t{INDEX_FORMAT}", f"release\t{manifest['release_id']}"]
    for layer in manifest["layers"]:
        lines.append("\t".join(["layer", layer["id"], layer["kind"], layer["install"],
                                layer["file_name"], str(layer["bytes"]), layer["sha256"],
                                "+".join(layer["requires"]) or "-"]))
        for part in layer["parts"]:
            lines.append("\t".join(["part", layer["id"], part["file"], str(part["bytes"]), part["sha256"]]))
    return "\n".join(lines) + "\n"


def build(args) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    layers = [parse_layer(text) for text in args.layer]
    ids = [layer["id"] for layer in layers]
    if len(set(ids)) != len(ids):
        raise SystemExit("layer ids must be unique")
    for layer in layers:
        missing = [r for r in layer["requires"] if r not in ids[: ids.index(layer["id"])]]
        if missing:
            raise SystemExit(f"{layer['id']} requires {missing}, which must be listed before it")
    manifest = {"schema_version": SCHEMA_VERSION, "release_id": args.release_id,
                "part_bytes_max": args.part_bytes, "layers": []}
    for layer in layers:
        parts, digest, size = split(layer["path"], out, layer["id"], args.part_bytes)
        manifest["layers"].append({
            "id": layer["id"], "kind": layer["kind"], "install": layer["install"],
            "requires": layer["requires"], "description": layer["description"],
            "file_name": layer["path"].name, "bytes": size, "sha256": digest, "parts": parts,
        })
    index = index_text(manifest)
    (out / "release.index").write_text(index, encoding="utf-8", newline="\n")
    manifest["index_sha256"] = hashlib.sha256(index.encode("utf-8")).hexdigest()
    (out / "release.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    print(f"release {args.release_id}: {len(layers)} layers, "
          f"{sum(len(layer['parts']) for layer in manifest['layers'])} parts, index {manifest['index_sha256']}")
    return 0


def verify(args) -> int:
    root = Path(args.directory)
    manifest = json.loads((root / "release.json").read_text(encoding="utf-8"))
    index = (root / "release.index").read_bytes()
    problems = []
    if hashlib.sha256(index).hexdigest() != manifest["index_sha256"]:
        problems.append("release.index does not match release.json")
    if index.decode("utf-8") != index_text(manifest):
        problems.append("release.index content differs from release.json")
    for layer in manifest["layers"]:
        whole = hashlib.sha256()
        size = 0
        for part in layer["parts"]:
            digest = hashlib.sha256()
            path = root / part["file"]
            with path.open("rb") as stream:
                while chunk := stream.read(CHUNK):
                    digest.update(chunk)
                    whole.update(chunk)
                    size += len(chunk)
            if digest.hexdigest() != part["sha256"] or path.stat().st_size != part["bytes"]:
                problems.append(f"{part['file']} differs from its manifest entry")
        if whole.hexdigest() != layer["sha256"] or size != layer["bytes"]:
            problems.append(f"layer {layer['id']} differs from its manifest entry")
    for problem in problems:
        print(problem)
    print("verified" if not problems else f"{len(problems)} problem(s)")
    return 0 if not problems else 1


def join(args) -> int:
    """Reassemble one layer from verified parts (the bootstrapper does the same natively)."""
    root = Path(args.directory)
    manifest = json.loads((root / "release.json").read_text(encoding="utf-8"))
    layer = next(item for item in manifest["layers"] if item["id"] == args.layer)
    whole = hashlib.sha256()
    with open(args.output, "wb") as output:
        for part in layer["parts"]:
            with (root / part["file"]).open("rb") as stream:
                while chunk := stream.read(CHUNK):
                    whole.update(chunk)
                    output.write(chunk)
    if whole.hexdigest() != layer["sha256"]:
        Path(args.output).unlink()
        raise SystemExit("joined layer failed SHA-256 verification")
    return 0


TRAILER_MAGIC = b"ARSETUP1"
TRAILER_NAME_BYTES = 96


def embed(args) -> int:
    """Append one layer archive to the setup exe: [exe][payload][magic][offset][size][sha256][name].

    Sign the resulting exe after embedding; Authenticode then covers the payload too.
    """
    name = Path(args.payload).name
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,94}", name) or ".." in name:
        raise SystemExit("payload file name must be a plain release file name")
    shutil.copyfile(args.exe, args.out)
    digest = hashlib.sha256()
    with open(args.out, "ab") as output, open(args.payload, "rb") as payload:
        offset = output.tell()
        size = 0
        while chunk := payload.read(CHUNK):
            digest.update(chunk)
            output.write(chunk)
            size += len(chunk)
        output.write(TRAILER_MAGIC + offset.to_bytes(8, "little") + size.to_bytes(8, "little")
                     + digest.hexdigest().encode("ascii") + name.encode("ascii").ljust(TRAILER_NAME_BYTES, b"\0"))
    print(f"embedded {name} ({size} bytes, sha256 {digest.hexdigest()}) into {args.out}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    e = commands.add_parser("embed")
    e.add_argument("--exe", required=True)
    e.add_argument("--payload", required=True)
    e.add_argument("--out", required=True)
    b = commands.add_parser("build")
    b.add_argument("--release-id", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--layer", action="append", required=True)
    b.add_argument("--part-bytes", type=int, default=DEFAULT_PART_BYTES)
    v = commands.add_parser("verify")
    v.add_argument("directory")
    j = commands.add_parser("join")
    j.add_argument("directory")
    j.add_argument("layer")
    j.add_argument("output")
    args = parser.parse_args()
    if args.command == "build":
        if not 1 <= args.part_bytes <= 2 * 1024**3 - 1:
            raise SystemExit("--part-bytes must be below 2 GiB")
        return build(args)
    if args.command == "embed":
        return embed(args)
    return verify(args) if args.command == "verify" else join(args)


if __name__ == "__main__":
    sys.exit(main())

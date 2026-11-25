"""Receipt-owned removal and recovery for the Model Hub."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import uuid

from .bounded_json import read_bounded_json
from .model_hub import (MAX_DOWNLOAD_FILES, MAX_FILE_BYTES, ModelHubConflict, _canonical, _digest,
                        _filename, _repository, _revision)
from .model_removal_files import ChangedModel, anchored_directory, open_model_file

SUFFIX = ".agent-rocko-model.json"
SHARD = re.compile(r"(.+)-(\d+)-of-(\d+)(\.gguf)", re.IGNORECASE)


@dataclass
class Member:
    raw: dict
    receipt: Path
    aliases: list
    file: object
    absent: tuple

    @property
    def binding(self):
        return self.raw["binding"]

    def public(self):
        return {"binding": self.binding, "filename": self.raw["filename"], "size_bytes": self.raw["size_bytes"]}

    def fingerprint(self):
        info = self.file.check()
        return [_digest(self.raw), info.st_dev, info.st_ino, info.st_mtime_ns, self.file.change_time(info), info.st_nlink]


def members(hub, binding, receipt_id, stack, *, check_active, opened=None):
    raw, path, receipt, aliases = hub.removal_target(binding, receipt_id)
    match = SHARD.fullmatch(raw["filename"])
    targets = [(raw, path, receipt, aliases)]
    absent = {}
    if match:
        prefix, index, total, extension = match.groups()
        if binding["kind"] != "huggingface_file":
            raise ModelHubConflict("A direct URL receipt cannot prove which repository and revision own this shard set.")
        if len(index) != 5 or len(total) != 5 or not 1 <= int(index) <= int(total) <= MAX_DOWNLOAD_FILES:
            raise ModelHubConflict("Cannot verify the complete numbered GGUF shard set.")
        targets = []
        for number in range(1, int(total) + 1):
            name = f"{prefix}-{number:05d}-of-{total}{extension}"
            sibling = hub._destination(binding["repository_id"], binding["revision"], name)
            sidecar = sibling.with_name(sibling.name + SUFFIX)
            if not os.path.lexists(sidecar) and not os.path.lexists(sibling):
                hub.check_removal_download_idle({**binding, "filename": name}, sibling)
                absent[number] = name
                continue
            if sidecar.resolve() != sidecar or not sidecar.is_file():
                raise ModelHubConflict(f"Missing the receipt for shard {name}. Review the complete set again.")
            saved = read_bounded_json(sidecar, max_bytes=16_384)
            if saved.get("removal_pending"):
                saved = finish_pending(hub, sidecar, saved, {})
                if saved is None:
                    absent[number] = name
                    continue
            selected = {**binding, "filename": name, "sha256": saved["sha256"]}
            if number == int(index) and selected != binding:
                raise ChangedModel()
            targets.append(hub.removal_target(selected))
        previously_removed = {n for rec, *_ in targets for n in rec.get("previously_removed_shards", [])}
        for number, name in absent.items():
            if number not in previously_removed:
                raise ModelHubConflict(f"Missing the receipt for shard {name}. Review the complete set again.")
    result = []
    for raw, path, receipt, aliases in targets:
        if type(raw.get("size_bytes")) is not int or not 0 < raw["size_bytes"] <= MAX_FILE_BYTES:
            raise ChangedModel()
        if raw.get("removal_pending"):
            raise ModelHubConflict("Removal being finished. Refresh the download inventory before reviewing again.")
        root = hub.model_root if raw["binding"]["kind"] == "huggingface_file" else hub.artifact_store.root
        if receipt.with_name(receipt.name + SUFFIX).exists():
            raise ModelHubConflict("A downloaded file occupies the receipt name. Review the file on disk.")
        if opened is None:
            proof = stack.enter_context(open_model_file(root, path, raw["size_bytes"], raw["sha256"],
                                                       check_active=check_active))
        else:
            proof = opened.get(receipt)
            if proof is None or proof.path != path:
                raise ChangedModel()
            proof.check_verified()
        result.append(Member(raw, receipt, aliases, proof, tuple(absent.values())))
    return result


def _check_receipt(receipt, expected):
    if receipt.resolve() != receipt or read_bounded_json(receipt, max_bytes=16_384) != expected:
        raise ModelHubConflict("The download receipt changed. Review removal again.")


def _receipt_change(hub, receipt, expected, body):
    with anchored_directory(hub.model_root, receipt.parent) as directory:
        current = directory / receipt.name
        if receipt.resolve() != receipt or (expected is not None and read_bounded_json(current, max_bytes=16_384) != expected):
            raise ModelHubConflict("The download receipt changed. Review removal again.")
        if body is None:
            current.unlink()
            return
        temp = directory / (".hub-remove-" + uuid.uuid4().hex + ".tmp")
        try:
            with temp.open("xb") as stream:
                stream.write(_canonical(body) + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
            if expected is None:
                os.link(temp, current)  # A downloader's newer receipt always wins.
            else:
                os.replace(temp, current)
        finally:
            temp.unlink(missing_ok=True)


def _forget(hub, receipt):
    destination = receipt.with_name(receipt.name.removesuffix(SUFFIX))
    for key, row in tuple(hub._downloads.items()):
        if row["status"] == "complete" and row["destination"] == destination:
            del hub._downloads[key]


def _identity(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def _pending(member, **extra):
    return {**member.raw, "removal_pending": True, "removal_file_identity": _identity(member.file.info), **extra}


def release_one(hub, member, recheck):
    raw, file, receipt = member.raw, member.file, member.receipt
    pending = _pending(member)
    _receipt_change(hub, receipt, raw, pending)
    try:
        _check_receipt(receipt, pending)
        recheck()
        file.check_verified()
        if member.binding["kind"] == "product_artifact":
            if not member.aliases:
                identity = member.binding["artifact_id"]
                hub.artifact_store.delete(identity, confirmation="delete:" + identity,
                    hub_download_sha256=raw["sha256"], verified_unlink=file.unlink)
                if not file.unlinked and os.path.lexists(file.path):
                    raise ModelHubConflict("The artifact store still retains the blob. Review its pending cleanup.")
        else:
            file.unlink(file.path)
    except Exception:
        # After the CAS commit its tombstone owns cleanup. Keep the pending
        # receipt so inventory can report the blob until its owner cleans it.
        if (os.path.lexists(file.path) and (member.binding["kind"] != "product_artifact" or
                hub.artifact_store.get(member.binding["artifact_id"]) is not None)):
            # A replacement at the original name cannot restore download ownership.
            file.check()
            _receipt_change(hub, receipt, pending, raw)
        raise
    _forget(hub, receipt)
    _receipt_change(hub, receipt, pending, None)


def _stage_name(token):
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token):
        raise ChangedModel()
    return ".ar-removing-" + token


def release_set(hub, files, recheck):
    """Move all shards reversibly before committing the set. Recovery uses the same receipts."""
    token = uuid.uuid4().hex
    parent = files[0].receipt.parent
    stage = parent / _stage_name(token)
    pending = []
    with anchored_directory(hub.model_root, parent) as directory:
        (directory / stage.name).mkdir(mode=0o755)
        try:
            with anchored_directory(hub.model_root, stage) as staged:
                for member in files:
                    marked = _pending(member, removal_group=token)
                    _receipt_change(hub, member.receipt, member.raw, marked)
                    pending.append((member, marked))
                recheck()
                for member, marked in pending:
                    _check_receipt(member.receipt, marked)
                    file = member.file
                    file.check_verified(links=1)
                    name = file.path.name
                    os.rename(file.anchored, staged / name)
                    file.path, file.anchored = stage / name, staged / name
                    file.verified_ctime = file.change_time(file.check(links=1))
                for member, marked in pending:
                    _check_receipt(member.receipt, marked)
                    member.file.check_verified(links=1)
                recheck()
                # mkdir publishes the whole decision in one filesystem operation.
                (staged / "committed").mkdir()
                for member, marked in pending:
                    member.file.unlink(member.file.path)
                    _forget(hub, member.receipt)
                    _receipt_change(hub, member.receipt, marked, None)
        except Exception:
            # With no commit marker restore every staged name. Never overwrite
            # a replacement, even during rollback. Committed leftovers stay tracked.
            if not (stage / "committed").exists():
                for member, marked in reversed(pending):
                    finish_pending(hub, member.receipt, marked, {})
            raise
        finally:
            _tidy_stage(hub, stage)


def _tidy_stage(hub, stage):
    if not stage.exists():
        return
    with anchored_directory(hub.model_root, stage) as directory:
        entries = [p.name for p in directory.iterdir()]
        marker = directory / "committed"
        if entries == ["committed"] and not marker.is_symlink() and marker.is_dir():
            marker.rmdir()
        elif entries:
            return
    with anchored_directory(hub.model_root, stage.parent) as parent:
        (parent / stage.name).rmdir()


def _restore_shard(hub, path, raw, status, restored):
    stage = path.parent / _stage_name(raw["removal_group"])
    backup = stage / path.name
    match = SHARD.fullmatch(path.name)
    if not match or len(match[3]) != 5 or not 1 <= int(match[3]) <= MAX_DOWNLOAD_FILES:
        raise ChangedModel()
    if stage.resolve() != stage:
        raise ChangedModel()
    if os.path.lexists(backup):
        if backup.resolve() != backup or _identity(backup.lstat()) != raw.get("removal_file_identity"):
            raise ChangedModel()
        if os.path.lexists(path):
            status["error"] = f"A restored file already occupies this name. The staged copy remains at {backup} ({backup.lstat().st_size} bytes)."
        else:
            # Restore the staged name without overwriting a concurrent re-download.
            with anchored_directory(hub.model_root, stage) as staged, anchored_directory(hub.model_root, path.parent) as parent:
                if os.name == "nt":
                    os.rename(staged / path.name, parent / path.name)
                else:
                    import ctypes
                    libc = ctypes.CDLL(None, use_errno=True)
                    if not hasattr(libc, "renameat2"):
                        raise OSError("The filesystem runtime cannot safely restore a staged shard")
                    if libc.renameat2(-100, os.fsencode(staged / path.name), -100, os.fsencode(parent / path.name), 1):
                        raise OSError(ctypes.get_errno(), "Could not restore the staged shard without replacing a file")
    if (stage / "committed").is_dir() and os.path.lexists(path):
        prefix, _, count, ext = match.groups()
        removed = []
        for i in range(1, int(count) + 1):
            name = f"{prefix}-{i:05d}-of-{count}{ext}"
            if not os.path.lexists(path.parent / name) and not os.path.lexists(stage / name):
                removed.append(i)
        if removed:
            restored["previously_removed_shards"] = removed
    return stage


def finish_pending(hub, receipt, raw, status):
    """Inventory holds the hub lock. Only finish a receipt at its recorded canonical location."""
    binding = raw["binding"]
    if (raw.get("removal_pending") is not True or not receipt.name.endswith(SUFFIX)
            or receipt.resolve() != receipt or receipt.with_name(receipt.name + SUFFIX).exists()
            or not isinstance(raw["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", raw["sha256"])
            or type(raw["size_bytes"]) is not int or not 0 < raw["size_bytes"] <= MAX_FILE_BYTES):
        raise ChangedModel()
    restored = {k: v for k, v in raw.items() if k not in {"removal_pending", "removal_group", "removal_file_identity"}}
    # Even when the same bytes came back, a pre-interruption review cannot authorize their removal.
    restored["removal_recovery_id"] = uuid.uuid4().hex
    stage = None
    transfer = receipt.with_name(receipt.name.removesuffix(SUFFIX))
    hub.check_removal_download_idle(binding, transfer)
    if binding["kind"] == "huggingface_file":
        path = hub._destination(_repository(raw["repository_id"]), _revision(raw["revision"]), _filename(raw["filename"]))
        if (receipt != path.with_name(path.name + SUFFIX)
                or binding != {k: raw[k] for k in ("repository_id", "revision", "filename", "sha256")} | {"kind": "huggingface_file"}):
            raise ChangedModel()
        if "removal_group" in raw:
            stage = _restore_shard(hub, path, raw, status, restored)
    elif binding == {"kind": "product_artifact", "artifact_id": "sha256:" + raw["sha256"]}:
        store = hub.artifact_store
        if (store is None or raw.get("source_kind") != "direct_url" or receipt.parent.parent != hub.model_root / "direct"
                or not re.fullmatch("[0-9a-f]{64}", receipt.parent.name) or receipt.name != "transfer.bin" + SUFFIX):
            raise ChangedModel()
        identity = binding["artifact_id"]
        path = store.root / "blobs" / "sha256" / raw["sha256"][:2] / raw["sha256"]
    else:
        raise ChangedModel()
    def present_receipt():
        if path.resolve() != path or not path.is_file():
            raise ChangedModel()
        if binding["kind"] == "product_artifact" and store.get(identity) is None:
            status["artifact_leftover"] = {"path": str(path), "size_bytes": path.lstat().st_size}
            status["error"] = "The artifact store owns cleanup of this remaining blob."
            return raw
        return restored

    if os.path.lexists(path):
        if present_receipt() is raw:
            return None
        _receipt_change(hub, receipt, raw, restored)
        if stage:
            _tidy_stage(hub, stage)
        return restored
    _receipt_change(hub, receipt, raw, None)
    if os.path.lexists(path):
        body = present_receipt()
        try:
            _receipt_change(hub, receipt, None, body)
        except FileExistsError:
            return read_bounded_json(receipt, max_bytes=16_384)
        return None if body is raw else body
    _forget(hub, receipt)
    if stage:
        _tidy_stage(hub, stage)
    return None

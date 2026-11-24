"""AR's one state word for the Windows guardian (Source348a, baby step 7).

Once the distro has stopped, the guardian cannot tell a server that died from the user's Shut down: both look the
same from Windows, and asking the guest would boot the distro again. So AR leaves one small file in the folder the
guardian already gives it (AGENT_ROCKO_SOURCE_UPDATE_ROOT): "serving <instance>" when the server begins to serve, and
"stopping <instance>" as the first act of `cli distro shutdown`, before anything is stopped. The guardian reads it on
the Windows side: stopped after "serving" of this launch means the server died; "stopping", no file, or another
launch's word means hold. A word that cannot be written never stops a start or a shutdown; it leaves one row.
A "stopping" that cannot be written removes the old word instead (one try), so an earlier "serving" is not left to
say the server died during the user's own Shut down. If that removal fails too, the old word stays: a stated limit.
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FILE_NAME = "runtime-state"
WORDS = frozenset({"serving", "stopping"})
# The guardian's launch IDs, as stop.sh and the distro runtime accept them.
_INSTANCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


@dataclass(frozen=True)
class WordResult:
    word: str
    outcome: str  # written | no-folder | no-instance | failed | failed-removed (stopping only)
    error_type: str | None = None


def write(word: str, instance: str | None = None, environ: Mapping[str, str] | None = None) -> WordResult:
    """Replace the word file atomically. Never raises: every failure is an outcome."""
    if word not in WORDS:
        return WordResult(word="invalid", outcome="failed", error_type="ValueError")
    environ = os.environ if environ is None else environ
    root = environ.get("AGENT_ROCKO_SOURCE_UPDATE_ROOT", "")
    instance = (environ.get("AR_DISTRO_INSTANCE_ID", "") if instance is None else instance).strip()
    if not root:
        return WordResult(word=word, outcome="no-folder")
    if not _INSTANCE.fullmatch(instance):
        return WordResult(word=word, outcome="no-instance")
    folder = Path(root)
    temporary = folder / f".{FILE_NAME}.{os.getpid()}.tmp"
    try:
        if not folder.is_dir():
            return WordResult(word=word, outcome="no-folder")
        with open(temporary, "wb") as stream:
            stream.write(f"{word} {instance}\n".encode("ascii"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, folder / FILE_NAME)
    except Exception as error:  # A word is advisory: nothing it does may stop a start or a shutdown.
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        return WordResult(word=word, outcome=_remove_old(folder) if word == "stopping" else "failed",
                          error_type=type(error).__name__)
    return WordResult(word=word, outcome="written")


def _remove_old(folder: Path) -> str:
    """One try to remove the old word after a failed "stopping". No file is as good as removed."""
    try:
        (folder / FILE_NAME).unlink(missing_ok=True)
    except Exception:  # Advisory, as the word itself.
        return "failed"
    return "failed-removed"


def record(operation_log: Any, result: WordResult, instance: str | None = None) -> None:
    """One row for one word. A row that cannot be written is dropped, never raised."""
    try:
        operation_log.emit(
            level="INFO" if result.outcome == "written" else "WARNING",
            event_type="distro.runtime.state_word",
            component="distro.runtime",
            message=("Left the runtime state word for the Windows guardian." if result.outcome == "written"
                     else "Could not leave the runtime state word for the Windows guardian."),
            correlation={"distro_instance_id": instance} if instance else None,
            details={"word": result.word, "error_type": result.error_type},
            outcome=result.outcome,
            durable=True,
        )
    except Exception:  # Advisory, as the word itself.
        pass

"""Owned, killable worker for one optional model acquisition."""
from __future__ import annotations

import json
import sys

import bridge_models


def main() -> int:
    try:
        request = json.load(sys.stdin)
        model_id = str(request.get("model_id") or "")
        source_path = str(request.get("source_path") or "").strip()
        result = bridge_models.download_model(
            model_id,
            source_path=source_path or None,
        )
        sys.stdout.write(json.dumps({"ok": True, "result": result}, ensure_ascii=False))
        sys.stdout.write("\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
        }, ensure_ascii=False))
        sys.stdout.write("\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

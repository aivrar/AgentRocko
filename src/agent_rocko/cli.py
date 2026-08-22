"""Command-line entry point for the AgentRocko foundation bootstrap."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from .foundation_registry import (
    DEFAULT_REGISTRY_PATH,
    FoundationRegistryValidationError,
    load_foundation_registry,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent-rocko")
    subparsers = parser.add_subparsers(dest="command", required=True)
    legacy_validate = subparsers.add_parser(
        "validate", help="validate the foundation service registry"
    )
    legacy_validate.add_argument("registry_path", nargs="?", default=DEFAULT_REGISTRY_PATH)

    foundation = subparsers.add_parser("foundation", help="foundation commands")
    foundation_subparsers = foundation.add_subparsers(dest="foundation_command", required=True)
    foundation_validate = foundation_subparsers.add_parser(
        "validate", help="validate the foundation service registry"
    )
    foundation_validate.add_argument(
        "registry_path", nargs="?", default=DEFAULT_REGISTRY_PATH
    )
    return parser


def _diagnostic(exc: Exception, registry_path: str) -> str:
    if isinstance(exc, FoundationRegistryValidationError):
        issue = exc.issues[0] if exc.issues else None
        return f"{issue.path}: {issue.message}" if issue else "foundation registry validation failed"
    if isinstance(exc, json.JSONDecodeError):
        return f"invalid JSON: line {exc.lineno} column {exc.colno}"
    if isinstance(exc, FileNotFoundError):
        return f"registry not found: {registry_path}"
    return str(exc) or exc.__class__.__name__


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the narrow AgentRocko foundation command."""
    args = _parser().parse_args(argv)
    if args.command == "foundation" and args.foundation_command != "validate":
        return 2
    if args.command not in {"validate", "foundation"}:  # pragma: no cover
        return 2
    registry_path = args.registry_path
    try:
        load_foundation_registry(registry_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {_diagnostic(exc, registry_path)}", file=sys.stderr)
        return 1
    print(f"foundation registry valid: {Path(registry_path)}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

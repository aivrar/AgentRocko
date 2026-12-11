"""Strict bounded contracts for durable per-capsule Canvas documents."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit


CANVAS_SCHEMA_VERSION = 1
MAX_CANVAS_NODES = 512
MAX_CANVAS_EDGES = 2_048
MAX_CANVAS_GROUPS = 128
MAX_CANVAS_GROUP_MEMBERS = 512
MAX_CANVAS_LABEL_BYTES = 256
MAX_CANVAS_ANNOTATION_BYTES = 4_096
MAX_CANVAS_REFERENCE_BYTES = 2_048
MAX_CANVAS_SNAPSHOT_BYTES = 2 * 1024 * 1024
MAX_CANVAS_EVENT_PAGE = 100
MAX_CANVAS_DIRECTORY_PAGE = 100
MAX_CANVAS_COMMAND_CHANGES = 128
MAX_CANVAS_INTEGER = (1 << 63) - 1
MAX_CANVAS_LOCAL_ID_CHARACTERS = 96
MAX_CANVAS_EXTERNAL_ID_CHARACTERS = 256

CANVAS_LIFECYCLES = ("active", "archived", "deleted")
CANVAS_NODE_KINDS = ("artifact", "document", "note", "url")
CANVAS_EVENT_TYPES = ("canvas.created", "canvas.changed", "canvas.lifecycle")
CANVAS_READ_ACTIONS = (
    "capabilities",
    "directory",
    "events",
    "inspect_workspace_file",
    "live_browser.status",
    "manifest.compile",
    "manifest.preview",
    "preview.frame",
    "preview.lookup",
    "preview.view",
    "snapshot",
)
CANVAS_GET_READ_ACTIONS = tuple(
    action
    for action in CANVAS_READ_ACTIONS
    if action not in {"manifest.compile", "manifest.preview"}
)

_ID = re.compile(
    rf"\A[A-Za-z0-9][A-Za-z0-9._:/-]{{0,{MAX_CANVAS_LOCAL_ID_CHARACTERS - 1}}}\Z"
)
_EXTERNAL_ID = re.compile(
    rf"\A[A-Za-z0-9][A-Za-z0-9._:/-]{{0,{MAX_CANVAS_EXTERNAL_ID_CHARACTERS - 1}}}\Z"
)
_TOKEN = re.compile(r"\A[A-Za-z0-9_-]{43}\Z")
_ARTIFACT_ID = re.compile(r"\Asha256:[0-9a-f]{64}\Z")
_LABEL = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}\Z")


def canonical_json(value: Any, *, maximum: int = MAX_CANVAS_SNAPSHOT_BYTES) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("value must be finite JSON") from exc
    if len(encoded) > maximum:
        raise ValueError("encoded Canvas value exceeds its byte limit")
    return encoded


def _strict(value: Any, kind: str, names: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise TypeError(f"{kind} must be an object with string keys")
    missing = [name for name in names if name not in value]
    unexpected = sorted(key for key in value if key not in names)
    if missing or unexpected:
        raise ValueError(
            f"{kind} fields differ: missing={missing}; unexpected={unexpected}"
        )
    return {name: value[name] for name in names}


def canvas_identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def canvas_optional_identifier(value: Any, field: str) -> str | None:
    return None if value is None else canvas_identifier(value, field)


def canvas_external_identifier(value: Any, field: str) -> str:
    """Validate an identity owned by another AR authority.

    Canvas-local document, command, node, edge, and group identities remain at
    their original 96-character bound. Capsule, session, operation, and project
    identities use the shared 256-character product-operation bound so every
    valid orchestrator scope can be represented without relaxing local IDs.
    """

    if not isinstance(value, str) or _EXTERNAL_ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded external opaque identifier")
    return value


def canvas_optional_external_identifier(value: Any, field: str) -> str | None:
    return None if value is None else canvas_external_identifier(value, field)


def canvas_token(value: Any, field: str) -> str:
    if not isinstance(value, str) or _TOKEN.fullmatch(value) is None:
        raise ValueError(f"{field} must be a 32-byte base64url token")
    return value


def _text(value: Any, field: str, maximum: int, *, allow_empty: bool = True) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be text")
    if not allow_empty and not value:
        raise ValueError(f"{field} must be nonempty")
    if len(value.encode("utf-8")) > maximum:
        raise ValueError(f"{field} exceeds its byte limit")
    return value


def _integer(value: Any, field: str, *, minimum: int = 0) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= MAX_CANVAS_INTEGER
    ):
        raise ValueError(f"{field} must be an integer of at least {minimum}")
    return value


def _number(
    value: Any,
    field: str,
    *,
    minimum: float = -1_000_000_000.0,
    maximum: float = 1_000_000_000.0,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a finite number")
    result = float(value)
    if not math.isfinite(result) or not minimum <= result <= maximum:
        raise ValueError(f"{field} is outside its finite bound")
    return result


def _labels(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(sorted(value))
    if len(result) > 16 or len(set(result)) != len(result):
        raise ValueError(f"{field} is duplicate or exceeds its item limit")
    if any(
        not isinstance(item, str) or _LABEL.fullmatch(item) is None for item in result
    ):
        raise ValueError(f"{field} contains an invalid label")
    return result


def _reference(kind: str, value: Any) -> str | None:
    if kind == "note":
        if value is not None:
            raise ValueError("note nodes cannot contain an external reference")
        return None
    if not isinstance(value, str) or not value:
        raise ValueError(f"{kind} nodes require reference_id")
    if len(value.encode("utf-8")) > MAX_CANVAS_REFERENCE_BYTES:
        raise ValueError("reference_id exceeds its byte limit")
    if kind == "artifact":
        if _ARTIFACT_ID.fullmatch(value) is None:
            raise ValueError(
                "artifact reference_id must be a SHA-256 artifact identity"
            )
    elif kind == "document":
        canvas_identifier(value, "reference_id")
    elif kind == "url":
        parts = urlsplit(value)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.netloc
            or parts.username is not None
            or parts.password is not None
            or any(ord(character) < 32 for character in value)
        ):
            raise ValueError(
                "URL references must be bounded HTTP(S) URLs without userinfo"
            )
    return value


@dataclass(frozen=True)
class CanvasViewport:
    x: float
    y: float
    zoom: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "x", _number(self.x, "viewport.x"))
        object.__setattr__(self, "y", _number(self.y, "viewport.y"))
        object.__setattr__(
            self,
            "zoom",
            _number(self.zoom, "viewport.zoom", minimum=0.01, maximum=64.0),
        )

    def as_dict(self) -> dict[str, float]:
        return {"x": self.x, "y": self.y, "zoom": self.zoom}

    @classmethod
    def from_dict(cls, value: Any) -> "CanvasViewport":
        if isinstance(value, cls):
            return value
        return cls(**_strict(value, "Canvas viewport", tuple(cls.__dataclass_fields__)))


@dataclass(frozen=True)
class CanvasNode:
    schema_version: int
    node_id: str
    node_kind: str
    reference_id: str | None
    reference_revision: str | None
    label: str
    annotation: str
    x: float
    y: float
    width: float
    height: float
    z_index: int
    provenance_labels: tuple[str, ...] = ()
    permission_labels: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.schema_version != CANVAS_SCHEMA_VERSION:
            raise ValueError("Canvas node schema_version is unsupported")
        canvas_identifier(self.node_id, "node_id")
        if self.node_kind not in CANVAS_NODE_KINDS:
            raise ValueError("node_kind is unsupported")
        object.__setattr__(
            self, "reference_id", _reference(self.node_kind, self.reference_id)
        )
        if self.node_kind == "artifact" and self.reference_revision is not None:
            raise ValueError("immutable artifact nodes cannot select another revision")
        if self.reference_revision is not None:
            object.__setattr__(
                self,
                "reference_revision",
                _text(
                    self.reference_revision,
                    "reference_revision",
                    256,
                    allow_empty=False,
                ),
            )
        _text(self.label, "label", MAX_CANVAS_LABEL_BYTES)
        _text(self.annotation, "annotation", MAX_CANVAS_ANNOTATION_BYTES)
        object.__setattr__(self, "x", _number(self.x, "x"))
        object.__setattr__(self, "y", _number(self.y, "y"))
        object.__setattr__(
            self,
            "width",
            _number(self.width, "width", minimum=1.0, maximum=1_000_000.0),
        )
        object.__setattr__(
            self,
            "height",
            _number(self.height, "height", minimum=1.0, maximum=1_000_000.0),
        )
        _integer(self.z_index, "z_index")
        object.__setattr__(
            self,
            "provenance_labels",
            _labels(self.provenance_labels, "provenance_labels"),
        )
        object.__setattr__(
            self,
            "permission_labels",
            _labels(self.permission_labels, "permission_labels"),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "node_id": self.node_id,
            "node_kind": self.node_kind,
            "reference_id": self.reference_id,
            "reference_revision": self.reference_revision,
            "label": self.label,
            "annotation": self.annotation,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "z_index": self.z_index,
            "provenance_labels": list(self.provenance_labels),
            "permission_labels": list(self.permission_labels),
        }

    @classmethod
    def from_dict(cls, value: Any) -> "CanvasNode":
        if isinstance(value, cls):
            return value
        fields = _strict(value, "Canvas node", tuple(cls.__dataclass_fields__))
        return cls(
            **{
                **fields,
                "provenance_labels": tuple(fields["provenance_labels"]),
                "permission_labels": tuple(fields["permission_labels"]),
            }
        )


@dataclass(frozen=True)
class CanvasEdge:
    schema_version: int
    edge_id: str
    source_node_id: str
    target_node_id: str
    label: str
    directed: bool

    def __post_init__(self) -> None:
        if self.schema_version != CANVAS_SCHEMA_VERSION:
            raise ValueError("Canvas edge schema_version is unsupported")
        for field in ("edge_id", "source_node_id", "target_node_id"):
            canvas_identifier(getattr(self, field), field)
        _text(self.label, "label", MAX_CANVAS_LABEL_BYTES)
        if not isinstance(self.directed, bool):
            raise TypeError("directed must be boolean")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "edge_id": self.edge_id,
            "source_node_id": self.source_node_id,
            "target_node_id": self.target_node_id,
            "label": self.label,
            "directed": self.directed,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "CanvasEdge":
        if isinstance(value, cls):
            return value
        return cls(**_strict(value, "Canvas edge", tuple(cls.__dataclass_fields__)))


@dataclass(frozen=True)
class CanvasGroup:
    schema_version: int
    group_id: str
    label: str
    node_ids: tuple[str, ...]
    collapsed: bool

    def __post_init__(self) -> None:
        if self.schema_version != CANVAS_SCHEMA_VERSION:
            raise ValueError("Canvas group schema_version is unsupported")
        canvas_identifier(self.group_id, "group_id")
        _text(self.label, "label", MAX_CANVAS_LABEL_BYTES)
        node_ids = tuple(
            sorted(canvas_identifier(item, "node_id") for item in self.node_ids)
        )
        if len(node_ids) > MAX_CANVAS_GROUP_MEMBERS or len(set(node_ids)) != len(
            node_ids
        ):
            raise ValueError("group node_ids are duplicate or exceed their item limit")
        object.__setattr__(self, "node_ids", node_ids)
        if not isinstance(self.collapsed, bool):
            raise TypeError("collapsed must be boolean")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "group_id": self.group_id,
            "label": self.label,
            "node_ids": list(self.node_ids),
            "collapsed": self.collapsed,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "CanvasGroup":
        if isinstance(value, cls):
            return value
        fields = _strict(value, "Canvas group", tuple(cls.__dataclass_fields__))
        return cls(**{**fields, "node_ids": tuple(fields["node_ids"])})


@dataclass(frozen=True)
class CanvasSnapshot:
    schema_version: int
    generation: str
    canvas_id: str
    owner_capsule_id: str
    session_id: str
    operation_id: str | None
    project_id: str | None
    name: str
    lifecycle: str
    revision: int
    change_token: str
    created_at_ns: int
    updated_at_ns: int
    viewport: CanvasViewport
    nodes: tuple[CanvasNode, ...] = ()
    edges: tuple[CanvasEdge, ...] = ()
    groups: tuple[CanvasGroup, ...] = ()

    def __post_init__(self) -> None:
        if self.schema_version != CANVAS_SCHEMA_VERSION:
            raise ValueError("Canvas schema_version is unsupported")
        canvas_token(self.generation, "generation")
        canvas_identifier(self.canvas_id, "canvas_id")
        for field in ("owner_capsule_id", "session_id"):
            canvas_external_identifier(getattr(self, field), field)
        object.__setattr__(
            self,
            "operation_id",
            canvas_optional_external_identifier(self.operation_id, "operation_id"),
        )
        object.__setattr__(
            self,
            "project_id",
            canvas_optional_external_identifier(self.project_id, "project_id"),
        )
        _text(self.name, "name", MAX_CANVAS_LABEL_BYTES, allow_empty=False)
        if self.lifecycle not in CANVAS_LIFECYCLES:
            raise ValueError("Canvas lifecycle is unsupported")
        _integer(self.revision, "revision", minimum=1)
        canvas_token(self.change_token, "change_token")
        _integer(self.created_at_ns, "created_at_ns", minimum=1)
        _integer(self.updated_at_ns, "updated_at_ns", minimum=self.created_at_ns)
        object.__setattr__(self, "viewport", CanvasViewport.from_dict(self.viewport))
        nodes = tuple(
            sorted(
                (CanvasNode.from_dict(item) for item in self.nodes),
                key=lambda item: item.node_id,
            )
        )
        edges = tuple(
            sorted(
                (CanvasEdge.from_dict(item) for item in self.edges),
                key=lambda item: item.edge_id,
            )
        )
        groups = tuple(
            sorted(
                (CanvasGroup.from_dict(item) for item in self.groups),
                key=lambda item: item.group_id,
            )
        )
        for values, maximum, identity, field in (
            (nodes, MAX_CANVAS_NODES, "node_id", "nodes"),
            (edges, MAX_CANVAS_EDGES, "edge_id", "edges"),
            (groups, MAX_CANVAS_GROUPS, "group_id", "groups"),
        ):
            if len(values) > maximum or len(
                {getattr(item, identity) for item in values}
            ) != len(values):
                raise ValueError(f"{field} are duplicate or exceed their item limit")
        node_ids = {item.node_id for item in nodes}
        if any(
            edge.source_node_id not in node_ids or edge.target_node_id not in node_ids
            for edge in edges
        ):
            raise ValueError("Canvas edge references a missing node")
        if any(not set(group.node_ids) <= node_ids for group in groups):
            raise ValueError("Canvas group references a missing node")
        if self.lifecycle == "deleted" and (nodes or edges or groups):
            raise ValueError("deleted Canvases cannot retain presentation records")
        object.__setattr__(self, "nodes", nodes)
        object.__setattr__(self, "edges", edges)
        object.__setattr__(self, "groups", groups)
        canonical_json(self.as_dict())

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "generation": self.generation,
            "canvas_id": self.canvas_id,
            "owner_capsule_id": self.owner_capsule_id,
            "session_id": self.session_id,
            "operation_id": self.operation_id,
            "project_id": self.project_id,
            "name": self.name,
            "lifecycle": self.lifecycle,
            "revision": self.revision,
            "change_token": self.change_token,
            "created_at_ns": self.created_at_ns,
            "updated_at_ns": self.updated_at_ns,
            "viewport": self.viewport.as_dict(),
            "nodes": [item.as_dict() for item in self.nodes],
            "edges": [item.as_dict() for item in self.edges],
            "groups": [item.as_dict() for item in self.groups],
        }

    @classmethod
    def from_dict(cls, value: Any) -> "CanvasSnapshot":
        if isinstance(value, cls):
            return value
        fields = _strict(value, "Canvas snapshot", tuple(cls.__dataclass_fields__))
        return cls(
            **{
                **fields,
                "viewport": CanvasViewport.from_dict(fields["viewport"]),
                "nodes": tuple(CanvasNode.from_dict(item) for item in fields["nodes"]),
                "edges": tuple(CanvasEdge.from_dict(item) for item in fields["edges"]),
                "groups": tuple(
                    CanvasGroup.from_dict(item) for item in fields["groups"]
                ),
            }
        )


@dataclass(frozen=True)
class CanvasSummary:
    canvas_id: str
    owner_capsule_id: str
    session_id: str
    operation_id: str | None
    project_id: str | None
    name: str
    lifecycle: str
    revision: int
    change_token: str
    updated_at_ns: int

    def __post_init__(self) -> None:
        canvas_identifier(self.canvas_id, "canvas_id")
        for field in ("owner_capsule_id", "session_id"):
            canvas_external_identifier(getattr(self, field), field)
        canvas_optional_external_identifier(self.operation_id, "operation_id")
        canvas_optional_external_identifier(self.project_id, "project_id")
        _text(self.name, "name", MAX_CANVAS_LABEL_BYTES, allow_empty=False)
        if self.lifecycle not in CANVAS_LIFECYCLES:
            raise ValueError("Canvas lifecycle is unsupported")
        _integer(self.revision, "revision", minimum=1)
        canvas_token(self.change_token, "change_token")
        _integer(self.updated_at_ns, "updated_at_ns", minimum=1)

    def as_dict(self) -> dict[str, Any]:
        return {
            field: getattr(self, field) for field in tuple(self.__dataclass_fields__)
        }


@dataclass(frozen=True)
class CanvasDirectoryPage:
    generation: str
    owner_capsule_id: str
    summaries: tuple[CanvasSummary, ...]
    next_after_canvas_id: str | None

    def __post_init__(self) -> None:
        canvas_token(self.generation, "generation")
        canvas_external_identifier(self.owner_capsule_id, "owner_capsule_id")
        summaries = tuple(self.summaries)
        if len(summaries) > MAX_CANVAS_DIRECTORY_PAGE:
            raise ValueError("Canvas directory page exceeds its item limit")
        ids = tuple(item.canvas_id for item in summaries)
        if ids != tuple(sorted(set(ids))):
            raise ValueError("Canvas directory page must be unique and ordered")
        if any(item.owner_capsule_id != self.owner_capsule_id for item in summaries):
            raise ValueError("Canvas directory page crossed its owner boundary")
        object.__setattr__(self, "summaries", summaries)
        canvas_optional_identifier(self.next_after_canvas_id, "next_after_canvas_id")

    def as_dict(self) -> dict[str, Any]:
        return {
            "generation": self.generation,
            "owner_capsule_id": self.owner_capsule_id,
            "summaries": [item.as_dict() for item in self.summaries],
            "next_after_canvas_id": self.next_after_canvas_id,
        }


@dataclass(frozen=True)
class CanvasEvent:
    event_id: str
    canvas_id: str
    revision: int
    command_id: str
    event_type: str
    lifecycle: str
    changed_node_ids: tuple[str, ...]
    changed_edge_ids: tuple[str, ...]
    changed_group_ids: tuple[str, ...]
    changes_truncated: bool
    created_at_ns: int

    def __post_init__(self) -> None:
        for field in ("event_id", "canvas_id", "command_id"):
            canvas_identifier(getattr(self, field), field)
        _integer(self.revision, "revision", minimum=1)
        if self.event_type not in CANVAS_EVENT_TYPES:
            raise ValueError("Canvas event_type is unsupported")
        if self.lifecycle not in CANVAS_LIFECYCLES:
            raise ValueError("Canvas event lifecycle is unsupported")
        for field in ("changed_node_ids", "changed_edge_ids", "changed_group_ids"):
            values = tuple(
                sorted(
                    canvas_identifier(item, field[:-1]) for item in getattr(self, field)
                )
            )
            if len(values) > MAX_CANVAS_COMMAND_CHANGES or len(set(values)) != len(
                values
            ):
                raise ValueError(f"{field} is duplicate or exceeds its bound")
            object.__setattr__(self, field, values)
        if not isinstance(self.changes_truncated, bool):
            raise TypeError("changes_truncated must be boolean")
        _integer(self.created_at_ns, "created_at_ns", minimum=1)

    def as_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "canvas_id": self.canvas_id,
            "revision": self.revision,
            "command_id": self.command_id,
            "event_type": self.event_type,
            "lifecycle": self.lifecycle,
            "changed_node_ids": list(self.changed_node_ids),
            "changed_edge_ids": list(self.changed_edge_ids),
            "changed_group_ids": list(self.changed_group_ids),
            "changes_truncated": self.changes_truncated,
            "created_at_ns": self.created_at_ns,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "CanvasEvent":
        if isinstance(value, cls):
            return value
        fields = _strict(value, "Canvas event", tuple(cls.__dataclass_fields__))
        return cls(
            **{
                **fields,
                "changed_node_ids": tuple(fields["changed_node_ids"]),
                "changed_edge_ids": tuple(fields["changed_edge_ids"]),
                "changed_group_ids": tuple(fields["changed_group_ids"]),
            }
        )


@dataclass(frozen=True)
class CanvasEventPage:
    generation: str
    canvas_id: str
    current_revision: int
    after_revision: int
    oldest_available_revision: int
    events: tuple[CanvasEvent, ...]
    next_after_revision: int
    has_more: bool
    resync_required: bool

    def __post_init__(self) -> None:
        canvas_token(self.generation, "generation")
        canvas_identifier(self.canvas_id, "canvas_id")
        for field in (
            "current_revision",
            "after_revision",
            "oldest_available_revision",
            "next_after_revision",
        ):
            _integer(getattr(self, field), field)
        events = tuple(self.events)
        if len(events) > MAX_CANVAS_EVENT_PAGE:
            raise ValueError("Canvas event page exceeds its item limit")
        revisions = tuple(item.revision for item in events)
        if revisions != tuple(sorted(set(revisions))):
            raise ValueError("Canvas event page revisions must be unique and ordered")
        if any(item.canvas_id != self.canvas_id for item in events):
            raise ValueError("Canvas event page crossed its Canvas boundary")
        if not isinstance(self.has_more, bool) or not isinstance(
            self.resync_required, bool
        ):
            raise TypeError("Canvas event-page flags must be boolean")
        if self.resync_required and events:
            raise ValueError("resync-required event pages cannot contain events")
        object.__setattr__(self, "events", events)

    def as_dict(self) -> dict[str, Any]:
        return {
            "generation": self.generation,
            "canvas_id": self.canvas_id,
            "current_revision": self.current_revision,
            "after_revision": self.after_revision,
            "oldest_available_revision": self.oldest_available_revision,
            "events": [item.as_dict() for item in self.events],
            "next_after_revision": self.next_after_revision,
            "has_more": self.has_more,
            "resync_required": self.resync_required,
        }


@dataclass(frozen=True)
class CanvasMutationReceipt:
    canvas_id: str
    revision: int
    change_token: str
    lifecycle: str
    command_id: str
    replayed: bool = False

    def __post_init__(self) -> None:
        canvas_identifier(self.canvas_id, "canvas_id")
        _integer(self.revision, "revision", minimum=1)
        canvas_token(self.change_token, "change_token")
        if self.lifecycle not in CANVAS_LIFECYCLES:
            raise ValueError("Canvas lifecycle is unsupported")
        canvas_identifier(self.command_id, "command_id")
        if not isinstance(self.replayed, bool):
            raise TypeError("replayed must be boolean")

    def as_dict(self) -> dict[str, Any]:
        return {
            "canvas_id": self.canvas_id,
            "revision": self.revision,
            "change_token": self.change_token,
            "lifecycle": self.lifecycle,
            "command_id": self.command_id,
            "replayed": self.replayed,
        }


__all__ = [
    "CANVAS_EVENT_TYPES",
    "CANVAS_LIFECYCLES",
    "CANVAS_NODE_KINDS",
    "CANVAS_SCHEMA_VERSION",
    "MAX_CANVAS_COMMAND_CHANGES",
    "MAX_CANVAS_DIRECTORY_PAGE",
    "MAX_CANVAS_EDGES",
    "MAX_CANVAS_EVENT_PAGE",
    "MAX_CANVAS_GROUPS",
    "MAX_CANVAS_INTEGER",
    "MAX_CANVAS_EXTERNAL_ID_CHARACTERS",
    "MAX_CANVAS_LOCAL_ID_CHARACTERS",
    "MAX_CANVAS_NODES",
    "CanvasDirectoryPage",
    "CanvasEdge",
    "CanvasEvent",
    "CanvasEventPage",
    "CanvasGroup",
    "CanvasMutationReceipt",
    "CanvasNode",
    "CanvasSnapshot",
    "CanvasSummary",
    "CanvasViewport",
    "canonical_json",
    "canvas_external_identifier",
    "canvas_identifier",
    "canvas_optional_external_identifier",
    "canvas_optional_identifier",
    "canvas_token",
]

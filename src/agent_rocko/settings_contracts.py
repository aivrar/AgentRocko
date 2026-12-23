"""Strict contracts for Agent Rocko's durable scoped Settings authority."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .bounded_json import loads_bounded_json


SETTINGS_SCHEMA_VERSION = 1
SETTINGS_STORE_SCHEMA_VERSION = 1
MAX_SETTING_DEFINITIONS = 1_024
MAX_SETTING_VALUE_BYTES = 32 * 1024
MAX_SETTINGS_PAGE_SIZE = 100
MAX_SETTINGS_CHANGES = 128
MAX_SETTINGS_SCOPE_CHAIN = 6
MAX_SETTINGS_SEARCH_CHARS = 128
MAX_SETTINGS_COMMAND_RECEIPTS = 10_000
MAX_SETTINGS_EVENTS = 100_000
MAX_SETTINGS_EVENT_SEQUENCE = 9_223_372_036_854_775_807
MAX_SETTINGS_SCOPE_DOCUMENTS = 10_000

SETTING_AREAS = (
    "general",
    "appearance",
    "intelligence",
    "creation",
    "system",
    "advanced",
)
SETTING_SCOPE_KINDS = (
    "app",
    "user",
    "project",
    "capsule",
    "engine_profile",
    "session",
)
SETTING_APPLY_MODES = ("live", "new_work_only", "restart_required")
SETTING_VALUE_TYPES = ("boolean", "string", "integer", "number", "string_list")
SETTING_SENSITIVITIES = ("public", "secret")
SETTINGS_READ_ACTIONS = ("capabilities",)

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_SETTING_KEY = re.compile(r"^[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)+$")
_SECTION = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class SettingsError(RuntimeError):
    """Base error for Settings validation and persistence."""


class SettingsConflict(SettingsError):
    """A scope revision or idempotency identity conflicted."""

    def __init__(
        self,
        message: str,
        *,
        current_revision: int | None = None,
        conflict_kind: str = "revision",
    ) -> None:
        super().__init__(message)
        self.current_revision = current_revision
        self.conflict_kind = conflict_kind


class SettingsIntegrityError(SettingsError):
    """Durable Settings state does not match its strict contract."""


class SettingsCapacityError(SettingsError):
    """The durable Settings store reached a declared admission bound."""


class SettingsSecretRejected(SettingsError):
    """Raw secret material was offered to the generic Settings store."""


def bounded_identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def setting_key(value: Any) -> str:
    if not isinstance(value, str) or _SETTING_KEY.fullmatch(value) is None:
        raise ValueError("setting key must be a dotted lowercase identifier")
    if len(value) > 128:
        raise ValueError("setting key exceeds its length limit")
    return value


def nonnegative_integer(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def positive_integer(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def canonical_json(value: Any, *, maximum: int = MAX_SETTING_VALUE_BYTES) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("setting value must be finite JSON") from exc
    if not encoded or len(encoded) > maximum:
        raise ValueError("setting value exceeds its byte limit")
    try:
        loads_bounded_json(encoded, max_bytes=maximum)
    except (UnicodeError, ValueError) as exc:
        raise ValueError("setting value is invalid JSON") from exc
    return encoded


def json_copy(value: Any, *, maximum: int = MAX_SETTING_VALUE_BYTES) -> Any:
    return loads_bounded_json(canonical_json(value, maximum=maximum), max_bytes=maximum)


@dataclass(frozen=True)
class SettingScope:
    """One explicit Settings scope identity."""

    kind: str
    scope_id: str

    def __post_init__(self) -> None:
        if self.kind not in SETTING_SCOPE_KINDS:
            raise ValueError("setting scope kind is unsupported")
        bounded_identifier(self.scope_id, "scope_id")

    @property
    def token(self) -> str:
        return f"{self.kind}:{self.scope_id}"

    def as_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "scope_id": self.scope_id}

    @classmethod
    def from_value(cls, value: Any) -> "SettingScope":
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            kind, separator, scope_id = value.partition(":")
            if not separator:
                raise ValueError("scope token must be kind:scope_id")
            return cls(kind, scope_id)
        if isinstance(value, Mapping) and set(value) == {"kind", "scope_id"}:
            return cls(value["kind"], value["scope_id"])
        raise TypeError("scope must be a scope object or kind:scope_id token")


def normalize_scope_chain(values: Sequence[Any]) -> tuple[SettingScope, ...]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise TypeError("scopes must be an ordered array")
    if not 1 <= len(values) <= MAX_SETTINGS_SCOPE_CHAIN:
        raise ValueError("scope chain must contain between one and six scopes")
    scopes = tuple(SettingScope.from_value(value) for value in values)
    kinds = tuple(scope.kind for scope in scopes)
    if len(set(kinds)) != len(kinds):
        raise ValueError("scope chain must not repeat a scope kind")
    ranks = tuple(SETTING_SCOPE_KINDS.index(kind) for kind in kinds)
    if ranks != tuple(sorted(ranks)):
        raise ValueError("scope chain must follow canonical precedence")
    return scopes


@dataclass(frozen=True)
class SettingDefinition:
    """Code-owned type, scope, default, and application contract for one key."""

    key: str
    area: str
    section: str
    title: str
    description: str
    value_type: str
    default_value: Any
    allowed_scopes: tuple[str, ...]
    apply_mode: str = "live"
    sensitivity: str = "public"
    enum_values: tuple[Any, ...] = ()
    minimum: int | float | None = None
    maximum: int | float | None = None
    maximum_length: int | None = None
    default_source: str = "agent_rocko"

    def __post_init__(self) -> None:
        setting_key(self.key)
        if self.area not in SETTING_AREAS:
            raise ValueError("setting area is unsupported")
        if (
            not isinstance(self.section, str)
            or _SECTION.fullmatch(self.section) is None
        ):
            raise ValueError("setting section is invalid")
        for field, value, maximum in (
            ("title", self.title, 128),
            ("description", self.description, 1_024),
            ("default_source", self.default_source, 128),
        ):
            if not isinstance(value, str) or not value or len(value) > maximum:
                raise ValueError(f"{field} must be bounded nonempty text")
        if self.value_type not in SETTING_VALUE_TYPES:
            raise ValueError("setting value_type is unsupported")
        if self.apply_mode not in SETTING_APPLY_MODES:
            raise ValueError("setting apply_mode is unsupported")
        if self.sensitivity not in SETTING_SENSITIVITIES:
            raise ValueError("setting sensitivity is unsupported")
        if self.sensitivity == "secret":
            raise SettingsSecretRejected(
                "generic Settings definitions cannot contain secret material"
            )
        scopes = tuple(self.allowed_scopes)
        if not scopes or len(scopes) != len(set(scopes)):
            raise ValueError("allowed_scopes must be nonempty and unique")
        if any(scope not in SETTING_SCOPE_KINDS for scope in scopes):
            raise ValueError("allowed_scopes contains an unsupported scope")
        if scopes != tuple(sorted(scopes, key=SETTING_SCOPE_KINDS.index)):
            raise ValueError("allowed_scopes must follow canonical precedence")
        object.__setattr__(self, "allowed_scopes", scopes)
        enum_values = tuple(json_copy(value) for value in self.enum_values)
        if len(enum_values) != len({canonical_json(value) for value in enum_values}):
            raise ValueError("enum_values must be unique")
        object.__setattr__(self, "enum_values", enum_values)
        if self.maximum_length is not None:
            positive_integer(self.maximum_length, "maximum_length")
            if self.value_type != "string":
                raise ValueError("maximum_length applies only to string settings")
        for field, bound in (("minimum", self.minimum), ("maximum", self.maximum)):
            if bound is not None and (
                isinstance(bound, bool) or not isinstance(bound, (int, float))
            ):
                raise ValueError(f"{field} must be numeric")
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ValueError("setting numeric bounds are inverted")
        self.validate_value(self.default_value)
        object.__setattr__(self, "default_value", json_copy(self.default_value))

    def validate_value(self, value: Any) -> Any:
        normalized = json_copy(value)
        if self.value_type == "boolean":
            valid_type = isinstance(normalized, bool)
        elif self.value_type == "string":
            valid_type = isinstance(normalized, str)
        elif self.value_type == "string_list":
            valid_type = isinstance(normalized, list) and all(isinstance(item, str) for item in normalized)
        elif self.value_type == "integer":
            valid_type = isinstance(normalized, int) and not isinstance(
                normalized, bool
            )
        else:
            valid_type = isinstance(normalized, (int, float)) and not isinstance(
                normalized, bool
            )
        if not valid_type:
            raise ValueError(f"{self.key} must be {self.value_type}")
        if (
            isinstance(normalized, str)
            and self.maximum_length is not None
            and len(normalized) > self.maximum_length
        ):
            raise ValueError(f"{self.key} exceeds its string length limit")
        if self.key == _FIRST_CHAT_STARTERS_KEY:
            _validate_chat_starters(normalized)
        if self.enum_values and normalized not in self.enum_values:
            raise ValueError(f"{self.key} is not one of its declared values")
        if (
            self.minimum is not None
            and isinstance(normalized, (int, float))
            and normalized < self.minimum
        ):
            raise ValueError(f"{self.key} is below its minimum")
        if (
            self.maximum is not None
            and isinstance(normalized, (int, float))
            and normalized > self.maximum
        ):
            raise ValueError(f"{self.key} exceeds its maximum")
        return normalized

    def as_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {
            "key": self.key,
            "area": self.area,
            "section": self.section,
            "title": self.title,
            "description": self.description,
            "value_type": self.value_type,
            "default_value": json_copy(self.default_value),
            "default_source": self.default_source,
            "allowed_scopes": list(self.allowed_scopes),
            "apply_mode": self.apply_mode,
            "sensitivity": self.sensitivity,
            "enum_values": [json_copy(value) for value in self.enum_values],
            "minimum": self.minimum,
            "maximum": self.maximum,
            "maximum_length": self.maximum_length,
        }
        value["definition_sha256"] = hashlib.sha256(canonical_json(value)).hexdigest()
        return value

    @property
    def definition_sha256(self) -> str:
        return self.as_dict()["definition_sha256"]


@dataclass(frozen=True)
class SettingChange:
    """One set or delete inside an atomic scope mutation."""

    operation: str
    key: str
    value: Any = None

    def __post_init__(self) -> None:
        if self.operation not in {"set", "delete"}:
            raise ValueError("setting change operation must be set or delete")
        setting_key(self.key)
        if self.operation == "delete" and self.value is not None:
            raise ValueError("delete changes must not carry a value")
        if self.operation == "set":
            object.__setattr__(self, "value", json_copy(self.value))

    def as_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {"operation": self.operation, "key": self.key}
        if self.operation == "set":
            value["value"] = json_copy(self.value)
        return value

    @classmethod
    def from_value(cls, value: Any) -> "SettingChange":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("each setting change must be an object")
        operation = value.get("operation")
        expected = (
            {"operation", "key", "value"}
            if operation == "set"
            else {
                "operation",
                "key",
            }
        )
        if set(value) != expected:
            raise ValueError("setting change fields are invalid")
        return cls(operation, value.get("key"), value.get("value"))


def normalize_changes(values: Sequence[Any]) -> tuple[SettingChange, ...]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise TypeError("changes must be an array")
    if not 1 <= len(values) <= MAX_SETTINGS_CHANGES:
        raise ValueError("changes must contain between one and 128 entries")
    changes = tuple(SettingChange.from_value(value) for value in values)
    keys = tuple(change.key for change in changes)
    if len(set(keys)) != len(keys):
        raise ValueError("changes must not repeat a setting key")
    return tuple(sorted(changes, key=lambda change: change.key))


_FIRST_CHAT_STARTERS_KEY = "general.first_chat_starters"
_DEFAULT_FIRST_CHAT_STARTERS = [
    "Happy birthday, Rocko", "What can you do?", "Tell me what's next", "Run a resource check",
]


def _validate_chat_starters(value: list[str]) -> None:
    if len(value) > 8:
        raise ValueError("First chat starters must contain between zero and eight messages")
    for text in value:
        # Nonbreaking spaces are ordinary spacing in localized text.
        printable = text.replace("\u00a0", " ").replace("\u202f", " ")
        if not 1 <= len(text) <= 32 or text != text.strip() or not printable.isprintable():
            raise ValueError("Each starter must be 1 to 32 printable characters with no surrounding whitespace")


INITIAL_SETTING_DEFINITIONS = (
    SettingDefinition(
        key=_FIRST_CHAT_STARTERS_KEY,
        area="general",
        section="chat",
        title="First chat starters",
        description=(
            "Up to eight messages before Rocko's first chat. The button shows the exact message it sends. "
            "Each message can be up to 32 characters. An empty list hides the buttons."
        ),
        value_type="string_list",
        default_value=_DEFAULT_FIRST_CHAT_STARTERS,
        allowed_scopes=("app", "user"),
    ),
    SettingDefinition(
        key="general.show_welcome",
        area="general",
        section="welcome",
        title="Show Welcome",
        description="Show the first-use Welcome workspace in primary navigation.",
        value_type="boolean",
        default_value=True,
        allowed_scopes=("app", "user"),
    ),
    SettingDefinition(
        key="appearance.theme",
        area="appearance",
        section="theme",
        title="Theme",
        description="Select one of Agent Rocko's owned semantic themes.",
        value_type="string",
        default_value="midnight",
        enum_values=(
            "midnight",
            "mono",
            "daylight",
            "contrast",
            "aurora",
            "ocean",
            "plum",
            "ember",
            "sand",
        ),
        maximum_length=32,
        allowed_scopes=("app", "user"),
    ),
    SettingDefinition(
        key="appearance.density",
        area="appearance",
        section="layout",
        title="Density",
        description="Choose comfortable or compact information density.",
        value_type="string",
        default_value="comfortable",
        enum_values=("comfortable", "compact"),
        maximum_length=32,
        allowed_scopes=("app", "user"),
    ),
    SettingDefinition(
        key="appearance.motion",
        area="appearance",
        section="accessibility",
        title="Motion",
        description="Choose restrained or reduced interface motion.",
        value_type="string",
        default_value="full",
        enum_values=("full", "reduced"),
        maximum_length=32,
        allowed_scopes=("app", "user"),
    ),
    SettingDefinition(
        key="appearance.dashboard_level",
        area="appearance",
        section="layout",
        title="Dashboard level",
        description="Choose how much workspace chrome is exposed: auto-adapt by window size, Focus (Chat + Canvas), Standard, or Full Workbench.",
        value_type="string",
        default_value="auto",
        enum_values=("auto", "focus", "standard", "full"),
        maximum_length=32,
        allowed_scopes=("app", "user"),
    ),
    SettingDefinition(
        key="appearance.show_sidebar",
        area="appearance",
        section="layout",
        title="Navigation sidebar",
        description="Follow the dashboard level automatically, or explicitly show or hide the left navigation sidebar.",
        value_type="string",
        default_value="auto",
        enum_values=("auto", "show", "hide"),
        maximum_length=16,
        allowed_scopes=("app", "user"),
    ),
    SettingDefinition(
        key="appearance.show_workspace_header",
        area="appearance",
        section="layout",
        title="Workspace header banner",
        description="Follow the dashboard level automatically, or explicitly show or hide the top workspace title banner.",
        value_type="string",
        default_value="auto",
        enum_values=("auto", "show", "hide"),
        maximum_length=16,
        allowed_scopes=("app", "user"),
    ),
    SettingDefinition(
        key="appearance.show_secondary_tabs",
        area="appearance",
        section="layout",
        title="Secondary workspace tabs",
        description="Follow the dashboard level automatically, or explicitly show or hide secondary workspace section tabs.",
        value_type="string",
        default_value="auto",
        enum_values=("auto", "show", "hide"),
        maximum_length=16,
        allowed_scopes=("app", "user"),
    ),
    SettingDefinition(
        key="appearance.compact_composer",
        area="appearance",
        section="layout",
        title="Chat permission & options bar",
        description="Follow the dashboard level automatically, or keep permissions/options collapsed in a slim clickable pill or always expanded.",
        value_type="string",
        default_value="auto",
        enum_values=("auto", "compact", "expanded"),
        maximum_length=16,
        allowed_scopes=("app", "user"),
    ),
    SettingDefinition(
        key="appearance.canvas_layout",
        area="appearance",
        section="layout",
        title="Canvas / Browser split layout",
        description="Choose how Chat and Canvas/Browser share the window: Canvas-first 70/30, Balanced 50/50, Stacked top/bottom, or Full pane.",
        value_type="string",
        default_value="canvas_focus",
        enum_values=("canvas_focus", "balanced", "stacked", "full"),
        maximum_length=32,
        allowed_scopes=("app", "user"),
    ),
    SettingDefinition(
        key="consensus.mode",
        area="intelligence",
        section="consensus",
        title="Multi-head consensus mode",
        description="Run one agent with multiple parallel thinking heads on its single DB: Off (standard), Finder + Adversarial Skeptic, or Parallel Best-of-N.",
        value_type="string",
        default_value="off",
        enum_values=("off", "finder_skeptic", "best_of_n"),
        maximum_length=32,
        allowed_scopes=("app", "user", "capsule"),
        apply_mode="new_work_only",
    ),
    SettingDefinition(
        key="consensus.width",
        area="intelligence",
        section="consensus",
        title="Consensus head count",
        description="Number of thinking heads (2, 3, or 4) fanned out across available parallel model slots; single-slot local endpoints queue cleanly without failing.",
        value_type="integer",
        default_value=2,
        enum_values=(2, 3, 4),
        allowed_scopes=("app", "user", "capsule"),
        apply_mode="new_work_only",
    ),
    SettingDefinition(
        key="consensus.pool_scope",
        area="intelligence",
        section="consensus",
        title="Consensus model pool scope",
        description="Choose which routes may supply heads: any eligible pool route, local-only ($0) routes, or diverse model families.",
        value_type="string",
        default_value="any_pool",
        enum_values=("any_pool", "local_only", "diverse_families"),
        maximum_length=32,
        allowed_scopes=("app", "user", "capsule"),
        apply_mode="new_work_only",
    ),
    SettingDefinition(
        key="consensus.tie_breaker",
        area="intelligence",
        section="consensus",
        title="Consensus tie-breaker escalation",
        description="When parallel heads disagree, choose whether a judge/tie-breaker head arbitrates: on disagreement, always, or never.",
        value_type="string",
        default_value="on_disagreement",
        enum_values=("none", "on_disagreement", "always"),
        maximum_length=32,
        allowed_scopes=("app", "user", "capsule"),
        apply_mode="new_work_only",
    ),
    SettingDefinition(
        key="consensus.rejected_retention",
        area="intelligence",
        section="consensus",
        title="Rejected head retention",
        description="Keep only a lightweight consensus receipt on the winning turn (recommended) or attach bounded rejected previews for inspection (never saved to memory or archive).",
        value_type="string",
        default_value="receipt_only",
        enum_values=("receipt_only", "save_for_review"),
        maximum_length=32,
        allowed_scopes=("app", "user", "capsule"),
        apply_mode="new_work_only",
    ),
)


def normalize_definitions(
    values: Sequence[SettingDefinition] = INITIAL_SETTING_DEFINITIONS,
) -> Mapping[str, SettingDefinition]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise TypeError("definitions must be a sequence")
    if not 1 <= len(values) <= MAX_SETTING_DEFINITIONS:
        raise ValueError("definition catalog exceeds its bound")
    if any(not isinstance(value, SettingDefinition) for value in values):
        raise TypeError("definitions contains an invalid definition")
    ordered = sorted(values, key=lambda definition: definition.key)
    if len({definition.key for definition in ordered}) != len(ordered):
        raise ValueError("setting definition keys must be unique")
    return MappingProxyType({definition.key: definition for definition in ordered})


def definition_catalog_sha256(definitions: Mapping[str, SettingDefinition]) -> str:
    value = [definitions[key].as_dict() for key in sorted(definitions)]
    return hashlib.sha256(canonical_json(value, maximum=1024 * 1024)).hexdigest()


def validate_sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise SettingsIntegrityError(f"{field} is not lowercase SHA-256")
    return value


__all__ = [
    "INITIAL_SETTING_DEFINITIONS",
    "MAX_SETTING_DEFINITIONS",
    "MAX_SETTING_VALUE_BYTES",
    "MAX_SETTINGS_CHANGES",
    "MAX_SETTINGS_COMMAND_RECEIPTS",
    "MAX_SETTINGS_EVENTS",
    "MAX_SETTINGS_EVENT_SEQUENCE",
    "MAX_SETTINGS_PAGE_SIZE",
    "MAX_SETTINGS_SCOPE_DOCUMENTS",
    "MAX_SETTINGS_SCOPE_CHAIN",
    "MAX_SETTINGS_SEARCH_CHARS",
    "SETTING_APPLY_MODES",
    "SETTING_AREAS",
    "SETTING_SCOPE_KINDS",
    "SETTING_SENSITIVITIES",
    "SETTING_VALUE_TYPES",
    "SETTINGS_SCHEMA_VERSION",
    "SETTINGS_STORE_SCHEMA_VERSION",
    "SettingChange",
    "SettingDefinition",
    "SettingScope",
    "SettingsConflict",
    "SettingsCapacityError",
    "SettingsError",
    "SettingsIntegrityError",
    "SettingsSecretRejected",
    "bounded_identifier",
    "canonical_json",
    "definition_catalog_sha256",
    "json_copy",
    "nonnegative_integer",
    "normalize_changes",
    "normalize_definitions",
    "normalize_scope_chain",
    "positive_integer",
    "setting_key",
    "validate_sha256",
]

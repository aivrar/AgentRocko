"""One strict configuration authority for Agent Rocko's global broker."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from .bounded_json import loads_bounded_json, read_bounded_json
from .global_resource_contracts import (
    MAX_GLOBAL_RESOURCE_JSON_BYTES,
    MAX_PROVIDER_QUOTA_VALUE,
    GlobalProviderQuotaLimit,
)
from .resource_authority import ResourceAuthorityState, reserve
from .resource_contracts import ResourceBudget, ResourceVector

if TYPE_CHECKING:
    from .product_resource_policy import ProductHostCapacity


GLOBAL_RESOURCE_CONFIGURATION_SCHEMA_VERSION = 1
MAX_GLOBAL_RESOURCE_CONFIGURATION_BYTES = 64 * 1024
_PHASES = ("chat", "worker", "reviewer")
SERVER_MODEL_PROVIDERS = ("openai.codex-cli", "xai.grok-cli", "anthropic.claude-sdk", "google.antigravity-cli", "lmstudio")
# Room for a workflow's workers on one provider. These are ceilings shared by all routes of a provider,
# not resident allocations: each route's line and the host budget still bound real work. A saved
# provider limit replaces this.
DEFAULT_PROVIDER_SLOTS = 8
_PHASE_ADMISSION_CLASSES = {
    "chat": "interactive",
    "worker": "batch",
    "reviewer": "batch",
}
_REQUIRED_FIELDS = frozenset(
    {
        "schema_version",
        "broker_id",
        "owner_instance_id",
        "lease_duration_seconds",
        "budget",
        "phase_resources",
    }
)
_OPTIONAL_FIELDS = frozenset(
    {
        "activity_resources",
        "provider_quota_limits",
        "provider_cost_microunits_per_token",
        "host_capacity",
    }
)
_ACTIVITY_RESOURCE_NAMES = frozenset(
    {"component_download", "component_probe", "component_release"}
)


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_GLOBAL_RESOURCE_CONFIGURATION_BYTES:
        raise ValueError("global resource configuration exceeds its size limit")
    return encoded


def phase_slot_requirements(phase_provider_ids, background_slots):
    """Count known fixed routes, including the first background worker."""
    if type(background_slots) is not int or not 1 <= background_slots <= 63:
        raise ValueError("background_slots must be between 1 and 63")
    slots = Counter(phase_provider_ids.values())
    slots[phase_provider_ids["worker"]] += background_slots - 1
    return dict(slots)


def validate_phase_limits(phase_provider_ids, background_slots, pool_provider_slots):
    required = phase_slot_requirements(phase_provider_ids, background_slots)
    for provider, count in required.items():
        if pool_provider_slots.get(provider, count) < count:
            raise ValueError(f"pool provider slots cannot undercut configured phases for {provider} (need {count})")


def _identifier(value: Any, field_name: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 256
        or value[0].isspace()
        or value[-1].isspace()
    ):
        raise ValueError(f"{field_name} must be bounded nonempty text")
    allowed = set(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/-"
    )
    if any(character not in allowed for character in value):
        raise ValueError(f"{field_name} contains unsupported characters")
    return value


@dataclass(frozen=True)
class GlobalResourceConfiguration:
    """Validated immutable inputs shared by every global-resource consumer."""

    schema_version: int
    broker_id: str
    owner_instance_id: str
    lease_duration_seconds: int
    budget: ResourceBudget
    phase_resources: dict[str, ResourceVector]
    activity_resources: dict[str, ResourceVector] = field(default_factory=dict)
    provider_quota_limits: dict[str, GlobalProviderQuotaLimit] = field(
        default_factory=dict
    )
    provider_cost_microunits_per_token: dict[str, int] = field(
        default_factory=dict
    )
    host_capacity: ProductHostCapacity | None = None
    host_budget_computed: bool = False

    def __post_init__(self) -> None:
        if self.schema_version != GLOBAL_RESOURCE_CONFIGURATION_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.broker_id, "broker_id")
        _identifier(self.owner_instance_id, "owner_instance_id")
        if type(self.host_budget_computed) is not bool:
            raise ValueError("host_capacity.budget_computed must be a boolean")
        if (
            isinstance(self.lease_duration_seconds, bool)
            or not isinstance(self.lease_duration_seconds, int)
            or not 1 <= self.lease_duration_seconds <= 604_800
        ):
            raise ValueError("lease_duration_seconds must be between 1 and 604800")
        if not isinstance(self.budget, ResourceBudget):
            object.__setattr__(
                self,
                "budget",
                ResourceBudget.from_dict(self.budget),
            )
        if not isinstance(self.phase_resources, Mapping) or set(
            self.phase_resources
        ) != set(_PHASES):
            raise ValueError("phase_resources must contain chat, worker, and reviewer")
        normalized_phases: dict[str, ResourceVector] = {}
        for phase in _PHASES:
            value = self.phase_resources[phase]
            normalized = (
                value
                if isinstance(value, ResourceVector)
                else ResourceVector.from_dict(value)
            )
            decision, _ = reserve(
                ResourceAuthorityState(self.budget, {}),
                {
                    "request_id": f"configuration/{phase}",
                    "admission_class": {
                        "name": _PHASE_ADMISSION_CLASSES[phase]
                    },
                    "requested": normalized.as_dict(),
                },
            )
            if not decision.admitted:
                raise ValueError(
                    f"phase_resources.{phase} cannot be admitted by configured budget"
                )
            normalized_phases[phase] = normalized
        object.__setattr__(
            self,
            "phase_resources",
            MappingProxyType(normalized_phases),
        )

        if not isinstance(self.activity_resources, Mapping) or not set(
            self.activity_resources
        ) <= _ACTIVITY_RESOURCE_NAMES:
            raise ValueError(
                "activity_resources may contain component_download, component_probe, "
                "and component_release"
            )
        normalized_activities: dict[str, ResourceVector] = {}
        for activity_name in sorted(self.activity_resources):
            value = self.activity_resources[activity_name]
            normalized = (
                value
                if isinstance(value, ResourceVector)
                else ResourceVector.from_dict(value)
            )
            decision, _ = reserve(
                ResourceAuthorityState(self.budget, {}),
                {
                    "request_id": f"configuration/{activity_name}",
                    "admission_class": {"name": "batch"},
                    "requested": normalized.as_dict(),
                },
            )
            if not decision.admitted:
                raise ValueError(
                    f"activity_resources.{activity_name} cannot be admitted by configured budget"
                )
            if (
                activity_name == "component_download"
                and normalized.network_receive_bytes_per_second < 1
            ):
                raise ValueError(
                    "activity_resources.component_download must reserve network receive capacity"
                )
            if (
                activity_name == "component_probe"
                and normalized.process_slots < 1
            ):
                raise ValueError(
                    "activity_resources.component_probe must reserve a process slot"
                )
            if (
                activity_name == "component_release"
                and normalized.io_write_bytes_per_second < 1
            ):
                raise ValueError(
                    "activity_resources.component_release must reserve storage write capacity"
                )
            normalized_activities[activity_name] = normalized
        object.__setattr__(
            self,
            "activity_resources",
            MappingProxyType(normalized_activities),
        )

        if not isinstance(self.provider_quota_limits, Mapping):
            raise TypeError("provider_quota_limits must be an object")
        normalized_limits: dict[str, GlobalProviderQuotaLimit] = {}
        for provider_id, value in self.provider_quota_limits.items():
            _identifier(provider_id, "provider quota key")
            limit = (
                value
                if isinstance(value, GlobalProviderQuotaLimit)
                else GlobalProviderQuotaLimit.from_dict(value)
            )
            if limit.provider_id != provider_id:
                raise ValueError("provider quota key must match provider_id")
            if self.budget.total.provider_slots_by_provider.get(provider_id, 0) < 1:
                raise ValueError(
                    "provider quota requires a provider slot in the total budget"
                )
            normalized_limits[provider_id] = limit
        object.__setattr__(
            self,
            "provider_quota_limits",
            MappingProxyType(dict(sorted(normalized_limits.items()))),
        )

        if not isinstance(self.provider_cost_microunits_per_token, Mapping):
            raise TypeError("provider_cost_microunits_per_token must be an object")
        normalized_prices: dict[str, int] = {}
        for provider_id, price in self.provider_cost_microunits_per_token.items():
            _identifier(provider_id, "provider price key")
            if provider_id not in normalized_limits:
                raise ValueError("provider price requires a configured provider quota")
            if (
                isinstance(price, bool)
                or not isinstance(price, int)
                or not 1 <= price <= MAX_PROVIDER_QUOTA_VALUE
            ):
                raise ValueError("provider cost per token must be a positive integer")
            normalized_prices[provider_id] = price
        for provider_id, limit in normalized_limits.items():
            if (
                limit.cost_limit_microunits > 0
                and provider_id not in normalized_prices
            ):
                raise ValueError(
                    "cost-limited provider quota requires a configured token price"
                )
        object.__setattr__(
            self,
            "provider_cost_microunits_per_token",
            MappingProxyType(dict(sorted(normalized_prices.items()))),
        )

    def as_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {
            "schema_version": self.schema_version,
            "broker_id": self.broker_id,
            "owner_instance_id": self.owner_instance_id,
            "lease_duration_seconds": self.lease_duration_seconds,
            "budget": self.budget.as_dict(),
            "phase_resources": {
                phase: self.phase_resources[phase].as_dict() for phase in _PHASES
            },
        }
        if self.activity_resources:
            value["activity_resources"] = {
                name: resource.as_dict()
                for name, resource in self.activity_resources.items()
            }
        if self.provider_quota_limits:
            value["provider_quota_limits"] = {
                provider_id: limit.as_dict()
                for provider_id, limit in self.provider_quota_limits.items()
            }
        if self.provider_cost_microunits_per_token:
            value["provider_cost_microunits_per_token"] = dict(
                self.provider_cost_microunits_per_token
            )
        if self.host_capacity is not None:
            value["host_capacity"] = {
                **self.host_capacity.as_dict(),
                "budget_computed": self.host_budget_computed,
            }
        return value

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    def with_server_provider_routes(self, pool_provider_slots=None) -> "GlobalResourceConfiguration":
        """Server permits exist independently of which model runs the chat UI.

        These are shared inference ceilings, not resident model allocations.
        Every provider gets the default ceiling; higher limits, saved limits
        and the interactive resource reserve remain.
        """
        slots = dict(self.budget.total.provider_slots_by_provider)
        for provider in (*slots, *SERVER_MODEL_PROVIDERS):
            slots[provider] = max(slots.get(provider, 0), DEFAULT_PROVIDER_SLOTS)
        if pool_provider_slots is not None:
            if not isinstance(pool_provider_slots, Mapping) or len(pool_provider_slots) > 64:
                raise ValueError("pool_provider_slots must contain at most 64 providers")
            for provider, capacity in pool_provider_slots.items():
                provider = _identifier(provider, "pool provider_id")
                if type(capacity) is not int or not 1 <= capacity <= 64:
                    raise ValueError("pool provider slots must be between 1 and 64")
                slots[provider] = capacity
        total = ResourceVector.from_dict({**self.budget.total.as_dict(), "provider_slots_by_provider": slots})
        return replace(self, budget=ResourceBudget(total, self.budget.interactive_reserve, self.budget.recovery_reserve))

    def with_phase_provider_routes(
        self,
        phase_provider_ids: Mapping[str, str],
        *,
        background_slots: int = 1,
        pool_provider_slots: Mapping[str, int] | None = None,
        upgrade_generated_defaults: bool = True,
    ) -> "GlobalResourceConfiguration":
        """Reconcile the configured harness routes into exact H2 slot budgets.

        Provider identities are runtime configuration, not hardware capacity.
        Rebinding a worker or reviewer must therefore replace stale route slots
        deterministically instead of requiring a hand-edited resource file.
        """

        if not isinstance(phase_provider_ids, Mapping) or set(
            phase_provider_ids
        ) != set(_PHASES):
            raise ValueError(
                "phase_provider_ids must contain chat, worker, and reviewer"
            )
        # Startup and endpoint rebinding already reconcile this proposed budget
        # with the idle broker before saving it. Upgrade only exact old defaults;
        # custom policies and recorded lease vectors remain unchanged.
        from .product_resource_policy import (upgrade_generated_chat_concurrency,
                                               add_generated_network_accounting,
                                               upgrade_generated_io_budget,
                                               observe_product_host_capacity)
        if type(upgrade_generated_defaults) is not bool:
            raise ValueError('upgrade_generated_defaults must be a boolean')
        if upgrade_generated_defaults:
            def observe_capacity():
                return observe_product_host_capacity(strict_limits=True)

            self = upgrade_generated_io_budget(self)
            self = upgrade_generated_chat_concurrency(self, observe_capacity)
            self = add_generated_network_accounting(self, observe_capacity)  # Source201
        normalized = {
            phase: _identifier(phase_provider_ids[phase], f"{phase} provider_id")
            for phase in _PHASES
        }
        phase_slots = phase_slot_requirements(normalized, background_slots)
        provider_totals = dict(phase_slots)
        for provider in (*phase_slots, *SERVER_MODEL_PROVIDERS):
            # A background worker count above one was chosen, so it stays exact.
            if background_slots == 1 or provider != normalized["worker"]:
                provider_totals[provider] = max(provider_totals.get(provider, 0), DEFAULT_PROVIDER_SLOTS)
        if pool_provider_slots is not None:
            if not isinstance(pool_provider_slots, Mapping) or len(pool_provider_slots) > 64:
                raise ValueError("pool_provider_slots must contain at most 64 providers")
            for provider, slots in pool_provider_slots.items():
                provider = _identifier(provider, "pool provider_id")
                if type(slots) is not int or not 1 <= slots <= 64:
                    raise ValueError("pool provider slots must be between 1 and 64")
                # A pool limit is the total allowance for that provider, shared
                # by fixed phases and dynamic routes; it is not extra capacity.
                if slots < phase_slots.get(provider, 0):
                    raise ValueError("pool provider slots cannot undercut configured phases")
                provider_totals[provider] = slots

        def vector_with_slots(
            vector: ResourceVector,
            slots: Mapping[str, int],
        ) -> ResourceVector:
            value = vector.as_dict()
            value["provider_slots_by_provider"] = dict(sorted(slots.items()))
            return ResourceVector.from_dict(value)

        budget = ResourceBudget(
            vector_with_slots(self.budget.total, provider_totals),
            vector_with_slots(
                self.budget.interactive_reserve,
                {normalized["chat"]: 1},
            ),
            vector_with_slots(self.budget.recovery_reserve, {}),
        )
        phases = {
            phase: vector_with_slots(
                self.phase_resources[phase],
                {normalized[phase]: 1},
            )
            for phase in _PHASES
        }
        retained_limits = {
            provider_id: limit
            for provider_id, limit in self.provider_quota_limits.items()
            if provider_id in provider_totals
        }
        retained_prices = {
            provider_id: price
            for provider_id, price in self.provider_cost_microunits_per_token.items()
            if provider_id in retained_limits
        }
        return replace(
            self,
            budget=budget,
            phase_resources=phases,
            provider_quota_limits=retained_limits,
            provider_cost_microunits_per_token=retained_prices,
        )

    @classmethod
    def from_dict(cls, value: Any) -> "GlobalResourceConfiguration":
        if not isinstance(value, Mapping):
            raise TypeError("global resource configuration must be an object")
        keys = frozenset(value)
        if not _REQUIRED_FIELDS <= keys or not keys <= (
            _REQUIRED_FIELDS | _OPTIONAL_FIELDS
        ):
            raise ValueError("global resource configuration has incorrect fields")
        host_capacity, host_budget_computed = None, False
        if "host_capacity" in value:
            from .product_resource_policy import ProductHostCapacity

            host = value["host_capacity"]
            if not isinstance(host, Mapping):
                raise ValueError("host_capacity must be an object")
            fields = dict(host)
            host_budget_computed = fields.pop("budget_computed", None)
            host_capacity = ProductHostCapacity(**fields)
        return cls(
            schema_version=value["schema_version"],
            broker_id=value["broker_id"],
            owner_instance_id=value["owner_instance_id"],
            lease_duration_seconds=value["lease_duration_seconds"],
            budget=ResourceBudget.from_dict(value["budget"]),
            phase_resources=dict(value["phase_resources"]),
            activity_resources=dict(value.get("activity_resources", {})),
            provider_quota_limits={
                provider_id: GlobalProviderQuotaLimit.from_dict(limit)
                for provider_id, limit in dict(
                    value.get("provider_quota_limits", {})
                ).items()
            },
            provider_cost_microunits_per_token=dict(
                value.get("provider_cost_microunits_per_token", {})
            ),
            host_capacity=host_capacity,
            host_budget_computed=host_budget_computed,
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "GlobalResourceConfiguration":
        return cls.from_dict(
            loads_bounded_json(
                data,
                max_bytes=min(
                    MAX_GLOBAL_RESOURCE_CONFIGURATION_BYTES,
                    MAX_GLOBAL_RESOURCE_JSON_BYTES,
                ),
            )
        )

    @classmethod
    def from_file(cls, path: str | Path) -> "GlobalResourceConfiguration":
        source = Path(path)
        if source.is_symlink() or not source.resolve(strict=True).is_file():
            raise ValueError("global resource configuration must be a real file")
        from .primary_budget_transaction import recover, recover_selection
        configuration = cls.from_dict(read_bounded_json(source, max_bytes=MAX_GLOBAL_RESOURCE_CONFIGURATION_BYTES))
        return recover_selection(source, recover(source, configuration))


__all__ = [
    "GLOBAL_RESOURCE_CONFIGURATION_SCHEMA_VERSION",
    "MAX_GLOBAL_RESOURCE_CONFIGURATION_BYTES",
    "GlobalResourceConfiguration",
]

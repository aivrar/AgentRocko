"""Typed production checkpoint evidence; structure grants no execution authority."""
from dataclasses import InitVar, dataclass, field, replace
import hashlib
import json
import re

from .harness_event_store import HarnessEvent
from .contract_spine.json_value import thaw_json_value

STAGE_EVENT = 'production.stage'
STATES = frozenset({'awaiting_review', 'speech_paused', 'paused', 'cleanup_required', 'completed'})


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def validate_stage(value):
    if (type(value) is not dict or set(value) != {'schema_version', 'production_id',
            'owner_capsule_id', 'root_id', 'occurrence_id', 'state', 'snapshot'}
            or type(value['schema_version']) is not int or value['schema_version'] != 1
            or type(value['state']) is not str or value['state'] not in STATES):
        raise ValueError('Invalid production stage fields')
    for key in ('production_id', 'owner_capsule_id', 'root_id', 'occurrence_id'):
        item = value[key]
        if type(item) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,159}', item):
            raise ValueError('Invalid production stage identity')
    if type(value['snapshot']) is not dict or len(canonical(value).encode()) > 12 * 1024:
        raise ValueError('Production stage exceeds its bound')
    return value


@dataclass(frozen=True, kw_only=True)
class ProductionStageNotice:
    event: InitVar[HarnessEvent]
    content: str = field(init=False)
    request_id: str = field(init=False)

    def __post_init__(self, event):
        if not isinstance(event, HarnessEvent):
            raise TypeError('Production stage requires a HarnessEvent')
        event = replace(event)
        if event.event_type != STAGE_EVENT or event.stream_kind != 'operation':
            raise ValueError('Not a canonical production stage event')
        payload = validate_stage(thaw_json_value(event.payload))
        content = canonical(dict(schema_version=1, origin=STAGE_EVENT,
            instruction_authority=False, source=dict(stream_id=event.stream_id,
                event_id=event.event_id, event_hash=event.event_hash), stage=payload))
        object.__setattr__(self, 'content', content)
        object.__setattr__(self, 'request_id', 'production-stage-' + hashlib.sha256(
            canonical([event.stream_id, event.event_id, event.event_hash]).encode()).hexdigest())

    def as_dict(self):
        return json.loads(self.content)

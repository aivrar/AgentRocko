"""Journal-anchored graph checkpoints; process ownership is never restored here."""
from dataclasses import dataclass
from collections.abc import Mapping

from .agent_graph_archive import ARCHIVE_MEDIA_TYPE, _reference
from .agent_graph_contracts import AgentGraphSnapshot
from .harness_event_store import HarnessEvent

# Outside agent_graph.* so older readers can still replay the full graph.
GRAPH_CHECKPOINT_EVENT = 'agent_graph_checkpoint.created'
GRAPH_CHECKPOINT_INTERVAL = 128


@dataclass(frozen=True)
class AgentGraphCheckpoint:
    event: HarnessEvent
    source_sequence: int
    source_head_hash: str
    snapshot: AgentGraphSnapshot

    @classmethod
    def read(cls, event, archive, graph_id):
        payload = event.payload
        fields = {'schema_version', 'graph_id', 'revision', 'source_sequence',
                  'source_head_hash', 'archive'}
        if (event.event_type != GRAPH_CHECKPOINT_EVENT or not isinstance(payload, Mapping)
                or set(payload) != fields or type(payload['schema_version']) is not int
                or payload['schema_version'] != 1 or payload['graph_id'] != graph_id
                or type(payload['source_sequence']) is not int
                or not 1 <= payload['source_sequence'] < event.sequence
                or type(payload['revision']) is not int or payload['revision'] < 1):
            raise ValueError('graph checkpoint journal anchor is invalid')
        reference = _reference(payload['archive'], ARCHIVE_MEDIA_TYPE)
        snapshot = archive.load(reference)
        if snapshot.graph_id != graph_id or snapshot.revision != payload['revision']:
            raise ValueError('graph checkpoint snapshot identity is invalid')
        return cls(event, payload['source_sequence'], payload['source_head_hash'], snapshot)

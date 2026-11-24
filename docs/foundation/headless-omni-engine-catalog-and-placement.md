# Headless Omni engine catalog and placement

This is the operational contract for the second pre-UI Area 5 slice. Read ADR
0033 and Sections 26-29 of `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md` before extending it.

## Current source truth

`config/product/omni-engines.json` currently records twelve families:

- ACE-Step 1.5 and Audio Lab;
- AnyGPT, MiniCPM-o, Moshi, Nemotron Nano Omni, and Qwen3-Omni;
- Qwen Omni 3B and 7B;
- MiniMax Music 3;
- MOSS TTS and MOSS sound effects.

The full donor variant identifiers are retained. Confidence, transfer state,
optional component, dependency policy, placement family/modes, estimated VRAM,
modalities, operation modes, and default variant are explicit data. The
catalog has exactly one default variant per engine and rejects duplicate or
structurally impossible records. MiniMax Music 3 is `verified`; all other
families are `source_transferred`, not falsely advertised as runnable.

The generic donor configuration, ACE-Step and Audio Lab loaders, shared worker,
MOSS loaders, MiniMax loader, and resource-limit helper are preserved under
`engines/omni/server`. The transfer manifest binds every file to the exact
donor commit and its post-adaptation hash. AR adaptations enforce the direct
product Python, AR state/cache/model roots, loopback plus a private token,
offline loading by default, reviewed remote-code opt-in, and rejection of
donor venv/override trees.

`omni.manage` supports `catalog`, `engine`, `workers`, `placement_families`, and
`analyze`. Discovery is weight-free and does not observe GPUs. Analyze obtains
device and memory truth from AR-owned providers at request time and ignores any
client attempt to provide device inventory.

## Placement vocabulary

- `dedicated_single_device`: one full worker owns one selected device.
- `standalone_sharding`: one compatible model distributes its own modules over
  its visible devices.
- `component_split`: independently loadable components use different devices;
  this is not layer sharding.
- `staged_execution`: intermediate artifacts and verified unload boundaries
  separate stages.
- `independent_replicas`: multiple complete workers provide throughput.
- `explicit_cpu_offload`: host memory is reserved and measured, not treated as
  invisible spare VRAM.

These mechanisms can be composed only where the specific adapter says so. A
single global "use all GPUs" setting is prohibited.

## Honest readiness

Placement-plan validity means only that the requested mechanism fits its typed
contract and current observed resources. Execution readiness also requires its
optional dependency/model pack, production H2 supervisor binding, live loaded
worker, unload, cleanup, and representative weighted evidence. The typed
request and artifact-import adapter is now production-composed for all 29
supported generic modes; it does not upgrade source transfer to weighted
readiness. MiniMax retains its prior verified weighted runtime and native
`omni.generate`/CAS evidence.

The actual transferred generic worker has a no-weight process qualification:
the direct active Python starts it on a private loopback lease, authenticated
health reports the selected idle engine, unauthenticated access is rejected,
and exact shutdown closes the port with no survivor. This proves the adapted
control plane, not any model load or output quality. The remaining eleven
families still need their shared dependency/model groups and representative
weighted execution qualified individually; no compatibility environment is
approved unless evidence proves one unavoidable.

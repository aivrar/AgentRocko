# ADR 0011: Omni placement families and stable GPU identity

## Status

Approved and implemented for no-weight placement planning on 2026-08-27.
Concrete Omni engines still require model load, execution, unload, and exact
cleanup qualification before their capability rows become verified.

MiniMax Music 3 subsequently passed that concrete dedicated-worker gate. This
does not qualify the standalone-sharding or component-workflow engine families.

## Context

The Omni donor contains three materially different multi-device mechanisms:
standalone Transformer model sharding, staged/component placement for Comfy
workflows, and dedicated audio workers that own one device. A single generic
`device_map` would make these mechanisms look interchangeable and could send a
single-device worker across GPUs or mistake component assignment for layer
sharding.

The live AR machine also demonstrates why numeric GPU indices are not durable
identities. In the qualified Linux runtime, CUDA logical device 0 is the RTX
3090 while `nvidia-smi` physical index 0 is the RTX 3060.

## Decision

- Every Omni placement request declares exactly one family:
  `dedicated_single_device`, `standalone_sharding`, or `component_split`.
- Dedicated audio workers accept only `single` mode and receive one worker
  logical device. They never receive a Hugging Face sharding map.
- Standalone models may use `single`, `auto`, or explicit manual module maps.
  Only this family may emit a Hugging Face `device_map` strategy.
- Component workflows receive a physical component GPU pool or an explicit
  component-to-physical-device map. They never receive a Hugging Face layer
  map from this authority.
- Placement is no-weight planning. Model-specific callers supply current VRAM
  estimates and optional component maps; AR does not copy the donor's model
  catalog or freeze its historical estimates into the placement authority.
- Free VRAM is reduced by explicit safety reserves and optional caps before
  admission. CPU placement/offload requires an explicit memory budget bounded
  by safe worker memory.
- AR records both stable GPU UUIDs and process-local logical CUDA mappings.
  Discovery joins PyTorch and `nvidia-smi` observations by UUID, never by
  assuming their numeric index orders are equal.
- Non-AR compute PIDs are warnings in no-weight planning. Concrete resource
  admission and leases remain responsible for collision policy at execution.

## Implementation and evidence

- Authority: `src/agent_rocko/omni_placement.py`
- Unit contract: `tests/foundation/test_omni_placement.py`
- Live qualifier: `packaging/linux/qualify_omni_placement.py`
- Evidence: `docs/qualification/2026-08-27-omni-placement-cp314.json`

The live proof passed under direct `/usr/local/bin/python3.14` version 3.14.7,
Torch 2.13.0 with CUDA 13.0, and no venv. It planned a one-device dedicated
worker, a two-GPU standalone shard across the RTX 3090 and RTX 3060, and a
two-GPU physical component pool without loading model weights.

The first concrete application of this contract used the stable RTX 3090 UUID
to launch MiniMax Music 3 as a single-device worker. It produced a real WAV,
unloaded, and shut down with zero survivors both directly and through public
port 10190. Evidence is recorded in
`docs/qualification/2026-08-27-minimax-music3-real-generation-cp314.json` and
`docs/qualification/2026-08-27-minimax-music3-public-ingress-cp314.json`.

## Consequences

The shared ingress and supervisor may present one Omni API/lifecycle while
engine adapters retain their real execution semantics. A future concrete
engine cannot claim placement qualification merely because this no-weight
planner passed; it must prove actual load, execution, unload, and zero-survivor
shutdown with its own managed content and dependency delta.

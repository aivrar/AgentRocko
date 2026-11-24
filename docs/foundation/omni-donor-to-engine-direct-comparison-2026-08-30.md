# Omni donor-to-engine direct comparison

Date: 2026-08-30

## Scope and result

A direct relative-path and SHA-256 comparison was run between the retained
donor server at `E:/linux/template/app/apps/Omni_Studio/server` and AR's
executable engine tree at `engines/omni/server`. Generated `__pycache__`
content was excluded.

- donor files: 74 total;
- donor non-UI backend files: 56;
- donor static UI files: 18;
- executable AR engine files: 9;
- common relative paths: 7, of which 2 are byte-identical and 5 are adapted;
- donor files absent from the executable engine tree: 67, comprising 49
  non-UI backend files and all 18 donor UI files; and
- executable target-only files: 2.

These counts deliberately do not claim that a donor file must remain as a
same-path executable module. AR is flattening behavior into shared product
authorities, not stacking four donor applications. They do prove that the
nine-file engine directory by itself is not evidence of full Omni transfer.

## Loss-prevention boundary

All 56 non-UI donor backend files are retained byte-for-byte under
`config/product/donor-source/omni-backend`. The preservation manifest records
1,380,442 bytes and aggregate SHA-256
`4c788b49050d9b507c18c3a49198a164908247f3a3adc44feb1807322c273468`.
The exactly-once feature-disposition ledger accounts for every one of those
files. Neither archive presence nor a partial adaptation enables donor imports,
the donor gateway, another public listener, another Python, or raw route
proxying.

The 18 static donor files remain UI evidence outside this non-UI archive and
were not copied or modified in this foundation tranche. UI transfer requires
the user's advance notice gate.

## Current adaptation truth

AR has separate product-owned implementations for MiniMax Music 3, ComfyUI
workflow control, placement/resource authorities, artifact storage, product
operations, containment, and shutdown. The eleven non-MiniMax worker families
also now have an AR-owned private-worker foundation with exact engine/variant/
instance/placement identities, token-authenticated loopback protocols, H1/H2
ownership, containment, abort, unload, and process-first shutdown. That
foundation is not weighted-runtime qualification and is not full gateway
parity; its typed production composition is tracked separately.

High-value unflattened families remain visible in the disposition ledger,
including job/scheduler details, chat sessions, output metadata, maintenance,
metrics, security/key behavior, controlled acquisition/install behavior, and
unsupported specialist modes. They must be adapted, unified, kept optional,
retired, or rejected explicitly rather than silently disappearing.


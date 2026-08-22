# Migration Ledger Index (Deferred Packets)

This directory contains **deferred** migration-ledger placeholders for packets that are not
to be scheduled or executed in F0.

The following integration packets are explicitly deferred beyond F0 and must not be claimed as
in-progress or started:

| Packet | Target service | Current status | Notes |
| --- | --- | --- | --- |
| TQ | TQ integration packet | Deferred beyond F0 | Ledger exists as a planning artifact only. |
| Omni | Omni integration packet | Deferred beyond F0 | Ledger exists as a planning artifact only. |
| TTS | TTS integration packet | Deferred beyond F0 | Ledger exists as a planning artifact only. |
| Video Maker/VME | Video Maker/VME integration packet | Deferred beyond F0 | Ledger exists as a planning artifact only. |

## How to use

When a later phase is approved, copy
`migration-ledger.template.json` into a packet-specific file (for example, `migration-ledger.tq.json`)
and fill values only after the owning team provides authoritative evidence.

## Scope guardrails

- No migration is scheduled in this folder.
- No token, credential, endpoint, or live state is recorded.
- No packet should claim that integration has begun.
- Packet state must remain deterministic and evidence-based through receipts, acceptance gates, and rollback fields.

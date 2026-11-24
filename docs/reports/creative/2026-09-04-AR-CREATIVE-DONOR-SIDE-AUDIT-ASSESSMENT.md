# Agent Rocko creative donor side-audit assessment

Date: 2026-09-04

> **Superseded implementation status:** This assessment records the initial
> audit review. Its immediate defects and several recommended dependency and
> behavior tranches were subsequently repaired. Use
> `docs/reports/creative/2026-09-04-AR-CREATIVE-DONOR-AUDIT-REMEDIATION.md` for current truth.

Reviewed reports:

- `side_auditor/TTS-DONOR-PORT-COMPLETENESS-AUDIT-2026-09-04.md`
- `side_auditor/OMNI-DONOR-PORT-COMPLETENESS-AUDIT-2026-09-04.md`
- `side_auditor/VME-DONOR-PORT-COMPLETENESS-AUDIT-2026-09-04.md`

These reports are evidence and recommendations, not implementation
instructions. No production code or donor source was changed during this
assessment.

## Overall judgment

The reports make the correct central distinction: AR has substantial native
control planes, contracts, lifecycle ownership, APIs, and UI for the creative
donors, but catalog or preserved-source presence does not prove that every
optional engine is packaged, installable, weighted-qualified, and usable.

Their broad conclusions are therefore useful. Their single percentage ranges
are less useful because they combine unlike layers. Control-plane completion,
optional-pack installability, weighted execution, behavioral breadth, and
evidence integrity must remain separate measurements.

## Claims independently confirmed

### TTS (initial audit snapshot)

- `tts-engine-lock-status.json` currently contains 20 records: 19 synthesis
  engines and one Whisper transcription auxiliary.
- Zero records have an installable component lock. The report's central TTS
  runtime-pack warning is current.
- Direct comparison of the 14 common donor/AR engine modules currently finds
  six byte-identical modules and eight adapted modules. The source manifest's
  `eight exact / six adapted` text and the feature ledger's `seven / seven`
  text are stale.
- The retained donor skill remains partial and inactive. The new reviewed H5
  route authority supplies a safe activation mechanism, but it does not make
  that legacy port/path-dependent skill production-equivalent automatically.

### Omni and Comfy (initial audit snapshot)

- The lock inventory currently reports 12 engine families, one verified family
  (MiniMax Music 3), eleven source-transferred families, zero qualified
  installable locks, seven pending lock candidates, and zero approved
  compatibility environments.
- All 13 AR `omni_bridge` payload files exist and match AR's own payload
  manifest, but zero of the 13 are byte-identical to the current clean donor
  files. The differences in file size and hash confirm that the ledger note
  claiming exact donor byte/hash locking is false. Because the payload is
  preserved-unbound, this is currently a provenance/UI-label defect rather
  than an active execution failure.
- The seven tracked Omni behavioral items remain partial: one chat behavior and
  six donor skill packages. Preservation is not activation or routing.

### Linux VME (initial audit snapshot)

- The selected Linux VME scope is substantial and operational, but optional
  MIDI/FluidSynth/SoundFont, shared Whisper, advanced effects/beat behavior,
  ten orchestrator-tool decisions, and nine role-prompt decisions are not all
  production equivalents.
- The VME optional-dependency ledger has two real stale evidence bindings:
  `packaging/linux/setup.sh` and
  `contracts/product/qualified-native-component-lock.schema.json`. The strict
  VME dependency-ledger test currently fails on the first stale byte count.
- The current behavior index still reports 36 of 46 VME orchestrator tools as
  composed or conditionally composed. Eight of nine prompt roles remain
  partial and one remains intentionally rejected.
- The separate Windows VME product is explicitly out of AR scope and must not
  lower the Linux VME port score. Its launcher, updater, WebView, and 159-route
  product are reference-only exclusions, not AR gaps.

## Claims that became stale after the audits

All three reports repeat a stale aggregate four-donor application-catalog hash
failure. That finding was valid at the auditors' snapshot but is no longer
current.

The aggregate index has since been deterministically regenerated. It now binds
the actual application-service catalog SHA-256
`f19f1ffb8cdc138d5b576a49ee3430b1216eeff0f4a041ecec52980c328d23e9`,
58 declared capabilities, and routing policy `agent-rocko.default@2.1.0`.
The current four-donor gate passes. The old recorded and interim hashes quoted
by the audits should not be used as present blockers.

## Correct interpretation by layer

| Donor | Native AR control plane | Qualified optional runtime breadth | Main present truth |
| --- | --- | --- | --- |
| TTS | Strong | Zero of 20 packs installable | APIs, planning, jobs, artifacts, and UI exist; the engine-pack program remains unfinished. |
| Omni/Comfy | Strong for transferred subset | One of 12 families has weighted evidence; zero qualified installable locks | Lifecycle and workflow authorities are real; broad engine and Comfy packaging remains unfinished. |
| Linux VME | Strongest and already useful | Core FFmpeg/NumPy path works; optional FluidSynth/Whisper and advanced behavior remain | The selected Linux editor core is operational, but not every retained Linux behavior is complete. |

The donor trees should remain read-only evidence sources and should not yet be
discarded. They also must not be executed as parallel product authorities or
allowed to restore separate ports, Pythons, environments, schedulers, or
shutdown owners.

## Recommended next order

1. Repair the small truth defects first: recopy the 13 Comfy payload files
   byte-for-byte from the recorded donor commit and regenerate independent
   hashes; reconcile the TTS six/eight module counts; review and refresh the two
   VME evidence bindings.
2. Finish the shared optional-component mechanism with one representative pack
   per dependency family instead of attempting all heavy engines at once.
3. Qualify Comfy core/shared Python and adapt the four gateway-dependent custom
   nodes to AR's unified API before activating the payload.
4. Build TTS engine packs in rational compatibility groups, keeping every
   engine optional and avoiding duplicated dependencies wherever exact
   compatibility permits.
5. Close the smaller Linux VME gaps: exact FFmpeg identity, FluidSynth and
   SoundFont, shared Whisper, then the explicitly retained effects/tools/roles.
6. Expand weighted qualification progressively and keep installed breadth
   separate from control-plane completeness. Do not turn qualification into a
   single all-engine test marathon.

## Final assessment

The audits found real remaining creative-runtime work and should not be
dismissed. They do not invalidate the completed 10/10 AR harness core: the
harness authority spine and optional creative payload breadth are separate
layers.

The most important immediate defects are evidence-sized, not architectural:
the 13-file Comfy preservation mismatch, TTS descriptive count drift, and two
VME dependency evidence hashes. The substantial work after those repairs is
the intentional optional-pack and weighted-engine completion program.

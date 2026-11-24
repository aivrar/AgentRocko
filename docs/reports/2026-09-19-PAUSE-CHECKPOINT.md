# Paused operation — September 19, 2026

User-requested pause for approximately six hours. **Do not resume work or restart
AR until the user returns.** This checkpoint supersedes older pending-launch and
next-action prose in the startup file and scorecard. Local date September 19;
shutdown occurred September 20 at 05:15 UTC.

## Scope and authority

Codex directly implements the remaining donor ports and repairs. AR is the
application under test; AR self-authoring is not a prerequisite. Keep portable
paths, robust ordinary code, focused tests, and native-app UI verification. Do not
start another model trial or replay passed installs/renders just to resume.

The authoritative remaining-work index is
[PORT19-01 through PORT19-34](../../2026-09-06-OVERALL-READINESS-SCORECARD.md).
The full donor port and full UI acceptance are **not complete**. No new 10/10 or
whole-app completion claim is made.

## Exact installed state

- Qualified image remains source448:
  `build-c04984d58b9df2a46c7ed7a549fc9c4bf4b8f7099f617fdf0400f1216c2815c0`.
- Installed Python inventory: **474 distributions**, all nine requested shared
  groups match qualified versions. Package presence is distinct from successful
  model activation/output.
- Latest source update is **recovered source453**. It retains the source452/453
  UI fixes, but the two TTS engine files were restored to exact source451 bytes.
  Their fixes remain in workspace source and are **not installed**.
- Actual installed source identity is
  `artifacts/maintenance/port19-source453/recovery-manifest.json`, not the original
  `source453-manifest.json`. `engine-restoration.json` verifies the restoration and
  unchanged immutable qualification. Dependency identity verification passes.
- `native-start-recovery.json` accepted Ready and served UI hashes for instance
  `distro-1789880700364957157-103`. That instance has now shut down normally.
- Portable WSL distro: `linbox-Agent_Rocko`; installed Python
  `/usr/local/bin/python3.14`; installed source
  `/usr/local/share/agent-rocko/source`. Native app uses ingress10190/CDP9229.

## Accepted milestones — reuse these receipts

1. Source448 qualified library delivery: 474 distributions. Native FluidSynth
   review/install plus a hash-verified three-second stereo render; no residual
   resources. MOSS shared source installed; its weights/output remain open.
2. Native video controls and animation/render/inverse roundtrip passed; QA project
   restored to revision16. Preserve existing Linux pixel evidence.
3. Source449 SpeechT5 download/install, CPU load and one actual output passed:
   5.64 seconds, mono16kHz,180524 bytes. Artifact
   `sha256:56e61e8f24d8cba46e117b02522eb73b9ca71c2c2cd9e96a0c10b6462789a397`.
   Original text: “Agent Rocko is ready. The music and video tools are working
   together.” Source450 repaired mount/observer retention; source451 CPU load
   passed in26.026s. Native unload completed with all resource counts zero.
4. Source450 managed Whisper base content installation passed. The sole native451
   transcription attempt failed **before inference** on GPU admission. No CPU
   transcription or speech-verification success is claimed.
5. Recovered453 Comfy native CPU Start passed in85.883s with correct launch/worker
   identity. Exact Stop reached stopped, released its listener, verified cleanup,
   and left all resource counts zero. The UI rejected the successful Stop receipt;
   see the pending timestamp fix below. Do not start it again to reconcile Stop.

Evidence folders: `artifacts/maintenance/port19-library-delivery448`,
`port19-source449`, `port19-source450`, `port19-source451`, `port19-source452`,
and `port19-source453`. Native screenshots remain with those receipts.
The [component matrix](creative/2026-09-19-COMPONENT-ACCEPTANCE-MATRIX.md)
separates library, source, model, runtime and output boundaries.

## Recent repairs and remaining delivery

**Installed UI repairs:** Speech/Omni/Comfy views retain state during product
pulses; manual Runtime choices include Whisper auxiliaries; synthesis choices do
not. Lifecycle device expectations follow the actual request, so a retained CPU
draft no longer invalidates unload review. Successful load clears stale status
errors. Comfy validates the prefixed worker identity and reviewed placement,
targets Stop correctly, and consumes Start review before issuing the effect.

**Source-only, pending qualified delivery:**

- `engines/tts_server/server/tts_worker.py`: Whisper's lazy model loader explicitly
  uses the worker's resolved `_device`. Otherwise a CPU reservation could still
  cause default CUDA allocation. Placement, authorization/cache reuse and
  local-only checks: three passed in0.44s; Ruff clean.
- `engines/tts_server/server/tts_api_server.py`: unavailable Whisper verification
  raises an actionable failure instead of returning fake success/confidence1.0.
  The focused regression passed.
- `packaging/linux/verify_source_refresh.py` and `setup.sh`: source-refresh
  dependency preflight reuses the canonical immutable identity verifier before
  any installation mutation. One focused regression passed in1.18s; Ruff clean.
  `port19-source453/refresh-dependency-preflight.json` independently shows rejection
  of the incompatible source453 stage and acceptance of restored live source.
- `src/agent_rocko/ui/comfy-client.js`: accept finite positive integer nanosecond
  timestamps without treating them as exact safe-integer identifiers. Current
  epoch nanoseconds exceed JavaScript's safe-integer range. IDs, generations,
  counters and revisions retain their existing strict checks. All nine Comfy
  client tests pass, including real-scale timestamps and malformed/wrong-identity
  cases. **Not installed or native-accepted yet.**
- Previously pending Edge/Comfy catalog, dependency graph and SBOM changes remain
  outside the fast UI source updates; deliver through the qualified image path.

## Failures retained honestly

**PORT19-27/04: source-refresh boundary.** Source452 installed in77.094s and was
not launched. Source453 installed in75.623s, then startup correctly rejected its
changed immutable TTS engine source. The maintenance fast installer had checked
packages/catalog/graph but missed the engine-source identity boundary. This was
our delivery-path error, not a reason to weaken the guard. Exact engine restoration
recovered Ready; no immutable request or qualification was changed. The attempted
recovery launcher stopped at its live-listener precondition and issued no launch.

**PORT19-08/15: Comfy Stop UI.** Backend cleanup succeeded, but the installed client
rejected `completed_at_ns:1789880900731804081`; the UI retained stale Ready/Stop
state. Source fix and nine passing tests are saved. Native receipt:
`port19-source453/native-comfy-lifecycle.json`. Do not confuse its UI assertion
failure with a surviving worker.

**PORT19-28/15: cold read latency.** Source451's first Comfy catalog read exceeded
the5s UI deadline; one read-only retry recovered. Correlated server work took
6361.824ms, predominantly durable observability commits; actual catalog work was
about6ms. Evidence: `port19-source451/cold-read-correlated.json`. No timeout increase,
durability reduction or speculative storage rewrite was made. This remains open.

**PORT19-05: Whisper admission.** Automatic GPU selection requested11.5GiB against
9.8GiB free. Manual CPU controls now exist, but truthful CPU inference acceptance
must wait for the source-only worker placement fix to be qualified and installed.
Do not lower memory reserves blindly or claim success from installation alone.

## Next actions after the user resumes

1. Read this checkpoint and the scorecard action index. Inspect shutdown and
   recovery receipts before any launch. Use the actual recovery manifest as the
   installed basis. Resume directly; no new permissions are needed for authorized
   donor completion.
2. Deliver the pending repairs with immutable dependency preflight. Batch the two
   TTS engine changes, preflight guard and pending catalog/graph/SBOM changes into
   a properly qualified image; reuse exact qualified packages where supported.
   Do not put changed immutable engines through an incompatible fast source patch.
   The Comfy timestamp fix can first be checked against the saved Stop receipt;
   no new expensive Comfy lifecycle is needed solely for timestamp parsing.
3. After verifying installed worker bytes, use native Runtime to load Whisper on
   CPU, transcribe the retained SpeechT5 artifact once, verify output text/artifact
   hash/lineage, then unload and confirm cleanup. The prepared source453
   `native-whisper-*.py` scripts have **not been issued** and assume the fix is
   installed; inspect/update that assumption before using them.
4. Continue the scorecard's retained Omni/Comfy weighted workflows, donor controls,
   Linux video features and native usability/manual-tool parity. Reconcile older
   evidence rather than repeat passed trials. Keep the measured cold-read issue
   visible. No new Grok/Qwen/Codex inference or AR-authored changes occurred in this
   creative runtime slice.

## Shutdown evidence

`artifacts/maintenance/pause-20260919/native-shutdown.json` confirms the user-facing
Shut down/confirmation flow was issued once while idle and ingress closed.
The final durable shutdown receipt confirms all17 participants succeeded, no
process survivors and zero remaining resource/cleanup counts.
`shutdown-completed.json` and `process-shutdown.json` in the same folder preserve
the durable receipt and final Windows/WSL process verification. No automatic resume
is scheduled; the operation stays paused until the user returns.

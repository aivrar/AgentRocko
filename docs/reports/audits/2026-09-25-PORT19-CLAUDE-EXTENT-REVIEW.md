# PORT19 extent review after the Claude session — 2026-09-25

Requested review of `2026-09-25-PORT19-CLAUDE-SESSION-HANDOFF.md`, the current
scorecard, source, donor ledgers and retained evidence. This is an assessment,
not a new implementation/delivery cycle. No product code was changed, no app was
launched, no models were downloaded, and no builds or test suites were repeated.

## Conclusion

The Claude session made substantial, verifiable source progress across all four
donors. It did not finish or deploy the complete port. Source implementation,
dependency/model-pack definitions, installed behavior and native UI acceptance
must remain separate completion states. The handoff is useful but its older
sections and final remaining-work list do not fully describe current source.

## Measured source progress

One streamed comparison against
`E:/AgentRocko-source-snapshots/ar-source-20260925-pre-takeover.tar.gz` examined
2,289 baseline text files under `src`, `engines`, `config/product`,
`config/migration`, `tests/ui` and `tests/foundation`. Within those roots and the
selected Python/JS/CSS/JSON/Markdown/lock extensions, **73 files changed, 69 were
added and none were removed**. This measures the batch, not functional completeness.

| Area | Confirmed current source | Acceptance boundary |
| --- | --- | --- |
| TQ connectors | Six provider adapters: GitHub, Gmail, Outlook, Discord, Telegram and X; encrypted credentials; local account-management UI; OAuth callback through AR ingress; connector specialist routing. | 67 provider operations: 38 reads and 29 effects, plus two shared account/health reads. Source and focused test code exist; authenticated provider end-to-end acceptance was not established by this review. |
| TQ browser/search | DuckDuckGo search with domain/freshness filters; cleaned HTML extraction; diagnostics/action journals; code generation; host blocking; six device presets; artifact upload. | Handoff reports a live browser/search trial. Latest extras are source-only. Canvas still calls the basic browser actions, without dedicated controls for these new extras. |
| TTS Server | Nine merged engine modules, including new audio I/O, plus shared audio-core repairs. | All nine current engine hashes match `port19-tts-audit/install-manifest.json`. Handoff reports AR tests 588/588 and adapted donor tests 47 passed/9 skipped; those suites were not rerun here. |
| Omni Studio | Managed model-directory resolution, MiniCPM compatibility adaptation and donor repairs to worker, ACE, Audio Lab and MiniMax. | All five files in `port19-omni-audit/install-record.json` match current source. Handoff reports 136 Omni/four-donor checks; not rerun here. |
| Model packs | 22 new managed-content manifests and 22 corresponding SBOMs: 11 TTS and 11 Omni. Catalog still contains 49 components; 22 existing entries gained managed-content paths. | Saved Linux receipts show successful import/config/processor checks for 12 engines, explicitly without weights, GPU or network. These are not model-generation or installation proofs. VITS remains pending qualification. |
| Linux Video Editor | Move/trim/split/delete/nudge/snap and waveform editing; server-inverse undo/redo; layer add/reorder/duplicate/delete/lock/mute/solo/settings; track mixing reaches the render compiler. | Source and targeted tests are present. New layer UI lacks native acceptance. A separate transferred live-preview module is not integrated, as detailed below. |

The saved `port19-content-image/build-result.json` confirms one successful
content-pack image build (3,439.674 seconds), but the handoff explicitly records
that it was not qualified or activated. Later connectors, audit merges and layer
changes are not proven by that earlier build. The last installed browser image
and source refresh remain the recorded installed baseline; no new installed-state
claim is made by this read-only review.

## Ledger reconciliation

The current `FourDonorBehaviorIndex` loader successfully validates all 412 records.
This confirms internal consistency, not live behavior. The TQ subset changed:

| TQ disposition | Pre-Claude snapshot | Current source ledger |
| --- | ---: | ---: |
| Composed | 31 | 31 |
| Conditionally composed | 28 | 122 |
| Partial | 137 | 139 |
| Missing | 114 | 13 |
| Intentionally retired | 27 | 32 |
| Intentionally rejected | 11 | 11 |
| Implementation only | 1 | 1 |

Across all four donors: **72 composed, 141 conditionally composed, 139 partial,
13 missing, 46 intentionally retired/rejected, and one implementation-only**.
The reported 213 composed-equivalent records include the 141 conditional ones.
These uneven, sometimes stale semantic records must not become a percentage of
the whole app or a claim that only 13 tasks remain.

The 139 partial TQ records comprise 56 profiles, 18 skills and 65 tools. They
include Comfy management/execution, workspace preview/indexing, creative recipe
flows, browser/Canvas work and memory/profile semantics. Some explicitly describe
deliberate AR alternatives; reconcile exact behavior before adding implementation.
The main PORT19 table remains 36 rows: 12 Done, one Done with visible limits,
four Open, 15 Verify and four Later. It has not been rewritten around this batch.

## Concrete unfinished work and tracking corrections

1. **VME live preview is implementation-only (PORT19-10/11/15).**
   `src/agent_rocko/ui/vme-live-player.js` contains 3,897 lines transferred from the
   donor, with factory `createVmeLivePlayer`. A targeted search across AR UI source,
   served-asset registration and UI tests finds no importing/calling integration
   and no served-asset entry. The handoff omits this newer file. Its presence does
   not establish live timeline preview parity. Finish the editor integration and
   lifecycle wiring before claiming it works; do not remove the unbound file.
2. **Browser upload is incorrectly still marked missing (PORT19-01/26).**
   `browser_control.py` has driver/runtime/service upload paths, and
   `test_browser_control_extras.py` covers artifact-only, confirmation and input
   validation behavior. The ledger's `tool.browser_upload` still says no upload
   path exists. Related web-research gap wording is stale too. Reclassify through
   the normal ledger machinery after confirming the intended manual/model routes;
   do not implement a duplicate upload path.
3. **The handoff contradicts its latest scope (PORT19-26).** Its latest-direction
   section includes redacted trace/HAR export, bounded artifact downloads and
   saved web recipes. Its older remaining-work section calls these optional or
   disabled by design. Current browser contexts still set `accept_downloads=False`;
   trace/HAR and recipe authority remain missing in the ledger. Keep the agreed
   items pending. Login/signup are deferred; Media Buddy is outside the four donors.
4. **Manual browser controls lag the added API (PORT19-12/15/26).** Canvas uses
   status/open/close/navigate/snapshot/interact/screenshot, but has no dedicated
   calls for new upload, codegen, journals, host blocking or device presets. Decide
   which intended user controls must be exposed and verify them with the delivery.
5. **VME parity is still broader than layers (PORT19-10/11).** The compiler still
   rejects keyed clips in paired transitions (`key_color cannot participate in
   transitions`). Generated/true mixed beat sources remain listed as unbound.
   Preserve those truthful restrictions until the supported behavior is implemented.
6. **Packs are definitions, not successful installations (PORT19-04/05/06).**
   The 22 new manifests have qualified source targets, while final image delivery,
   representative installed workflows and several optional variants remain pending.
   Earlier Orpheus/MiniCPM import failures were superseded by successful second
   receipts; do not reopen them solely from the older top scorecard note.
7. **Routing policy has little size headroom (PORT19-24).** Direct source loading
   measures policy 2.37.0 at 63,941 bytes against 65,536, leaving 1,595 bytes. It
   currently loads successfully. This is a constraint on the next relevant routing
   edit, not justification for a speculative harness redesign.

The handoff's blanket description of remaining suite failures as pre-existing
is reported evidence, not a fresh independently established clean-suite result.
No new test failure was produced by this review. Likewise, the handoff's older
"current step" and "merge in progress" paragraphs are superseded by its later
completed audit-review section and verified merge hashes.

## Resume order

Reconcile these findings into the existing PORT19 rows; complete the unfinished
VME integration and explicitly retained browser work; inspect the material partial
records against current AR replacements; batch focused verification and required
native visual checks; then make the single final image delivery when the source
scope is complete. Do not repeat passed generation, renders, broad suites or the
earlier image build merely to recount progress. Preserve all retained user state.

## Evidence locations

- Root handoff: `2026-09-25-PORT19-CLAUDE-SESSION-HANDOFF.md`.
- Planning authority: `2026-09-06-OVERALL-READINESS-SCORECARD.md`.
- Ledgers: `config/product/harness-library/full-behavior-semantic-dispositions.json`,
  `config/product/four-donor-behavior-dispositions.json`,
  `config/product/creative-donor-transfer.json`.
- Merge hashes: `artifacts/maintenance/port19-tts-audit/install-manifest.json`,
  `artifacts/maintenance/port19-omni-audit/install-record.json`.
- Import receipts: `artifacts/maintenance/port19-content-batch/linux-runtime-check-2.json`,
  `linux-runtime-check-audio-lab.json`, `linux-runtime-check-csm.json` in that directory.
- Unbound preview generator: `artifacts/maintenance/port19-vme-live-preview/make_live_player.py`.
- Earlier image evidence: `artifacts/maintenance/port19-content-image/build-result.json`.

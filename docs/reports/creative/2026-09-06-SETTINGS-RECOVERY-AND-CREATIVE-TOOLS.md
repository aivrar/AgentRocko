# Installed Settings recovery and creative-tool smoke, September 6

AR authored and the normal launcher installed a bounded Settings startup recovery.
The full four-distro port remains incomplete. Evidence is in
artifacts/qa/startup-settings-20260906/. This pass includes actual manual Install
controls, main Rocko's component tools and native WebView fault tests; it does not
add a creative library, model execution, CLI update or portable promotion.

## Installed behavior and evidence

The prior startup's first Settings responses were valid server-side after 11.467s
and 6.852s, beyond the client's 5s timeout. Welcome then stayed unavailable until
manual retry. The repair permits one additional read when Product State is ready,
initialization finished, no Settings snapshot has succeeded, and no read/write is
pending. It adds no timer, global retry or timeout increase, and replays no migration
or settings write. Pending feedback is inline; failed recovery leaves manual retry.

Older read and initialization successes/errors respect mutation epoch and disposal.
Explicit current read cancellation consumes the automatic opportunity without
displaying AbortError. Automatic reconnect does not remount Chat/Create, including
when navigation happens during the read. The default manual read behavior remains.

Actual AR Codex configured-default authors:

- settings-startup-author-20260906-01: 234.363s, initial source and tests.
- settings-startup-correction-20260906-01: 65.366s, cancelled-manual-read and background redraw fixes.
- settings-navigation-correction-20260906-01: 43.718s, route change during auto-read.

Every application has exact response, before-file and hash receipts. This is recorded
external AR-reply bootstrap, not autonomous portable promotion. Final app.js SHA256:
f31048a5c69e74d3e848354291a73e28e6703a58261921539c69e97356798f06.
Workspace, copied Linux source and installed package match. Test SHA256:
8e3a34ebae690cf0af29eee86bdc0d9efe0df7494ee88aebfd1f5de6fbc1d3c3.

Final validation: 93 focused UI tests (40 new recovery cases), 43 served-UI Python
tests and JS syntax checks pass. The separate fixed behavioral evaluator passes
6 host/28 contained checks with complete cleanup, 256MiB/16PIDs/half CPU limits;
that evaluator explicitly does not qualify UI/models/GPU. Two intermediate test
sets each reproduce 6 failures before the corresponding AR correction. The first
recovery-before run cannot load the old source's missing helper, so is not claimed
as a behavioral reproduction. Existing baseline client tests: 17 pass.

Actual installed native timeout tests:

- Two stalled Settings GETs: one automatic third GET succeeds without clicking Retry.
- Three stalled GETs: reconnect is visible and disabled while pending; after failure
  and another Product State pulse there is no fourth automatic read. Manual Retry
  sends the fourth GET and succeeds.
- Both cases preserve the exact Settings snapshot, issue no application mutations,
  leave no timeout-injection hooks, and return to main Chat with empty composer.

Native screenshots include pending, manual fallback and recovered Settings. Pending
and recovered screenshots were visually inspected. No viewport override or toast.

## Reviews and model limitations

Actual operation settings-startup-review-20260906-01: Codex accepted supplied source;
Grok 4.6 xhigh timed out without a verdict. Total 323.399s. Compact unchanged-source
operation settings-startup-review-20260906-02: Codex accepted, Grok again timed out;
total 320.606s. Both have canonical recursive.model.failed events with error_code
timeout and error_type ModelProviderError. Live argv confirms xhigh/read-only/plan
for both. These are retained failures, not approvals or successful automatic retries.
No third review was launched merely to obtain an approval.

Codex output hashes are independently checked:
f6d98a6b614eabb6e261df545de520be5c49ad20eeee9742ded3ca0158b2e91c and
26cc452680c203b4a3253ded84deed5843e3ede6986cd1bb76cfe8ec0de261b0.
Installation rests on these supplied-source audits, external code review and the
passing targeted tests. No Grok acceptance or autonomous reviewed promotion is claimed.
Per-role Grok effort/deadline fit remains an operational priority; no defaults changed.

## Startup and final running state

Final normal codex-grok launcher PID 20868, started 2026-09-06T19:46:51.1432189Z. The corrected passive
probe continuously pumps actual CDP driver events and tolerates initial native
navigation before the listener is ready. It waits for Welcome, then explicitly
opens Chat. Static UI observed at 104.447s, automatic Welcome Settings ready at
122.158s, explicit Chat navigation 4.447s, Chat ready at 127.014s after launch.
These are observation timings including the stated navigation; startup remains slow.
This Settings recovery is not a startup-speed optimization.

The preceding installation launch's first probe failed on transient
ERR_CONNECTION_REFUSED. A restarted probe observed static UI 108.543s, automatic
Settings readiness 143.277s and Chat 151.796s, with a monitoring gap; it is not a clean
launch timing. Native fault QA initially only changed the URL hash (no new document),
then needed CDP Page.enable to register document-start injection. Corrected QA explicitly
reloads and enables Page, and removes its exact hook and reloads cleanly in finally.
An initial creative selector used button instead of the actual option role; corrected
selection uses its existing data-focus-key. These are QA corrections, not product bugs.

Final native Chat is dark at 1441x901, no document-width overflow/open dialogs,
composer empty; broker revision 634, zero active leases, processes, activities,
cleanup requirements and provider reservations. A separate single read during two
live CLI processes took 1.034s with zero cleanup requirements; this is not a load benchmark.

## Manual and main-orchestrator creative checks

Actual Install selectors for Whisper and FluidSynth work. Their installation controls
remain disabled for the stated blockers. Screenshots were inspected: large summary
and filter cards push catalog controls below the initial screen; nested scrolling,
technical blocker labels and long confirmation copy remain usability gaps. The
catalog shows 43 entries, 4 installed, 0 ready to review. This is not a completion count.

The restricted authoring capsule's read-only request creative-readiness-tools-20260906-01
returned no tool calls and reported the tools unavailable. This is role-specific,
not evidence that main Rocko lacks the tools. It took 42.921s.

Actual main request main-creative-readiness-20260906-01 completed in 54.960s through
Codex configured-default. It handled the explicitly requested simple reads directly;
this is not a general automatic delegation-policy qualification. Four canonical
mediated_tool.succeeded events and all four result-artifact hashes were verified:
two application.components.read calls, application.components.review_installation,
and application.components.verify_package. Exact operation:
chat-tools-b4bf73ae3890272e49bab189f351dc99. The three model turns are retained.

Whisper is absent with inactive python.media-core, python.accelerated-inference,
python.speech-transcription and non-installable tts.core. Its read-only package
review additionally reports pack.lock_missing for system.media-core and the four
shared Python/service groups. Expensive confirmation is intentionally false; no
acquisition/install was requested. These package-lock errors are not proof that
the separately qualified shared runtime locks do not exist; the lifecycles need
correct composition. Built-in cores also depend on system.media-core, so merely
allowing built_in in a Python-only planner would be insufficient.

SoundFont is installed with verified integrity for 3 files, shared blob/projection
stores, shared-hardlink projection and 0 isolated-copy bytes. This re-verifies the
existing installation; it is not a new download. FluidSynth itself remains blocked
by native qualification/lock and shared Python activation.

Next: managed creative activation across built-in cores/shared Python/native media,
manual and main-orchestrator installation acceptance, remaining library/model tests,
then denser Install/Process views with clear saved-result links. Startup profiling,
Grok review fit, broader TQ/browser/video/user-parameter acceptance and autonomous
promotion remain open. Do not replay any completed author, review or main-chat ID.

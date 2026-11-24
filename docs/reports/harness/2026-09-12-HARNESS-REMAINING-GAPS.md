# Harness remaining gaps

Updated September13: source249 / native197 / guardian171 / routing2.15.0.
[The scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md) is the authoritative issue list.

The user clarified that10/10 requires the complete adapted TQ harness before AR
builds the rest of the app. [The completion gate](2026-09-13-TQ-HARNESS-COMPLETION-GATE.md)
restores explicit donor breadth: profiles/procedures, editable memory/knowledge,
workspace lifecycle and browser/web/tool extensions. Passing coding64/65 alone
does not close those areas. Codex continues direct harness implementation.

Source248/249 improved four core TQ procedures and clarified the native routing
update control.36 backend and21 UI checks passed. Native249 accepted: Ready75.069s
after launch, no page errors, resource/cleanup counts zero, Chat empty. Rocko now
uses routing2.15.0; its idle-session rebind was explicitly verified. No model calls.

A242-01 startup Settings recovery is closed for the verified path. Installed native
acceptance passed without intervention: Ready60.975s, Settings250.6ms, no page errors,
four resource/cleanup counts zero, both CLIs current. Chat/System screenshots checked.

A237-04/05 are partially addressed: graph capacity guards/warnings, verified archive
search and immutable harness-blob reservation accounting are implemented. Global
shared-history lifecycle, cross-authority reference-safe reclamation and aggregate
storage across the rest of the app remain open. Further startup I/O work remains.

RETAINED-RUNTIME-BACKUP / A245-01 remains open: VHD export failed with a Windows
sharing violation; TAR export exceeded600s. There is no completed runtime backup
or operational restore. The incomplete copy was removed after the export clients
exited and an exclusive output lock was verified; failure logs remain. Small
backup validation/staging fixtures passed. Do not substitute those for real recovery.
The historical interpreter crash remains unreproduced; current fault log is empty.

[Source245 repair report](../runtime/2026-09-13-STARTUP-AND-RETAINED-STATE-REPAIRS.md) records
current evidence and limits. Ratings remain8/10 capability and7/10 dependable
unattended operation; full app/four-distro completion has not been certified.

Retained closures: A237-01/03/07 provenance, routine read logging and Python metadata;
A237-02 telemetry rollover within its2GiB/eight-file envelope; A237-06 automatic
current-stable CLI checks/updates every startup. The active telemetry format2 needs
a compatible reader and complete closed-directory backup. Older source237 must
not read it. Artifact quotas require a quota-aware writer; rolling back code alone
must not be treated as preserving the new capacity policy.

[Earlier gap history](../history/2026-09-13-HARNESS-GAPS-HISTORY.md) and
[qualification history](../history/2026-09-13-READINESS-SCORECARD-HISTORY.md) preserve prior
checkpoints and failures. Moving a record to history does not close its issue.

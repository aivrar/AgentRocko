# Typed workflow Run guidance: C565

The existing native-review example now explicitly names typed
`application.orchestrators.run_workflow`, with workflow_id/run_id, after typed
creation. It states that generic management is an exact-approval fallback.
This addresses the observed wrapper choice without weakening cross-task
control, changing authority, altering tool catalogs or raising limits.

The example remains one existing entry, with 968-byte notes. Two API cases
passed; the initial OpenAPI check caught my use of the wrong JSON canonicalizer.
The official package generator corrected that byte-only error, and the failed
case passes on final bytes. No unchanged successful suite was repeated.

Isolated source settings were changed through the existing first-party API from
revision 10 to 11: primary/default worker now uses authorized Grok 4.6 with no
explicit reasoning override and a 180-second call limit. The independent
reviewer stays inexpensive Codex Sol. This avoids blindly repeating unknown
Codex owner failures. Installed settings, credentials and accepted media are
untouched. The source app still has old loaded settings/examples until restart.

Next: source-only restart, then one ordinary request to recover/report the exact
accepted metadata review without rerunning the workflow. Continue creative
qualification; no one-prompt autonomy or finished-operation claim is made here.
The shadow auditor is investigating the bounded diagnostic gap separately.

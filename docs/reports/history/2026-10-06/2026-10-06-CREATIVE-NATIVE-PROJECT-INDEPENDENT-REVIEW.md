# Native project handoff: live qualification C564

The new typed path created `tiny-robot-metadata-review-native-1` from a fresh
native load without external approval. Its native artifact is 17,579 bytes,
SHA-256 `69bfe131a8bd88ff9ad35b476567ef8965ea1a6d35921b4d18c2b740b704950c`.
The user prompt deliberately claimed eleven subtitles; no corrected count was
supplied. Both models independently found ten (four, three, three), excluding
the title and three scene cards. The reviewer approved with both the native
artifact hash and exact worker-output hash.

The saved canonical context reconstructs the complete native record identically
in both role prompts using the real producer. The exported acceptance records
and outputs match this result. Full network request bytes were not separately
retained; this is canonical reconstruction, not a claim to a captured wire dump.
The worker used gpt-6-sol for 16.67 seconds; the reviewer used gpt-5.6-sol for
12.03 seconds. Neither role invoked a tool, changed media or claimed playback.

Assistance and failures matter:
- The operator explicitly updated three idle sessions with exact saved hashes.
- The lead made five successful reads/coordination calls, then its sixth model
  call failed with provider_failed, return code -15 and a 297-byte diagnostic.
  Failure came at about 77.85 seconds, not the 300-second turn deadline. The
  sanitized log records error/turn.failed but no useful cause. No cause is inferred.
- An ordinary continuation chose generic management to start the saved workflow.
  Its approval gate correctly paused. Operator UI helpers first used the wrong
  label, then missed the enabled approval window. The expired buttons were
  disabled. The operator cancelled that turn and used the manual control to
  start this exact workflow. No duplicate was created and no approval accepted.
- The workflow finished accepted and the UI shows its team result. The automatic
  owner callback then had another provider failure, so a natural final report
  is not qualified. This is assisted metadata qualification, not one-prompt
  production autonomy, independent perception, listening or skill activation.

The delta export now includes the actual round operation streams and the
original-request artifact referenced inside their canonical context. Export
helper errors (bytes serialization, text mistaken for JSON, shape assumptions
and prefix parsing) are retained in the packet. They did not change app state
or require new model work. This overhead was my own, not a shadow-auditor defect.

The shadow auditor confirmed C563's bounded authority/legacy protections and
exact rebinds. Its useful collector and assistance wording corrections are
recorded. The read message was archived unchanged with its hash. No new tests
were needed for this evidence-only receipt; C563 source fingerprints remain
unchanged. Accepted render, project revision and creative jobs are unchanged.

Next: make the existing example name typed Run explicitly, inspect the provider
failure diagnostics without logging secrets, and use the other authorized CLI
for a fresh owner report if needed. Continue remaining perception/listening,
held-out reuse and representative creative gates. No package build or activation.

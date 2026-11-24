# C1166: public repair pages sized against the working turn

Fixed the two C1165 repair-context boundaries without raising context, reply ceilings, time or tool limits. No model, server, browser, network, build or installed app ran in this slice.

## Exact replay before editing

Reconstructed both real repair bases with SHA-256 a7faa11f... (Hermes) and 1deb60bb... (Pi), exactly matching saved context policies. The saved reviewer cited the reconstructed public-source bundle hashes. This preserved the original request identity, not merely similar synthetic prompts.

Hermes's bare request consumed an estimated 15,208 tokens including reply; Pi's 16,091, both under 16,384. Therefore the old paging trigger kept all evidence inline. Actual mandatory schemas and the host note left only 36,239 message bytes even with the existing 2,048-token reply floor. Hermes's base alone was 35,598 bytes; its next smallest valid projection required 36,427, too large. Pi's base was 38,247, already too large. The real runner reproduces Pi's initial refusal and Hermes's exact first native request (reply 2,261). Hermes's later minimum-projection failure is a distinct stage, not an initial failure.

## Small change

New public-repair runs save paging policy 2. They calculate available message space through the existing real envelope budget, including the host note and required schemas. Inline evidence is retained when it also leaves room for one of its saved page bodies. Otherwise existing exact source-page references replace large bodies; the existing reader retrieves them without refetching. Required task instructions, own prior output, reviewer findings, source hashes and completeness metadata stay present.

Saved paging policy 1 keeps its original decision and request bytes. No context version, routing policy, tool schema, public API, authority or retry behavior changed. Large contexts retain inline sources. Existing per-turn checks and bounded reader allocation remain in force; this is not a promise that arbitrary future traffic always fits.

## Verification and self-audit

- Both regression cases fail on old code. Their new runner paths read an exact saved source and finish within 16K without HTTP.
- 57 distinct cases pass on final relevant bytes: 52 existing related cases in the initial run; all five new cases after correcting two test-only assertions. The initial run was 55 passed/2 failed because those assertions searched unescaped text inside JSON. No product code changed afterward. Logs and source pins are retained; this is not claimed as one all-green 57-case invocation.
- New tests cover tight initial/working budgets, exact page use, result replay, interrupted old paging policy, unchanged old failure behavior and a 131K route retaining inline evidence. Existing tests cover malformed saved policy, exact-source scope, interrupted page reads, reader allocation and research selection/recovery.
- Offline real-base replay pages two Hermes bodies and three Pi bodies. Every original field and source byte reconstructs exactly. The first requests estimate 11,806 and 10,880 tokens; each individual full saved-page exchange also fits (maximum 14,936), with the original 2,800 reply ceiling. This uses the saved Hermes first host cue and equal-width receipt hashes, not a cumulative model transcript or live-success claim.
- All unchanged line endings preserved. No old evidence or runtime state rewritten. No model-quality or rating increase claimed.

Next: one fresh visible UI qualification on this changed source. Keep the same declared operator URLs, profile and provider timeout. Observe accepted completion or the exact next failure; do not repeat unchanged failures or rescue silently.

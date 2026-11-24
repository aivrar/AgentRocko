# C1014: local public-source research completed

The known-source research gap is closed for this bounded qualification. One
ordinary UI message supplied the official Python copy documentation URL and asked
for three bullets, a local research worker and independent review. Sol 6.1 created
and ran the workflow, native dense Qwen 27B read the page once and answered, Grok
approved the exact output, and Sol delivered the final three bullets automatically.
There were no follow-up prompts, manual approvals, search calls, operator answers,
or model-output edits. One of eight authorized public actions was used.

## Source change and authority

- New `web.read_page` reads a known public HTTP(S) URL using AR's governed browser
  runtime in a fresh owned session. It inherits public DNS/redirect/subrequest
  checks and resource ownership. It does not expose shared sessions, login,
  private origins, arbitrary browser actions, or downloads.
- Results contain at most 8,000 UTF-8 bytes per page, offsets, explicit truncation,
  and separate returned-text and extracted-source hashes. Paging does not claim a
  truncated HTML extraction is complete. Every page is another counted action.
- New execution grants (38) require the existing explicit public-research opt-in;
  page reads and searches share the original action limit, expiry and revocation.
  Older grants cannot automatically authorize the reader. Count exhaustion has
  the existing no-effect terminal receipt; revocation and expiry still refuse.
- Routing 2.88 / discovery 66 adds the reader and task guidance. Earlier catalogs
  exclude it before backend result wrapping, preserving old result catalog hashes
  as well as tool definitions. No saved session or failed result is rewritten.
- The opt-in UI now mentions public-page requests leaving the device.

## Qualification and costs

Evidence packet: `artifacts/maintenance/harness-public-pages-20261012/`.

| Measurement | Result |
|---|---:|
| Request to delivered final, warm | 351.147 s |
| Managed cold plan / load | 228.66 s / 222.81 s |
| Sol 6.1 calls / model time | 10 / 211.389 s |
| Local Qwen calls / model time | 2 / 51.989 s |
| Grok direct review calls / model time | 1 / 54.357 s |
| Public page tool elapsed | 21.079 s |
| Public actions used / allowed | 1 / 8 |

The full extracted page was 6,199 characters and was not truncated. All three
verbatim excerpts, the source hashes, invocation hash, result artifact ID and
terminal event hash in Qwen's answer match the actual host record. The final
answer matches the frozen acceptance criteria. Both owner turns used the correct
24-turn profile, closing C1013's live-profile qualification gap for this request.

Reported token totals: Sol 536,470; Qwen 9,694; Grok 22,701. These are provider
usage counters including repeated context, not a bill or cache-hit measurement.
The direct Grok call is included without double-counting the local mediated run's
aggregate record. This task is correct but remains slow; lead coordination is the
largest measured model-time component.

Grok independently evaluated the exact worker output and its supplied quotations.
It did **not** fetch the source or receive host-injected source text. The offline
qualification verified those quotations against the actual source receipt. This
is a narrow factual pass, not proof against a worker forging its evidence. The
next inspection should use existing read-only evidence mechanisms where possible.

## Verification and visible UI

132 targeted Python cases pass on the final production code: 129 in the final
focused run and three restored historical-policy cases rerun afterward. The first
run found a stale machine-readable routing version, now corrected. I also
temporarily changed three assertions explicitly testing policy 2.86 as though
they tested the current policy; those changes were restored, and the file is
byte-identical to its preimage. Earlier overlapping runs are not added to totals.
70 targeted UI cases pass. No full suite or app build was run.

The self-audit compares the saved original built-in factory against current code
with all capabilities explicitly available: 130 catalogs across versions 1–65,
19,442 definitions, all exact. Backend-result catalog preservation is also tested.
Unchanged source lines preserve their endings; `pyproject.toml` is unchanged.

The visible source UI showed the request and background acknowledgement. The final
was automatically present in the transcript and DOM, but its screenshot retained
the earlier scroll position. Reopening the same agent brought the final text into
view without a model prompt. Do not claim automatic final-message scrolling was
qualified. Source links are deliberately literal in the current Markdown subset.

An adapted setup helper reused an old grant command ID; AR refused the mismatched
retry before any model call. A new unique grant completed setup, and routing was
checked current. One operator UI action used the wrong role for “Open by ID” and
did nothing; the observed generic role worked. These are setup mistakes, not app
defects. Qualification helper field-name mistakes were corrected offline; saved
events were untouched.

The incremental export preserves all 5,935 prior events, validates all hash chains,
and adds 151 events and 39 verified blobs with no unresolved artifact references.
The resource sample showed roughly 29 GiB available RAM and 9% CPU; it is a sample,
not a peak-performance benchmark.

## Scope and next work

No full app distribution build, install, activation or installed/native acceptance.
The source UI, owned browser and managed local model remain available for the
continuing harness operation at this checkpoint; no cleanup claim is made here.

Next: strengthen the reviewer's access to actual source receipts, assess measured
coordination overhead, and keep smaller-worker reliability/useful learning on the
broader roadmap. Do not repeat the refusing searches, inflate limits, manufacture
a learning candidate, or treat this one supplied-URL pass as universal research
autonomy. Shadow-auditor requests and exact source snapshots are in the packet.

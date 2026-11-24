# C472: narration and subtitles checked through the Speech UI

The three existing Observatory Story narration artifacts were transcribed in the
visible source app with Whisper base, English, word timestamps, and no source-text
hint. All three operations finished and saved verified Media transcripts. No new
speech, picture, music or video was generated.

Across 32 expected words, one spelling substitution remains: Whisper writes
"It's yellow dome" where the script says "Its yellow dome". Case/punctuation
normalization retains that apostrophe for word-error scoring: WER is 3.125%,
within the plan's existing <=5% criterion. The homophone does not establish a
spoken-word defect and is not a reason to regenerate narration. It is explicitly
retained in the evidence rather than claiming perfect literal recognition.

All eleven revision-6 subtitle cues preserve the expected word sequence. Their
start/end boundaries differ from the independent word-timestamp estimates by at
most 200 ms. One zero-duration Whisper word is disclosed. Timestamps are ASR
estimates, not exact acoustic ground truth; human listening/prosody is not
certified. C470's reading-speed and unchanged-audio checks were not repeated.

This is operator-driven UI qualification, not Rocko-model autonomy. Inputs and
transcription controls were selected by the operator. The transcript artifacts
were read only after their IDs appeared in the UI, with content verification
and exact parent-audio checks. The final screenshot shows the actual ready result.

## Self-review and limits

Self-review checked the fixed revision-6 project, all three transcript hashes and
parents, normalized text, ordered bounded word times, each subtitle's matched
words and both boundaries, and the saved UI state. There is no production code
change, so no unchanged unit suites were rerun. Two observation mistakes are
retained: an initial wrong tab role was refused, and an unnecessary second detail
toggle closed an already-open result. Neither resubmitted a transcription.

The user-directed visual draft remains unchanged. The earlier prompt check found
no positive/negative wiring conflict; prompt specificity may contribute to its
style, but that is not a proven cause. There is no new image experiment.

Source and the owned visible browser remain running for the next creative block.
This packet contains copied fixed UI evidence, not active logs/databases. No app
build, install, activation, model download, paid media service or Astra call took
place. The installed app, guardian and unrelated Omni runtime are untouched.

Evidence: `artifacts/maintenance/creative-narration-asr-20261004/manifest.json`.
Read `qualification.json`, the three transcript/manifest pairs, `scope.json`,
`baseline-project.json` and `ui-evidence/`. One-time scripts must not be rerun.
The wider creative operation remains active: weighted generation, resource
placement, autonomous production/reviewer loops and skill reuse are still open.

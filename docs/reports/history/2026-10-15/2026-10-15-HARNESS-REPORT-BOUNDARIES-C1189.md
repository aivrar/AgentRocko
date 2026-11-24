# C1189: saved-output diagnosis, without another model attempt

C1188's remaining length rejection does not establish a new AR code defect. The exact 400-word assignment remained present in all 13 local inputs. The initial 1,990-word answer had the complete, exact 8,952-byte template. The repair instead read exact targeted passages covering every disputed line and the complete provenance README. It corrected the substance but returned 460 words, using 2,008 completion tokens of an actual 2,980-token allowance. It was not cut off by that allowance. The correct 188-word parent answer does not retroactively accept the worker report.

Evidence: `artifacts/maintenance/harness-report-boundary-diagnosis-20261015/diagnosis.json`. This is a saved-data check, not a new model, UI or test-suite run. The first analysis helper incorrectly assumed the repair reread the whole template; its assertion stopped. Inspection showed appropriate targeted reads instead. The helper now verifies those exact page bytes and disputed line coverage. No source or sealed C1188 file was changed.

## Literal marker uncertainty

The AR nonstream response decoder takes `message.content` as supplied and does not substitute thinking markers. The installed llama.cpp revision's parser uses decoded thinking delimiters. An upstream issue describes ambiguity when literal source text contains those delimiters, including a maintainer's qualification that token identity is not a complete solution. This is relevant to a task analyzing a chat template, but C1188 lacks generated-token identities and a raw pre-parser response: causation remains unproved. [Pinned parser](https://raw.githubusercontent.com/ggml-org/llama.cpp/d81235049/common/parsers/qwen3-coder.cpp), [upstream discussion](https://github.com/ggml-org/llama.cpp/issues/28679).

Do not strip literal source text, disguise task failure as success, raise context/token limits, or add a retry loop from this evidence. The complete source was available when the first bad report was produced; the repair had the specific evidence needed. The rejected output remains in history. No further identical trial is justified.

## Follow-through

Native controls remain an explicit, qualified option rather than a special Qwen code path. The practical remaining questions are task sizing, useful acceptance per unit time and whether reusable procedures help distinct work. A procedure must be evaluated separately from its development examples and remain inactive without demonstrated benefit. Existing learning infrastructure and earlier comparisons should be checked before designing a small controlled trial; do not infer benefit from a newly written skill or from successful publication. Broader ratings remain unchanged.

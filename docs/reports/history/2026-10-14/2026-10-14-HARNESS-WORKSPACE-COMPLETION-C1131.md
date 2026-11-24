# C1131: distinguish a worker report from an unexecuted tool request

New workspace-edit worker runs reject a final response consisting entirely of closed tool-call markup for a known host tool or the archive reader. They report `invalid_tool_protocol`, preserve the exact response and all preceding file/test evidence, and do not create a completion artifact from it. No text is interpreted as an executable call and no extra retry, turn or grant is added.

The rule is saved in the run before execution. Older workspace runs retain their original behavior. Other roles can still return raw syntax for documentation. Ordinary completion reports, honest limitations, fenced examples and prose containing examples remain valid. The existing public-research guard is unchanged. This narrow check is not general semantic verification of an answer.

26 targeted cases pass on final source: workspace completion/restart/evidence retention and the related research protocol boundary. Five meaningful refusal cases fail on the preceding source. A fixture initially omitted the required empty `required` schema list; that setup-only failure was corrected before the before/after comparison. No model, application build or browser was run for this change.

This closes the source gap found in C1128, where good code and matching tests coexisted with a worker's raw XML final text. It does not undo those saved edits, classify the historical accepted record differently, or prove that a new local model run will finish efficiently. A new failure can remain blocked for normal recovery or inspection; the guard does not fabricate a successful explanation or silently repeat implementation.

Evidence: `artifacts/maintenance/harness-workspace-completion-20261014/manifest.json`. Broader operation continues with one UI qualification of the combined evidence/budget/completion changes, followed by remaining planning and useful-learning work. Ratings remain unchanged.

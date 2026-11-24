# C790: keep MiniCPM's small quantizer concrete during meta loading

The first actual MiniCPM2.6/bf16 load failed before checkpoint loading: its legacy GroupedResidualFSQ constructor builds scalar levels/codebooks then calls item(), but Transformers5.15.1 constructs the model under torch.device(meta). Exact log retained; no OOM or corrupted weights were observed. That worker's stop was requested through the UI; ongoing packet records cleanup separately.

Only the GroupedResidualFSQ constructor is scoped to CPU during MiniCPM AutoModel.from_pretrained. Its original class constructor is restored on normal return or exception before the existing serialized loader releases ownership. All other model modules retain meta initialization and the same bounded device map, precision and CPU-offload choices. No global torch factory override, package downgrade, model source/weight mutation or whole-model CPU materialization.

A real installed-library probe on torch2.13.0+cu130/Transformers5.15.1 reproduces the original failure without weights or CUDA. Through the exact final source helper, the quantizer's parameters/nonpersistent buffers are concrete CPU tensors totaling38,608bytes; neighboring linear modules remain meta. Both success and failure restore the constructor. CUDA stays uninitialized. This proves the initialization boundary only; a full weighted load and speech/chat quality remain the next native gate.

Final13focused tests pass (3scoped-context cases,6loader-placement cases,4transfer checks), with Ruff clean. The exact native worker transfer checksum is refreshed; unchanged lines preserve bytes. Existing loader stand-ins now explicitly stub the compatibility context while retaining all device-map/memory assertions. An operator script initially assumed CRLF in the LF fixture and stopped before that fixture/manifest edit; resulting9pass/4fixture-checksum failures are kept, then corrected byte-aware and13passed. Edit helpers now validate all replacements before mutating any destination and subsequent tests are gated on command success.

No app build, activation, download, model inference, dependency change or routing/grant expansion. The source app remains C789; a fresh isolated worker imports this current C790file without restarting the app. Full creative queue continues.

Evidence: artifacts/maintenance/creative-minicpm-quantizer-init-20261008/manifest.json.


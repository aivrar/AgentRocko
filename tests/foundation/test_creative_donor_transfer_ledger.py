"""The creative donor transfer ledger must remain code-addressable and honest."""

from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_creative_donor_transfer_ledger_has_unique_features_and_real_ar_paths():
    ledger = json.loads(
        (ROOT / "config/product/creative-donor-transfer.json").read_text(
            encoding="utf-8"
        )
    )
    statuses = set(ledger["status_vocabulary"])
    assert statuses == {"working", "bound", "preserved-unbound", "missing"}
    features = ledger["features"]
    identities = [(item["domain"], item["feature"]) for item in features]
    assert len(identities) == len(set(identities))
    assert {item["domain"] for item in features} == {"tts", "omni", "comfyui", "vme"}
    assert all(item["status"] in statuses for item in features)
    assert all(item["note"] for item in features)
    for item in features:
        for source in item["donor_paths"]:
            if source.startswith("config/product/donor-source/"):
                assert (ROOT / source).is_file(), (
                    item["domain"],
                    item["feature"],
                    source,
                )
        for relative in item["ar_paths"]:
            assert (ROOT / relative).exists(), (
                item["domain"],
                item["feature"],
                relative,
            )

    indexed = {identity: item for identity, item in zip(identities, features)}
    assert indexed[("vme", "project-to-ffmpeg-render-execution")]["status"] == "bound"
    render_contract = indexed[
        ("vme", "render-contract-transitions-effects-keyframes-and-ffmpeg-compiler")
    ]
    assert render_contract["status"] == "bound"
    assert "existing static blur, grain, sharpen, cinematic, and scanlines effects" in (
        render_contract["note"]
    )
    assert "ordered track-before-clip application" in render_contract["note"]
    assert "missing-noise default strength * 10" in render_contract["note"]
    assert "explicit noise may emit at strength 0" in render_contract["note"]
    assert "blend_opacity scales and rounds it again" in render_contract["note"]
    assert "fixed t-then-u order" in render_contract["note"]
    assert "both false falling back to u" in render_contract["note"]
    assert "entering fixed noise grammar only when positive" in (
        render_contract["note"]
    )
    assert "Caller flags, enable expressions, beat/keyframe fields" in (
        render_contract["note"]
    )
    assert "Omitted sharpness uses strength clamped to 0.1..3" in (
        render_contract["note"]
    )
    assert "explicitly present invalid/nonfinite sharpness defaults to 1" in (
        render_contract["note"]
    )
    assert "clamps/rounds into odd 3..11" in render_contract["note"]
    assert "Threshold above 0.001 attenuates sharpness" in render_contract["note"]
    assert "chroma by 1 - 0.70 * threshold" in render_contract["note"]
    assert "fixed three-decimal unsharp emission" in render_contract["note"]
    assert "strength 0 remains active" in render_contract["note"]
    assert "omitted-field strength formulas for contrast, saturation, and brightness" in (
        render_contract["note"]
    )
    assert "invalid/nonfinite fields use declared defaults 1.16, 0.86, and -0.025" in (
        render_contract["note"]
    )
    assert "valid overrides are not strength-scaled" in render_contract["note"]
    assert "Strength 0 emits a neutral grade" in render_contract["note"]
    assert "orders contrast, saturation, and brightness at three decimals" in (
        render_contract["note"]
    )
    assert "eq=contrast=1.400:saturation=0.750:brightness=-0.080" in (
        render_contract["note"]
    )
    assert "Static film_warm and film_cool now preserve" in (
        render_contract["note"]
    )
    assert "omitted/invalid opacity default clamp(strength * 0.16, 0, 0.35)" in (
        render_contract["note"]
    )
    assert "explicit opacity may emit at strength 0" in render_contract["note"]
    assert "Spacing and thickness clamp/round to 2..24 and 1..6" in (
        render_contract["note"]
    )
    assert "zero opacity is inert" in render_contract["note"]
    assert "compiler-owned GEQ frame time T with floor-based wrapping" in (
        render_contract["note"]
    )
    assert "Static zero-speed lines retain drawgrid" in render_contract["note"]
    assert "same frame-time gate for shading and RGB split" in (
        render_contract["note"]
    )
    assert "Radius defaults to 5, clamps to 0..32" in render_contract["note"]
    assert "strength-scales, rounds, and clamps to 0..32" in render_contract["note"]
    assert "zero effective radius is inert" in render_contract["note"]
    assert "Passes default to 1 and clamp/round to 1..3" in render_contract["note"]
    assert "Invalid modes fall back to fixed boxblur" in render_contract["note"]
    assert "Gaussian uses fixed three-decimal gblur" in render_contract["note"]
    assert "directional uses fixed three-decimal dblur" in render_contract["note"]
    assert "Zoom/radial are donor dblur aliases" in render_contract["note"]
    assert "center offsets beyond 0.001 derive a normalized atan2 angle" in (
        render_contract["note"]
    )
    assert "passes are ignored for these dblur modes" in render_contract["note"]
    assert "separate zoom_blur" in render_contract["note"]
    assert "static vignette fine controls" in render_contract["note"]
    assert "centers to 0.5/0..1" in render_contract["note"]
    assert "intensity to 1/0..2" in render_contract["note"]
    assert "Dark/spotlight/light map to forward/forward/backward" in (
        render_contract["note"]
    )
    assert "omitted angle uses the donor strength/intensity formula" in (
        render_contract["note"]
    )
    assert "present invalid/nonfinite angle defaults to 0.8" in (
        render_contract["note"]
    )
    assert "valid overrides stay unscaled" in render_contract["note"]
    assert "Color mix defaults/clamps to 0/0..1 independently of strength" in (
        render_contract["note"]
    )
    assert "strength 0 may emit exact-hex/black-fallback HSL colorize alone" in (
        render_contract["note"]
    )
    assert "Both inactive gates emit nothing" in render_contract["note"]
    assert "static saturate parity" in render_contract["note"]
    assert "Static saturate: omitted uses 1+strength" in render_contract["note"]
    assert "present invalid/nonfinite uses 2" in render_contract["note"]
    assert "valid 0..4 overrides stay unscaled" in render_contract["note"]
    assert "strength 0 still emits fixed three-decimal grammar" in (
        render_contract["note"]
    )
    assert "Temperature: omitted shift=strength-1" in render_contract["note"]
    assert "invalids=0" in render_contract["note"]
    assert "-1..1 unscaled" in render_contract["note"]
    assert "3dp" in render_contract["note"]
    assert "Static brightness_contrast" in render_contract["note"]
    assert (
        "omitted fields use 0.18*(strength-1) and "
        "max(0.1,1+0.45*(strength-1))"
    ) in render_contract["note"]
    assert "invalids use 0/1" in render_contract["note"]
    assert "valid bounds stay unscaled" in render_contract["note"]
    assert "fixed 3dp" in render_contract["note"]
    assert "Chromatic static parity" in render_contract["note"]
    assert "round(offset*strength) capped 64" in render_contract["note"]
    assert "fixed integer RGBA rgbashift" in render_contract["note"]
    assert "wrap >=0.5" in render_contract["note"]
    assert "compiler-owned jitter" in render_contract["note"]
    assert "GEQ/keyframe/beat excluded" in render_contract["note"]
    assert "Matte parity" in render_contract["note"]
    assert "omitted C/S/B=1-.10*strength/1-.08*strength/.04*strength" in (
        render_contract["note"]
    )
    assert "invalids=.9/.92/.04" in render_contract["note"]
    assert "valid bounds unscaled" in render_contract["note"]
    assert "strength0 neutral" in render_contract["note"]
    assert "fixed 3dp eq" in render_contract["note"]
    pixelate = indexed[("vme", "static-pixelate-effect")]
    assert pixelate["status"] == "bound"
    assert set(pixelate["donor_paths"]) == {
        "config/product/donor-source/vme-backend/bridge_project.py",
        "config/product/donor-source/vme-backend/bridge_tools.py",
    }
    assert "static pixelate effect" in pixelate["note"]
    assert "1 + round((pixel_size - 1) * strength * mix)" in pixelate["note"]
    assert "Only avg, min, and max" in pixelate["note"]
    assert "caller expressions never enter the filter" in pixelate["note"]
    assert "at or below 0.001" in pixelate["note"]
    posterize = indexed[("vme", "static-posterize-effect")]
    assert posterize["status"] == "bound"
    assert set(posterize["donor_paths"]) == {
        "config/product/donor-source/vme-backend/bridge_project.py",
        "config/product/donor-source/vme-backend/bridge_tools.py",
    }
    assert "ordered static clip/track posterize effect" in posterize["note"]
    assert "either value at or below 0.001 is inert" in posterize["note"]
    assert "default to 32 and clamp/round to 2..256" in posterize["note"]
    assert (
        "max(2, min(256, round(256 - (256 - requested) * strength * mix)))"
        in posterize["note"]
    )
    assert "clamp/round to 1..8" in posterize["note"]
    assert "clamp/round to 0..999999" in posterize["note"]
    assert "luma emits hue=s=0 before fixed compiler-owned elbg grammar" in (
        posterize["note"]
    )
    assert "Caller expressions never enter the filter" in posterize["note"]
    assert "No beat/keyframe/dynamic effect" in posterize["note"]
    edge_detect = indexed[("vme", "static-edge-detect-effect")]
    assert edge_detect["status"] == "bound"
    assert set(edge_detect["donor_paths"]) == {
        "config/product/donor-source/vme-backend/bridge_project.py",
        "config/product/donor-source/vme-backend/bridge_tools.py",
    }
    assert "ordered static clip/track edge_detect effect" in edge_detect["note"]
    assert "inert at or below 0.01" in edge_detect["note"]
    assert "clamp(0.04 + strength * 0.04, 0.01, 0.30)" in edge_detect["note"]
    assert "clamp(0.18 + strength * 0.12, 0.05, 0.80)" in edge_detect["note"]
    assert "high is raised to low" in edge_detect["note"]
    assert "wires, color, and canny" in edge_detect["note"]
    assert "color maps to fixed FFmpeg colormix" in edge_detect["note"]
    assert "below 0.999 append the donor's exact bounded post-edge eq" in (
        edge_detect["note"]
    )
    assert "Caller expressions never enter thresholds, mode, mix" in edge_detect["note"]
    assert "No beat/keyframe/dynamic effect" in edge_detect["note"]
    emboss = indexed[("vme", "static-emboss-effect")]
    assert emboss["status"] == "bound"
    assert set(emboss["donor_paths"]) == {
        "config/product/donor-source/vme-backend/bridge_project.py",
        "config/product/donor-source/vme-backend/bridge_tools.py",
    }
    assert "ordered static clip/track emboss effect" in emboss["note"]
    assert "inert at or below 0.01" in emboss["note"]
    assert "Low threshold defaults to 0.08 and clamps to 0.01..0.5" in emboss["note"]
    assert "high defaults to 0.36 and clamps to 0.05..1" in emboss["note"]
    assert "Contrast defaults to 1.12 and clamps to 0.1..3" in emboss["note"]
    assert "mix defaults to 1 and clamps to 0..1" in emboss["note"]
    assert "invalid or missing values fall back to color" in emboss["note"]
    assert "eq contrast * max(0.1, mix)" in emboss["note"]
    assert "does not claim directional-convolution emboss" in emboss["note"]
    assert "Caller expressions never enter thresholds, contrast, mix, mode" in (
        emboss["note"]
    )
    glow = indexed[("vme", "static-glow-effect")]
    assert glow["status"] == "bound"
    assert set(glow["donor_paths"]) == {
        "config/product/donor-source/vme-backend/bridge_project.py",
        "config/product/donor-source/vme-backend/bridge_tools.py",
    }
    assert "ordered static clip/track glow effect" in glow["note"]
    assert "inert at or below 0.001" in glow["note"]
    assert "Radius defaults to 10, clamps to 0..32" in glow["note"]
    assert "sigma radius * 0.45 with two steps" in glow["note"]
    assert "Intensity defaults to 0.65, clamps to 0..2" in glow["note"]
    assert "fixed bounded brightness, contrast, and saturation" in glow["note"]
    assert "Color mix defaults to 0, clamps to 0..1" in glow["note"]
    assert "accepts only exact #RRGGBB, falls back to white" in glow["note"]
    assert "donor-exact HSL values" in glow["note"]
    assert "All inactive gates emit nothing" in glow["note"]
    assert "Caller enable, expression, keyframe, beat, and preset fields" in (
        glow["note"]
    )
    lens_distortion = indexed[("vme", "static-lens-distortion-effect")]
    assert lens_distortion["status"] == "bound"
    assert set(lens_distortion["donor_paths"]) == {
        "config/product/donor-source/vme-backend/bridge_project.py",
        "config/product/donor-source/vme-backend/bridge_tools.py",
    }
    assert "ordered static clip/track lens_distortion effect" in (
        lens_distortion["note"]
    )
    assert "inert at or below 0.001" in lens_distortion["note"]
    assert "Distortion defaults to 0.25, clamps to 0..1" in lens_distortion["note"]
    assert "edge_stretch defaults to 0, clamps to -1..1" in (
        lens_distortion["note"]
    )
    assert "at or below 0.001 and absolute effective edge stretch" in (
        lens_distortion["note"]
    )
    assert "barrel and pincushion" in lens_distortion["note"]
    assert "falls back to barrel with their exact -1/+1 signs" in (
        lens_distortion["note"]
    )
    assert "K1 is clamp(sign * amount * 0.65, -1, 1)" in lens_distortion["note"]
    assert "K2 is clamp(sign * edge * 0.35, -1, 1)" in lens_distortion["note"]
    assert "i=bilinear:fc=black@0" in lens_distortion["note"]
    assert "Caller interpolation, beat, keyframe, preset, and custom-fill" in (
        lens_distortion["note"]
    )
    mirror = indexed[("vme", "static-mirror-effect")]
    assert mirror["status"] == "bound"
    assert set(mirror["donor_paths"]) == {
        "config/product/donor-source/vme-backend/bridge_project.py",
        "config/product/donor-source/vme-backend/bridge_tools.py",
    }
    assert "ordered static clip/track mirror effect" in mirror["note"]
    assert "inert at or below 0.001" in mirror["note"]
    assert "strength only gates emission" in mirror["note"]
    assert "horizontal, vertical, and quadrant modes" in mirror["note"]
    assert "missing mode falls back to horizontal" in mirror["note"]
    assert "Split center defaults to 0.5 and clamps to 0..1" in mirror["note"]
    assert "fixed format=rgba plus per-channel GEQ" in mirror["note"]
    assert "horizontal mirrors X, vertical mirrors Y" in mirror["note"]
    assert "Caller coordinate/channel expressions, beat, keyframe, and preset" in (
        mirror["note"]
    )
    key_color = indexed[("vme", "qualified-static-transparent-key-color-effect")]
    assert key_color["status"] == "bound"
    assert set(key_color["donor_paths"]) == {
        "config/product/donor-source/vme-backend/bridge_project.py",
        "config/product/donor-source/vme-backend/bridge_tools.py",
    }
    assert "transparent, invert, matte and inverse_matte" in key_color["note"]
    assert "bounded dominant-key-channel spill suppression" in key_color["note"]
    assert "final enabled effect" in key_color["note"]
    assert "all six clip blend modes are supported in source" in key_color["note"]
    assert "subject-color fade endpoints preserve the keyed alpha" in key_color["note"]
    assert "opacity/position clip keyframes and beat targets are qualified" in key_color["note"]
    assert "key-color paired transitions remain unverified" in key_color["note"]
    assert indexed[("omni", "unified-load-unload-cancel-controls")]["status"] == "bound"
    wav_shape = indexed[("omni", "generic-wav-output-shape-import")]
    assert wav_shape["status"] == "bound"
    assert "duration_seconds" in wav_shape["note"]
    assert "Invalid or unsupported WAVE headers" in wav_shape["note"]
    assert "no path probe" in wav_shape["note"]
    ranked = indexed[("omni", "audio-lab-cas-native-ranked-generation")]
    assert ranked["status"] == "bound"
    assert "without restoring the donor gateway" in ranked["note"]
    assert "bounded exclusive per-worker session" in ranked["note"]
    assert "one to sixteen serial existing generate calls" in ranked["note"]
    assert "load, unload, and invocation remain serialized" in ranked["note"]
    assert "abort and process stop stay independently callable" in ranked["note"]
    assert "immediate single-WAV CAS import" in ranked["note"]
    assert "exact replay never reruns reserved or indeterminate work" in (
        ranked["note"]
    )
    assert "no prompt, private error, path, base64, URL" in ranked["note"]
    assert {
        "src/agent_rocko/omni_application_services.py",
        "src/agent_rocko/omni_generic_generation.py",
        "src/agent_rocko/omni_private_worker.py",
    } <= set(ranked["ar_paths"])
    png_shape = indexed[("comfyui", "comfy-png-output-shape-import")]
    assert png_shape["status"] == "bound"
    assert "33-byte PNG signature/IHDR" in png_shape["note"]
    assert "alpha-channel presence" in png_shape["note"]
    assert "at-most-256" in png_shape["note"]
    assert "exact size and SHA-256" in png_shape["note"]
    assert "no IDAT decode" in png_shape["note"]
    assert "src/agent_rocko/product_artifacts.py" in png_shape["ar_paths"]
    png_input = indexed[("comfyui", "cas-native-png-input-staging")]
    assert png_input["status"] == "bound"
    assert set(png_input["donor_paths"]) == {
        "E:/linux/template/app/apps/Omni_Studio/server/proxy.py",
        "E:/linux/template/app/apps/Omni_Studio/server/routers/comfy.py",
    }
    assert "optional path-free input_artifacts array" in png_input["note"]
    assert "only LoadImage.image" in png_input["note"]
    assert "Pins exist before atomic streaming" in png_input["note"]
    assert "Exact replay neither stages nor submits twice" in png_input["note"]
    assert "ambiguous submit retains them for recovery" in png_input["note"]
    assert "no private path is returned" in png_input["note"]
    assert "parallel lifecycle authority" in png_input["note"]
    assert {
        "src/agent_rocko/comfy_private_supervisor.py",
        "src/agent_rocko/comfy_workflow_runtime.py",
        "src/agent_rocko/product_artifacts.py",
    } <= set(png_input["ar_paths"])
    assert indexed[("comfyui", "omni-bridge-custom-node-payload")]["status"] == (
        "bound"
    )
    assert indexed[("tts", "global-h2-job-admission-and-lifecycle")]["status"] == (
        "bound"
    )
    planning = indexed[("tts", "model-aware-static-synthesis-planning")]
    assert planning["status"] == "bound"
    assert "catalog version 1.5.1" in planning["note"]
    assert "46 safe fields" in planning["note"]
    assert "audio_profiles modules are compatibility exports" in planning["note"]
    assert "nine editable profile defaults" in planning["note"]
    assert "read-only sample_rate" in planning["note"]
    projects = indexed[("tts", "path-free-named-project-output-grouping")]
    assert projects["status"] == "bound"
    assert "project_name and optional output_stem" in projects["note"]
    assert "private PROJECTS_OUTPUT root" in projects["note"]
    assert "AR operations and CAS artifacts remain authoritative" in projects["note"]
    assert "dry-run is filesystem-free" in projects["note"]
    assert "VibeVoice CAS references" in projects["note"]
    assert "Bark-private history_reset_every" in planning["note"]
    assert "ten safe donor text examples" in planning["note"]
    assert "five validated default voice identifiers" in planning["note"]
    assert "donor free-form notes" in planning["note"]
    vibevoice = indexed[("tts", "ordered-vibevoice-cas-reference-seam")]
    assert vibevoice["status"] == "bound"
    assert "one-to-four CAS-backed speaker references" in vibevoice["note"]
    assert "lost committed 202" in vibevoice["note"]
    voice_transcription = indexed[
        ("tts", "saved-voice-transcription-through-shared-ingress")
    ]
    assert voice_transcription["status"] == "bound"
    assert "existing tts.manage authority" in voice_transcription["note"]
    assert "exactly replay-fenced" in voice_transcription["note"]
    assert "optional Whisper qualification" in voice_transcription["note"]
    assert indexed[("comfyui", "per-workflow-h2-admission")]["status"] == "bound"
    catalog_search = indexed[("comfyui", "saved-api-workflow-catalog-search")]
    assert catalog_search["status"] == "bound"
    assert "read-only catalog_search" in catalog_search["note"]
    assert "saved AR API-format workflow graphs" in catalog_search["note"]
    assert "case-insensitive query and all-of tags" in catalog_search["note"]
    assert "16 MiB of graph bytes" in catalog_search["note"]
    assert "never raw graphs, snippets, paths, Note text, or secrets" in (
        catalog_search["note"]
    )
    assert "corrupt CAS fails closed" in catalog_search["note"]
    assert "nested traversal stops immediately" in catalog_search["note"]
    assert "cooperatively checks request cancellation and deadlines" in (
        catalog_search["note"]
    )
    assert "index daemon remain unavailable" in catalog_search["note"]
    assert "24 tests plus Ruff" in catalog_search["note"]
    assert "comfy-workflow-catalog-search" in catalog_search["note"]
    assert "50 capabilities across 51 paths" in catalog_search["note"]
    assert "68 examples" in catalog_search["note"]
    assert "config/product/api-examples-v1.json" in catalog_search["ar_paths"]
    live_search = indexed[("comfyui", "live-ready-node-schema-search")]
    assert live_search["status"] == "bound"
    assert "exactly one explicitly named, already-ready instance" in live_search["note"]
    assert "one bounded object_info read" in live_search["note"]
    assert "no instance start" in live_search["note"]
    model_search = indexed[("comfyui", "live-ready-installed-model-name-search")]
    assert model_search["status"] == "bound"
    assert "one bounded /models/<folder> request" in model_search["note"]
    assert "no host path" in model_search["note"]
    assert "loadability" in model_search["note"]
    readiness = indexed[("comfyui", "category-aware-model-free-workflow-readiness")]
    assert readiness["status"] == "bound"
    assert set(readiness["donor_paths"]) == {
        "config/product/donor-source/omni-backend/routers/assets.py",
        "config/product/donor-source/omni-backend/routers/workflows.py",
    }
    assert "flat model_references compatibility field" in readiness["note"]
    assert "19 fixed input-name/category mappings" in readiness["note"]
    assert "never copies the donor's recursive generic walker" in readiness["note"]
    assert "explicit unclassified weight-looking inputs" in readiness["note"]
    assert "one bounded existing models(category) request" in readiness["note"]
    assert "exact display names" in readiness["note"]
    assert "make execution_ready false" in readiness["note"]
    assert "No host path, URL, installer, hash, loadability" in readiness["note"]
    assert "83 tests plus targeted Ruff" in readiness["note"]
    assert {
        "src/agent_rocko/comfy_api.py",
        "src/agent_rocko/comfy_application_services.py",
        "src/agent_rocko/comfy_workflow_runtime.py",
    } <= set(readiness["ar_paths"])
    assert indexed[("vme", "audio-composer-recipes")]["status"] == "bound"
    assert (
        indexed[("vme", "bounded-srt-and-cue-subtitle-import-to-text-clips")]["status"]
        == "bound"
    )
    manual_beats = indexed[
        (
            "vme",
            "deterministic-manual-bpm-transform-text-opacity-and-color-effect-reactors",
        )
    ]
    assert manual_beats["status"] == "bound"
    assert set(manual_beats["donor_paths"]) == {
        "config/product/donor-source/vme-backend/bridge_anim.py",
        "config/product/donor-source/vme-backend/bridge_beats.py",
        "config/product/donor-source/vme-backend/bridge_tools.py",
    }
    assert "strobe.strength" in manual_beats["note"]
    assert "vignette.strength" in manual_beats["note"]
    assert "vignette.radius" in manual_beats["note"]
    assert "eight expression-safe effects" in manual_beats["note"]
    assert "light_flash.strength" in manual_beats["note"]
    assert "each repeated binding keeps its own raw-envelope gate" in manual_beats["note"]
    assert "response intensity 0..2" in manual_beats["note"]
    assert "color/black/invert/cyclic flash modes" in manual_beats["note"]
    assert "club_strobe" in manual_beats["note"]
    assert "remaining effect/background beat targets" in manual_beats["note"]
    remaining_vme = indexed[
        (
            "vme",
            "remaining-generated-mix-multiclip-beats-subtitle-background-and-full-production-effects",
        )
    ]
    assert remaining_vme["status"] == "preserved-unbound"
    assert (
        "static pixelate, posterize, edge_detect, emboss, glow, lens_distortion, mirror, film_warm, and film_cool effects"
        in remaining_vme["note"]
    )
    assert "all four static key_color modes with bounded dominant-channel spill" in remaining_vme["note"]
    assert "static blur, grain, sharpen, cinematic, and scanlines parity upgrades" in (
        remaining_vme["note"]
    )
    assert "static vignette fine-control, saturate, and matte grade parity" in (
        remaining_vme["note"]
    )
    assert "film_warm, and film_cool effects" in remaining_vme["note"]
    assert "One plain fade transition pair passed native command, render, preview and inverse restore" in remaining_vme["note"]
    assert "keyed and animated pair combinations remain unverified" in remaining_vme["note"]
    assert "keyed non-normal blend" not in remaining_vme["note"]
    focus = indexed[
        ("vme", "artifact-native-fixed-frequency-focus-audio-clip-beat-analysis")
    ]
    assert focus["status"] == "bound"
    assert "lowpass=f=220" in focus["note"]
    assert "highpass=f=200,lowpass=f=2500" in focus["note"]
    assert "highpass=f=2500" in focus["note"]
    assert (
        "h2-resource-leases-for-native-processes-and-creative-activities"
        in ledger["invariants"]
    )

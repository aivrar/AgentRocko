"""Contract tests for typed, private ComfyUI access."""

from __future__ import annotations

import io
import hashlib
import json
import struct
import threading
import zlib
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

import agent_rocko.comfy_api as comfy_api_module
from agent_rocko.comfy_api import (
    ComfyApiRequestError,
    ComfyInputArtifactBinding,
    ComfyOutputDescriptor,
    ComfyPrivateApiClient,
    ComfyPrivateInstance,
    ComfyWorkflowValidationError,
    normalize_comfy_input_artifact_bindings,
    search_comfy_model_catalog,
    search_comfy_node_catalog,
    validate_comfy_api_workflow,
)


WORKFLOW = {
    "1": {
        "class_type": "CheckpointLoaderSimple",
        "inputs": {"ckpt_name": "checkpoints/model.safetensors"},
    },
    "2": {
        "class_type": "SaveImage",
        "inputs": {"images": ["1", 0]},
    },
}


def _png_chunk(kind: bytes, content: bytes) -> bytes:
    return (
        struct.pack(">I", len(content))
        + kind
        + content
        + struct.pack(">I", zlib.crc32(kind + content) & 0xFFFFFFFF)
    )


def _minimal_png(width: int = 640, height: int = 480, color_type: int = 6) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IEND", b"")


PNG = _minimal_png()
GIF = b"GIF89a" + b"qualified-animation-fixture"
INPUT_ARTIFACT_ID = "sha256:" + hashlib.sha256(PNG).hexdigest()
INPUT_WORKFLOW = {
    "1": {"class_type": "LoadImage", "inputs": {"image": INPUT_ARTIFACT_ID}},
    "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
}


class _State:
    def __init__(self) -> None:
        self.pending = ["prompt-pending"]
        self.running = []
        self.history = {}
        self.prompt_count = 0
        self.prompt_ids = []
        self.interrupt_count = 0
        self.exact_cancel_status = 404
        self.job = {"progress": 1, "max": 2}
        self.view_content = PNG
        self.view_content_by_filename = {}
        self.view_media_type = "image/png"
        self.include_load_image = False
        self.expected_prompt = WORKFLOW
        self.submitted_prompt = None
        # Bundled ComfyUI answers POST /queue, /interrupt, /history and /free with
        # an empty 200 body; the default fixture keeps replying {}.
        self.upstream_empty_replies = False
        self.interrupt_payloads = []
        self.history_deletes = []
        self.free_requests = []


@contextmanager
def _server():
    state = _State()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def _ack(self):
            if not state.upstream_empty_replies:
                self._json({})
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _json(self, value, status=200):
            content = json.dumps(value).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/system_stats":
                self._json({"devices": [{"name": "fixture", "vram_total": 1}]})
            elif path == "/object_info":
                catalog = {
                        "CheckpointLoaderSimple": {
                            "input": {},
                            "output": ["MODEL"],
                            "output_name": ["MODEL"],
                        },
                        "SaveImage": {
                            "input": {"required": {"images": ["MODEL", {}]}},
                            "output": [],
                            "output_node": True,
                        },
                    }
                if state.include_load_image:
                    catalog["LoadImage"] = {
                        "input": {"required": {"image": ["STRING", {}]}},
                        "output": ["IMAGE"],
                        "output_name": ["IMAGE"],
                    }
                    catalog["LoadImageMask"] = {
                        "input": {"required": {"image": ["STRING", {}], "channel": [["alpha", "red", "green", "blue"]]}},
                        "output": ["MASK"],
                    }
                self._json(catalog)
            elif path == "/models/checkpoints":
                self._json(
                    [
                        "zeta.safetensors",
                        "nested/Beta.safetensors",
                        "Alpha.safetensors",
                        "checkpoints/model.safetensors",
                    ]
                )
            elif path == "/models":
                self._json(["checkpoints", "vae"])
            elif path == "/queue":
                self._json(
                    {
                        "queue_running": [
                            [index, value, {}, {}, []]
                            for index, value in enumerate(state.running)
                        ],
                        "queue_pending": [
                            [index, value, {}, {}, []]
                            for index, value in enumerate(state.pending)
                        ],
                    }
                )
            elif path.startswith("/history/"):
                prompt_id = path.rsplit("/", 1)[1]
                self._json(
                    {prompt_id: state.history[prompt_id]}
                    if prompt_id in state.history
                    else {}
                )
            elif path.startswith("/api/jobs/"):
                self._json(state.job)
            elif path == "/view":
                filename = parse_qs(parsed.query).get("filename", [""])[0]
                content = state.view_content_by_filename.get(
                    filename, state.view_content
                )
                self.send_response(200)
                self.send_header("Content-Type", state.view_media_type)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            path = urlparse(self.path).path
            if path == "/prompt":
                assert body["prompt"] == state.expected_prompt
                state.submitted_prompt = body["prompt"]
                state.prompt_count += 1
                if state.prompt_ids:
                    prompt_id = state.prompt_ids.pop(0)
                    state.pending.append(prompt_id)
                    self._json({"prompt_id": prompt_id, "number": state.prompt_count})
                    return
                state.running = ["prompt-runtime"]
                self._json({"prompt_id": "prompt-runtime", "number": 1})
            elif path == "/queue":
                state.pending = [
                    value for value in state.pending if value not in body.get("delete", [])
                ]
                self._ack()
            elif path.endswith("/cancel"):
                self._json({}, state.exact_cancel_status)
            elif path == "/interrupt":
                state.interrupt_count += 1
                state.interrupt_payloads.append(body)
                state.running = []
                self._ack()
            elif path == "/history":
                for prompt_id in body.get("delete", []):
                    state.history_deletes.append(prompt_id)
                    state.history.pop(prompt_id, None)
                self._ack()
            elif path == "/free":
                state.free_requests.append(body)
                self._ack()
            else:
                self._json({"error": "not found"}, 404)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield state, server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _client(port: int, *, dedicated: bool = True) -> ComfyPrivateApiClient:
    return ComfyPrivateApiClient(
        ComfyPrivateInstance(
            "comfyui.fixture",
            "comfyui.fixture",
            "127.0.0.1",
            port,
            1,
            dedicated,
        )
    )


def test_weight_free_workflow_validation_reports_nodes_models_and_live_blockers():
    report = validate_comfy_api_workflow(WORKFLOW)
    assert report.valid
    assert report.node_count == 2
    assert report.model_references == ("checkpoints/model.safetensors",)
    assert not report.live_catalog_used

    live = validate_comfy_api_workflow(
        WORKFLOW, live_object_info={"SaveImage": {}}
    )
    assert not live.valid
    assert live.missing_node_types == ("CheckpointLoaderSimple",)
    assert live.blockers == ("comfy.missing_node_types",)


def test_static_model_requirements_are_fixed_canonical_and_compatibility_safe():
    workflow = {
        "1": {
            "class_type": "ClipProjLoader",
            "inputs": {
                "clip_name": "qwen/TEXT.SAFETENSORS",
                "projection": "h3_projection.safetensors",
                "description": "not-a-weight.json",
            },
        },
        "2": {
            "class_type": "OmniLTXStageSpatialRefine",
            "inputs": {"upscale_model_name": "ltx-spatial.safetensors"},
        },
        "3": {
            "class_type": "OmniLTXStageDurationPredictor",
            "inputs": {"duration_head_name": "duration.safetensors"},
        },
        "4": {
            "class_type": "ClipVisionLoader",
            "inputs": {"clip_name": "vision.safetensors"},
        },
        "5": {
            "class_type": "LoraStack",
            "inputs": {"lora_name_1": "style.safetensors"},
        },
    }
    compatibility = validate_comfy_api_workflow(workflow)
    assert compatibility.model_references == (
        "qwen/TEXT.SAFETENSORS",
        "vision.safetensors",
    )

    projection = comfy_api_module._project_comfy_model_requirements(workflow)
    assert [
        (item["category"], item["name"], item["availability"])
        for item in projection["model_requirements"]
    ] == [
        ("clip_projections", "h3_projection.safetensors", "unverified"),
        ("clip_vision", "vision.safetensors", "unverified"),
        ("latent_upscale_models", "ltx-spatial.safetensors", "unverified"),
        ("loras", "style.safetensors", "unverified"),
        ("model_patches", "duration.safetensors", "unverified"),
        ("text_encoders", "qwen/TEXT.SAFETENSORS", "unverified"),
    ]
    assert projection["unclassified_weight_inputs"] == []
    assert projection["model_categories_checked"] == []
    assert projection["model_catalogs_live"] is False
    assert projection["model_requirement_blockers"] == []


def test_static_model_requirements_report_only_safe_weight_looking_unknowns():
    workflow = {
        "1": {
            "class_type": "ThirdPartyLoader",
            "inputs": {
                "weights_choice": "future.gguf",
                "custom_setting": "preset.json",
            },
        }
    }
    projection = comfy_api_module._project_comfy_model_requirements(workflow)
    assert projection["model_requirements"] == []
    assert projection["unclassified_weight_inputs"] == [
        {
            "name": "future.gguf",
            "node_id": "1",
            "class_type": "ThirdPartyLoader",
            "input_name": "weights_choice",
        }
    ]
    assert projection["model_requirement_blockers"] == [
        "comfy.unclassified_weight_inputs"
    ]

    with pytest.raises(ComfyWorkflowValidationError, match="unsafe"):
        comfy_api_module._project_comfy_model_requirements(
            {
                "1": {
                    "class_type": "ThirdPartyLoader",
                    "inputs": {"weights_choice": "C:\\private\\future.gguf"},
                }
            }
        )


def test_input_artifact_bindings_are_exact_bounded_and_canonically_ordered():
    second_id = "sha256:" + "b" * 64
    workflow = {
        **INPUT_WORKFLOW,
        "3": {"class_type": "LoadImage", "inputs": {"image": second_id}},
    }
    result = normalize_comfy_input_artifact_bindings(
        workflow,
        [
            {"artifact_id": second_id, "node_id": "3", "input_name": "image"},
            {
                "artifact_id": INPUT_ARTIFACT_ID,
                "node_id": "1",
                "input_name": "image",
            },
        ],
    )
    assert result == (
        ComfyInputArtifactBinding(INPUT_ARTIFACT_ID, "1", "image"),
        ComfyInputArtifactBinding(second_id, "3", "image"),
    )


@pytest.mark.parametrize(
    "bindings, message",
    [
        (
            [
                {
                    "artifact_id": INPUT_ARTIFACT_ID,
                    "node_id": "missing",
                    "input_name": "image",
                }
            ],
            "missing node",
        ),
        (
            [
                {
                    "artifact_id": INPUT_ARTIFACT_ID,
                    "node_id": "2",
                    "input_name": "image",
                }
            ],
            "supported native loader",
        ),
        (
            [
                {
                    "artifact_id": INPUT_ARTIFACT_ID,
                    "node_id": "1",
                    "input_name": "mask",
                }
            ],
            "image, audio or file",
        ),
        (
            [
                {
                    "artifact_id": INPUT_ARTIFACT_ID,
                    "node_id": "1",
                    "input_name": "image",
                    "filename": "../caller.png",
                }
            ],
            "fields",
        ),
        (
            [
                {
                    "artifact_id": INPUT_ARTIFACT_ID,
                    "node_id": "1",
                    "input_name": "image",
                },
                {
                    "artifact_id": "sha256:" + "c" * 64,
                    "node_id": "1",
                    "input_name": "image",
                },
            ],
            "unique",
        ),
    ],
)
def test_input_artifact_bindings_reject_unqualified_selectors_and_path_fields(
    bindings, message
):
    with pytest.raises(ComfyWorkflowValidationError, match=message):
        normalize_comfy_input_artifact_bindings(INPUT_WORKFLOW, bindings)


def test_live_node_search_sorts_before_limit_and_reports_exact_coverage():
    inventory = {
        "ZetaSampler": {
            "display_name": "Zeta sampler",
            "category": "sampling",
            "description": "A diffusion sampler",
            "search_aliases": ["noise"],
            "input": {
                "required": {"seed": ["INT", {"default": 0}]},
                "hidden": {"prompt": "PROMPT"},
            },
            "output": ["LATENT"],
            "output_name": ["latent"],
            "output_is_list": [False],
            "input_is_list": {"seed": False},
        },
        "AlphaSampler": {
            "display_name": "Alpha sampler",
            "category": "sampling",
            "description": "Another diffusion sampler",
            "input": {"optional": {"steps": ["INT", {"default": 20}]}},
            "output": ["LATENT"],
        },
        "SaveImage": {"category": "image/output", "input": {}},
    }

    fuzzy = search_comfy_node_catalog(inventory, query="sampler", limit=1)
    assert [row["class_type"] for row in fuzzy["nodes"]] == ["AlphaSampler"]
    assert fuzzy["catalog_node_count"] == 3
    assert fuzzy["matched_total"] == 2
    assert fuzzy["returned"] == 1
    assert fuzzy["has_more"] is True
    assert fuzzy["schema_included"] is False
    assert "input_schema" not in fuzzy["nodes"][0]

    exact = search_comfy_node_catalog(
        inventory, query=" zeta sampler ", exact=True
    )
    assert exact["query"] == "zeta sampler"
    assert exact["matched_total"] == exact["returned"] == 1
    assert exact["schema_included"] is True
    assert exact["nodes"][0]["input_schema"] == {
        "required": {"seed": ["INT", {"default": 0}]}
    }
    assert exact["nodes"][0]["input_names"]["hidden"] == ["prompt"]


def test_live_node_search_fails_closed_on_unbounded_request_or_schema():
    with pytest.raises(ValueError, match="character bound"):
        search_comfy_node_catalog({}, query="x" * 161)

    too_deep: object = "INT"
    for _index in range(66):
        too_deep = [too_deep]
    with pytest.raises(ComfyApiRequestError, match="schema exceeds"):
        search_comfy_node_catalog(
            {
                "DeepNode": {
                    "input": {"required": {"value": too_deep}},
                    "output": [],
                }
            },
            query="DeepNode",
            exact=True,
        )


def test_live_node_schema_rejects_private_absolute_paths_but_allows_relative_models():
    base = {
        "ModelNode": {
            "input": {
                "required": {
                    "model": [
                        ["checkpoints/model.safetensors"],
                        {"default": "checkpoints/model.safetensors"},
                    ]
                }
            },
            "output": ["MODEL"],
        }
    }
    result = search_comfy_node_catalog(
        base, query="ModelNode", exact=True, include_schema=True
    )
    assert result["nodes"][0]["input_schema"]["required"]["model"][1] == {
        "default": "checkpoints/model.safetensors"
    }

    for private_reference in (
        "C:\\private\\model.safetensors",
        "\\\\server\\share\\model.safetensors",
        "file:///tmp/model.safetensors",
        "/workspace/models/model.safetensors",
    ):
        base["ModelNode"]["input"]["required"]["model"][1]["default"] = (
            private_reference
        )
        with pytest.raises(ComfyApiRequestError, match="private absolute path"):
            search_comfy_node_catalog(base, query="ModelNode", exact=True)


def test_live_model_search_is_path_safe_sorted_and_honest_about_coverage():
    catalog = [
        "zeta.safetensors",
        "nested/Beta.safetensors",
        "Alpha.safetensors",
    ]
    result = search_comfy_model_catalog(
        catalog, folder="checkpoints", query="", limit=2
    )

    assert result["catalog_model_count"] == 3
    assert result["matched_total"] == 3
    assert result["returned"] == 2
    assert result["has_more"] is True
    assert result["models"] == [
        {"name": "Alpha.safetensors"},
        {"name": "nested/Beta.safetensors"},
    ]
    nested = search_comfy_model_catalog(
        catalog, folder="checkpoints", query="BETA", limit=10
    )
    assert nested["matched_total"] == nested["returned"] == 1
    assert nested["models"] == [{"name": "nested/Beta.safetensors"}]


@pytest.mark.parametrize(
    "catalog",
    [
        "not-a-list",
        ["../escape.safetensors"],
        ["C:\\private\\model.safetensors"],
        ["model.safetensors", "model.safetensors"],
        [" model.safetensors"],
        [{"name": "model.safetensors"}],
    ],
)
def test_live_model_search_fails_closed_on_malformed_or_unsafe_names(catalog):
    with pytest.raises(ComfyApiRequestError):
        search_comfy_model_catalog(catalog, folder="checkpoints")


@pytest.mark.parametrize(
    "workflow",
    [
        {"../1": {"class_type": "SaveImage", "inputs": {}}},
        {"1": {"class_type": "SaveImage", "inputs": {"images": ["missing", 0]}}},
        {"1": {"class_type": "Loader", "inputs": {"ckpt_name": "../escape"}}},
        {"nodes": []},
    ],
)
def test_workflow_validation_rejects_unsafe_or_non_api_graphs(workflow):
    with pytest.raises(ComfyWorkflowValidationError):
        validate_comfy_api_workflow(workflow)


def test_typed_client_discovers_submits_observes_and_retrieves_outputs():
    with _server() as (state, port):
        client = _client(port)
        assert client.system_stats()["devices"][0]["name"] == "fixture"
        assert sorted(client.object_info()) == ["CheckpointLoaderSimple", "SaveImage"]
        assert client.models() == ["checkpoints", "vae"]
        assert client.models("checkpoints") == [
            "zeta.safetensors",
            "nested/Beta.safetensors",
            "Alpha.safetensors",
            "checkpoints/model.safetensors",
        ]
        assert client.submit(WORKFLOW, client_id="ar-client") == "prompt-runtime"
        assert state.prompt_count == 1
        assert client.job("prompt-runtime") == {"progress": 1, "max": 2}

        state.history["prompt-runtime"] = {
            "status": {"completed": True},
            "outputs": {
                "2": {
                    "images": [
                        {"filename": "result.png", "subfolder": "", "type": "output"}
                    ]
                }
            },
        }
        history = client.history("prompt-runtime")
        descriptors = client.output_descriptors("prompt-runtime", history)
        assert descriptors == (
            ComfyOutputDescriptor("result.png", "", "output", "2", "image"),
        )
        fetched = client.fetch_output(descriptors[0])
        assert fetched.content == PNG
        assert fetched.media_type == "image/png"


def test_in_memory_output_rejects_large_artifacts_and_streaming_remains_available(
    monkeypatch,
):
    with _server() as (state, port):
        state.view_content = PNG + b"bounded-extra"
        descriptor = ComfyOutputDescriptor("result.png", "", "output", "2", "image")
        monkeypatch.setattr(
            comfy_api_module, "MAX_COMFY_IN_MEMORY_ARTIFACT_BYTES", len(PNG)
        )
        client = _client(port)
        with pytest.raises(ComfyApiRequestError, match="byte limit"):
            client.fetch_output(descriptor)
        destination = io.BytesIO()
        receipt = client.stream_output(
            descriptor, destination, maximum=len(state.view_content)
        )
        assert receipt.size_bytes == len(state.view_content)
        assert destination.getvalue() == state.view_content


def test_pending_cancel_is_exact_and_never_uses_global_interrupt():
    with _server() as (state, port):
        result = _client(port).cancel("prompt-pending")
        assert result == {"cancelled": True, "strategy": "exact_queue_delete"}
        assert state.pending == []
        assert state.interrupt_count == 0


def test_global_interrupt_refuses_sibling_work_and_is_allowed_only_when_dedicated():
    with _server() as (state, port):
        state.running = ["target", "sibling"]
        with pytest.raises(ComfyApiRequestError, match="sibling"):
            _client(port).cancel("target")
        assert state.interrupt_count == 0

        state.running = ["target"]
        result = _client(port).cancel("target")
        assert result["strategy"] == "dedicated_instance_interrupt"
        assert state.interrupt_count == 1


def test_output_descriptor_rejects_path_escape():
    with pytest.raises(ValueError, match="unsafe"):
        ComfyOutputDescriptor("../secret", "", "output", "1", "image")


def test_comfy_gifs_are_video_outputs_and_streaming_rejects_short_writes():
    with _server() as (state, port):
        state.history["prompt-video"] = {
            "status": {"completed": True},
            "outputs": {
                "7": {
                    "gifs": [
                        {
                            "filename": "result.webm",
                            "subfolder": "video",
                            "type": "output",
                        }
                    ]
                }
            },
        }
        client = _client(port)
        descriptors = client.output_descriptors(
            "prompt-video", client.history("prompt-video")
        )
        assert descriptors == (
            ComfyOutputDescriptor("result.webm", "video", "output", "7", "video"),
        )
        state.view_content = GIF
        state.view_media_type = "image/gif"
        animated = client.fetch_output(descriptors[0])
        assert animated.content == GIF
        assert animated.media_type == "image/gif"

        class ShortWriter(io.BytesIO):
            def write(self, value):
                super().write(value[:-1])
                return len(value) - 1

        image = ComfyOutputDescriptor("result.png", "", "output", "2", "image")
        state.view_content = PNG
        state.view_media_type = "image/png"
        with pytest.raises(ComfyApiRequestError, match="short write"):
            client.stream_output(image, ShortWriter())


def test_mask_binding_rejects_unknown_channel_before_staging():
    workflow = {"1": {"class_type": "LoadImageMask", "inputs": {"image": INPUT_ARTIFACT_ID, "channel": "luma"}}}
    with pytest.raises(ComfyWorkflowValidationError, match="mask channel"):
        normalize_comfy_input_artifact_bindings(workflow, [{"artifact_id": INPUT_ARTIFACT_ID, "node_id": "1", "input_name": "image"}])


@pytest.mark.parametrize("filename,media_type,content", [
    ("result.mp4", "video/mp4", b"\x00\x00\x00\x18ftypisom" + b"qualified-video-fixture"),
    ("result.WEBM", "video/webm", b"\x1a\x45\xdf\xa3" + b"qualified-video-fixture"),
])
def test_native_video_under_images_imports_without_weakening_media_checks(filename, media_type, content):
    # Comfy's native PreviewVideo returns images + animated, not videos.
    with _server() as (state, port):
        state.history["native-video"] = {"status": {"completed": True}, "outputs": {
            "11": {"images": [{"filename": filename, "subfolder": "video", "type": "output"}], "animated": [True]},
        }}
        client = _client(port)
        descriptors = client.output_descriptors("native-video", client.history("native-video"))
        assert descriptors == (ComfyOutputDescriptor(filename, "video", "output", "11", "video"),)
        state.view_content = content
        state.view_media_type = media_type
        assert client.fetch_output(descriptors[0]).content == content
        stream = io.BytesIO()
        receipt = client.stream_output(descriptors[0], stream)
        assert stream.getvalue() == content
        assert receipt.media_type == media_type
        assert receipt.sha256 == hashlib.sha256(content).hexdigest()
        # A video suffix is only a classification hint: header and signature
        # checks still reject an image response or forged video contents.
        state.view_media_type = "image/png"
        state.view_content = PNG
        for reader in (lambda: client.fetch_output(descriptors[0]),
                       lambda: client.stream_output(descriptors[0], io.BytesIO())):
            with pytest.raises(ComfyApiRequestError, match="kind does not match"):
                reader()
        state.view_media_type = media_type
        for reader in (lambda: client.fetch_output(descriptors[0]),
                       lambda: client.stream_output(descriptors[0], io.BytesIO())):
            with pytest.raises(ComfyApiRequestError, match="signature"):
                reader()

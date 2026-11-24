"""TQ-to-AR symbolic ComfyUI compiler adaptation checks."""

from __future__ import annotations

import pytest

from agent_rocko.comfy_symbolic_compiler import (
    ComfyPlanCompilationError,
    compile_comfy_symbolic_plan,
)


@pytest.fixture
def schemas():
    return {
        "CheckpointLoader": {
            "input": {
                "required": {
                    "ckpt_name": [
                        ["model-a.safetensors", "model-b.safetensors"],
                        {"default": "model-a.safetensors"},
                    ]
                }
            },
            "output": ["MODEL"],
            "output_name": ["MODEL"],
        },
        "Sampler": {
            "input": {
                "required": {
                    "model": ["MODEL", {}],
                    "steps": ["INT", {"default": 20, "min": 1, "max": 100}],
                },
                "optional": {
                    "cfg": ["FLOAT", {"default": 7.0, "min": 0.0, "max": 30.0}]
                },
            },
            "output": ["LATENT"],
            "output_name": ["samples"],
        },
        "SaveImage": {
            "input": {
                "required": {
                    "images": ["LATENT", {}],
                    "filename_prefix": ["STRING", {"default": "AgentRocko"}],
                }
            },
            "output": [],
            "output_node": True,
        },
        "ImageSource": {
            "input": {"required": {}},
            "output": ["IMAGE"],
            "output_name": ["IMAGE"],
        },
    }


def _plan():
    return {
        "nodes": [
            {"key": "loader", "class": "CheckpointLoader", "params": {}},
            {"key": "sampler", "class": "Sampler", "params": {"steps": 30}},
            {
                "key": "save",
                "class": "SaveImage",
                "params": {"filename_prefix": "agent-rocko/cat"},
            },
        ],
        "connections": [
            {"from": "loader.MODEL", "to": "sampler.model"},
            {"from": "sampler.samples", "to": "save.images"},
        ],
    }


def test_compiler_assigns_deterministic_ids_connections_and_live_defaults(schemas):
    result = compile_comfy_symbolic_plan(_plan(), schemas)

    assert result["workflow"] == {
        "1": {
            "class_type": "CheckpointLoader",
            "inputs": {"ckpt_name": "model-a.safetensors"},
        },
        "2": {
            "class_type": "Sampler",
            "inputs": {"model": ["1", 0], "steps": 30, "cfg": 7.0},
        },
        "3": {
            "class_type": "SaveImage",
            "inputs": {"images": ["2", 0], "filename_prefix": "agent-rocko/cat"},
        },
    }
    assert result["report"]["id_map"] == {
        "loader": "1",
        "sampler": "2",
        "save": "3",
    }
    assert result["report"]["loads_weights"] is False
    assert result["report"]["executes_workflow"] is False


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda plan: plan["nodes"][0].update({"class": "MissingNode"}), "unavailable live class"),
        (lambda plan: plan["nodes"][1]["params"].update({"bogus": 1}), "not a live input"),
        (lambda plan: plan["nodes"][1]["params"].update({"steps": 101}), "must be <= 100"),
        (
            lambda plan: plan["connections"].append(
                {"from": "loader.MODEL", "to": "sampler.model"}
            ),
            "duplicate connection ownership",
        ),
    ],
)
def test_compiler_rejects_invalid_live_contracts(schemas, change, message):
    plan = _plan()
    change(plan)
    with pytest.raises(ComfyPlanCompilationError) as captured:
        compile_comfy_symbolic_plan(plan, schemas)
    assert any(message in item for item in captured.value.errors)


def test_compiler_rejects_type_mismatch_and_cycles(schemas):
    mismatch = _plan()
    mismatch["nodes"].insert(
        1, {"key": "image", "class": "ImageSource", "params": {}}
    )
    mismatch["connections"][0] = {
        "from": "image.IMAGE",
        "to": "sampler.model",
    }
    with pytest.raises(ComfyPlanCompilationError) as captured:
        compile_comfy_symbolic_plan(mismatch, schemas)
    assert any("type mismatch" in item for item in captured.value.errors)

    cyclic_schemas = dict(schemas)
    cyclic_schemas["Sampler"] = {
        **schemas["Sampler"],
        "input": {
            "required": dict(schemas["Sampler"]["input"]["required"]),
            "optional": {
                **schemas["Sampler"]["input"]["optional"],
                "feedback": ["LATENT", {}],
            },
        },
    }
    cyclic = _plan()
    cyclic["connections"].append(
        {"from": "sampler.samples", "to": "sampler.feedback"}
    )
    with pytest.raises(ComfyPlanCompilationError) as captured:
        compile_comfy_symbolic_plan(cyclic, cyclic_schemas)
    assert "workflow contains a connection cycle" in captured.value.errors


def test_compiler_expands_dynamic_combo_and_autogrow_inputs():
    schemas = {
        "Number": {
            "input": {"required": {"value": ["INT", {"default": 1}]}},
            "output": ["INT"],
            "output_name": ["INT"],
        },
        "Dynamic": {
            "input": {
                "required": {
                    "resize_type": [
                        "COMFY_DYNAMICCOMBO_V3",
                        {
                            "options": [
                                {
                                    "key": "scale dimensions",
                                    "inputs": {
                                        "required": {
                                            "width": ["INT", {"default": 512}],
                                            "height": ["INT", {"default": 512}],
                                        }
                                    },
                                }
                            ]
                        },
                    ],
                    "values": [
                        "COMFY_AUTOGROW_V3",
                        {
                            "template": {
                                "input": {
                                    "required": {"value": ["FLOAT,INT,BOOLEAN", {}]}
                                },
                                "names": ["a", "b"],
                                "min": 1,
                            }
                        },
                    ],
                }
            },
            "output": ["IMAGE"],
            "output_name": ["IMAGE"],
        },
        "Save": {
            "input": {"required": {"images": ["IMAGE", {}]}},
            "output": [],
            "output_node": True,
        },
    }
    result = compile_comfy_symbolic_plan(
        {
            "nodes": [
                {"key": "number", "class": "Number", "params": {"value": 9}},
                {
                    "key": "dynamic",
                    "class": "Dynamic",
                    "params": {
                        "resize_type": "scale dimensions",
                        "resize_type.width": 768,
                        "resize_type.height": 448,
                    },
                },
                {"key": "save", "class": "Save", "params": {}},
            ],
            "connections": [
                {"from": "number.INT", "to": "dynamic.values.a"},
                {"from": "dynamic.IMAGE", "to": "save.images"},
            ],
        },
        schemas,
    )
    inputs = result["workflow"]["2"]["inputs"]
    assert inputs["resize_type.width"] == 768
    assert inputs["resize_type.height"] == 448
    assert inputs["values.a"] == ["1", 0]

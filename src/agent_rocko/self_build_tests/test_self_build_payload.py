"""Self-build transport bounds through the real mediated definition builder."""
import unittest
from unittest.mock import Mock, patch

from agent_rocko.application_services import ApplicationServiceDefinition
from agent_rocko.mediated_application_services import _tool_definition
from agent_rocko.mediated_tool_contracts import (
    MAX_MEDIATED_TOOL_ARGUMENT_BYTES,
    MAX_MEDIATED_TOOL_RESULT_BYTES,
    MAX_MEDIATED_TOOL_TEXT_CHARS,
    _validate_property_schema,
)


class SelfBuildPayloadTests(unittest.TestCase):
    def tool(self, capability="self_build.manage", effect="external_effect"):
        # Stub service metadata only; exercise the real schema builder and
        # MediatedToolDefinition validation without registering a handler.
        service = Mock(spec=ApplicationServiceDefinition, capability_id=capability)
        with patch(
            "agent_rocko.mediated_application_services._tool_description",
            return_value="Transport regression fixture",
        ), patch(
            "agent_rocko.mediated_application_services._implementation_sha256",
            return_value="a" * 64,
        ):
            return _tool_definition(service, effect=effect, split_effect=True)

    def test_self_build_effect_accepts_larger_payload(self):
        tool = self.tool()
        self.assertEqual(
            tool.argument_schema["properties"]["payload_json"]["maxLength"],
            32768,
        )
        for length in (9000, 32768):
            payload = '{"data":"' + "x" * (length - 11) + '"}'
            self.assertEqual(len(payload), length)
            arguments = {"payload_json": payload}
            self.assertEqual(tool.validate_arguments(arguments), arguments)
        with self.assertRaises(ValueError):
            tool.validate_arguments({"payload_json": "x" * 32769})

    def test_encoded_whole_argument_limit_is_independent(self):
        tool = self.tool()
        for character in ("\U0001f600", "\x00"):
            with self.subTest(character=repr(character)):
                payload = character * 17000
                self.assertLess(len(payload), 32768)
                with self.assertRaisesRegex(ValueError, "byte limit"):
                    tool.validate_arguments({"payload_json": payload})
        self.assertEqual(MAX_MEDIATED_TOOL_ARGUMENT_BYTES, 65536)

    def test_other_and_read_only_payload_bounds_remain_small(self):
        for capability, effect in (
            ("self_build.manage", "read_only"),
            ("fixture.manage", "external_effect"),
            ("fixture.manage", "read_only"),
        ):
            with self.subTest(capability=capability, effect=effect):
                tool = self.tool(capability, effect)
                self.assertEqual(
                    tool.argument_schema["properties"]["payload_json"]["maxLength"],
                    4096,
                )
                tool.validate_arguments({"payload_json": "x" * 4096})
                with self.assertRaises(ValueError):
                    tool.validate_arguments({"payload_json": "x" * 4097})
                self.assertEqual(tool.effect, effect)
                self.assertEqual(tool.approval_required, effect != "read_only")

    def test_effect_approval_and_result_bounds_remain(self):
        tool = self.tool()
        self.assertEqual(tool.effect, "external_effect")
        self.assertIs(tool.approval_required, True)
        self.assertIn("application.service.invoke", tool.required_authorities)
        self.assertEqual(tool.max_result_bytes, MAX_MEDIATED_TOOL_RESULT_BYTES)
        self.assertEqual(MAX_MEDIATED_TOOL_RESULT_BYTES, 65536)
        self.assertEqual(MAX_MEDIATED_TOOL_TEXT_CHARS, 4096)

    def test_explicit_schema_length_ceiling(self):
        schema = {"type": "string", "minLength": 2, "maxLength": 65536}
        self.assertEqual(_validate_property_schema("payload", schema), schema)
        with self.assertRaises(ValueError):
            _validate_property_schema("payload", {**schema, "maxLength": 65537})


if __name__ == "__main__":
    unittest.main()

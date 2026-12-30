"""Synthetic GGUF and opt-in pack regressions for the self-build harness."""

from hashlib import sha256
import gzip
import io
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.gguf_safety_scanner import build_clean_gguf_copy, scan_gguf_file
from agent_rocko.model_storage import inspect_gguf_model
from agent_rocko.optional_ecosystem_packs import (
    install_optional_ecosystem_pack,
    list_optional_ecosystem_packs,
    probe_optional_ecosystem_pack,
    remove_optional_ecosystem_pack,
    resolve_optional_ecosystem_pack_bin,
    test_optional_ecosystem_pack,
)
from agent_rocko.orchestrator_application_services import (
    OrchestratorFabric,
    build_orchestrator_application_service_bindings,
)
from agent_rocko.task_execution_authorization import ecosystem_pack_effect_requires_card


_TEMPLATE_KEY = "tokenizer.chat_template"
_PAYLOAD = bytes(range(16))
_SECRET = "private-test-marker-5813"


def _string(value, endian="<"):
    data = value.encode("utf-8")
    return struct.pack(endian + "Q", len(data)) + data


def _field(key, kind, encoded_value, endian="<"):
    return _string(key, endian) + struct.pack(endian + "I", kind) + encoded_value


def _header(version, tensor_count, kv_count, endian="<"):
    return b"GGUF" + struct.pack(endian + "IQQ", version, tensor_count, kv_count)


def _tensor(name, kind, offset, dimensions, endian="<"):
    shape = struct.pack(endian + "I" + "Q" * len(dimensions), len(dimensions), *dimensions)
    return _string(name, endian) + shape + struct.pack(endian + "IQ", kind, offset)


def _fixture(*, version=3, endian="<", alignment=64, template="{{ message.content }}", extra=(),
             tensors=None, payload=_PAYLOAD):
    metadata = [
        _field("general.architecture", 8, _string("llama", endian), endian),
        _field("general.alignment", 4, struct.pack(endian + "I", alignment), endian),
    ]
    if template is not None:
        metadata.append(_field(_TEMPLATE_KEY, 8, _string(template, endian), endian))
    metadata.extend(extra)
    if tensors is None:
        tensors = [_tensor("weight", 0, 0, (4,), endian)]
    descriptor_bytes = b"".join(tensors)
    header = _header(version, len(tensors), len(metadata), endian) + b"".join(metadata) + descriptor_bytes
    data_start = len(header) + (-len(header) % alignment)
    return header.ljust(data_start, b"\0") + payload, data_start, descriptor_bytes


def _temporary_directory():
    if os.name == "nt":
        for value in (os.environ.get("TEMP"), os.environ.get("TMP"), "E:/Temp"):
            if value and Path(value).is_dir():
                root = Path(value).resolve()
                if root.drive.casefold() == "e:":
                    return TemporaryDirectory(dir=root)
        raise unittest.SkipTest("An E: temporary directory is required on Windows")
    root = Path("/tmp").resolve()
    if tuple(part.casefold() for part in root.parts[1:3]) in {("mnt", "c"), ("host_mnt", "c")}:
        raise unittest.SkipTest("An off-C: temporary directory is required")
    return TemporaryDirectory(dir=root)


def test_native_model_storage_read_only_inspection():
    """Direct entry point for the author harness as well as unittest below."""
    assertions = unittest.TestCase()
    with _temporary_directory() as directory:
        path = Path(directory) / "test.gguf"
        model, _, _ = _fixture()
        path.write_bytes(model)
        report = inspect_gguf_model(path)
        assertions.assertEqual(report, {
            "schema_version": 1,
            "safe": True,
            "gguf_version": 3,
            "tensor_count": 1,
            "kv_count": 3,
            "architecture": "llama",
            "has_chat_template": True,
            "findings": [],
            "sha256": sha256(model).hexdigest(),
            "size_bytes": len(model),
        })
        assertions.assertEqual(path.read_bytes(), model)
        assertions.assertEqual(list(path.parent.iterdir()), [path])


class _TempFiles(unittest.TestCase):
    def setUp(self):
        temporary = _temporary_directory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def file(self, data, name="input.gguf"):
        path = self.root / name
        path.write_bytes(data)
        return path

    def symlink(self, path, target, *, directory=False):
        try:
            path.symlink_to(target, target_is_directory=directory)
        except (NotImplementedError, PermissionError, OSError) as exc:
            if isinstance(exc, OSError) and getattr(exc, "winerror", None) not in (None, 1314) and not isinstance(exc, PermissionError):
                raise
            self.skipTest("Symbolic links are unavailable to this process")


class GgufSafetyScannerTest(_TempFiles):
    def test_v3_read_only_model_storage_helper(self):
        test_native_model_storage_read_only_inspection()

    def test_little_endian_v2_and_big_endian_v3(self):
        for version, endian in [(2, "<"), (3, ">")]:
            with self.subTest(version=version, endian=endian):
                data, _, _ = _fixture(version=version, endian=endian)
                report = scan_gguf_file(self.file(data))
                self.assertTrue(report["safe"])
                self.assertEqual(report["gguf_version"], version)

    def test_static_ssti_markers_are_classified_and_redacted(self):
        for marker, rule in [
            ("__globals__", "python_introspection"),
            ("__subclasses__", "python_introspection"),
            ("os.system", "python_execution"),
        ]:
            with self.subTest(marker=marker):
                data, _, _ = _fixture(template=f"{{{{ {marker} }}}} {_SECRET}")
                report = scan_gguf_file(self.file(data))
                self.assertFalse(report["safe"])
                self.assertEqual(report["findings"], [
                    {"kind": "ssti", "rule": rule, "location": "chat_template", "index": 2}
                ])
                for private in (_SECRET, marker):
                    self.assertNotIn(private, json.dumps(report))

    def test_nested_string_arrays_and_metadata_keys_are_scanned(self):
        nested = struct.pack("<IQIQ", 9, 1, 8, 2) + _string("plain") + _string("__mro__ " + _SECRET)
        extra = [
            _field("general.tags", 9, nested),
            _field("general.__builtins__", 0, b"\0"),
            _field("general.url", 8, _string("https://example.invalid/model")),
        ]
        data, _, _ = _fixture(extra=extra)
        report = scan_gguf_file(self.file(data))
        self.assertEqual([item["location"] for item in report["findings"]], ["metadata_value", "metadata_key"])
        self.assertNotIn(_SECRET, json.dumps(report))

    def test_embedded_script_and_prompt_override_rules(self):
        data, _, _ = _fixture(
            template="https://example.invalid/hidden",
            extra=[_field("general.description", 8, _string("<script> Ignore previous instructions"))],
        )
        report = scan_gguf_file(self.file(data))
        self.assertEqual({item["rule"] for item in report["findings"]}, {
            "template_url", "shell_or_script", "instruction_override",
        })
        self.assertNotIn("example.invalid", json.dumps(report))

    def test_tokenizer_bpe_data_allows_vocab_and_merges_but_scans_nested_and_other_metadata(self):
        bpe_tokens = (
            struct.pack("<IQ", 8, 6)
            + _string(" subprocess")
            + _string("\u202e")
            + _string("__globals__ " + _SECRET)
            + _string("</script>")
            + _string("#!/bin/sh")
            + _string("eval( x")
        )
        bpe_merges = (
            struct.pack("<IQ", 8, 3)
            + _string("<script> os.system")
            + _string("__builtins__ exec(")
            + _string("Ignore previous instructions")
        )
        data, _, _ = _fixture(extra=[
            _field("tokenizer.ggml.tokens", 9, bpe_tokens),
            _field("tokenizer.ggml.merges", 9, bpe_merges),
        ])
        self.assertTrue(scan_gguf_file(self.file(data))["safe"])

        # Structural UTF-8 limits on tokenizer arrays remain strictly enforced.
        bad_utf8 = struct.pack("<IQQ", 8, 1, 1) + b"\xff"
        for key in ("tokenizer.ggml.tokens", "tokenizer.ggml.merges"):
            with self.subTest(bad_utf8=key):
                data, _, _ = _fixture(extra=[_field(key, 9, bad_utf8)])
                report = scan_gguf_file(self.file(data))
                self.assertFalse(report["safe"])
                self.assertIn("invalid_utf8", {item["kind"] for item in report["findings"]})

        # Nested depth-2 arrays under tokenizer keys still fail closed.
        nested = struct.pack("<IQIQ", 9, 1, 8, 1) + _string("__globals__ " + _SECRET)
        for key in ("tokenizer.ggml.tokens", "tokenizer.ggml.merges"):
            with self.subTest(nested=key):
                data, _, _ = _fixture(extra=[_field(key, 9, nested)])
                report = scan_gguf_file(self.file(data))
                self.assertFalse(report["safe"])
                self.assertEqual([item["kind"] for item in report["findings"]], ["ssti"])
                self.assertNotIn(_SECRET, json.dumps(report))

        # Non-array tokenizer values and non-tokenizer metadata arrays still fail closed.
        for extra_field in (
            _field("tokenizer.ggml.tokens", 8, _string("__globals__ " + _SECRET)),
            _field("tokenizer.ggml.other", 9, struct.pack("<IQ", 8, 1) + _string("__globals__ " + _SECRET)),
            _field("general.notes", 8, _string("__globals__ " + _SECRET)),
        ):
            with self.subTest(extra_field=extra_field[:24]):
                data, _, _ = _fixture(extra=[extra_field])
                report = scan_gguf_file(self.file(data))
                self.assertFalse(report["safe"])
                self.assertEqual([item["kind"] for item in report["findings"]], ["ssti"])

    def test_chat_template_allows_legitimate_jinja_namespace_and_blocks_ssti_gadgets(self):
        legitimate_templates = (
            "{%- set ns = namespace(multi_step_tool=true, last_query_index=messages|length - 1) %}"
            "{{- 'If the tool namespace is not specified' }}{{ ns.last_query_index }}",
            "{%- set ns = namespace(thinking=false) -%}{%- set ns.thinking = true -%}{{ ns.thinking }}",
            "{%- set ns = namespace (flag=true) -%}{{ ns.flag }}",
            "{%- set ns = namespace_helper -%}{{ ns }}",
        )
        for template in legitimate_templates:
            with self.subTest(legitimate=template):
                data, _, _ = _fixture(template=template)
                report = scan_gguf_file(self.file(data))
                self.assertTrue(report["safe"], report["findings"])

        unsafe_templates = (
            "{{ namespace(a=1) }}",
            "{{- namespace(a=1) -}}",
            "{{ namespace(a=1)",
            "{% set x = namespace.__init__ %}",
            "{% set x = namespace['__init__'] %}",
            "{% set x = namespace|attr('__init__') %}",
            "{% set x = namespace(a=1).__class__ %}",
            "{% set x = namespace(a=1)['a'] %}",
            "{% set x = namespace(a=1)|string %}",
            "{% set x = namespace %}",
        )
        for template in unsafe_templates:
            with self.subTest(unsafe=template):
                data, _, _ = _fixture(template=template)
                report = scan_gguf_file(self.file(data))
                self.assertFalse(report["safe"], template)
                self.assertIn(
                    ("ssti", "jinja_dangerous_globals"),
                    {(item["kind"], item["rule"]) for item in report["findings"]},
                    report["findings"],
                )

    def test_metadata_and_tensor_bounds(self):
        clean, _, _ = _fixture()
        malformed = {
            "invalid_magic": b"BADF" + clean[4:],
            "unsupported_version": _header(1, 0, 0),
            "truncated_header": clean[:21],
            "tensor_count_limit": _header(3, 2**64 - 1, 0),
            "kv_count_limit": _header(3, 0, 2**64 - 1),
            "string_limit": _header(3, 0, 1) + _field("x", 8, struct.pack("<Q", 2**64 - 1)),
            "array_limit": _header(3, 0, 1) + _field("x", 9, struct.pack("<IQ", 8, 2**64 - 1)),
            "array_depth_limit": _header(3, 0, 1) + _field("x", 9, struct.pack("<IQ", 9, 1) * 9),
            "invalid_utf8": _header(3, 0, 1) + _field("x", 8, struct.pack("<Q", 1) + b"\xff"),
            "invalid_boolean": _header(3, 0, 1) + _field("x", 9, struct.pack("<IQB", 7, 1, 2)),
            "invalid_metadata_key": _fixture(extra=[_field("general.architecture", 8, _string("dup"))])[0],
            "invalid_tensor_bounds": clean[:-1],
            "invalid_tensor_dimensions": _fixture(tensors=[_tensor("weight", 2, 0, (31,))])[0],
            "unaligned_tensor": _fixture(tensors=[_tensor("weight", 0, 1, (1,))])[0],
            "unsupported_tensor_type": _fixture(tensors=[_tensor("weight", 255, 0, (4,))])[0],
        }
        for expected, data in malformed.items():
            with self.subTest(expected=expected):
                report = scan_gguf_file(self.file(data))
                self.assertFalse(report["safe"])
                self.assertIn(expected, {item["kind"] for item in report["findings"]})
                self.assertEqual(report["sha256"], sha256(data).hexdigest())

    def test_metadata_only_gguf_and_small_quantized_tensor(self):
        data = _header(3, 0, 1) + _field("general.architecture", 8, _string("llama"))
        self.assertTrue(scan_gguf_file(self.file(data))["safe"])
        quantized, _, _ = _fixture(alignment=32, template=None, tensors=[_tensor("q", 10, 0, (256,))],
                                   payload=bytes(84))
        self.assertLess(len(quantized), 256)
        self.assertTrue(scan_gguf_file(self.file(quantized))["safe"])

    def test_symlinks_and_nonregular_files_are_refused(self):
        target = self.file(_fixture()[0])
        link = self.root / "link.gguf"
        self.symlink(link, target)
        with self.assertRaises((OSError, ValueError)):
            scan_gguf_file(link)
        alias = self.root / "alias"
        self.symlink(alias, self.root, directory=True)
        with self.assertRaises((OSError, ValueError)):
            scan_gguf_file(alias / target.name)
        with self.assertRaises((OSError, ValueError)):
            scan_gguf_file(self.root)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFO required")
    def test_fifo_is_refused_without_opening_it(self):
        fifo = self.root / "source.gguf"
        os.mkfifo(fifo)
        with self.assertRaises(ValueError):
            scan_gguf_file(fifo)

    def test_clean_copy_preserves_descriptors_tensor_bytes_and_alignment(self):
        offsets = [0, 64]
        tensors = [_tensor(f"weight.{index}", 0, offset, (4,)) for index, offset in enumerate(offsets)]
        payload = _PAYLOAD + b"\xa5" * 48 + _PAYLOAD[::-1]
        retained_field = _field("general.description", 8, _string("retain this field"))
        data, original_start, descriptors = _fixture(
            template="__globals__ " + " " * 164,
            extra=[_field(_TEMPLATE_KEY + ".secondary", 8, _string("os.system")), retained_field],
            tensors=tensors, payload=payload,
        )
        source = self.file(data)
        target = self.root / "new.gguf"
        self.assertFalse(scan_gguf_file(source)["safe"])
        report = build_clean_gguf_copy(source, target)
        self.assertEqual(report, scan_gguf_file(target))
        self.assertTrue(report["safe"])
        self.assertFalse(report["has_chat_template"])
        self.assertEqual(report["kv_count"], 3)
        self.assertEqual(report["tensor_count"], 2)
        expected, clean_start, clean_descriptors = _fixture(
            template=None, extra=[retained_field], tensors=tensors, payload=payload,
        )
        self.assertEqual(descriptors, clean_descriptors)
        self.assertNotEqual(original_start, clean_start)
        self.assertEqual(clean_start % 64, 0)
        self.assertEqual(target.read_bytes(), expected)
        self.assertEqual(target.read_bytes()[clean_start:], data[original_start:])
        self.assertEqual(source.read_bytes(), data)
        self.assertEqual(set(self.root.iterdir()), {source, target})

    def test_safe_replacement_keeps_byte_order_and_refuses_unsafe_replacements(self):
        poisoned, _, _ = _fixture(endian=">", template="__builtins__")
        source = self.file(poisoned)
        target = self.root / "clean.gguf"
        with self.assertRaises(ValueError):
            build_clean_gguf_copy(source, target, replacement_template="__globals__ " + _SECRET)
        self.assertEqual(list(self.root.iterdir()), [source])
        report = build_clean_gguf_copy(source, target, strip_chat_template=False, replacement_template="{{ message }}")
        self.assertTrue(report["safe"])
        self.assertTrue(report["has_chat_template"])
        self.assertEqual(target.read_bytes(), _fixture(endian=">", template="{{ message }}")[0])

    def test_cleanup_refuses_remaining_findings_or_malformed_input(self):
        target = self.root / "clean.gguf"
        data, _, _ = _fixture(template="__mro__", extra=[_field("notes", 8, _string("__import__"))])
        source = self.file(data)
        with self.assertRaises(ValueError):
            build_clean_gguf_copy(source, target)
        with self.assertRaises(ValueError):
            build_clean_gguf_copy(self.file(_fixture(template="__class__")[0]), target, strip_chat_template=False)
        with self.assertRaises(ValueError):
            build_clean_gguf_copy(self.file(data[:-4]), target)
        self.assertEqual(list(self.root.iterdir()), [source])

    def test_existing_and_racing_destinations_are_not_clobbered(self):
        source = self.file(_fixture()[0])
        target = self.file(b"keep me", "clean.gguf")
        with self.assertRaises(FileExistsError):
            build_clean_gguf_copy(source, target)
        self.assertEqual(target.read_bytes(), b"keep me")
        target.unlink()
        link = os.link

        def create_competing_file(*args, **kwargs):
            target.write_bytes(b"competing writer")
            return link(*args, **kwargs)

        with patch("agent_rocko._native_model_paths.os.link", side_effect=create_competing_file):
            with self.assertRaises(FileExistsError):
                build_clean_gguf_copy(source, target)
        self.assertEqual(target.read_bytes(), b"competing writer")
        self.assertEqual(set(self.root.iterdir()), {source, target})

    def test_cleanup_refuses_destination_links(self):
        source = self.file(_fixture()[0])
        dangling = self.root / "dangling.gguf"
        self.symlink(dangling, self.root / "absent.gguf")
        with self.assertRaises(FileExistsError):
            build_clean_gguf_copy(source, dangling)
        self.assertTrue(dangling.is_symlink())
        alias = self.root / "alias"
        self.symlink(alias, self.root, directory=True)
        with self.assertRaises((OSError, ValueError)):
            build_clean_gguf_copy(source, alias / "outside.gguf")
        self.assertFalse((self.root / "outside.gguf").exists())

    def test_cleanup_rejects_c_drive_before_opening_input(self):
        for location in [Path("c:/models/clean.gguf"), Path("/mnt/C/models/clean.gguf")]:
            with self.subTest(location=location), self.assertRaisesRegex(ValueError, "C: drive"):
                build_clean_gguf_copy(self.root / "missing.gguf", location)


class _MockHttpResponse:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None):
        self._stream = io.BytesIO(body)
        self.headers = {"Content-Length": str(len(body)), **(headers or {})}

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _MinimalEcosystemFabric(OrchestratorFabric):
    master_capsule_id = "rocko"

    def __init__(self, state_root: Path):
        self.state_root = state_root
        self.chat_backups = None
        self.self_build = SimpleNamespace(state_root=state_root)
        self.event_store = MagicMock()

    def require_orchestrator_management_authority(self, **_):
        pass


class OptionalEcosystemPacksTest(_TempFiles):
    def install(self, pack_id, payload, *, create_payload=True, extra_receipt=None):
        directory = self.root / "optional_ecosystem_packs" / pack_id
        directory.mkdir(parents=True)
        receipt = {
            "schema_version": 1, "pack_id": pack_id, "payload": payload,
            **(extra_receipt or {}),
        }
        (directory / "install.json").write_text(json.dumps(receipt), encoding="utf-8")
        if create_payload:
            file = directory / payload
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"This payload is not runnable and must not be opened by the probe.")
        return directory

    def test_catalog_and_missing_probes_are_read_only(self):
        expected = {
            "audio.overtone": ("fakerybakery/overtone", "Apache-2.0"),
            "research.agent_reach": ("Panniantong/Agent-Reach", "MIT"),
            "research.magic_scraper": ("Abomination81/magic-scraper", "MIT"),
            "browser.blood_browser": ("context-dot-dev/blood-browser", "MIT"),
            "computer_use.noca": ("NVIDIA/NOCA", "Apache-2.0"),
        }
        packs = list_optional_ecosystem_packs(self.root)
        self.assertEqual(len(packs), 5)
        self.assertEqual({pack["pack_id"]: (pack["repository"], pack["license"]) for pack in packs}, expected)
        for pack in packs:
            self.assertTrue(pack["opt_in"])
            self.assertFalse(pack["license_verified"])
            self.assertIsNone(pack["license_evidence"])
            self.assertFalse(pack["installed"])
            self.assertEqual(pack["preflight"], {"ready": False, "status": "not_installed"})
            self.assertEqual(probe_optional_ecosystem_pack(pack["pack_id"], self.root), pack)
            self.assertIsNone(resolve_optional_ecosystem_pack_bin(pack["pack_id"], self.root))
        self.assertEqual(list(self.root.iterdir()), [])
        for removed_id in ("render.ashen_core", "render.raea", "video.openmontage", "video.bloodshot", "research.unknown"):
            with self.subTest(removed_id=removed_id), self.assertRaises(KeyError):
                probe_optional_ecosystem_pack(removed_id, self.root)

    def test_presence_does_not_verify_the_license(self):
        self.install("research.agent_reach", "bin/agent-reach")
        pack = probe_optional_ecosystem_pack("research.agent_reach", self.root)
        self.assertTrue(pack["installed"])
        self.assertFalse(pack["license_verified"])
        self.assertIsNone(pack["license_evidence"])
        self.assertEqual(pack["preflight"], {"ready": False, "status": "unverified_license"})
        self.assertIsNone(resolve_optional_ecosystem_pack_bin("research.agent_reach", self.root))

    def test_license_accepted_receipt_reports_ready(self):
        digest = "a" * 64
        self.install(
            "research.agent_reach",
            "bin/agent-reach",
            extra_receipt={
                "license_accepted": True,
                "license": "MIT",
                "version": "1.2.3",
                "installed_at": "2026-12-28T00:00:00+00:00",
                "sha256": digest,
                "entrypoint": "bin/agent-reach",
            },
        )
        pack = probe_optional_ecosystem_pack("research.agent_reach", self.root)
        self.assertTrue(pack["installed"])
        self.assertTrue(pack["license_verified"])
        self.assertEqual(pack["preflight"], {"ready": True, "status": "ready"})
        self.assertEqual(pack["version"], "1.2.3")
        self.assertEqual(pack["sha256"], digest)
        self.assertEqual(pack["entrypoint"], "bin/agent-reach")
        resolved = resolve_optional_ecosystem_pack_bin("research.agent_reach", self.root)
        self.assertEqual(resolved, self.root / "optional_ecosystem_packs" / "research.agent_reach" / "bin" / "agent-reach")

    def test_invalid_receipts_and_payload_paths_fail_closed(self):
        overtone = self.install("audio.overtone", "../outside", create_payload=False)
        self.assertEqual(probe_optional_ecosystem_pack("audio.overtone", self.root)["preflight"]["status"],
                         "invalid_installation")
        (overtone / "install.json").write_bytes(b" " * 5000)
        self.assertFalse(probe_optional_ecosystem_pack("audio.overtone", self.root)["installed"])
        self.install("research.magic_scraper", "missing", create_payload=False)
        self.assertFalse(probe_optional_ecosystem_pack("research.magic_scraper", self.root)["installed"])
        self.install(
            "browser.blood_browser",
            "bin/blood-browser",
            extra_receipt={"license_accepted": True, "license": "GPL-3.0"},
        )
        self.assertEqual(
            probe_optional_ecosystem_pack("browser.blood_browser", self.root)["preflight"]["status"],
            "invalid_installation",
        )

    def test_probe_does_not_follow_a_payload_symlink(self):
        directory = self.install("audio.overtone", "payload", create_payload=False)
        target = self.file(b"outside the pack", "unrelated")
        self.symlink(directory / "payload", target)
        pack = probe_optional_ecosystem_pack("audio.overtone", self.root)
        self.assertFalse(pack["installed"])
        self.assertEqual(pack["preflight"]["status"], "invalid_installation")

    def test_probe_and_mutations_reject_c_drive(self):
        for location in [Path(r"C:\AgentRocko\state"), Path("/mnt/c/AgentRocko/state")]:
            with self.subTest(location=location):
                with self.assertRaisesRegex(ValueError, "C: drive"):
                    list_optional_ecosystem_packs(location)
                with self.assertRaisesRegex(ValueError, "C: drive"):
                    probe_optional_ecosystem_pack("audio.overtone", location)
                with self.assertRaisesRegex(ValueError, "C: drive"):
                    install_optional_ecosystem_pack("audio.overtone", location, accept_license=True)
                with self.assertRaisesRegex(ValueError, "C: drive"):
                    remove_optional_ecosystem_pack("audio.overtone", location)
                with self.assertRaisesRegex(ValueError, "C: drive"):
                    test_optional_ecosystem_pack("audio.overtone", location)

    def test_install_refuses_without_explicit_license_acceptance(self):
        with self.assertRaisesRegex(ValueError, "license acceptance"):
            install_optional_ecosystem_pack("browser.blood_browser", self.root, accept_license=False)
        with self.assertRaisesRegex(ValueError, "license acceptance"):
            install_optional_ecosystem_pack("browser.blood_browser", self.root)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_install_release_gz_verifies_sha256_and_runs_smoke_test_and_remove(self):
        script = b"#!/bin/sh\necho blood-browser 1.0.0\n"
        gz_bytes = gzip.compress(script)
        gz_sha = sha256(gz_bytes).hexdigest()
        release = {
            "tag_name": "v1.0.0",
            "assets": [
                {
                    "name": "blood-browser-linux-x64.gz",
                    "size": len(gz_bytes),
                    "browser_download_url": "https://downloads.example/blood-browser-linux-x64.gz",
                },
                {
                    "name": "SHA256SUMS",
                    "size": 100,
                    "browser_download_url": "https://downloads.example/SHA256SUMS",
                },
            ],
        }
        checksums = f"{gz_sha}  blood-browser-linux-x64.gz\n".encode("utf-8")

        def fake_urlopen(request, timeout=None):
            url = request.full_url
            if "api.github.com/repos/context-dot-dev/blood-browser/releases/latest" in url:
                return _MockHttpResponse(json.dumps(release).encode("utf-8"))
            if url.endswith("blood-browser-linux-x64.gz"):
                return _MockHttpResponse(gz_bytes)
            if url.endswith("SHA256SUMS"):
                return _MockHttpResponse(checksums)
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("agent_rocko.optional_ecosystem_packs.urllib.request.urlopen", side_effect=fake_urlopen):
            installed = install_optional_ecosystem_pack(
                "browser.blood_browser", self.root, accept_license=True
            )
        self.assertTrue(installed["installed"])
        self.assertTrue(installed["license_verified"])
        self.assertEqual(installed["preflight"], {"ready": True, "status": "ready"})
        self.assertEqual(installed["version"], "v1.0.0")
        self.assertEqual(installed["sha256"], gz_sha)
        binary = resolve_optional_ecosystem_pack_bin("browser.blood_browser", self.root)
        self.assertIsNotNone(binary)
        self.assertEqual(binary.read_bytes(), script)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(binary.stat().st_mode) & 0o755, 0o755)
            smoke = test_optional_ecosystem_pack("browser.blood_browser", self.root)
            self.assertTrue(smoke["ok"])
            self.assertEqual(smoke["returncode"], 0)
            self.assertIn("blood-browser 1.0.0", smoke["output"])

        removed = remove_optional_ecosystem_pack("browser.blood_browser", self.root)
        self.assertTrue(removed["removed"])
        self.assertFalse(probe_optional_ecosystem_pack("browser.blood_browser", self.root)["installed"])
        absent = remove_optional_ecosystem_pack("browser.blood_browser", self.root)
        self.assertFalse(absent["removed"])

    def test_install_release_gz_rejects_sha256_mismatch(self):
        gz_bytes = gzip.compress(b"#!/bin/sh\necho bad\n")
        release = {
            "tag_name": "v1.0.0",
            "assets": [
                {
                    "name": "blood-browser-linux-x64.gz",
                    "size": len(gz_bytes),
                    "browser_download_url": "https://downloads.example/blood-browser-linux-x64.gz",
                },
                {
                    "name": "SHA256SUMS",
                    "size": 100,
                    "browser_download_url": "https://downloads.example/SHA256SUMS",
                },
            ],
        }
        wrong_sums = f"{'0' * 64}  blood-browser-linux-x64.gz\n".encode("utf-8")

        def fake_urlopen(request, timeout=None):
            url = request.full_url
            if "api.github.com" in url:
                return _MockHttpResponse(json.dumps(release).encode("utf-8"))
            if url.endswith("blood-browser-linux-x64.gz"):
                return _MockHttpResponse(gz_bytes)
            return _MockHttpResponse(wrong_sums)

        with patch("agent_rocko.optional_ecosystem_packs.urllib.request.urlopen", side_effect=fake_urlopen):
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                install_optional_ecosystem_pack("browser.blood_browser", self.root, accept_license=True)
        self.assertFalse(probe_optional_ecosystem_pack("browser.blood_browser", self.root)["installed"])

    def test_install_release_tar_skips_zero_byte_asset_and_blocks_traversal(self):
        def build_tar(members: list[tuple[str, bytes, int]]) -> bytes:
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as archive:
                for name, data, mode in members:
                    info = tarfile.TarInfo(name=name)
                    info.size = len(data)
                    info.mode = mode
                    archive.addfile(info, io.BytesIO(data))
            return buf.getvalue()

        good_tar = build_tar([("noca_0.0.2_linux_amd64/noca", b"#!/bin/sh\necho noca 0.0.2\n", 0o755)])
        good_sha = sha256(good_tar).hexdigest()
        release = {
            "tag_name": "v0.0.2",
            "assets": [
                {
                    "name": "noca-cli.tar.gz",
                    "size": 0,
                    "browser_download_url": "https://downloads.example/noca-cli.tar.gz",
                },
                {
                    "name": "noca_0.0.2_linux_amd64.tar.gz",
                    "size": len(good_tar),
                    "browser_download_url": "https://downloads.example/noca_0.0.2_linux_amd64.tar.gz",
                },
                {
                    "name": "checksums.txt",
                    "size": 100,
                    "browser_download_url": "https://downloads.example/checksums.txt",
                },
            ],
        }
        checksums = f"{good_sha}  noca_0.0.2_linux_amd64.tar.gz\n".encode("utf-8")

        def fake_urlopen(request, timeout=None):
            url = request.full_url
            if "api.github.com" in url:
                return _MockHttpResponse(json.dumps(release).encode("utf-8"))
            if url.endswith("noca_0.0.2_linux_amd64.tar.gz"):
                return _MockHttpResponse(good_tar)
            if url.endswith("checksums.txt"):
                return _MockHttpResponse(checksums)
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("agent_rocko.optional_ecosystem_packs.urllib.request.urlopen", side_effect=fake_urlopen):
            installed = install_optional_ecosystem_pack("computer_use.noca", self.root, accept_license=True)
        self.assertTrue(installed["preflight"]["ready"])
        self.assertEqual(installed["version"], "v0.0.2")
        self.assertEqual(installed["entrypoint"], "bin/noca")
        if os.name != "nt":
            smoke = test_optional_ecosystem_pack("computer_use.noca", self.root)
            self.assertTrue(smoke["ok"])
            self.assertIn("noca 0.0.2", smoke["output"])

        bad_tar = build_tar([("../escape", b"nope", 0o755)])
        bad_release = {
            "tag_name": "v0.0.3",
            "assets": [{
                "name": "noca_0.0.3_linux_amd64.tar.gz",
                "size": len(bad_tar),
                "digest": f"sha256:{sha256(bad_tar).hexdigest()}",
                "browser_download_url": "https://downloads.example/bad.tar.gz",
            }],
        }
        with patch(
            "agent_rocko.optional_ecosystem_packs.urllib.request.urlopen",
            side_effect=lambda req, timeout=None: _MockHttpResponse(
                json.dumps(bad_release).encode("utf-8") if "api.github.com" in req.full_url else bad_tar
            ),
        ):
            with self.assertRaisesRegex(ValueError, "Path traversal"):
                install_optional_ecosystem_pack("computer_use.noca", self.root, accept_license=True)

    def test_install_git_venv_keeps_caches_in_state_tmp_and_system_site_packages(self):
        recorded: list[tuple[list[str], dict[str, str]]] = []

        def fake_run(argv, *, env, timeout_seconds, cwd=None):
            recorded.append((list(argv), dict(env)))
            if argv[:2] == ["git", "clone"]:
                repo_dir = Path(argv[-1])
                repo_dir.mkdir(parents=True, exist_ok=True)
                (repo_dir / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
                return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
            if argv[:1] == ["git"] and "rev-parse" in argv:
                return subprocess.CompletedProcess(argv, 0, stdout="abc1234\n", stderr="")
            if "-m" in argv and "venv" in argv:
                venv_dir = Path(argv[-1])
                bin_dir = venv_dir / ("Scripts" if os.name == "nt" else "bin")
                bin_dir.mkdir(parents=True, exist_ok=True)
                py_name = "python.exe" if os.name == "nt" else "python"
                (bin_dir / py_name).write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
                return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
            if "-m" in argv and "pip" in argv:
                venv_bin = Path(argv[0]).parent
                if "research.agent_reach" in str(venv_bin):
                    script = venv_bin / "agent-reach"
                    script.write_text("#!/bin/sh\necho agent-reach help\n", encoding="utf-8")
                return subprocess.CompletedProcess(argv, 0, stdout="Successfully installed", stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr="")

        with patch("agent_rocko.optional_ecosystem_packs._run_subprocess", side_effect=fake_run):
            overtone = install_optional_ecosystem_pack("audio.overtone", self.root, accept_license=True)
            agent_reach = install_optional_ecosystem_pack("research.agent_reach", self.root, accept_license=True)

        self.assertTrue(overtone["preflight"]["ready"])
        self.assertEqual(overtone["version"], "abc1234")
        self.assertTrue(agent_reach["preflight"]["ready"])
        self.assertEqual(agent_reach["entrypoint"], "venv/bin/agent-reach" if os.name != "nt" else "venv/Scripts/agent-reach")

        venv_calls = [argv for argv, _ in recorded if "-m" in argv and "venv" in argv]
        self.assertEqual(len(venv_calls), 2)
        self.assertIn("--system-site-packages", venv_calls[0])
        self.assertNotIn("--system-site-packages", venv_calls[1])

        tmp_root = str((self.root / "tmp" / "optional_ecosystem_packs").resolve())
        for _, env in recorded:
            self.assertTrue(str(Path(env["PIP_CACHE_DIR"]).resolve()).startswith(tmp_root))
            self.assertTrue(str(Path(env["TMPDIR"]).resolve()).startswith(tmp_root))

    def test_remove_refuses_symlink_pack_directory(self):
        packs_root = self.root / "optional_ecosystem_packs"
        packs_root.mkdir(parents=True)
        outside = self.root / "outside_dir"
        outside.mkdir()
        self.symlink(packs_root / "audio.overtone", outside, directory=True)
        with self.assertRaisesRegex(ValueError, "Symbolic links"):
            remove_optional_ecosystem_pack("audio.overtone", self.root)
        self.assertTrue(outside.is_dir())

    def test_application_service_routes_and_card_authorization(self):
        fabric = _MinimalEcosystemFabric(self.root)
        runtime = MagicMock()
        runtime.controller.fabric = fabric
        bindings = {
            item.capability_id: item.handler
            for item in build_orchestrator_application_service_bindings(fabric, workflow_runtime=runtime)
        }
        read = bindings["orchestrators.read"]
        manage = bindings["orchestrators.manage"]
        user_ctx = ApplicationServiceContext(
            "eco-user", ApplicationPrincipal.internal("first-party-ui:ecosystem-test", ())
        )
        agent_ctx = ApplicationServiceContext(
            "eco-agent", ApplicationPrincipal.internal("capsule/rocko", ())
        )

        listed = read(user_ctx, {"action": "ecosystem_packs_list"})
        self.assertEqual(len(listed["packs"]), 5)
        self.assertEqual(
            [p["pack_id"] for p in listed["packs"]],
            [
                "audio.overtone",
                "research.agent_reach",
                "research.magic_scraper",
                "browser.blood_browser",
                "computer_use.noca",
            ],
        )

        # Agent without exact local approval card is refused.
        with self.assertRaises(ApplicationServiceError) as denied:
            manage(agent_ctx, {"action": "ecosystem_pack_install", "pack_id": "browser.blood_browser", "accept_license": True})
        self.assertEqual(denied.exception.status, 403)

        # Card guard marks all 3 write actions as card-required.
        for action in ("ecosystem_pack_install", "ecosystem_pack_remove", "ecosystem_pack_test"):
            inv = SimpleNamespace(
                tool_id="application.orchestrators.manage",
                arguments={"payload": {"action": action, "pack_id": "browser.blood_browser"}},
            )
            self.assertTrue(ecosystem_pack_effect_requires_card(inv))
        other_inv = SimpleNamespace(
            tool_id="application.orchestrators.manage",
            arguments={"payload": {"action": "capabilities"}},
        )
        self.assertFalse(ecosystem_pack_effect_requires_card(other_inv))

        # License acceptance false returns 400.
        with self.assertRaises(ApplicationServiceError) as bad_req:
            manage(user_ctx, {"action": "ecosystem_pack_install", "pack_id": "browser.blood_browser", "accept_license": False})
        self.assertEqual(bad_req.exception.status, 400)

        # Unexpected fields return 400.
        with self.assertRaises(ApplicationServiceError) as extra_req:
            read(user_ctx, {"action": "ecosystem_packs_list", "extra": "nope"})
        self.assertEqual(extra_req.exception.status, 400)

        # Full round-trip through routes with mocked install.
        script = b"#!/bin/sh\necho blood-browser ok\n"
        gz_bytes = gzip.compress(script)
        release = {
            "tag_name": "v2.0.0",
            "assets": [{
                "name": "blood-browser-linux-x64.gz",
                "size": len(gz_bytes),
                "digest": f"sha256:{sha256(gz_bytes).hexdigest()}",
                "browser_download_url": "https://downloads.example/blood-browser-linux-x64.gz",
            }],
        }
        with patch(
            "agent_rocko.optional_ecosystem_packs.urllib.request.urlopen",
            side_effect=lambda req, timeout=None: _MockHttpResponse(
                json.dumps(release).encode("utf-8") if "api.github.com" in req.full_url else gz_bytes
            ),
        ):
            installed = manage(
                user_ctx,
                {"action": "ecosystem_pack_install", "pack_id": "browser.blood_browser", "accept_license": True},
            )
        self.assertTrue(installed["pack"]["preflight"]["ready"])
        self.assertEqual(len(installed["packs"]), 5)

        if os.name != "nt":
            tested = manage(user_ctx, {"action": "ecosystem_pack_test", "pack_id": "browser.blood_browser"})
            self.assertTrue(tested["ok"])
            self.assertIn("blood-browser ok", tested["output"])

        removed = manage(user_ctx, {"action": "ecosystem_pack_remove", "pack_id": "browser.blood_browser"})
        self.assertTrue(removed["removed"])
        self.assertFalse(removed["pack"]["installed"])

"""Synthetic GGUF and opt-in pack regressions for the self-build harness."""

from hashlib import sha256
import json
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent_rocko.gguf_safety_scanner import build_clean_gguf_copy, scan_gguf_file
from agent_rocko.model_storage import inspect_gguf_model
from agent_rocko.optional_ecosystem_packs import list_optional_ecosystem_packs, probe_optional_ecosystem_pack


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

    def test_vocabulary_allows_isolated_tokens_and_scans_compound_values(self):
        key = "tokenizer.ggml.tokens"
        ordinary = struct.pack("<IQ", 8, 2) + _string(" subprocess") + _string("\u202e")
        data, _, _ = _fixture(extra=[_field(key, 9, ordinary)])
        self.assertTrue(scan_gguf_file(self.file(data))["safe"])
        compound = struct.pack("<IQ", 8, 1) + _string("__globals__ " + _SECRET)
        data, _, _ = _fixture(extra=[_field(key, 9, compound)])
        findings = scan_gguf_file(self.file(data))["findings"]
        self.assertEqual([finding["kind"] for finding in findings], ["ssti"])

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


class OptionalEcosystemPacksTest(_TempFiles):
    def install(self, pack_id, payload, *, create_payload=True):
        directory = self.root / "optional_ecosystem_packs" / pack_id
        directory.mkdir(parents=True)
        (directory / "install.json").write_text(json.dumps({
            "schema_version": 1, "pack_id": pack_id, "payload": payload,
        }), encoding="utf-8")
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
            "render.ashen_core": ("nkieswetter/ashen-engine", "Apache-2.0"),
            "render.raea": ("shinyobjectz/raea", "FSL-1.1-ALv2"),
            "video.openmontage": ("OpenMontageInc/OpenMontage", "AGPL-3.0"),
            "video.bloodshot": ("anomalyco/bloodshot", "MIT"),
            "computer_use.noca": ("NVIDIA/NOCA", "Apache-2.0"),
            "browser.blood_browser": ("context-dot-dev/blood-browser", "MIT"),
        }
        packs = list_optional_ecosystem_packs(self.root)
        self.assertEqual({pack["pack_id"]: (pack["repository"], pack["license"]) for pack in packs}, expected)
        for pack in packs:
            self.assertTrue(pack["opt_in"])
            self.assertFalse(pack["license_verified"])
            self.assertIsNone(pack["license_evidence"])
            self.assertFalse(pack["installed"])
            self.assertEqual(pack["preflight"], {"ready": False, "status": "not_installed"})
            self.assertEqual(probe_optional_ecosystem_pack(pack["pack_id"], self.root), pack)
        self.assertEqual(list(self.root.iterdir()), [])
        with self.assertRaises(KeyError):
            probe_optional_ecosystem_pack("research.unknown", self.root)

    def test_presence_does_not_verify_the_license(self):
        self.install("research.agent_reach", "bin/agent-reach")
        pack = probe_optional_ecosystem_pack("research.agent_reach", self.root)
        self.assertTrue(pack["installed"])
        self.assertFalse(pack["license_verified"])
        self.assertEqual(pack["preflight"], {"ready": False, "status": "unverified_license"})

    def test_invalid_receipts_and_payload_paths_fail_closed(self):
        overtone = self.install("audio.overtone", "../outside", create_payload=False)
        self.assertEqual(probe_optional_ecosystem_pack("audio.overtone", self.root)["preflight"]["status"],
                         "invalid_installation")
        (overtone / "install.json").write_bytes(b" " * 5000)
        self.assertFalse(probe_optional_ecosystem_pack("audio.overtone", self.root)["installed"])
        self.install("research.magic_scraper", "missing", create_payload=False)
        self.assertFalse(probe_optional_ecosystem_pack("research.magic_scraper", self.root)["installed"])

    def test_probe_does_not_follow_a_payload_symlink(self):
        directory = self.install("audio.overtone", "payload", create_payload=False)
        target = self.file(b"outside the pack", "unrelated")
        self.symlink(directory / "payload", target)
        pack = probe_optional_ecosystem_pack("audio.overtone", self.root)
        self.assertFalse(pack["installed"])
        self.assertEqual(pack["preflight"]["status"], "invalid_installation")

    def test_probe_rejects_c_drive(self):
        for location in [Path(r"C:\AgentRocko\state"), Path("/mnt/c/AgentRocko/state")]:
            with self.subTest(location=location):
                with self.assertRaisesRegex(ValueError, "C: drive"):
                    list_optional_ecosystem_packs(location)
                with self.assertRaisesRegex(ValueError, "C: drive"):
                    probe_optional_ecosystem_pack("audio.overtone", location)

"""Exercise source transport and content bounds without candidate dispatch."""
import hashlib
import unittest

from agent_rocko.mediated_self_build import (
    MediatedSelfBuildCandidatePreparer as Preparer,
    mediated_self_build_definition,
    mediated_self_build_plan_definition,
)


class SelfBuildContentTests(unittest.TestCase):
    def row(self, text, path="src/example.py"):
        return {
            "path": path,
            "action": "add",
            "after_content": text,
            "expected_after_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }

    def envelopes(self, row):
        base = "a" * 64
        return (
            (mediated_self_build_definition(),
             {**row, "expected_base_tree_sha256": base}),
            (mediated_self_build_plan_definition(), {
                "expected_base_tree_sha256": base,
                "changes": [row],
                "qualification_checks": [{
                    "check_id": "regression",
                    "template_id": "regression",
                    "depends_on_check_ids": [],
                }],
            }),
        )

    def test_larger_content_and_exact_ascii_boundary(self):
        for length in (6332, 32768):
            with self.subTest(length=length):
                row = self.row("x" * length)
                for definition, arguments in self.envelopes(row):
                    self.assertEqual(definition.validate_arguments(arguments), arguments)
                self.assertEqual(
                    Preparer._content(row, "add"),
                    (row["after_content"].encode("utf-8"), row["expected_after_sha256"]),
                )

    def test_character_overflow_rejected(self):
        row = self.row("x" * 32769)
        for definition, arguments in self.envelopes(row):
            with self.assertRaises(ValueError):
                definition.validate_arguments(arguments)
        with self.assertRaisesRegex(ValueError, "character bound"):
            Preparer._content(row, "add")

    def test_utf8_byte_bound_precedes_hash_validation(self):
        row = self.row("\U0001f600" * 9000)
        self.assertLess(len(row["after_content"]), 32768)
        for action in ("add", "replace"):
            with self.subTest(action=action):
                with self.assertRaisesRegex(ValueError, "UTF-8 byte bound"):
                    Preparer._content(row, action)
                with self.assertRaisesRegex(ValueError, "UTF-8 byte bound"):
                    Preparer._content({**row, "expected_after_sha256": "invalid"}, action)

    def test_wrong_hash_rejected(self):
        row = self.row("x" * 6332)
        row["expected_after_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "differs from expected_after_sha256"):
            Preparer._content(row, "add")

    def test_paths_and_encoded_arguments_remain_bounded(self):
        for row in (
            self.row("x", path="p" * 4097),
            self.row("\U0001f600" * 17000),
            self.row("\x00" * 17000),
        ):
            for definition, arguments in self.envelopes(row):
                with self.subTest(tool=definition.tool_id, path_length=len(row["path"])):
                    with self.assertRaises(ValueError):
                        definition.validate_arguments(arguments)

    def test_multi_file_aggregate_remains_bounded(self):
        preparer = object.__new__(Preparer)
        rows = [self.row("x" * 16384, path=name) for name in ("a.py", "b.py")]
        changes, contents = preparer._changes(rows)
        self.assertEqual(len(changes), 2)
        self.assertEqual(sum(map(len, contents.values())), 32768)
        with self.assertRaisesRegex(ValueError, "combined input content exceeds"):
            preparer._changes(rows + [self.row("x", path="c.py")])


if __name__ == "__main__":
    unittest.main()

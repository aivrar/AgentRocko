"""Check kind-specific directory purposes in the implementation map."""
import json
import sqlite3
import unittest

from agent_rocko.implementation_map import rebuild_map


class AreaDescriptions(unittest.TestCase):
    def test_directory_purposes(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE implementation_files(path TEXT PRIMARY KEY, role TEXT, language TEXT,
                                              summary TEXT, size_bytes INTEGER);
            CREATE TABLE implementation_relations(path TEXT, target_name TEXT, kind TEXT);
            CREATE TABLE implementation_symbols(path TEXT, qualified_name TEXT, line INTEGER);
            CREATE TABLE implementation_map(path TEXT, kind TEXT, directory INTEGER, entry TEXT,
                                            PRIMARY KEY(path,kind,directory));
        """)
        own = ("config", "config/product", "contracts", "contracts/product", "engines",
               "engines/comfy", "engines/omni", "src/agent_rocko/ui",
               "src/agent_rocko/self_build_tests", "packaging", "native",
               "config/product/harness-library")
        external = {
            "vendor": ("engines/comfy/upstream", "src/agent_rocko/vendor"),
            "donor": ("config/product/donor-source", "config/product/harness-library/tq-source"),
        }
        areas = [*own, *external["vendor"], *external["donor"], "scratch_unknown"]
        db.executemany("INSERT INTO implementation_files VALUES (?, 'data', 'text', '', 1)",
                       [(area + "/file_a.txt",) for area in areas])
        db.execute("INSERT INTO implementation_files VALUES "
                   "('docs/__init__.py', 'module', 'python', 'Package overview.', 17)")
        rebuild_map(db)
        purposes = {(path, kind): json.loads(entry)["purpose"] for path, kind, entry in
                    db.execute("SELECT path,kind,entry FROM implementation_map WHERE directory=1")}
        for area in own:
            with self.subTest(area=area):
                purpose = purposes[area, "own"]
                self.assertTrue(purpose.strip())
                self.assertFalse(purpose.startswith("Contains "))
        for kind, directories in external.items():
            for directory in directories:
                parts = directory.split("/")
                for depth in range(1, len(parts) + 1):
                    area = "/".join(parts[:depth])
                    if area.endswith("/tq-source"):
                        continue
                    with self.subTest(area=area, kind=kind):
                        purpose = purposes[area, kind]
                        self.assertTrue(purpose.strip())
                        self.assertFalse(purpose.startswith("Contains "))
                        self.assertNotEqual(purpose, purposes.get((area, "own")))
        self.assertEqual(purposes["docs", "own"], "Package overview.")
        self.assertEqual(purposes["scratch_unknown", "own"], "Contains file_a.txt")


def test_area_descriptions():
    AreaDescriptions("test_directory_purposes").debug()

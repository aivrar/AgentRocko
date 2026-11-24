"""Regression for current literal JS imports, not a JS parser or browser test."""
import re
import unittest
from urllib.parse import urljoin

from agent_rocko.served_ui import _load_ui_bundle


# Static from-imports, side-effect imports, and literal dynamic imports.
_IMPORT = re.compile(
    r"\b(?:import\s*\(\s*|import\s+(?:[^;\"']*?\bfrom\s*)?)"
    r"(?P<quote>[\"'])(?P<path>(?:\.{1,2}/|/ui/)[^\"']+\.js)(?P=quote)"
)
_JS_TYPES = {"text/javascript", "application/javascript"}


def is_javascript(content_type):
    return content_type.split(";", 1)[0].strip().lower() in _JS_TYPES


def inspect_imports(assets):
    modules = 0
    imports = []
    missing = []
    for route, (body, content_type) in assets.items():
        if not is_javascript(content_type):
            continue
        modules += 1
        for match in _IMPORT.finditer(body.decode("utf-8")):
            target = urljoin(route, match.group("path"))
            reference = (route, target)
            imports.append(reference)
            asset = assets.get(target)
            if asset is None or not is_javascript(asset[1]):
                missing.append(reference)
    return modules, imports, missing


class UiAssetImportTests(unittest.TestCase):
    def test_current_literal_syntax(self):
        source = b'''import { value } from './named.js';
import './side.js';
const lazy = import('./dynamic.js');
import absolute from "/ui/absolute.js";
'''
        targets = ["named", "side", "dynamic", "absolute"]
        assets = {
            "/ui/app.js": (source, "text/javascript; charset=utf-8"),
            **{
                f"/ui/{name}.js": (b"", "text/javascript")
                for name in targets
            },
        }
        modules, imports, missing = inspect_imports(assets)
        self.assertEqual(modules, 5)
        self.assertEqual(imports, [
            ("/ui/app.js", f"/ui/{name}.js") for name in targets
        ])
        self.assertEqual(missing, [])
        assets["/ui/named.js"] = (b"", "text/plain")
        self.assertEqual(inspect_imports(assets)[2], [
            ("/ui/app.js", "/ui/named.js")
        ])

    def test_packaged_imports_resolve_to_served_javascript(self):
        _, assets = _load_ui_bundle()
        modules, imports, missing = inspect_imports(assets)
        self.assertGreater(modules, 0, "No JavaScript modules inspected")
        self.assertTrue(imports, "No literal JavaScript imports inspected")
        self.assertEqual(missing, [], f"Unserved JavaScript imports: {missing}")

    def test_missing_actually_imported_route_is_reported(self):
        _, assets = _load_ui_bundle()
        _, imports, _ = inspect_imports(assets)
        candidates = [
            (source, target) for source, target in imports
            if source != target and target in assets
        ]
        self.assertTrue(candidates, "No served imported asset to remove")
        source, target = candidates[0]
        copied = dict(assets)
        del copied[target]
        _, _, missing = inspect_imports(copied)
        self.assertIn((source, target), missing)
        self.assertIn(target, assets, "Original bundle must remain unchanged")


if __name__ == "__main__":
    unittest.main()

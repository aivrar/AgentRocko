"""C4: static checks of the person-only skill lifecycle controls against the backend contracts.

Not a browser or JS-parser test: it reads the served UI sources as text, like test_cycle6c_lrn1a_ui.
"""
import re
import unittest
from pathlib import Path

from agent_rocko import learned_artifact_authority as laa
from agent_rocko import skill_activation, skill_qualification, skill_suite_runs
from agent_rocko.historical_failure_curriculum import FAILURE_CURRICULUM_SPLITS
from agent_rocko.orchestrator_application_services import _FAILURE_ADMIT_FIELDS

UI = Path(__file__).resolve().parents[1] / "ui"
PANEL = "skill-lifecycle-panel.js"
ROUTE = "/ui/" + PANEL
# Backend request contracts, in the order the person takes the steps.
BACKEND = (
    ("admit_failure_case", _FAILURE_ADMIT_FIELDS),
    # C5 adds the optional independent-review fields to these three requests.
    ("evaluate_skill_candidate", getattr(skill_suite_runs, "EVALUATE_FIELDS", ())),
    ("qualify_skill_candidate", getattr(skill_qualification, "QUALIFY_REVIEW_FIELDS", ())),
    ("begin_skill_canary", skill_qualification.CANARY_FIELDS),
    ("record_skill_canary_result", skill_activation.CANARY_RESULT_FIELDS),
    ("activate_skill", skill_activation.ACTIVATE_FIELDS),
    ("publish_active_skill", getattr(skill_activation, "PUBLISH_REVIEW_FIELDS", ())),
)
CSP_BANS = {
    "HTML string sink": r"\b(?:innerHTML|outerHTML|insertAdjacentHTML)\b",
    "document.write": r"\bdocument\s*\.\s*write(?:ln)?\b",
    "inline handler property": r"\.\s*on[a-z]+\s*=[^=]",
    "inline handler attribute": r"setAttribute\(\s*['\"`]on",
    "eval": r"\beval\s*\(",
    "Function constructor": r"\bnew\s+Function\b|\bFunction\s*\(",
    "string timer": r"\bset(?:Timeout|Interval)\s*\(\s*['\"`]",
    "style attribute": r"setAttribute\(\s*['\"`]style|\.style\b|cssText",
    "javascript: URL": r"javascript:",
}


class SkillLifecycleUi(unittest.TestCase):
    longMessage = False  # every failure reads as its own "gap:" message
    def read(self, name):
        path = UI / name
        if not path.is_file():
            self.fail(f"gap: {name} is missing from the served UI sources")
        return path.read_text(encoding="utf-8")

    def blocks(self):
        """The panel's action specs as {action: text up to the next spec}, in source order."""
        panel = self.read(PANEL)
        marks = list(re.finditer(r"\baction: '([a-z_]+)'", panel))
        if not marks:
            self.fail("gap: the lifecycle panel declares no actions")
        end = panel.find("export function")
        return panel, [(mark.group(1), panel[mark.start():(marks[index + 1].start() if index + 1 < len(marks) else end)])
                       for index, mark in enumerate(marks)]

    def test_factory_exported(self):
        panel = self.read(PANEL)
        self.assertIn("export function createSkillLifecyclePanel({ governanceClient, owner, visible", panel,
                      "gap: createSkillLifecyclePanel is not exported with the agreed arguments")
        self.assertIn("'Qualify and publish a skill (you only)'", panel, "gap: the disclosure title is missing")
        self.assertRegex(panel, r"node\('details'\)", "gap: the panel is not one details disclosure")
        for name in ("element,", "suspend()", "dispose()"):
            self.assertIn(name, panel[panel.rfind("return {"):], f"gap: the panel does not return {name}")

    def test_panel_actions_match_backend_fields(self):
        panel, blocks = self.blocks()
        self.assertEqual([name for name, _ in blocks], [name for name, _ in BACKEND],
                         "gap: the panel does not offer exactly the seven person-only actions in order")
        for (name, block), (_, backend) in zip(blocks, BACKEND):
            fields = set(re.findall(r"\{ name: '([a-z0-9_]+)'", block))
            self.assertNotIn("capsule_id", fields, f"gap: {name} lets the person type capsule_id")
            self.assertEqual(fields | {"action", "capsule_id"}, set(backend),
                             f"gap: {name} form fields differ from the backend request fields")
        self.assertIn("const draft = { action: spec.action, capsule_id: owner };", panel,
                      "gap: capsule_id is not always the owner")
        self.assertIn("governanceClient.manageOrchestrator(request, { signal: controller.signal })", panel,
                      "gap: requests are not sent through governanceClient.manageOrchestrator")
        splits = re.search(r"name: 'split'.*?options: \[(.*?)\]\] \}", panel, re.S)
        self.assertIsNotNone(splits, "gap: the split choice is missing")
        self.assertEqual(tuple(re.findall(r"\['([a-z_]+)',", splits.group(1) + "]")), tuple(FAILURE_CURRICULUM_SPLITS),
                         "gap: the split choices differ from the backend splits")
        self.assertIn("return raw === 'pass';", panel, "gap: pass/fail is not sent as a real boolean")
        self.assertIn("raw.split(',').map(item => item.trim()).filter(item => item.length > 0)", panel,
                      "gap: lists are not comma-separated, trimmed and emptied of blanks")

    def test_panel_bounds_match_backend(self):
        _, blocks = self.blocks()
        found = {name: {field: (int(low), int(high)) for field, low, high in re.findall(
            r"name: '([a-z_]+)'[^}]*?minimum: (\d+), maximum: (\d+)", block)} for name, block in blocks}
        expected = {
            "qualify_skill_candidate": {"failure_case_ids": (1, skill_qualification.MAX_QUALIFY_FAILURE_CASES)},
            "begin_skill_canary": {"assignment_ids": (laa.MIN_CANARY_ASSIGNMENTS, laa.MAX_CANARY_ASSIGNMENTS)},
            "publish_active_skill": {"allowed_roles": (1, skill_activation.MAX_PUBLISH_ROLES),
                                     "required_authorities": (1, skill_activation.MAX_PUBLISH_AUTHORITIES),
                                     "approved_tools": (0, skill_activation.MAX_PUBLISH_TOOLS)},
        }
        self.assertEqual({name: rows for name, rows in found.items() if rows}, expected,
                         "gap: the panel's list bounds differ from the backend limits")

    def test_client_fields_and_validation(self):
        client = self.read("governance-client.js")
        table = client[client.find("const ORCHESTRATOR_ACTION_FIELDS"):]
        table = table[:table.find("});")]
        for name, backend in BACKEND:
            row = re.search(r"^  " + name + r": \[([^\]]*)\],?$", table, re.M)
            self.assertIsNotNone(row, f"gap: the client does not expose {name}")
            fields = re.findall(r'"([a-z0-9_]+)"', row.group(1))
            self.assertEqual(len(fields), len(set(fields)), f"gap: {name} repeats a client field")
            self.assertEqual(set(fields) | {"action"}, set(backend),
                             f"gap: {name} client fields differ from the backend request fields")
        start = client.find("if (SKILL_LIFECYCLE_ACTIONS.has(action)) {")
        self.assertGreaterEqual(start, 0, "gap: the client has no skill lifecycle validation branch")
        branch = client[start:client.find("if (action === 'capture_skill_candidate')", start)]
        self.assertTrue(branch.rstrip().endswith("return source;\n  }".rstrip()),
                        "gap: the lifecycle branch does not return the validated source")
        listed = re.search(r"const SKILL_LIFECYCLE_ACTIONS = new Set\(\[(.*?)\]\);", client, re.S)
        self.assertIsNotNone(listed, "gap: the client does not name the lifecycle actions")
        self.assertEqual(set(re.findall(r'"([a-z_]+)"', listed.group(1))), {name for name, _ in BACKEND},
                         "gap: the client's lifecycle action set differs from the seven actions")
        splits = re.search(r"const FAILURE_CURRICULUM_SPLITS = new Set\(\[(.*?)\]\);", client)
        self.assertIsNotNone(splits, "gap: the client does not bound split")
        self.assertEqual(set(re.findall(r'"([a-z_]+)"', splits.group(1))), set(FAILURE_CURRICULUM_SPLITS),
                         "gap: the client's splits differ from the backend splits")
        needed = (
            "integer(source.expected_revision, 'expected_revision', 1, Number.MAX_SAFE_INTEGER)",
            "FAILURE_CURRICULUM_SPLITS.has(source.split)",
            "bool(source.passed, 'passed')",
            "/^[0-9a-f]{64}$/.test(source.evidence_sha256)",
            "route.startsWith(SKILL_ROUTE_PREFIX)",
            "ID.test(route.slice(SKILL_ROUTE_PREFIX.length))",
            "new Set(value).size !== value.length",
            f"unique(source.failure_case_ids, 'failure_case_ids', 1, {skill_qualification.MAX_QUALIFY_FAILURE_CASES}, ID)",
            f"unique(source.assignment_ids, 'assignment_ids', {laa.MIN_CANARY_ASSIGNMENTS}, {laa.MAX_CANARY_ASSIGNMENTS}, ID)",
            f"unique(source.allowed_roles, 'allowed_roles', 1, {skill_activation.MAX_PUBLISH_ROLES}, SKILL_LOWER_ID)",
            f"unique(source.required_authorities, 'required_authorities', 1, {skill_activation.MAX_PUBLISH_AUTHORITIES}, SKILL_LOWER_ID)",
            f"unique(source.approved_tools, 'approved_tools', 0, {skill_activation.MAX_PUBLISH_TOOLS}, SKILL_TOOL)",
        )
        for text in needed:
            self.assertIn(text, branch, f"gap: the client lifecycle branch lacks {text}")
        # The client patterns are the backend's own, written for JavaScript.
        for constant, pattern in (("SKILL_RUN_ID", skill_suite_runs._RUN_ID), ("SKILL_LOWER_ID", skill_activation._PACKAGE_ID),
                                  ("SKILL_TOOL", skill_activation._TOOL)):
            body = pattern.pattern.removeprefix(r"\A").removesuffix(r"\Z")
            self.assertIn(f"const {constant} = /^{body}$/;", client, f"gap: {constant} differs from the backend pattern")
        self.assertIn(f'const SKILL_ROUTE_PREFIX = "{skill_suite_runs.ROUTE_PREFIX}";', client,
                      "gap: the client's route prefix differs from the backend's")

    def test_confirm_gating_and_exact_retry(self):
        panel, blocks = self.blocks()
        needed = {
            "confirm checkbox gates submit": "submit.disabled = busy || !ok.checked || disposed;",
            "submit handler re-checks the confirmation": "if (busy || !ok.checked || disposed) return;",
            "one request in flight / exact pending request": "version = ++epoch; const request = structuredClone(pending);",
            "abort controller": "controller = new AbortController();",
            "retry label": "pending ? 'Retry exact request'",
            "new draft button": "node('button', 'New draft')",
            "pending cleared only once confirmed": "if (!confirmed) throw new Error(NOT_CONFIRMED);\n        pending = null;",
            "not confirmed wording": "const NOT_CONFIRMED = 'Result was not confirmed. Retry the exact request.';",
            "live status": "status.setAttribute('aria-live', 'polite')",
            "alert error": "error.setAttribute('role', 'alert')",
            "replayed shown": "['Replayed', result.replayed",
            "status shown": "['Status', result.status]",
            "next step shown": "['Next step', result.next_step]",
        }
        for what, text in needed.items():
            self.assertIn(text, panel, f"gap: {what} is missing from the lifecycle panel")
        self.assertEqual(len(re.findall(r"(?<!let )pending = null;", panel)), 2,
                         "gap: the pending request is cleared somewhere other than confirmation and New draft")
        self.assertEqual(panel.count("manageOrchestrator("), 1, "gap: more than one send path exists")
        # Each action confirms only from keys its backend function really returns.
        confirms = {
            "admit_failure_case": ("result.training_performed === false", "result.case?.case_id"),
            "evaluate_skill_candidate": ("result.qualification_performed === false", "result.activation_performed === false"),
            "qualify_skill_candidate": ("result.qualified === true", "result.canary_started === false", "quiet(result)"),
            "begin_skill_canary": ("result.status === 'canary'", "quiet(result)"),
            "record_skill_canary_result": ("result.passed === request.passed", "quiet(result)"),
            "activate_skill": ("result.activation_performed === true", "result.publication_performed === false"),
            "publish_active_skill": ("result.publication_performed === true", "result.activation_performed === false"),
        }
        self.assertIn("const quiet = result => result.activation_performed === false && result.publication_performed === false;",
                      panel, "gap: the no-activation/no-publication confirmation is missing")
        for name, block in blocks:
            for text in confirms.get(name, ("gap",)):
                self.assertIn(text, block, f"gap: {name} is confirmed without {text}")

    def test_one_request_in_flight_for_the_whole_panel(self):
        panel = self.read(PANEL)
        start, loop = panel.find("export function"), panel.find("for (const spec of ACTIONS) {")
        self.assertTrue(0 <= start < loop, "gap: the lifecycle panel does not build its forms in one ACTIONS loop")
        scope, body = panel[start:loop], panel[loop:panel.rfind("return {")]
        self.assertEqual(scope.count("let busy = false, controller = null, epoch = 0, active = null;"), 1,
                         "gap: the in-flight state is not declared once at panel scope before the ACTIONS loop")
        self.assertIsNone(re.search(r"\b(?:let|const|var)\s+(?:[^;\n]*,\s*)?(?:busy|controller|epoch|active)\b", body),
                          "gap: a form redeclares the in-flight state inside the ACTIONS loop")
        self.assertIn("let pending = null;", body, "gap: each form does not keep its own exact pending request")
        for what, text in {
            "submit and retry refuse while any request is in flight": "if (busy || !ok.checked || disposed) return;",
            "every send button is disabled while any request is in flight": "submit.disabled = busy || !ok.checked || disposed;",
            "taking the slot updates every form": "busy = true; active = form;",
            "only the request that took the slot releases it":
                "if (version === epoch) { busy = false; controller = null; active = null; }",
        }.items():
            self.assertIn(text, body, f"gap: {what} is missing from the lifecycle forms")
        self.assertEqual(body.count("busy = false"), 1, "gap: a form releases the in-flight state outside its own request")
        self.assertGreaterEqual(body.count("syncAll();"), 2, "gap: taking or releasing the slot does not refresh every form")
        self.assertIn("epoch++; controller?.abort(); controller = null; busy = false; active = null;",
                      panel[panel.rfind("return {"):], "gap: suspend() does not abort the one shared request")

    def test_client_lists_reject_holes(self):
        client = self.read("governance-client.js")
        start = client.find("const unique = (value, field, minimum, maximum, pattern) => {")
        self.assertGreaterEqual(start, 0, "gap: the client has no lifecycle list validation")
        unique = client[start:client.find("};", start)]
        hole = ("for (let index = 0; index < value.length; index++) if (!Object.hasOwn(value, index)) "
                "throw new TypeError(`${field} must not have missing entries`);")
        self.assertIn(hole, unique, "gap: the client list validation lets a sparse array through as null entries")
        self.assertTrue(unique.find("!Array.isArray(value)") < unique.find(hole) < unique.find("value.some("),
                        "gap: holes are not rejected before the entries are checked")

    def test_csp_safe_sources(self):
        for name in (PANEL, "skill-candidate-panel.js"):
            source = self.read(name)
            for what, pattern in CSP_BANS.items():
                self.assertIsNone(re.search(pattern, source), f"gap: {name} uses a CSP-unsafe {what}")
        panel = self.read(PANEL)
        for text in ("document.createElement(tag)", "value.textContent = text", ".addEventListener('submit'"):
            self.assertIn(text, panel, f"gap: the lifecycle panel does not build its DOM with {text}")

    def test_mounted_in_candidate_panel(self):
        self.read(PANEL)
        host = self.read("skill-candidate-panel.js")
        self.assertIn("import { createSkillLifecyclePanel } from './skill-lifecycle-panel.js';", host,
                      "gap: the candidate panel does not import the lifecycle panel")
        self.assertIn("const lifecycle = createSkillLifecyclePanel({ governanceClient, owner, visible });", host,
                      "gap: the lifecycle panel is not created with the same arguments")
        inventory, mount = host.find("element.append(inventory);"), host.find("element.append(lifecycle.element);")
        self.assertTrue(0 <= inventory < mount, "gap: the lifecycle panel is not appended after the inventory")
        self.assertRegex(host, r"\n    suspend\(\) \{ [^\n]*lifecycle\.suspend\(\);",
                         "gap: suspend() does not suspend the lifecycle panel")
        self.assertRegex(host, r"\n    dispose\(\) \{ [^\n]*lifecycle\.dispose\(\);",
                         "gap: dispose() does not dispose the lifecycle panel")

    def test_served_as_javascript(self):
        from agent_rocko.served_ui import _UI_ASSET_SPECS, _load_ui_bundle
        self.assertIn(ROUTE, _UI_ASSET_SPECS, "gap: the lifecycle panel is not a served UI asset")
        filename, content_type = _UI_ASSET_SPECS[ROUTE]
        self.assertEqual(filename, PANEL, "gap: the lifecycle route serves another file")
        self.assertEqual(content_type.split(";", 1)[0].strip().lower(), "text/javascript",
                         "gap: the lifecycle panel is not served as JavaScript")
        source = self.read(PANEL).encode("utf-8")
        body, _ = _load_ui_bundle()[1][ROUTE]
        self.assertEqual(bytes(body), source, "gap: the served lifecycle panel differs from its source")


def test_skill_lifecycle_ui_contract():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SkillLifecycleUi)
    result = unittest.TestResult()
    suite.run(result)
    problems = [text.strip().splitlines()[-1] for _, text in result.failures + result.errors]
    assert result.testsRun == 10 and not problems, "gap: " + "; ".join(problems)


if __name__ == "__main__":
    unittest.main()

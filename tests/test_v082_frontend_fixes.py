"""v0.8.2 functional QA — regression tests for the frontend defects found by
the browser audit. Static structural checks (no browser required) + the
scenarios/validate backend route used by the Visual Arena Forge."""

import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCREENS = os.path.join(ROOT, "frontend", "js", "screens")


def read(name):
    with open(os.path.join(SCREENS, name)) as f:
        return f.read()


class TestNoTdzModalPattern(unittest.TestCase):
    """The v0.8.1 blocking defect: `onclick: close` evaluated while building
    the argument list of openModal() — ReferenceError before initialization."""

    def test_no_screen_references_close_before_openmodal_returns(self):
        for name in os.listdir(SCREENS):
            if not name.endswith(".js"):
                continue
            src = read(name)
            # find every openModal( call; within its argument list there must
            # be no bare `onclick: close` (arrow-wrapped forwarders are fine)
            for m in re.finditer(r"openModal\(", src):
                depth, i = 1, m.end()
                while i < len(src) and depth:
                    if src[i] == "(":
                        depth += 1
                    elif src[i] == ")":
                        depth -= 1
                    i += 1
                args = src[m.end():i - 1]
                self.assertNotIn(
                    "onclick: close", args,
                    f"{name}: bare `onclick: close` inside openModal(...) args "
                    f"re-introduces the TDZ crash (use a bound forwarder)")

    def test_openmodal_imported_where_called(self):
        for name in os.listdir(SCREENS):
            if not name.endswith(".js"):
                continue
            src = read(name)
            if not re.search(r"(?<!function )(?<!import )openModal\(", src.replace("await import(", "IMPORT(")):
                continue
            has_import = ("openModal" in (re.search(r'import \{[^}]*\} from "../ui.js";', src) or re.match(r"$^", "")).group(0)
                          if re.search(r'import \{[^}]*\} from "../ui.js";', src) else False)
            has_dynamic = "await import(\"../ui.js\")" in src or "import(\"../ui.js\")" in src
            self.assertTrue(has_import or has_dynamic,
                            f"{name}: calls openModal without importing it")


class TestForgeValidateRoute(unittest.TestCase):
    def test_scenarios_validate_route_registered(self):
        src = open(os.path.join(ROOT, "black_arena", "server", "api.py")).read()
        self.assertIn('rest[0] == "validate"', src,
                      "the /api/scenarios/validate endpoint (Forge) must stay registered")

    def test_forge_default_doc_has_starter_agents(self):
        src = read("forge.js")
        self.assertIn("forge_agent_purple", src)
        self.assertIn("forge_agent_orange", src)

    def test_forge_binds_start_locations(self):
        src = read("forge.js")
        self.assertIn("if (!a.start_location) a.start_location = id;", src)


class TestWorkbenchWrap(unittest.TestCase):
    def test_no_phantom_dom_id_in_workbench_autoload(self):
        src = read("workbench.js")
        self.assertNotIn('querySelector("#workbench-wrap")', src.replace("'", '"').replace('"#workbench-wrap"', 'X') if False else src,
                         "workbench must pass the in-memory wrap node, not a "
                         "nonexistent element id (null -> TypeError on load)")
        # the FIX comment may mention the old id in prose; the CODE must not query it
        code = src.replace('v0.8.2: was querying a nonexistent #workbench-wrap id', '')
        self.assertNotIn('querySelector("#workbench-wrap")', code)


class TestCampaignsFederationImports(unittest.TestCase):
    def test_campaigns_and_federation_import_openmodal(self):
        for name in ("campaigns.js", "federation.js"):
            self.assertIsNotNone(
                re.search(r'import \{[^}]*openModal[^}]*\} from "../ui.js";', read(name)),
                f"{name} must import openModal")


if __name__ == "__main__":
    unittest.main()

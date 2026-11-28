"""v0.8.1 Stability Patch — targeted regressions for the three confirmed defects.

1. First-Competition Setup rendering lifecycle (panel appended; dual selects).
2. Swarm Command initialization lifecycle (no premature getElementById).
3. Research History routing (summary/export/architectures coexist).

Frontend checks are static source-contract tests (no browser dependency in CI).
API checks exercise the real in-process server against an empty research DB.
"""

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.test_reliability import AppHarness

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend", "js", "screens")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class TestSetupLifecycleSource(unittest.TestCase):
    """Defect 1: setup form panel must be attached to the screen body."""

    def test_setup_appends_panel_to_body(self):
        src = _read(os.path.join(FRONTEND, "setup.js"))
        self.assertIn("body.append(panel)", src)
        # Must not recreate the old failure mode of building panel then
        # appending only an empty body shell.
        self.assertRegex(src, r"body\.append\(\s*panel\s*\)")
        # Purple / orange endpoint selects must each get their own option nodes.
        self.assertGreaterEqual(src.count("epOptions()"), 2)
        self.assertIn('id: "su-purple-ep"', src)
        self.assertIn('id: "su-orange-ep"', src)
        self.assertIn('id: "su-tokens"', src)
        self.assertIn('id: "su-actions"', src)
        self.assertIn('id: "su-mode"', src)
        self.assertIn('id: "su-energy"', src)
        self.assertIn('id: "su-seed"', src)
        self.assertIn("/api/preflight", src)


class TestSwarmLifecycleSource(unittest.TestCase):
    """Defect 2: swarm must not call getElementById before nodes exist."""

    def test_swarm_uses_element_refs_for_initial_layout(self):
        src = _read(os.path.join(FRONTEND, "swarm.js"))
        # The confirmed crash was document.getElementById("sw-count").value
        # during the first renderNodes() before container.append.
        self.assertNotRegex(
            src,
            r"function renderNodes\(\)\s*\{[^}]*getElementById\([\"']sw-count[\"']\)",
            msg="renderNodes must not read sw-count via document.getElementById",
        )
        self.assertIn("countInput.value", src)
        self.assertIn("nodesBox.innerHTML", src)
        # Initial layout must happen against in-memory refs.
        self.assertIn("renderNodes()", src)
        self.assertIn("container.append", src)
        # Save/reload contract preserved.
        self.assertIn("localStorage", src)
        self.assertIn("saveBlueprint", src)
        self.assertIn("loadBlueprint", src)


class TestResearchRouting(AppHarness):
    """Defect 3: research summary must not be overwritten by architectures."""

    def test_research_summary_and_architectures_coexist(self):
        # Empty DB: summary returns empty collections, not 404.
        st, summary = self.api(self.base, "GET", "/api/research/summary")
        self.assertEqual(st, 200)
        self.assertIn("matches", summary)
        self.assertIn("by_model", summary)
        self.assertEqual(summary["matches"], [])
        self.assertEqual(summary["by_model"], [])

        st, arch = self.api(self.base, "GET", "/api/research/architectures")
        self.assertEqual(st, 200)
        self.assertIn("architectures", arch)
        self.assertIn("methodology", arch)
        self.assertEqual(arch["architectures"], [])

        st, export = self.api(self.base, "GET", "/api/research/export")
        self.assertEqual(st, 200)
        self.assertIn("csv", export)
        self.assertIn("match_id", export["csv"])

    def test_research_route_table_has_single_arity1_handler(self):
        from black_arena.server import api as api_mod
        table = api_mod.ROUTES[("GET", "research")]
        self.assertIn(1, table)
        # Exactly one arity-1 handler — the overwrite bug registered a second
        # function under the same key.
        self.assertEqual(table[1].__name__, "_research")

    def test_experiments_still_accessible(self):
        st, res = self.api(self.base, "GET", "/api/experiments")
        self.assertEqual(st, 200)
        self.assertIn("experiments", res)

    def test_matches_history_still_accessible(self):
        st, res = self.api(self.base, "GET", "/api/matches")
        self.assertEqual(st, 200)
        self.assertIn("matches", res)


class TestDuplicateResearchDecoratorGuard(unittest.TestCase):
    """Static guard: api.py must not re-register GET research arity 1."""

    def test_only_one_get_research_arity1_decorator(self):
        src = _read(os.path.join(ROOT, "black_arena", "server", "api.py"))
        matches = re.findall(r'(?m)^@route\(\s*"GET"\s*,\s*"research"\s*,\s*1\s*\)', src)
        self.assertEqual(len(matches), 1,
                         "duplicate @route(GET, research, 1) would recreate the overwrite bug")


if __name__ == "__main__":
    unittest.main()

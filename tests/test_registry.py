"""The negative build test: if a side-effecting tool is ever registered,
this test fails the build. Capability-by-absence is enforced here, not by
convention."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import registry


class TestRegistry(unittest.TestCase):
    def test_registry_not_empty(self):
        self.assertGreater(len(registry.TOOLS), 0)

    def test_no_forbidden_tool_names(self):
        for tool in registry.TOOLS:
            for token in registry.FORBIDDEN_NAME_TOKENS:
                self.assertNotIn(
                    token, tool.name,
                    f"tool {tool.name!r} contains forbidden token {token!r}: "
                    "side-effecting capabilities must not be registered")

    def test_side_effects_are_local_only(self):
        for tool in registry.TOOLS:
            self.assertIn(tool.side_effect, registry.ALLOWED_SIDE_EFFECTS,
                          f"{tool.name} has non-local side effect {tool.side_effect!r}")

    def test_no_network_write_tools(self):
        for tool in registry.TOOLS:
            if tool.category.startswith("network"):
                self.assertEqual(tool.side_effect, "none",
                                 f"network tool {tool.name} must be read-only")

    def test_manifest_lists_absent_capabilities(self):
        text = registry.manifest_text()
        for word in ("submit", "pay", "create account"):
            self.assertIn(word, text.lower())


if __name__ == "__main__":
    unittest.main()

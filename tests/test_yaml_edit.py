"""Preserve adjacent blocks, nested keys and repeatable edits without a YAML dependency."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fix


class YamlEditTests(unittest.TestCase):
    def test_bounds_and_direct_children(self):
        source = "tun:\n    future:\n        mtu: 9000\n    mtu: 1500 # link\nrules:\n- MATCH,DIRECT\n"
        self.assertEqual(fix._block_range(source.splitlines(), "tun"), (1, 4))
        self.assertEqual(fix.block_get(source, "tun", "mtu"), "1500")
        changed = fix.yaml_set(source, "tun", "mtu", 1400)
        self.assertEqual(fix.yaml_set(changed, "tun", "mtu", 1400), changed)
        self.assertIn("        mtu: 9000\n", changed)
        self.assertIn("    mtu: 1400", changed)
        self.assertTrue(changed.endswith("rules:\n- MATCH,DIRECT\n"))
        added = fix.yaml_set(source, "tun", "stack", "gvisor")
        self.assertIn("    stack: gvisor", added)

    def test_new_and_unsupported_blocks(self):
        source = "mode: rule\n"
        once = fix.yaml_set(source, "tun", "enable", "true")
        self.assertEqual(fix.yaml_set(once, "tun", "enable", "true"), once)
        self.assertEqual(fix.block_get(once, "tun", "enable"), "true")
        self.assertEqual(fix._block_range(source.splitlines(), "tun"), (-1, -1))
        with self.assertRaises(ValueError):
            fix.yaml_set("tun: {enable: true}\n", "tun", "mtu", 1280)

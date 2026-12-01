"""Use native ping output formats, including CP936 bytes from a Chinese Windows console."""
import sys
import unittest
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
sys.path.insert(0, str(FIXTURES.parents[1] / "scripts"))
from _plat_base import parse_ping


class PingFixtureTests(unittest.TestCase):
    def test_darwin_all_replies(self):
        actual = parse_ping((FIXTURES / "mac-success.txt").read_text(), 3)
        self.assertEqual(actual["loss"], 0)
        self.assertEqual(actual["sent"], actual["recv"])
        self.assertGreater(actual["recv"], 0)
        self.assertIsNotNone(actual["avg"])

    def test_darwin_decimal_total_loss(self):
        actual = parse_ping((FIXTURES / "mac-loss.txt").read_text(), 3)
        self.assertEqual((actual["loss"], actual["recv"], actual["avg"]), (100, 0, None))

    def test_darwin_df(self):
        actual = parse_ping((FIXTURES / "mac-df.txt").read_text(), 1)
        self.assertTrue(actual["df"])
        self.assertIsNone(actual["avg"])

    def test_windows_cp936(self):
        raw = (FIXTURES / "win-loss.gbk").read_bytes()
        self.assertIn("丢失", raw.decode("gbk"))
        actual = parse_ping(raw.decode("utf-8", "replace"), 1)
        self.assertEqual((actual["sent"], actual["recv"], actual["loss"]), (1, 0, 100))

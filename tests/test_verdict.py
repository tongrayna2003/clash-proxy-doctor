"""Severity, number of findings, and insufficient MTU evidence."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import doctor


class VerdictTests(unittest.TestCase):
    def setUp(self):
        self.facts = {"env": {"api_ok": True, "tun_mtu": 1500}, "dns": {},
                      "matrix": {n: {k: {"code": "200"} for k in ("proxy", "direct")} for n, _ in doctor.SITES}}

    def test_missing_controller_is_one_blocker(self):
        self.facts["env"]["api_ok"] = False
        self.assertEqual([level for level, _ in doctor.verdict(self.facts)], ["阻断"])

    def test_healthy_and_incomplete_evidence(self):
        self.assertEqual([v[0] for v in doctor.verdict(self.facts)], ["正常"])
        self.facts["mtu"] = {"ideal": None, "probe_usable": False, "icmp_blocked": True}
        self.assertEqual([v[0] for v in doctor.verdict(self.facts)], ["提示"])

    def test_severe_drift_sorts_after_dead_matrix(self):
        self.facts["env"]["drift"] = ["TUN drift"]
        for value in self.facts["matrix"].values():
            value["proxy"]["code"] = "000"
        self.assertEqual([v[0] for v in doctor.verdict(self.facts)], ["致命", "严重"])

    def test_reported_mtu_ends_the_ladder(self):
        ping = {"loss": 0, "avg": 1}
        fragment = {"loss": None, "avg": None, "df": True, "reported_mtu": 1421}
        with mock.patch.object(doctor.E, "ping_host", return_value=ping), mock.patch.object(doctor, "_mtu_probe", return_value=fragment) as probe:
            facts = doctor.check_mtu(1500)
        self.assertEqual(probe.call_count, 1)
        self.assertEqual((facts["ideal"], facts["reported_mtu"], facts["best"]), (1421, 1421, None))

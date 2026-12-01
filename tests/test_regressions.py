"""Offline OS transcripts, safety invariants and an HTTP controller on loopback."""
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import _env as E
import _plat_linux as linux
import _plat_mac as mac
import _plat_win as win
import bench
import doctor
import fix


class PingTests(unittest.TestCase):
    def test_decimal_losses_and_counts(self):
        for sent, recv, percent in ((3, 0, 100), (5, 3, 40), (3, 3, 0)):
            with self.subTest(percent=percent):
                transcript = f"{sent} packets transmitted, {recv} packets received, {percent}.0% packet loss"
                actual = E.parse_ping(transcript, sent)
                self.assertEqual((actual["sent"], actual["recv"], actual["loss"]), (sent, recv, percent))

    def test_linux_fragmentation_has_no_invented_loss(self):
        result = E.parse_ping("ping: local error: Message too long, mtu=1492", 3)
        self.assertEqual((result["df"], result["reported_mtu"], result["loss"]), (True, 1492, None))

    def test_reply_formats(self):
        bsd = "64 bytes from 127.0.0.1: icmp_seq=0 ttl=64 time=0.223 ms\nround-trip min/avg/max/stddev = 0.18/0.201/0.223/0.02 ms"
        self.assertEqual(E.parse_ping(bsd, 1)["avg"], 0.201)
        self.assertEqual(E.parse_ping("3 packets transmitted, 0 received, 100% packet loss", 3)["loss"], 100)
        self.assertEqual(E.parse_ping("丢失 = 3 (100% 丢失)", 3)["loss"], 100)
        win_en = "Reply from 127.0.0.1: bytes=32 time<1ms TTL=128\nPackets: Sent = 1, Received = 1, Lost = 0 (0% loss)"
        self.assertEqual(E.parse_ping(win_en, 1)["recv"], 1)
        self.assertIsNone(E.parse_ping("ping: permission denied", 3)["loss"])

    def test_native_flags(self):
        self.assertEqual(mac.ping_command("x", 3, 1200, True), ["ping", "-c", "3", "-W", "2000", "-s", "1200", "-D", "x"])
        self.assertIn("-f", win.ping_command("x", 5, 100, True))
        self.assertIn("-M", linux.ping_command("x", 5, 100, True))
        self.assertNotIn("-D", linux.ping_command("x", 5, 100, True))

    def test_no_ping_permission_reports_unknown(self):
        with mock.patch.object(E.subprocess, "run", side_effect=PermissionError()):
            answer = E.ping_host("127.0.0.1", count=1)
        self.assertEqual(answer["error"], "PermissionError")
        self.assertIsNone(answer["loss"])


class FakeController(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.calls.append(("GET", self.path))
        if self.path == "/version":
            result = {"version": "fixture"}
        elif self.path == "/configs":
            result = {"tun": self.server.tun}
        elif "/delay?" in self.path:
            result = {"delay": 0 if self.path.startswith("/proxies/A/") else 17}
        elif self.path == "/proxies":
            result = {"proxies": {"AI": {"type": "Selector", "all": ["A", "B"], "now": self.server.now},
                                  "A": {"type": "Shadowsocks"}, "B": {"type": "Shadowsocks"}}}
        elif self.path == "/proxies/AI":
            result = {"all": ["A", "B"], "type": "Selector", "now": self.server.now}
        else:
            result = {}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())

    def do_PUT(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(("PUT", self.path))
        if self.path == "/proxies/AI":
            self.server.now = body["name"]
        else:
            self.server.reload = body["payload"]
        self.send_response(204)
        self.end_headers()

    def do_PATCH(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(("PATCH", self.path))
        self.server.tun = body["tun"]
        self.send_response(204)
        self.end_headers()


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeController)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        self.server.calls, self.server.now = [], "B"
        self.server.tun = {"enable": True, "stack": "system", "future-option": ["keep"], "device": "utun8"}
        self.s = {**E.DEFAULTS, "api": "http://127.0.0.1:" + str(self.server.server_port)}
        self.enter = contextlib.ExitStack()
        self.addCleanup(self.enter.close)
        self.enter.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.enter.enter_context(contextlib.redirect_stderr(io.StringIO()))

    def test_all_bench_requests_are_get(self):
        self.enter.enter_context(mock.patch.object(E, "settings", return_value=self.s))
        self.enter.enter_context(mock.patch.object(bench.time, "sleep"))
        self.enter.enter_context(mock.patch.object(sys, "argv", ["bench.py", "--all", "--times", "1", "--json"]))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(bench.main(), 0)
        rows = json.loads(output.getvalue())["rows"]
        self.assertEqual([(row["ok"], row["median"]) for row in rows], [(1, 0), (1, 17)])
        self.assertEqual(self.server.now, "B")
        self.assertTrue(all(method == "GET" for method, _ in self.server.calls))
        self.assertEqual(sum("/delay?" in p for _, p in self.server.calls), 2)

    def test_bandwidth_requires_yes_before_discovery(self):
        for args in (["--bw"], ["--all", "--bw"]):
            with mock.patch.object(sys, "argv", ["bench.py", *args]), mock.patch.object(E, "settings") as settings:
                self.assertEqual(bench.main(), 3)
                settings.assert_not_called()

    def test_switching_restores_original_even_on_exception(self):
        self.enter.enter_context(mock.patch.object(bench.time, "sleep"))
        self.enter.enter_context(mock.patch.object(E, "http_probe", side_effect=RuntimeError("stop")))
        with self.assertRaises(RuntimeError):
            bench.bench_switching(["A"], "AI", self.s, 1, 10, ("AI", "B"))
        self.assertEqual(self.server.now, "B")
        self.assertEqual(sum(m == "PUT" for m, _ in self.server.calls), 2)

    def test_patch_preserves_unknown_tun_fields(self):
        fix.patch_tun(self.s, mtu=1280)
        self.assertTrue(self.server.tun["enable"])
        self.assertEqual(self.server.tun["future-option"], ["keep"])

    def test_incomplete_tun_blocks_patch(self):
        self.server.tun = {}
        with self.assertRaises(RuntimeError):
            fix.patch_tun(self.s, mtu=1280)
        self.assertFalse(any(m == "PATCH" for m, _ in self.server.calls))

    def test_single_file_profile_dns_and_no_double_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            body = "mixed-port: 7897\ndns:\n  enhanced-mode: fake-ip\n"
            path.write_text(body, encoding="utf-8")
            self.s.update(verge_dir=path.parent, profile=E.active_profile(path.parent))
            with mock.patch.object(E, "resolve", return_value="198.18.0.3"):
                self.assertEqual(doctor.check_dns(self.s)["source"], "config.yaml")
            fix.cmd_reload(self.s)
            self.assertEqual(self.server.reload, body)
            self.assertEqual(len(list(path.parent.glob("*.bak-*"))), 1)


class PlatformTests(unittest.TestCase):
    def test_port_fallback_and_auth(self):
        s = dict(E.DEFAULTS, api="http://127.0.0.1:1")
        with mock.patch.object(E, "ping_api", side_effect=[(False, "URLError"), (False, "URLError"), (True, "v1")]) as probe:
            self.assertEqual(E.discover_controller(s), (True, "v1", True))
            self.assertEqual([c.args[0]["api"] for c in probe.call_args_list[1:]],
                             ["http://127.0.0.1:9090", "http://127.0.0.1:9097"])
            self.assertEqual(s["api"], "http://127.0.0.1:9097")
        with mock.patch.object(E, "ping_api", return_value=(False, "HTTP 401")) as probe:
            self.assertFalse(E.discover_controller(s)[0])
            self.assertEqual(probe.call_count, 1)
        with mock.patch.object(E, "ping_api", return_value=(False, "URLError")) as probe:
            E.discover_controller(dict(E.DEFAULTS, api="https://example.invalid:443"))
            self.assertEqual(probe.call_count, 1)

    def test_directory_order_and_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            dirs = mac.candidate_dirs(home)
            self.assertEqual([p.name for p in dirs], ["io.github.clash-verge-rev.clash-verge-rev", "clash-verge", "mihomo-party", "clash.meta", "clash"])
            with mock.patch.object(E, "candidate_dirs", return_value=dirs):
                for path in reversed(dirs):
                    path.mkdir(parents=True, exist_ok=True)
                    (path / "config.yaml").touch()
                    self.assertEqual(E.verge_dir(), path)
            (dirs[0] / "profiles").mkdir()
            (dirs[0] / "profiles" / "selected.yaml").touch()
            (dirs[0] / "profiles.yaml").write_text("current: abc\nitems:\n- uid: abc\n  file: selected.yaml\n", encoding="utf-8")
            self.assertEqual(E.active_profile(dirs[0]).name, "selected.yaml")

    def test_route_uses_exact_enabled_device(self):
        order = "(1) *Disabled\n(Hardware Port: A, Device: en0)\n(2) Dock\n(Hardware Port: B, Device: en01)\n(3) USB Ethernet\n(Hardware Port: C, Device: en0)"
        self.assertEqual(mac.service_for_device(order, "en0"), "USB Ethernet")
        with self.assertRaises(RuntimeError):
            mac.service_for_device(order, "utun5")

    def test_mac_wifi_on_another_device_and_redacted_ssid(self):
        with mock.patch.object(mac, "default_route", return_value={"gateway": None, "iface": "en4"}):
            radios = {"SPAirPortDataType": [{"spairport_airport_interfaces": [{"_name": "en4",
                "spairport_current_network_information": {"spairport_network_rate": 700}}]}]}
            with mock.patch.object(mac, "command", side_effect=["  SSID : Example network", json.dumps(radios)]) as cmd:
                self.assertEqual(mac.wifi_info(), {"ssid": "Example network", "rate": "700"})
                self.assertEqual(cmd.call_args_list[0].args, ("ipconfig", "getsummary", "en4"))
            with mock.patch.object(mac, "command", side_effect=["", "Current Wi-Fi Network: <redacted>"]) as cmd:
                self.assertEqual(mac.wifi_info(), {})
                self.assertEqual(cmd.call_args.args, ("networksetup", "-getairportnetwork", "en4"))

    def test_profile_uid_does_not_take_the_next_entry_file(self):
        with tempfile.TemporaryDirectory() as folder:
            vd = Path(folder)
            (vd / "profiles").mkdir()
            (vd / "profiles" / "other.yaml").touch()
            (vd / "profiles.yaml").write_text("current: wanted\nitems:\n- uid: wanted\n- uid: other\n  file: other.yaml\n", encoding="utf-8")
            self.assertIsNone(E.active_profile(vd))

    def test_quoted_yaml_scalar_keeps_hash(self):
        self.assertEqual(E.yaml_top("secret: 'example#value' # local\n", "secret"), "example#value")

    def test_helper_and_verdict_order(self):
        env = {"api_ok": True, "tun": "true", "tun_enable": False, "drift": ["drift"],
               "tun_diagnostics": {"helper_installed": True, "helper_running": False, "helper_label": mac.BUNDLE_LABEL}}
        facts = {"env": env, "dns": {}, "matrix": {k: {m: {"code": "000"} for m in ("direct", "proxy")} for k, _ in doctor.SITES}}
        findings = doctor.verdict(facts)
        self.assertEqual(findings[0][0], "致命")
        self.assertTrue(any("sudo launchctl kickstart" in message for _, message in findings))
        env["tun_enable"] = True
        self.assertFalse(any("kickstart" in m for _, m in doctor.verdict(facts)))

    def test_managed_verge_only_verifies(self):
        before = {lane: {"enabled": True, "server": "127.0.0.1", "port": 7897} for lane in mac.LANES}
        before["bypass"] = list(mac.BYPASS)
        writer = mock.Mock()
        with mock.patch.object(mac, "verge_running", return_value=True), mock.patch.object(mac, "active_service", return_value="Wi-Fi"), mock.patch.object(mac, "proxy_state", return_value=before), mock.patch.object(mac, "_set_service") as setter:
            mac.MacPlatform().configure_proxy("on", 7897, {"verge_dir": None, "sysproxy": "true"}, writer)
            writer.assert_not_called()
            setter.assert_not_called()

    def test_mac_adapter_forwards_optional_device(self):
        platform = mac.MacPlatform()
        with mock.patch.object(mac, "tun_diagnostics", return_value={"utun_iface": "utun8"}) as native:
            self.assertEqual(platform.tun_diagnostics()["utun_iface"], "utun8")
            native.assert_called_once_with()
            platform.tun_diagnostics_for("utun8")
            native.assert_called_with("utun8")

    def test_nested_inactive_selector_route(self):
        proxies = {"AI": {"type": "Selector", "now": "Old", "all": ["Old", "Regions"]},
                   "Regions": {"type": "Selector", "now": "Fallback", "all": ["Fallback", "Desired"]},
                   "Old": {"type": "URLTest", "now": "A", "all": ["A", "Desired"]}}
        self.assertEqual(bench.selector_route("AI", "Desired", proxies),
                         [("AI", "Regions", "Old"), ("Regions", "Desired", "Fallback")])
        self.assertIsNone(bench.selector_route("AI", "Absent", proxies))

    def test_backups_unique_and_rollback(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "config.yaml"
            p.write_bytes(b"a: 1\r\n")
            s = {}
            fix.edit(s, p, lambda _: "a: 2\n")
            fix.edit(s, p, lambda _: "a: 3\n")
            self.assertEqual(len(list(p.parent.glob("*.bak-*"))), 2)
            fix.rollback(s)
            self.assertEqual(p.read_bytes(), b"a: 1\r\n")
            fix.edit(s, p, lambda old: old, backup_unchanged=True)
            self.assertEqual(len(list(p.parent.glob("*.bak-*"))), 3)

    def test_sensitive_display(self):
        marker = "test-only-marker"
        url = "https://example.invalid/subscribe?id=" + marker
        for item in (E.public_text(url), E.public_text("secret=" + marker), E.endpoint(url)):
            self.assertNotIn(marker, item)
            self.assertNotIn("subscribe", item)


if __name__ == "__main__":
    unittest.main()

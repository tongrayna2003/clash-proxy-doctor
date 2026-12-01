"""Exercise normal CLI entry points with an unreachable loopback port and no external network."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Keep local user settings and any real controller on a fallback port outside this test.
LAUNCH = """
import runpy, socket, sys
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import _env as E
connect = socket.socket.connect
def isolated(sock, address):
    if address != ("127.0.0.1", 1):
        raise ConnectionRefusedError()
    return connect(sock, address)
sys.argv = sys.argv[2:]
with patch.object(socket.socket, 'connect', isolated), patch.object(E, 'candidate_dirs', return_value=[]), \
     patch.object(E.PLAT, 'default_route', return_value={}), patch.object(E.PLAT, 'link_mtu', return_value=None), \
     patch.object(E.PLAT, 'wifi_info', return_value={}), patch.object(E.PLAT, 'tun_diagnostics_for', return_value={}):
    runpy.run_path(sys.argv[0], run_name='__main__')
"""


class SmokeCliTests(unittest.TestCase):
    def test_no_core(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "CLASH_API": "http://127.0.0.1:1", "CLASH_VERGE_DIR": tmp, "PYTHONUTF8": "1",
                   "HOME": tmp, "USERPROFILE": tmp, "CLASH_SECRET": "test-only-unprinted"}
            for cmd, flag, marker in (("doctor", "--quick", "阻断"), ("fix", "show", "控制器不可达")):
                proc = subprocess.run([sys.executable, "-B", "-c", LAUNCH, str(ROOT / "scripts"),
                                       str(ROOT / "scripts" / (cmd + ".py")), flag],
                                      env=env, capture_output=True, timeout=20, text=True, encoding="utf-8")
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn(marker, proc.stdout)
                self.assertNotIn("Traceback", proc.stderr)
                self.assertNotIn(env["CLASH_SECRET"], proc.stdout + proc.stderr)

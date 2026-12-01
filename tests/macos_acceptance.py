"""Real Darwin commands. Only the disposable Actions shell entry point invokes these writes."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import _env as E
import _plat_mac as mac

if __name__ != "__main__" or sys.platform != "darwin" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
    raise SystemExit("Run via tests/macos_acceptance.sh on a disposable GitHub-hosted Mac")


def run(*args, **kw):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=kw.pop("timeout", 60), **kw).stdout.strip()


def cli(script, *args, env=None, preauthorized=False):
    cmd = [sys.executable, "-B", str(ROOT / "scripts" / script), *args]
    if preauthorized:
        cmd = ["sudo", "-n", "/usr/bin/env", "HOME=" + str(home), *cmd]
    result = subprocess.run(cmd, env=env, capture_output=True, text=True,
                            timeout=300 if script == "doctor.py" else 45)
    assert token not in result.stdout + result.stderr, "CLI disclosed its controller credential"
    if result.returncode:
        raise RuntimeError(f"{script} {' '.join(args)} exited {result.returncode}: " + result.stderr[-500:])
    return result.stdout


def check(label, condition):
    if not condition:
        raise AssertionError(label)
    print("PASS", label, flush=True)


def digest(folder):
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*") if p.is_file()}


scratch = Path(os.environ["DOCTOR_NATIVE_TEMP"])
installer = os.environ["DOCTOR_HELPER_INSTALLER"]
home = scratch / "home"
home.mkdir()
os.environ["HOME"] = str(home)
for var in ("CLASH_VERGE_DIR", "CLASH_API", "CLASH_PROXY", "CLASH_SECRET"):
    os.environ.pop(var, None)
dirs = mac.candidate_dirs(home)
for folder in reversed(dirs):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.yaml").touch()
    check("macOS client discovery: " + folder.name, E.verge_dir() == folder)
check("ClashX single-file DNS source", E.active_profile(dirs[-1]) == dirs[-1] / "config.yaml")
vd = dirs[0]
(vd / "profiles").mkdir()
(vd / "profiles/active.yaml").write_text("dns:\n  enable: false\n", encoding="utf-8")
(vd / "profiles.yaml").write_text("current: chosen\nitems:\n- uid: chosen\n  file: active.yaml\n", encoding="utf-8")
(vd / "verge.yaml").write_text("enable_tun_mode: true\nenable_system_proxy: false\n", encoding="utf-8")
token = secrets.token_urlsafe(24)
existing = set(run("ifconfig", "-l").split())
device = next("utun" + str(i) for i in range(20, 200) if "utun" + str(i) not in existing)
config = vd / "config.yaml"
base = f"""mixed-port: 17897
external-controller: 127.0.0.1:9090
secret: '{token}'
mode: rule
log-level: warning
geo-auto-update: false
tun:
  enable: false
  stack: system
  device: {device}
  mtu: 1500
  auto-route: false
  auto-detect-interface: false
proxy-groups:
  - name: AI
    type: select
    proxies: [DIRECT, REJECT]
rules:
  - MATCH,DIRECT
"""
config.write_text(base, encoding="utf-8")
check("Verge directory, current subscription, controller and mixed port", E.settings()["profile"].name == "active.yaml"
      and E.settings()["mixed_port"] == 17897)
run("ls", str(config), str(vd / "verge.yaml"), str(vd / "profiles.yaml"))
core_home = scratch / "core"
core_home.mkdir()
# The isolated test core owns the test utun. No default route is installed.
core = subprocess.Popen(["sudo", "-n", str(scratch / "mihomo"), "-d", str(core_home), "-f", str(config)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
original_proxy = None
try:
    for _ in range(60):
        if E.ping_api(E.settings())[0]:
            break
        time.sleep(.25)
    check("authenticated mihomo /version", E.ping_api(E.settings())[0])
    # Verify curl with the bearer supplied through stdin, never through a log or argv.
    version = run("curl", "-fsS", "--noproxy", "*", "-K", "-", "http://127.0.0.1:9090/version",
                  input='header = "Authorization: Bearer ' + token + '"\n')
    print("mihomo version", json.loads(version)["version"])
    alternate = dict(os.environ, CLASH_API="http://127.0.0.1:1")
    result = cli("_env.py", env=alternate)
    check("controller fallback kept in this process", "已自动纠正控制器地址为 http://127.0.0.1:9090" in result)
    files = digest(vd)
    facts = json.loads(cli("doctor.py", "--quick", "--json", env=alternate))
    check("read-only doctor CLI reuses the corrected port for runtime TUN and chain",
          digest(vd) == files and facts["env"]["api_ok"] and facts["env"]["tun_mtu"] == 1500 and facts["chain"]["node"] == "DIRECT")
    check("missing helper + drift reported at severity 严重", any(level == "严重" and "helper" in msg for level, msg in facts["verdict"]))
    local = E.ping_host("127.0.0.1", count=3, size=1000, nofrag=True)
    check("Darwin decimal-loss echo and RTT", local["loss"] == 0 and local["recv"] == 3 and local["avg"] is not None)
    gateway = re.search(r"^\s*gateway:\s*(\S+)", run("route", "-n", "get", "default"), re.M)[1]
    oversize = E.ping_host(gateway, count=1, size=32000, nofrag=True)
    check("native oversized DF probe", oversize["df"])

    service = mac.active_service()
    identity, original_raw = mac._preferences(service)
    original_state = mac.proxy_state(service)
    original_proxy = {"service": service, "id": identity, "raw": original_raw, "state": original_state}
    print("Default network service:", service)
    cli("fix.py", "sysproxy", "on")
    before = mac.proxy_state(service)
    check("native HTTP/HTTPS/SOCKS loopback endpoints and bypasses", mac._matches(before, "on", 17897))
    snap = home / ".cache/clash-proxy-doctor/sysproxy-snapshot.json"
    saved = snap.read_bytes()
    cli("fix.py", "sysproxy", "on")
    check("repeated on preserved original snapshot", saved == snap.read_bytes())
    for name, options in (("curl default", []), ("curl explicit mixed port", ["-x", "http://127.0.0.1:17897"])):
        probe = subprocess.run(["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", "12",
                                *options, "https://chatgpt.com/"], capture_output=True, text=True)
        print(name, "chatgpt.com HTTP", probe.stdout.strip() or "000")
    cli("fix.py", "sysproxy", "off")
    after = mac.proxy_state(service)
    check("off changed only enable flags", mac._matches(after, "off", 17897) and after["bypass"] == before["bypass"]
          and all(after[k]["port"] == before[k]["port"] and after[k]["server"] == before[k]["server"] for k in mac.LANES))
    try:
        cli("fix.py", "sysproxy", "restore")
        print("System proxy restored as the runner user.")
    except RuntimeError as exc:
        if "需要系统授权" not in str(exc):
            raise
        cli("fix.py", "sysproxy", "restore", preauthorized=True)
        print("Exact restore used the runner's preauthorized administrator context.")
    check("exact native restore, including previously empty endpoints and Verge switch",
          not snap.exists() and mac.proxy_state(service) == original_state and mac._preferences(service)[1] == original_raw
          and E.settings()["sysproxy"] == "false")

    run("sudo", "-n", installer, timeout=90)
    diag = mac.tun_diagnostics()
    check("official Verge privileged helper installed", diag["helper_installed"])
    label = "system/" + diag["helper_label"]
    run("sudo", "-n", "launchctl", "print", label)
    run("sudo", "-n", "launchctl", "kickstart", "-k", label)
    check("launchd label loaded after kickstart", mac.tun_diagnostics()["helper_running"])
    print("launchd service:", label)
    cli("fix.py", "stack", "default")
    check("gvisor read back from real /configs", E.tun_config()["stack"].lower() == "gvisor")
    cli("fix.py", "tun", "on")
    cfg = E.tun_config()
    diag = mac.tun_diagnostics(cfg["device"])
    check("real UP utun matches core device", cfg["enable"] and diag["utun_up"] and diag["utun_iface"] == device)
    cli("fix.py", "mtu", "1400")
    check("MTU PATCH preserved enabled utun", E.tun_config()["enable"] and E.tun_config()["mtu"] == 1400)
    check("fix show reports actual device and stack", device in cli("fix.py", "show"))
    cli("fix.py", "tun", "off")
    cli("fix.py", "sniffer", "on")
    check("sniffing read back from real core", E.api("/configs")["sniffing"] is True)
    cli("fix.py", "reload")
    check("profile reload accepted by real core", E.ping_api()[0])
finally:
    try:
        if original_proxy is not None:
            if mac._preferences(original_proxy["service"])[1] != original_proxy["raw"]:
                snapshot = home / ".cache/clash-proxy-doctor/sysproxy-snapshot.json"
                if snapshot.exists():
                    cli("fix.py", "sysproxy", "restore", preauthorized=True)
    finally:
        subprocess.run(["sudo", "-n", "pkill", "-TERM", "-f", str(scratch / "mihomo")], capture_output=True)
        try:
            core.wait(timeout=8)
        except subprocess.TimeoutExpired:
            os.killpg(core.pid, signal.SIGTERM)

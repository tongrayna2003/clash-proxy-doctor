"""Real Darwin commands. Only the disposable Actions shell entry point invokes these writes."""
from __future__ import annotations

import hashlib
import ipaddress
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import native_browser
import json
import os
import plistlib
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
import fix

if __name__ != "__main__" or sys.platform != "darwin" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
    raise SystemExit("Run via tests/macos_acceptance.sh on a disposable GitHub-hosted Mac")


def run(*args, **kw):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=kw.pop("timeout", 60), **kw).stdout.strip()


def cli(script, *args, env=None, preauthorized=False):
    cmd = [sys.executable, "-B", str(ROOT / "scripts" / script), *args]
    if preauthorized:
        cmd = ["sudo", "-n", "/usr/bin/env", "HOME=" + str(home), *cmd]
    result = subprocess.run(cmd, env=env, capture_output=True, text=True,
                            timeout=300 if script in ("doctor.py", "bench.py") else 130)
    assert token not in result.stdout + result.stderr, "CLI disclosed its controller credential"
    cli.stderr = result.stderr
    if result.returncode:
        raise RuntimeError(f"{script} {' '.join(args)} exited {result.returncode}: " + result.stderr[-500:])
    return result.stdout


def check(label, condition):
    if not condition:
        raise AssertionError(label)
    print("PASS", label, flush=True)


measured_failures = []


def measure(label, condition):
    if condition:
        check(label, True)
    else:
        measured_failures.append(label)
        print("FAIL", label, flush=True)


class DelayTarget(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(204)
        self.end_headers()
    do_HEAD = do_GET
    def log_message(self, *args):
        pass


def bench_checks():
    with ThreadingHTTPServer(("127.0.0.1", 0), DelayTarget) as target:
        thread = threading.Thread(target=target.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{target.server_port}/check"
        try:
            current = E.chain()
            one = json.loads(cli("bench.py", "--times", "1", "--url", url, "--json"))
            measure("04 current node delay + 10 MB, unchanged chain", one["current"]["ok"] == 1
                  and one["current"]["kbps"] > 0 and E.chain() == current)
            print("04 current bandwidth KB/s:", one["current"]["kbps"])
            before = E.chain()
            rows = json.loads(cli("bench.py", "--all", "--times", "1", "--url", url, "--json"))["rows"]
            after = E.chain()
            print("05 E.chain() before:", repr(before), "after:", repr(after))
            measure("05 zero-switch group scan", len(rows) == 2 and all(x["ok"] == 1 for x in rows) and before == after)
            refused = subprocess.run([sys.executable, str(ROOT / "scripts/bench.py"), "--all", "--bw"], capture_output=True, text=True)
            measure("06 --all --bw refuses before network access", refused.returncode == 3 and "--yes" in refused.stderr)
            bw = json.loads(cli("bench.py", "--all", "--bw", "--yes", "--top", "1", "--times", "1", "--url", url, "--json"))
            measure("07 confirmed node switch, bandwidth and original selector restored",
                  len(bw["bw_rows"]) == 1 and bw["bw_rows"][0]["kbps"] > 0 and E.chain() == before)
            print("07 switched node:", bw["bw_rows"][0]["node"], "KB/s:", bw["bw_rows"][0]["kbps"], "restored:", repr(E.chain()))
        finally:
            target.shutdown()


def literal_cli_checks():
    """Run the commands as typed in the README, including their default website and sample count."""
    start = time.monotonic()
    quick = cli("doctor.py", "--quick")
    elapsed = time.monotonic() - start
    check("default quick command: six sections, human verdict and under 40s",
          "结论" in quick and all(f"{i}. " in quick for i in range(1, 7)) and elapsed < 40)
    full = cli("doctor.py")
    check("default full command: bandwidth and human verdict", "6. 带宽" in full and "结论" in full
          and re.search(r"(致命|阻断|严重|注意|提示|正常)：", full))
    initial = E.chain()
    one = cli("bench.py")
    check("default bench: 3 delay probes, 10 MB and unchanged chain",
          re.search(r"延迟 [1-3]/3 次成功", one) and re.search(r"带宽 [1-9][0-9]* KB/s", one) and E.chain() == initial)
    scan = cli("bench.py", "--all")
    check("default --all: two candidates ranked, unchanged chain",
          "Local-A" in scan and "Local-B" in scan and E.chain() == initial)
    print("DEFAULT E.chain() before:", repr(initial), "after:", repr(E.chain()))
    switched = cli("bench.py", "--all", "--bw", "--yes")
    check("default --all --bw --yes: both nodes measured and original selection restored",
          "已还原并复检" in switched and re.search(r"Local-A.*带宽 [1-9][0-9]* KB/s", switched)
          and re.search(r"Local-B.*带宽 [1-9][0-9]* KB/s", switched) and E.chain() == initial)
    print(f"DEFAULT quick {elapsed:.2f}s, target chatgpt.com, final selection {E.chain()!r}")


browser_results = {}
browser_hosts = ("example.com", "chatgpt.com")


def check_browser(lane, options):
    inbound = {host: set() for host in browser_hosts}
    stop = threading.Event()
    def observe():
        while not stop.is_set():
            for conn in E.connections().get("connections") or []:
                meta = conn.get("metadata", {})
                host = (meta.get("host") or "").casefold().rstrip(".")
                if host in inbound:
                    inbound[host].add(str(meta.get("type", "")))
            stop.wait(.1)
    observer = threading.Thread(target=observe, daemon=True)
    observer.start()
    try:
        observation = native_browser.browse(scratch / ("browser-" + lane), options, browser_hosts)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        observation = {host: {"http": [], "title": "", "error": type(exc).__name__} for host in browser_hosts}
    finally:
        stop.set()
        observer.join(timeout=3)
    for host, outcome in observation.items():
        outcome["core_inbound"] = sorted(inbound[host])
        print("BROWSER", lane, host, json.dumps(outcome, ensure_ascii=False), flush=True)
    browser_results[lane] = observation


def capture_ping(name, *args):
    from subprocess import STDOUT, PIPE
    proc = subprocess.run(["ping", "-n", *args], stderr=STDOUT, stdout=PIPE, timeout=12)
    text = proc.stdout.decode("utf-8", "replace")
    # Fixtures preserve ping's native grammar and timings; publish only documentation IPs.
    text = re.sub(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])",
                  lambda m: m[0] if m[0] == "127.0.0.1" else "192.0.2.1", text)
    fixture_dir = Path(os.environ["RUNNER_TEMP"]) / "ping-fixtures"
    fixture_dir.mkdir(exist_ok=True)
    (fixture_dir / (name + ".txt")).write_text(text, encoding="utf-8")


def digest(folder):
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*") if p.is_file()}


def restore_cli():
    try:
        cli("fix.py", "sysproxy", "restore")
        print("System proxy restored as the runner user.")
    except RuntimeError as exc:
        if "需要系统授权" not in str(exc):
            raise
        cli("fix.py", "sysproxy", "restore", preauthorized=True)
        print("Exact restore used the runner's preauthorized administrator context.")


def restore_original(snapshot):
    if mac._preferences(snapshot["service"])[1] != snapshot["raw"]:
        script = ("import json,sys; sys.path.insert(0,sys.argv[1]); import _plat_mac; "
                  "_plat_mac._restore_service(json.load(sys.stdin))")
        run("sudo", "-n", sys.executable, "-B", "-c", script, str(ROOT / "scripts"), input=json.dumps(snapshot))


def check_verge_ui():
    bundle = scratch / "Clash Verge.app/Contents"
    with (bundle / "Info.plist").open("rb") as file:
        app_name = plistlib.load(file)["CFBundleExecutable"]
    app = subprocess.Popen([str(bundle / "MacOS" / app_name)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        for _ in range(60):
            if mac.verge_running():
                break
            time.sleep(.25)
        check("real Clash Verge UI process identified independently of mihomo", mac.verge_running())
        # Isolate the preference-file assertion from any startup writes by the real application.
        managed = scratch / "managed-client"
        managed.mkdir()
        (managed / "config.yaml").write_text("mixed-port: 17897\n", encoding="utf-8")
        (managed / "verge.yaml").write_text("enable_system_proxy: true\n", encoding="utf-8")
        original = digest(managed)
        result = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/fix.py"), "sysproxy", "on"],
                                env=dict(os.environ, CLASH_VERGE_DIR=str(managed)),
                                capture_output=True, text=True, timeout=25)
        check("live Verge owns the system proxy: verify only",
              result.returncode in (0, 1) and "由 Verge 管理" in result.stdout
              and digest(managed) == original and not (home / ".cache/clash-proxy-doctor/sysproxy-snapshot.json").exists())
    finally:
        if app.poll() is None:
            app.terminate()
            try:
                app.wait(timeout=5)
            except subprocess.TimeoutExpired:
                app.kill()
                app.wait(timeout=3)


scratch = Path(os.environ["DOCTOR_NATIVE_TEMP"])
installer = os.environ.get("DOCTOR_HELPER_INSTALLER")
defaults_only = os.getenv("DOCTOR_DEFAULTS_ONLY") == "1"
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
(vd / "profiles/active.yaml").write_text("# Isolated subscription fixture\n", encoding="utf-8")
(vd / "profiles/Merge.yaml").write_text("tun:\n  enable: false\n  stack: system\n  mtu: 1500\n", encoding="utf-8")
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
dns:
  enable: true
  listen: 127.0.0.1:15353
  enhanced-mode: fake-ip
  fake-ip-range: 198.18.0.1/16
  nameserver: [system]
  fallback-filter:
    geoip: false
tun:
  enable: false
  stack: system
  device: {device}
  mtu: 1500
  auto-route: false
  auto-detect-interface: false
proxies:
  - {{name: Local-A, type: http, server: 127.0.0.1, port: 17898}}
  - {{name: Local-B, type: http, server: 127.0.0.1, port: 17898}}
proxy-groups:
  - name: AI
    type: select
    proxies: [DIRECT, Local-A, Local-B]
rules:
  - MATCH,AI
"""
config.write_text(base, encoding="utf-8")
check("Verge directory, current subscription, controller and mixed port", E.settings()["profile"].name == "active.yaml"
      and E.settings()["mixed_port"] == 17897)
run("ls", str(config), str(vd / "verge.yaml"), str(vd / "profiles.yaml"))
core_home = scratch / "core"
core_home.mkdir()
# The isolated test core owns the test utun. No default route is installed.
negative_env = dict(os.environ, CLASH_API="http://127.0.0.1:1")
absent = json.loads(cli("doctor.py", "--quick", "--json", env=negative_env))
check("14 missing core: readable doctor and fix show", absent["verdict"][0][0] == "阻断"
      and "控制器不可达" in cli("fix.py", "show", env=negative_env))
core = subprocess.Popen(["sudo", "-n", str(scratch / "mihomo"), "-d", str(core_home), "-f", str(config)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
original_proxy = None
try:
    for _ in range(60):
        if E.ping_api(E.settings())[0]:
            break
        time.sleep(.25)
    check("authenticated mihomo /version", E.ping_api(E.settings())[0])
    route = E.PLAT.default_route()
    check("real default route, interface and link MTU", route["gateway"] and route["iface"] and E.PLAT.link_mtu())
    gateway = route["gateway"]
    capture_ping("mac-success", "-c", "3", "-W", "2000", "127.0.0.1")
    capture_ping("mac-loss", "-c", "2", "-t", "3", "-W", "700", "192.0.2.1")
    capture_ping("mac-df", "-D", "-c", "1", "-W", "1000", "-s", "32000", gateway)
    print("Native link:", route["iface"], "MTU", E.PLAT.link_mtu(), "SSID available:", bool(E.PLAT.wifi_info().get("ssid")))
    # Verify curl with the bearer supplied through stdin, never through a log or argv.
    version = run("curl", "-fsS", "--noproxy", "*", "-K", "-", "http://127.0.0.1:9090/version",
                  input='header = "Authorization: Bearer ' + token + '"\n')
    print("mihomo version", json.loads(version)["version"])
    open_cfg = scratch / "empty-secret.yaml"
    open_cfg.write_text("external-controller: 127.0.0.1:6170\nmixed-port: 17898\nsecret: ''\nrules:\n  - MATCH,DIRECT\n", encoding="utf-8")
    open_home = scratch / "empty-secret-core"
    open_home.mkdir()
    with subprocess.Popen([str(scratch / "mihomo"), "-d", str(open_home), "-f", str(open_cfg)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as open_core:
        try:
            public = dict(E.DEFAULTS, api="http://127.0.0.1:6170")
            for _ in range(40):
                if E.ping_api(public)[0]:
                    break
                time.sleep(.15)
            public["api"] = "http://127.0.0.1:1"
            check("empty-secret live core discovered on port 6170",
                  E.discover_controller(public)[0] and public["api"].endswith(":6170"))
            check("native listener inventory and core process", 6170 in E.PLAT.listening_ports() and E.PLAT.app_running())
            if defaults_only:
                literal_cli_checks()
            else:
                bench_checks()
        finally:
            open_core.terminate()
    if defaults_only:
        raise SystemExit(0)
    alternate = dict(os.environ, CLASH_API="http://127.0.0.1:1")
    result = cli("_env.py", env=alternate)
    check("controller fallback kept in this process", "已自动纠正控制器地址为 http://127.0.0.1:9090" in result)
    check("01 environment shows profile, mixed port and complete current chain", "active.yaml" in result
          and "17897" in result and "AI → DIRECT" in result and str(vd) in result)
    files = digest(vd)
    start = time.monotonic()
    facts = json.loads(cli("doctor.py", "--quick", "--json", env=alternate))
    duration = time.monotonic() - start
    quick_text = cli.stderr
    print(f"02 quick elapsed: {duration:.2f}s")
    measure("02 all six quick sections under 40 seconds", duration < 40 and all(f"{i}. " in quick_text for i in range(1, 7)))
    excerpt = [line for line in quick_text.splitlines() if line.strip() and not line.startswith("=")]
    excerpt = "\n".join(excerpt[:18]).replace(str(home), "~").replace(gateway, "<gateway>")
    native_browser.screenshot(scratch, "$ python3 scripts/doctor.py --quick\n" + excerpt)
    full = json.loads(cli("doctor.py", "--json"))
    measure("03 full matrix, two bandwidth results and graded verdict", len(full["matrix"]) == 5
          and len(full["bandwidth"]) == 2 and full["verdict"]
          and all(v[0] in ("阻断", "致命", "严重", "注意", "提示", "正常") for v in full["verdict"]))
    check("read-only doctor CLI reuses the corrected port for runtime TUN and chain",
          digest(vd) == files and facts["env"]["api_ok"] and facts["env"]["tun_mtu"] == 1500 and facts["chain"]["node"] == "DIRECT")
    check("missing helper + drift reported at severity 严重", any(level == "严重" and "helper" in msg for level, msg in facts["verdict"]))
    local = E.ping_host("127.0.0.1", count=3, size=1000, nofrag=True)
    check("Darwin decimal-loss echo and RTT", local["loss"] == 0 and local["recv"] == 3 and local["avg"] is not None)
    gateway = re.search(r"^\s*gateway:\s*(\S+)", run("route", "-n", "get", "default"), re.M)[1]
    oversize = E.ping_host(gateway, count=1, size=32000, nofrag=True)
    check("native oversized DF probe", oversize["df"])

    show = cli("fix.py", "show")
    measure("08 runtime, config and Merge MTU agree", "mtu=1500" in show and show.count("tun.mtu=1500") == 2)
    service = mac.active_service()
    identity, original_raw = mac._preferences(service)
    original_state = mac.proxy_state(service)
    original_proxy = {"service": service, "id": identity, "raw": original_raw, "state": original_state}
    print("Default network service:", service)
    cli("fix.py", "sysproxy", "on")
    lane = E.PLAT.sysproxy_get()
    check("native proxy getter reports active service, enable flag and loopback endpoint",
          lane == {"enabled": True, "server": "127.0.0.1", "port": 17897, "service": service})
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
    check_browser("system", [])
    check_browser("explicit", ["--proxy-server=http://127.0.0.1:17897"])
    cli("fix.py", "sysproxy", "off")
    after = mac.proxy_state(service)
    check("off changed only enable flags", mac._matches(after, "off", 17897) and after["bypass"] == before["bypass"]
          and all(after[k]["port"] == before[k]["port"] and after[k]["server"] == before[k]["server"] for k in mac.LANES))
    restore_cli()
    check("exact native restore, including previously empty endpoints and Verge switch",
          not snap.exists() and mac.proxy_state(service) == original_state and mac._preferences(service)[1] == original_raw
          and E.settings()["sysproxy"] == "false")
    # Seed a pre-existing proxy with a distinct hostname, a disabled lane and custom bypasses.
    for lane in mac.LANES:
        run("networksetup", "-set" + lane, service, "localhost", "17897")
    run("networksetup", "-setsocksfirewallproxystate", service, "off")
    run("networksetup", "-setproxybypassdomains", service, "localhost", "*.example.invalid")
    seeded = mac.proxy_state(service), mac._preferences(service)[1]
    cli("fix.py", "sysproxy", "on")
    check("existing bypass retained on enable", "*.example.invalid" in mac.proxy_state(service)["bypass"])
    restore_cli()
    check("pre-existing mixed enable flags, hosts, ports and bypass list restored",
          seeded == (mac.proxy_state(service), mac._preferences(service)[1]))
    restore_original(original_proxy)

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
    try:
        cli("fix.py", "mtu", "auto")
        cfg = E.tun_config()
        persisted = [fix.block_get(f.read_text(encoding="utf-8"), "tun", "mtu") for f in (config, vd / "profiles/Merge.yaml")]
        measure("09 mtu auto matches both files and preserves live TUN", cfg["enable"] and persisted == [str(cfg["mtu"])] * 2)
        print("09 auto MTU:", cfg["mtu"], "TUN enabled:", cfg["enable"])
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        print("09 auto MTU:", E.public_text(exc, token))
        measure("09 mtu auto applied and verified", False)
    host_routes = []
    try:
        mappings = []
        for host in browser_hosts:
            answers = run("dig", "@127.0.0.1", "-p", "15353", "+short", host, "A").splitlines()
            fake = next(ip for ip in answers if ipaddress.ip_address(ip) in ipaddress.ip_network("198.18.0.0/16"))
            run("sudo", "-n", "route", "-n", "add", "-host", fake, "-interface", device)
            host_routes.append(fake)
            check("13 browser destination routed through the real utun: " + host, re.search(r"^\s*interface:\s*" + device + r"$",
                  run("route", "-n", "get", fake), re.M))
            mappings.append("MAP " + host + " " + fake)
        check_browser("utun", ["--no-proxy-server", "--host-resolver-rules=" + ", ".join(mappings)])
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, StopIteration, AssertionError) as exc:
        print("13 TUN browser fixture:", type(exc).__name__, E.public_text(exc, token)[:220])
        browser_results["utun"] = {}
    finally:
        for fake in reversed(host_routes):
            run("sudo", "-n", "route", "-n", "delete", "-host", fake)
    check("fix show reports actual device and stack", device in cli("fix.py", "show"))
    cli("fix.py", "tun", "off")
    cli("fix.py", "sniffer", "on")
    check("sniffing read back from real core", E.api("/configs")["sniffing"] is True)
    cli("fix.py", "reload")
    check("profile reload accepted by real core", E.ping_api()[0])
    check_verge_ui()
    for lane in ("system", "explicit", "utun"):
        for host, title in (("example.com", "example domain"), ("chatgpt.com", "chatgpt")):
            outcome = browser_results.get(lane, {}).get(host, {})
            measure("10/13 graphical Chrome opened " + host + " via " + lane,
                    outcome.get("http", [])[-1:] == [200] and title in outcome.get("title", "").casefold()
                    and outcome.get("final_host") == host
                    and any(("tun" in v.casefold()) == (lane == "utun") for v in outcome.get("core_inbound", [])))
    if measured_failures:
        raise AssertionError("Failed acceptance checks: " + ", ".join(measured_failures))
finally:
    try:
        if original_proxy is not None:
            restore_original(original_proxy)
    finally:
        subprocess.run(["sudo", "-n", "pkill", "-TERM", "-f", str(scratch / "mihomo")], capture_output=True)
        try:
            core.wait(timeout=8)
        except subprocess.TimeoutExpired:
            os.killpg(core.pid, signal.SIGTERM)

"""Browser acceptance helper for disposable macOS CI only."""
import contextlib
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def browse(profile, options):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = "http://127.0.0.1:" + str(port)
    executable = shutil.which("chromedriver") or str(Path(os.getenv("CHROMEWEBDRIVER", "/usr/local/bin")) / "chromedriver")
    driver = subprocess.Popen([executable, "--port=" + str(port)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    def request(path, body=None, method=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
        with OPENER.open(req, timeout=45) as reply:
            return json.load(reply)["value"]
    session = None
    try:
        for _ in range(50):
            try:
                if request("/status")["ready"]:
                    break
            except OSError:
                time.sleep(.2)
        session = "/session/" + request("/session", {"capabilities": {"alwaysMatch": {
            "browserName": "chrome", "pageLoadStrategy": "eager", "goog:loggingPrefs": {"performance": "ALL"},
            "goog:chromeOptions": {"binary": CHROME, "args": ["--headless=new", "--disable-quic",
                "--disable-background-networking", "--no-first-run", "--user-data-dir=" + str(profile), *options]}}}})["sessionId"]
        request(session + "/timeouts", {"pageLoad": 30000})
        try:
            request(session + "/url", {"url": "https://chatgpt.com/"})
        except urllib.error.HTTPError:
            pass
        title = request(session + "/title")
        entries = request(session + "/log", {"type": "performance"})
        observed = []
        for row in entries:
            msg = json.loads(row["message"])["message"]
            if msg["method"] == "Network.responseReceived" and msg["params"].get("type") == "Document":
                resp = msg["params"]["response"]
                if urllib.parse.urlsplit(resp["url"]).hostname == "chatgpt.com":
                    observed.append(int(resp["status"]))
        return {"http": observed, "title": title[:90]}
    finally:
        if session:
            with contextlib.suppress(Exception):
                request(session, method="DELETE")
        driver.terminate()
        driver.wait(timeout=10)


def screenshot(folder, transcript):
    import html
    display = folder / "terminal.html"
    display.write_text('<meta charset="utf-8"><style>html{background:#16212b;color:#e4edf1}pre{font:22px/1.45 Menlo,monospace;white-space:pre-wrap;margin:30px}</style><pre>'
                       + html.escape(transcript) + "</pre>", encoding="utf-8")
    target = Path(folder).parent / "doctor-macos.png"
    subprocess.run([CHROME, "--headless=new", "--disable-background-networking", "--no-first-run",
                    "--user-data-dir=" + str(folder / "screen-profile"), "--window-size=1240,840",
                    "--screenshot=" + str(target), display.as_uri()], capture_output=True, check=True, timeout=40)
    assert target.is_file() and target.stat().st_size > 1000

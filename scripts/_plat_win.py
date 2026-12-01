"""Windows: WinINET, netsh and ICMP echo."""
import ctypes
import locale
import os
import re
import subprocess
from pathlib import Path

DEFAULT_STACK = "mixed"


def candidate_dirs(home):
    appdata = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    return [appdata / "io.github.clash-verge-rev.clash-verge-rev",
            appdata / "io.github.ClashNyanpasu.clash-nyanpasu", home / ".config/clash-verge"]


def ping_command(host, count, size, nofrag):
    cmd = ["ping", "-n", str(count), "-w", "2000"]
    if size is not None:
        cmd += ["-l", str(size)]
    if nofrag:
        cmd.append("-f")
    return [*cmd, host]


def wifi_info():
    try:
        proc = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, timeout=8)
        encoding = f"cp{ctypes.windll.kernel32.GetOEMCP()}" if os.name == "nt" else locale.getpreferredencoding(False)
        output = proc.stdout.decode(encoding, "replace")
    except (OSError, subprocess.TimeoutExpired):
        return {}
    info = {}
    for key, field in (("ssid", "SSID"), ("signal", "信号|Signal"),
                       ("rx", r"接收速率[^:]*|Receive rate[^:]*"), ("channel", "通道|频道|Channel")):
        match = re.search(rf"^\s*(?:{field})\s*:\s*(.+)$", output, re.M)
        if match:
            info[key] = match[1].strip()
    return info


def tun_diagnostics(device=None):
    return {}


def system_proxy(action, port, settings, write_verge):
    import winreg
    if action == "restore":
        raise ValueError("sysproxy restore 适用于 macOS")
    enabled = action == "on"
    path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        write_verge(settings, action)
        if enabled:
            winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, f"127.0.0.1:{port}")
            winreg.SetValueEx(key, "ProxyOverride", 0, winreg.REG_SZ, "<local>")
        winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, int(enabled))
        for option in (39, 37):
            ctypes.windll.wininet.InternetSetOptionW(0, option, 0, 0)
        actual = winreg.QueryValueEx(key, "ProxyEnable")[0]
        if actual != int(enabled) or (enabled and winreg.QueryValueEx(key, "ProxyServer")[0] != f"127.0.0.1:{port}"):
            raise RuntimeError("WinINET 复检与请求状态不符")
    print(f"  WinINET 复检通过：系统代理 {action}")

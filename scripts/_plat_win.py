"""Windows: WinINET, netsh and ICMP echo."""
import ctypes
import locale
import os
import re
import subprocess
from pathlib import Path
from _platforms import backup_system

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
        wanted = {"ProxyEnable": (int(enabled), winreg.REG_DWORD)}
        if enabled:
            wanted.update(ProxyServer=(f"127.0.0.1:{port}", winreg.REG_SZ), ProxyOverride=("<local>", winreg.REG_SZ))
        before = {}
        for name in wanted:
            try:
                before[name] = winreg.QueryValueEx(key, name)
            except FileNotFoundError:
                before[name] = None
        backup_system("wininet", before)
        write_verge(settings, action)
        applied = []
        try:
            for name in ("ProxyServer", "ProxyOverride", "ProxyEnable"):
                if name in wanted and wanted[name] != before[name]:
                    value, kind = wanted[name]
                    winreg.SetValueEx(key, name, 0, kind, value)
                    applied.append(name)
            if any(winreg.QueryValueEx(key, name) != value for name, value in wanted.items()):
                raise RuntimeError("WinINET 复检与请求状态不符")
        except (OSError, RuntimeError):
            for name in reversed(applied):
                if before[name] is None:
                    winreg.DeleteValue(key, name)
                else:
                    value, kind = before[name]
                    winreg.SetValueEx(key, name, 0, kind, value)
            raise
        finally:
            for option in (39, 37):
                ctypes.windll.wininet.InternetSetOptionW(0, option, 0, 0)
    print(f"  WinINET 复检通过：系统代理 {action}")

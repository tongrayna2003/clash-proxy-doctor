"""Windows: WinINET, netsh and ICMP echo."""
import ctypes
import locale
import os
import re
import subprocess
from pathlib import Path
from _plat_base import CommonPlatform, command, result
import json
from urllib.parse import urlsplit

DEFAULT_STACK = "mixed"


def candidate_dirs(home):
    appdata = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    return [appdata / "io.github.clash-verge-rev.clash-verge-rev",
            appdata / "io.github.ClashNyanpasu.clash-nyanpasu", home / ".config/clash-verge"]


def ping_command(host, count, size, nofrag):
    cmd = ["ping", "-n", str(count), "-w", "2000"]
    if size:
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


REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"


class WinPlatform(CommonPlatform):
    name = "windows"
    DEFAULT_STACK = DEFAULT_STACK
    candidate_dirs = staticmethod(candidate_dirs)
    ping_command = staticmethod(ping_command)
    tun_diagnostics = staticmethod(tun_diagnostics)

    def wifi_info(self):
        info = wifi_info()
        if "rx" in info:
            info["rate"] = info["rx"]
        return info

    def _route(self):
        script = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
                  "$r=Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' | "
                  "Sort-Object { $_.RouteMetric + $_.InterfaceMetric } | Select-Object -First 1; "
                  "if($r){$n=Get-NetIPInterface -AddressFamily IPv4 -InterfaceIndex $r.InterfaceIndex; "
                  "@{gateway=$r.NextHop;iface=$r.InterfaceAlias;mtu=$n.NlMtu}|ConvertTo-Json -Compress}")
        try:
            return json.loads(command("powershell", "-NoProfile", "-Command", script, optional=True))
        except ValueError:
            return {}

    def default_route(self):
        route = self._route()
        return {f: route.get(f) for f in ("gateway", "iface")}

    def link_mtu(self):
        return self._route().get("mtu")

    def app_running(self):
        text = command("tasklist", "/FO", "CSV", "/NH", optional=True)
        return bool(re.search(r'^"(?:clash-verge|verge-mihomo|mihomo)\.exe"', text, re.I | re.M))

    def listening_ports(self):
        text = command("netstat", "-ano", "-p", "tcp", optional=True)
        return sorted({int(v) for v in re.findall(r"^\s*TCP\s+\S+:(\d+)\s+\S+\s+LISTENING", text, re.I | re.M)})

    def sysproxy_snapshot(self):
        import winreg
        values = {}
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH) as key:
            for name in ("ProxyEnable", "ProxyServer", "ProxyOverride"):
                try:
                    values[name] = list(winreg.QueryValueEx(key, name))
                except FileNotFoundError:
                    values[name] = None
        return values

    def sysproxy_get(self):
        values = self.sysproxy_snapshot()
        raw = (values["ProxyServer"] or [""])[0]
        first = raw.split(";")[0].split("=")[-1]
        addr = urlsplit("//" + first)
        return {"enabled": bool((values["ProxyEnable"] or [0])[0]), "server": addr.hostname or "",
                "port": addr.port or 0, "service": None}

    def sysproxy_restore(self, snap):
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            for name in ("ProxyServer", "ProxyOverride", "ProxyEnable"):
                value = snap[name]
                if value is not None:
                    winreg.SetValueEx(key, name, 0, value[1], value[0])
                else:
                    try:
                        winreg.DeleteValue(key, name)
                    except FileNotFoundError:
                        pass
        for option in (39, 37):
            ctypes.windll.wininet.InternetSetOptionW(0, option, 0, 0)
        if self.sysproxy_snapshot() != snap:
            raise RuntimeError("WinINET 复检失败")
        return result("WinINET 代理已复检")

    def sysproxy_set(self, host, port, on):
        import winreg
        snap = self.sysproxy_snapshot()
        snap["ProxyEnable"] = [int(on), winreg.REG_DWORD]
        if on:
            snap.update(ProxyServer=[f"{host}:{port}", winreg.REG_SZ], ProxyOverride=["<local>", winreg.REG_SZ])
        self.sysproxy_restore(snap)
        return result(f"  注册表已更新: ProxyEnable={int(on)}  ProxyServer={host}:{port}")


Backend = WinPlatform

"""Linux: iputils, wireless-tools and GNOME desktop proxy settings."""
from _plat_base import CommonPlatform, command, result
import json
import re
from pathlib import Path

DEFAULT_STACK = "mixed"


def candidate_dirs(home):
    return [home / ".config/clash-verge", home / ".local/share/io.github.clash-verge-rev.clash-verge-rev",
            home / ".config/io.github.clash-verge-rev.clash-verge-rev", home / ".config/mihomo",
            home / ".config/clash"]


def ping_command(host, count, size, nofrag):
    cmd = ["ping", "-c", str(count), "-W", "2"]
    if size is not None:
        cmd += ["-s", str(size)]
    if nofrag:
        cmd += ["-M", "do"]
    return [*cmd, host]


def wifi_info():
    ssid = command("iwgetid", "-r", optional=True)
    return {"ssid": ssid} if ssid else {}


def tun_diagnostics(device=None):
    return {}


class LinuxPlatform(CommonPlatform):
    name = "linux"
    DEFAULT_STACK = DEFAULT_STACK
    candidate_dirs = staticmethod(candidate_dirs)
    ping_command = staticmethod(ping_command)
    wifi_info = staticmethod(wifi_info)
    tun_diagnostics = staticmethod(tun_diagnostics)

    def default_route(self):
        try:
            routes = json.loads(command("ip", "-j", "-4", "route", "show", "default", optional=True))
            route = min(routes, key=lambda r: r.get("metric", 0), default={})
        except ValueError:
            route = {}
        return {"gateway": route.get("gateway"), "iface": route.get("dev")}

    def link_mtu(self):
        iface = self.default_route()["iface"]
        if iface and Path(iface).name == iface:
            try:
                return int((Path("/sys/class/net") / iface / "mtu").read_text())
            except (OSError, ValueError):
                pass
        return None

    def app_running(self):
        return bool(command("pgrep", "-ix", "clash-verge|mihomo|verge-mihomo", optional=True))

    def listening_ports(self):
        ports = set()
        for name in ("tcp", "tcp6"):
            try:
                lines = (Path("/proc/net") / name).read_text().splitlines()[1:]
            except OSError:
                continue
            for line in lines:
                fields = line.split()
                if len(fields) > 3 and fields[3] == "0A":
                    ports.add(int(fields[1].rsplit(":", 1)[1], 16))
        return sorted(ports)

    def sysproxy_snapshot(self):
        root = "org.gnome.system.proxy"
        pairs = [(root + "." + proto, field) for proto in ("http", "https") for field in ("host", "port")]
        return [[key, field, command("gsettings", "get", key, field)] for key, field in [*pairs, (root, "mode")]]

    def sysproxy_get(self):
        snap = self.sysproxy_snapshot()
        return {"enabled": snap[-1][2].strip("'") == "manual", "server": snap[0][2].strip("'"),
                "port": int(snap[1][2]), "service": None}

    def sysproxy_restore(self, snap):
        for key, field, value in snap:
            command("gsettings", "set", key, field, value)
        if self.sysproxy_snapshot() != snap:
            raise RuntimeError("GNOME 系统代理复检失败")
        return result("GNOME 代理已复检")

    def sysproxy_set(self, host, port, on):
        state = self.sysproxy_snapshot()
        if on:
            for entry in state[:-1]:
                entry[2] = repr(host) if entry[1] == "host" else str(port)
        state[-1][2] = "'manual'" if on else "'none'"
        return self.sysproxy_restore(state)


Backend = LinuxPlatform

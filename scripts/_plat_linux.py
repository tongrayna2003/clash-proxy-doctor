"""Linux: iputils, wireless-tools and GNOME desktop proxy settings."""
from _platforms import command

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


def system_proxy(action, port, settings, write_verge):
    if action == "restore":
        raise ValueError("sysproxy restore 适用于 macOS")
    schema = "org.gnome.system.proxy"
    command("gsettings", "get", schema, "mode")
    write_verge(settings, action)
    if action == "on":
        for proto in ("http", "https"):
            command("gsettings", "set", f"{schema}.{proto}", "host", "127.0.0.1")
            command("gsettings", "set", f"{schema}.{proto}", "port", str(port))
    mode = "manual" if action == "on" else "none"
    command("gsettings", "set", schema, "mode", mode)
    if command("gsettings", "get", schema, "mode").strip("'") != mode:
        raise RuntimeError("GNOME 系统代理复检失败，请检查桌面会话")
    print(f"  GNOME 复检通过：系统代理 {mode}")

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""影子内核：拿订阅文件另开一个 mihomo 进程，专门用来"零切换"地探所有节点。

为什么需要它：
  项目的零切换扫描靠 GET /proxies/<node>/delay，这是 mihomo 的 HTTP 控制器接口。
  但有些客户端把内核跑在 stdio 管道模式里（和 Flutter 主进程一问一答），
  根本不对外开控制器 —— 你本机系统代理通了，API 却一个端口都没有。

  于是换个思路：不动你的客户端，也不碰你正在用的那条连接，而是
    用同一份订阅 → 起第二个 mihomo（独立端口、独立配置目录、不开 TUN）→ 问它要延迟
  这个影子进程只负责拨测，测完就退出。你当前的代理连接全程不受影响。

前提：本机有可执行的 mihomo（不是客户端内置的那个）。查找顺序
  --mihomo 参数 > 环境变量 MIHOMO_BIN > PATH 里的 mihomo > 常见安装位
没有的话，脚本会告诉你怎么装（brew install mihomo），不会自己下载二进制。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True

SEARCH_PATHS = (
    "/opt/homebrew/bin/mihomo",
    "/usr/local/bin/mihomo",
    "~/.local/bin/mihomo",
    "~/.config/mihomo/mihomo",
    "/Applications/Clash Verge.app/Contents/MacOS/verge-mihomo",
    "/Applications/Clash Verge Rev.app/Contents/MacOS/verge-mihomo",
)


def find_binary(explicit: str | None = None) -> str | None:
    if explicit and Path(explicit).expanduser().is_file():
        return str(Path(explicit).expanduser())
    env = os.environ.get("MIHOMO_BIN")
    if env and Path(env).expanduser().is_file():
        return str(Path(env).expanduser())
    found = shutil.which("mihomo")
    if found:
        return found
    for cand in SEARCH_PATHS:
        path = Path(cand).expanduser()
        if path.is_file():
            return str(path)
    return None


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def extract_proxies(text: str) -> tuple[str, list[str]]:
    """把订阅里的 proxies 段原样摘出来，同时列出节点名。"""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^proxies:\s*$", line):
            start = i
            break
    if start is None:
        raise ValueError("订阅里没有 proxies: 段")
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j] and not lines[j][0].isspace() and not lines[j].startswith("#"):
            end = j
            break
    block = "\n".join(lines[start:end]).rstrip() + "\n"
    names = re.findall(r"^\s*-\s*(?:\{\s*)?name:\s*['\"]?([^,\n'\"}]+)", block, re.M)
    names += re.findall(r"^\s{2,}name:\s*['\"]?([^,\n'\"]+)", block, re.M)
    seen, ordered = set(), []
    for n in names:
        n = n.strip().rstrip(",")
        if n and n not in seen:
            seen.add(n)
            ordered.append(n)
    return block, ordered


class ShadowCore:
    """临时 mihomo 实例，只用它的控制器做拨测。"""

    def __init__(self, binary: str, config_text: str, timeout: int = 15):
        self.binary = binary
        self.config_text = config_text
        self.timeout = timeout
        self.proc: subprocess.Popen | None = None
        self.dir: Path | None = None
        self.port = 0
        self.api = ""

    # -- 生命周期 ------------------------------------------------------
    def __enter__(self) -> "ShadowCore":
        self.dir = Path(tempfile.mkdtemp(prefix="clash-shadow-"))
        ctrl = _free_port()
        mixed = _free_port()
        head = (
            "mixed-port: %d\n"
            "external-controller: 127.0.0.1:%d\n"
            "allow-lan: false\n"
            "mode: rule\n"
            "log-level: silent\n"
            "ipv6: false\n"
            "unified-delay: true\n"
            "dns:\n  enable: false\n"
        ) % (mixed, ctrl)
        tail = ("proxy-groups:\n"
                "  - name: SHADOW\n"
                "    type: select\n"
                "    proxies: [DIRECT]\n"
                "rules:\n  - MATCH,SHADOW\n")
        (self.dir / "config.yaml").write_text(
            head + self.config_text.rstrip() + "\n" + tail, encoding="utf-8")
        self.api = f"http://127.0.0.1:{ctrl}"
        self.proc = subprocess.Popen(
            [self.binary, "-d", str(self.dir), "-f", str(self.dir / "config.yaml")],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                err = (self.proc.stderr.read() or "")[-600:] if self.proc.stderr else ""
                raise RuntimeError(f"影子内核启动失败：{err.strip() or '无输出'}")
            if self._ping():
                return self
            time.sleep(0.25)
        raise RuntimeError(f"影子内核 {self.timeout}s 内没起来")

    def __exit__(self, *exc) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.dir and self.dir.exists():
            shutil.rmtree(self.dir, ignore_errors=True)

    # -- API -----------------------------------------------------------
    def _ping(self) -> bool:
        try:
            with urllib.request.urlopen(self.api + "/version", timeout=1) as r:
                data = json.loads(r.read() or b"{}")
                return bool(data.get("version"))
        except Exception:
            return False

    def api_get(self, path: str, timeout: float = 20):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(self.api + path, timeout=timeout) as r:
                return json.loads(r.read() or b"{}")
        except (urllib.error.HTTPError, urllib.error.URLError, ValueError, OSError):
            return None

    def delay(self, node: str, url: str, timeout_ms: int = 8000) -> int | None:
        from urllib.parse import quote
        data = self.api_get(f"/proxies/{quote(node, safe='')}/delay"
                            f"?timeout={timeout_ms}&url={quote(url, safe='')}",
                            timeout=timeout_ms / 1000 + 8)
        if not data:
            return None
        value = data.get("delay")
        return value if isinstance(value, int) else None

    def names(self) -> list[str]:
        import _geo as G
        data = self.api_get("/proxies") or {}
        proxies = data.get("proxies") or {}
        return [name for name, entry in proxies.items() if G.is_node(name, entry)]


def hint_for_missing_binary() -> str:
    return ("没找到可用的 mihomo 可执行文件。影子内核需要它（不能用客户端内置的那个，\n"
            "那是 stdio 管道模式，不对外开控制器）。装一个即可：\n"
            "  brew install mihomo\n"
            "或用 --mihomo /path/to/mihomo 指定，或设环境变量 MIHOMO_BIN。\n"
            "装好后再跑一次即可，不影响你正在使用的客户端。")


if __name__ == "__main__":                       # 自检：起一个影子内核，打印节点名
    cfg = sys.argv[1] if len(sys.argv) > 1 else None
    binary = find_binary()
    if not binary:
        print(hint_for_missing_binary())
        raise SystemExit(2)
    print("内核:", binary)
    text = Path(cfg).read_text(encoding="utf-8") if cfg else ""
    block, names = extract_proxies(text)
    print(f"订阅里解析出 {len(names)} 个节点")
    with ShadowCore(binary, block) as core:
        print("控制器:", core.api)
        print("节点数:", len(core.names()))

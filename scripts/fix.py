#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按需修配置。每条命令都会先备份、再改文件、再热载，并复检结果。

用法：
  python fix.py show                  显示当前配置（运行中 vs 文件 vs Merge）
  python fix.py mtu 1280              设置 TUN MTU（1280/1400/1500…）
  python fix.py mtu auto              实测路径 MTU 后自动设定
  python fix.py tun on|off            开关 TUN（同时改 verge.yaml，防重启丢失）
  python fix.py stack default|gvisor|system|mixed  设置 TUN 栈并复检
  python fix.py sniffer on|off        开关域名嗅探
  python fix.py fakeip on|off         给当前订阅的 dns 段加/去 fake-ip 与境外 fallback
  python fix.py sysproxy on|off|restore       开关系统代理（指向混合端口）
  python fix.py reload                把 config.yaml + 当前订阅拼接后热载进内核

注意：config.yaml 由 Clash Verge 生成，Verge 重启可能覆盖。本脚本同时把
同样的值镜像写入 profiles/Merge.yaml（Verge 重新生成配置时会带上），
但 Merge 只在 Verge 重新生成配置时生效，要立即生效仍需 reload 或 PATCH。

危险操作红线：本脚本从不切换节点、从不删除订阅、从不改规则。
"""
from __future__ import annotations

import json
import re
import shutil
import os
import tempfile
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _env as E  # noqa: E402

TAB = "  "


# ------------------------------------------------------------------ YAML 编辑

def _block_range(lines: list[str], key: str) -> tuple[int, int]:
    """返回顶层键 key 的 [起, 止) 行号（不含该键自身行）。"""
    start = None
    for i, l in enumerate(lines):
        if re.match(rf"^{re.escape(key)}:\s*(?:#.*)?$", l):
            start = i
            break
        if re.match(rf"^{re.escape(key)}:\s*\S", l):
            raise ValueError(f"{key} 为行内 YAML，无法保留其其他字段")
    if start is None:
        return -1, -1
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if re.match(r"^[A-Za-z_][\w-]*:", lines[j]):
            end = j
            break
    return start + 1, end


def _child_indent(lines, start, end):
    widths = [len(line) - len(line.lstrip(" ")) for line in lines[start:end]
              if line.startswith(" ") and line.strip() and not line.lstrip().startswith("#")]
    return " " * min(widths) if widths else TAB


def yaml_set(text: str, key: str, sub: str, value) -> str:
    """在顶层块 key 里把 sub 设为 value；块不存在就新建。"""
    lines = text.splitlines()
    s, e = _block_range(lines, key)
    if s < 0:
        return text.rstrip("\n") + f"\n{key}:\n{TAB}{sub}: {value}\n"
    indent = _child_indent(lines, s, e)
    for i in range(s, e):
        m = re.match(rf"^({indent}){re.escape(sub)}:\s*(.*)$", lines[i])
        if m:
            if E.yaml_top(lines[i].strip(), sub) == str(value):
                return text
            comment = re.search(r"(\s+#.*)$", m[2])
            suffix = comment[1] if comment and not m[2].startswith(('"', "'")) else ""
            lines[i] = f"{indent}{sub}: {value}{suffix}"
            return "\n".join(lines) + "\n"
    lines.insert(s, f"{indent}{sub}: {value}")
    return "\n".join(lines) + "\n"


def yaml_append_block(text: str, key: str, block: str) -> str:
    lines = text.splitlines()
    s, e = _block_range(lines, key)
    if s < 0:
        return text.rstrip("\n") + f"\n{key}:\n" + block.rstrip("\n") + "\n"
    lines[e:e] = block.rstrip("\n").splitlines()
    return "\n".join(lines) + "\n"


def yaml_remove_key(text: str, key: str, sub: str) -> str:
    lines = text.splitlines()
    s, e = _block_range(lines, key)
    if s < 0:
        return text
    indent = _child_indent(lines, s, e)
    out = [l for i, l in enumerate(lines)
           if not (s <= i < e and re.match(rf"^{indent}{re.escape(sub)}:", l))]
    return "\n".join(out) + "\n"


def block_get(text: str, key: str, sub: str) -> str | None:
    """取顶层块 key 里 sub 的值（子键是缩进的，不能用顶层正则）。"""
    lines = text.splitlines()
    s, e = _block_range(lines, key)
    if s < 0:
        return None
    indent = _child_indent(lines, s, e)
    for line in lines[s:e]:
        if re.match(rf"^{indent}{re.escape(sub)}:", line):
            return E.yaml_top(line.strip(), sub)
    return None


def backup(p: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    fd, name = tempfile.mkstemp(prefix=f"{p.name}.bak-{stamp}-", dir=p.parent)
    try:
        with os.fdopen(fd, "wb") as out, p.open("rb") as src:
            shutil.copyfileobj(src, out)
        return Path(name)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def atomic_bytes(path, data):
    fd, name = tempfile.mkstemp(prefix="." + path.name + "-", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        shutil.copymode(path, tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def edit(s, path, transform, *, backup_unchanged=False):
    raw = path.read_bytes()
    old = raw.decode("utf-8-sig").replace("\r\n", "\n")
    new = transform(old)
    if old == new:
        if backup_unchanged:
            backup(path)
        return
    saved = backup(path)
    if path.read_bytes() != raw:
        raise RuntimeError(f"{path.name} 已被其他程序更改，请重试")
    data = new.encode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8")
    atomic_bytes(path, data)
    s.setdefault("_edits", []).append((path, saved, data))
    print(f"  已备份并写入 {path.name}")


def rollback(s):
    for path, saved, expected in reversed(s.get("_edits", [])):
        if path.read_bytes() == expected:
            atomic_bytes(path, saved.read_bytes())
            print(f"  已还原 {path.name}")
        else:
            print(f"  {path.name} 已发生其他变更，请用同目录的备份核对")


def write_config(s, mutate):
    vd = s["verge_dir"]
    if not vd or not (vd / "config.yaml").is_file():
        raise ValueError("找不到 config.yaml，可用 CLASH_VERGE_DIR 指定")
    edit(s, vd / "config.yaml", mutate, backup_unchanged=True)
    merge = vd / "profiles" / "Merge.yaml"
    if merge.is_file():
        edit(s, merge, mutate)


def verge_flag(s, key, value):
    vd = s["verge_dir"]
    if not vd or not (vd / "verge.yaml").is_file():
        return
    def change(text):
        pattern = rf"^{re.escape(key)}:[^\n]*(?:\n|$)"
        if value is None:
            return re.sub(pattern, "", text, count=1, flags=re.M)
        normalized = {"on": "true", "off": "false"}.get(value, value)
        line = f"{key}: {normalized}\n"
        if re.search(pattern, text, re.M):
            return re.sub(pattern, line, text, count=1, flags=re.M)
        return text.rstrip("\n") + "\n" + line
    edit(s, vd / "verge.yaml", change)


def patch_runtime(s, payload):
    ok, result = E.api_ok("/configs", method="PATCH", body=payload, timeout=15, s=s)
    if not ok:
        raise RuntimeError(f"运行时 PATCH 失败：{result}")


def patch_tun(s, **changes):
    current = E.tun_config(s)
    if not isinstance(current, dict) or not isinstance(current.get("enable"), bool):
        raise RuntimeError("无法读取完整运行中 TUN 配置，已停止 PATCH")
    patch_runtime(s, {"tun": {**current, **changes}})
    actual = E.tun_config(s)
    def same(a, b):
        return a.lower() == b.lower() if isinstance(a, str) and isinstance(b, str) else a == b
    if not all(same(actual.get(k), v) for k, v in changes.items()) or actual.get("enable") != changes.get("enable", current["enable"]):
        if actual:
            patch_runtime(s, {"tun": current})
        raise RuntimeError("TUN 复检失败，请检查服务模式及运行中的内核")
    print(f"  复检：tun.enable={actual.get('enable')}  stack={actual.get('stack')}  mtu={actual.get('mtu')}")
    return actual


def cmd_show(s: dict) -> None:
    tun = E.tun_config(s)
    ok, cfg = E.api_ok("/configs", s=s)
    print("运行中（内核实际生效）")
    if not ok:
        print("  控制器不可达，请启动内核并核对 CLASH_API 与 CLASH_SECRET。")
    print(f"  TUN        enable={tun.get('enable')}  stack={tun.get('stack')}  "
          f"mtu={tun.get('mtu') or '默认(9000)'}")
    diag = E.PLAT.tun_diagnostics_for(tun.get("device"))
    if diag:
        print(f"  TUN 设备   内核={tun.get('device') or '未指定'}  UP 的 utun={diag['utun_iface'] or '未发现'}")
        print(f"  helper     已安装={diag['helper_installed']}  launchd 已加载={diag['helper_running']}")
    print(f"  模式       {cfg.get('mode', '?') if ok else '?'}")

    vd = s["verge_dir"]
    print("\n文件")
    if vd:
        for f in ("config.yaml", "profiles/Merge.yaml"):
            p = vd / f
            if not p.exists():
                continue
            t = p.read_text(encoding="utf-8", errors="replace")
            mtu = block_get(t, "tun", "mtu")
            snif = block_get(t, "sniffer", "enable")
            print(f"  {f:24s} tun.mtu={mtu or '-'}  sniffer={snif or '-'}")
    prof = s["profile"]
    if prof:
        t = prof.read_text(encoding="utf-8", errors="replace")
        dns = E._section(t, "dns") or ""
        print(f"  {E.public_text(prof.name, s['secret']):24s} fake-ip={'开' if 'fake-ip' in dns else '关'}"
              f"  fallback={'有' if 'fallback' in dns else '无'}")
    print(f"\n  verge.yaml             TUN={s['tun']}  系统代理={s['sysproxy']}")
    print(f"  控制器                 {E.endpoint(s['api'])}   混合端口 {s['mixed_port']}")
    print("\n提示：Verge 重启会重新生成 config.yaml，若发现 mtu 被重置，重跑 fix.py mtu <值>")


def cmd_mtu(s: dict, arg: str) -> None:
    if arg == "auto":
        print("实测路径 MTU（不分片阶梯，取第一个能过的包）…")
        best = None
        reported = None
        current = E.tun_config(s).get("mtu") or 9000
        sizes = (current - 28, 1252, 1200, 1100, 1000) if 576 <= current <= 1328 else (1472, 1400, 1352, 1300, 1252, 1200, 1100, 1000)
        for size in dict.fromkeys(sizes):
            r = E.ping_host("8.8.8.8", count=3, size=size, nofrag=True)
            if r.get("df") and r.get("reported_mtu"):
                reported = r["reported_mtu"]
                break
            if not r["df"] and r["loss"] not in (0, 100, None):
                r = E.ping_host("8.8.8.8", count=3, size=size, nofrag=True)
                if r.get("df") and r.get("reported_mtu"):
                    reported = r["reported_mtu"]
                    break
                if not r["df"] and r["loss"] not in (0, 100):
                    raise ValueError("随机丢包干扰测量，已停止自动修改")
            print(f"  payload {size:5d} → "
                  + ("通过" if r["loss"] == 0 and not r["df"]
                     else ("需要分片" if r["df"] else f"丢包 {r['loss']}%")))
            if r["loss"] == 0 and not r["df"]:
                best = size
                break
        if not (best or reported):
            raise ValueError("未测得可用 MTU，已停止自动修改")
        n = max(1280, reported or (best + 28) // 8 * 8)
        print(f"  → 采用 MTU {n}" + ("（系统报告）" if reported else ""))
    else:
        try:
            n = int(arg)
        except ValueError:
            raise ValueError("用法：fix.py mtu 1280 | auto") from None
        if not 576 <= n <= 9000:
            raise ValueError("MTU 应在 576–9000 之间")

    write_config(s, lambda t: yaml_set(t, "tun", "mtu", n))
    patch_tun(s, mtu=n)


def cmd_tun(s: dict, arg: str) -> None:
    on = arg == "on"
    verge_flag(s, "enable_tun_mode", arg)
    changes = {"enable": on}
    if on:
        current = E.tun_config(s)
        if not current.get("stack") and not re.search(r"^\s+stack:", (s.get("raw") or {}).get("tun") or "", re.M):
            changes["stack"] = E.PLATFORM.DEFAULT_STACK
    def configure(text):
        text = yaml_set(text, "tun", "enable", "true" if on else "false")
        return yaml_set(text, "tun", "stack", changes["stack"]) if "stack" in changes else text
    write_config(s, configure)
    patch_tun(s, **changes)


def cmd_stack(s, value):
    stack = E.PLATFORM.DEFAULT_STACK if value == "default" else value
    write_config(s, lambda text: yaml_set(text, "tun", "stack", stack))
    patch_tun(s, stack=stack)


def cmd_sniffer(s, arg):
    on = arg == "on"
    write_config(s, lambda t: yaml_set(t, "sniffer", "enable", "true" if on else "false"))
    patch_runtime(s, {"sniffing": on})
    ok, actual = E.api_ok("/configs", s=s)
    if ok and actual.get("sniffing") is not on:
        # A core started with the dispatcher disabled accepts PATCH but keeps it disabled.
        cmd_reload(s, save_inputs=False)
        ok, actual = E.api_ok("/configs", s=s)
    if not ok or actual.get("sniffing") is not on:
        raise RuntimeError("无法从运行时确认 sniffing，检查内核是否支持该字段")
    print(f"  复检：sniffing={on}")


def cmd_fakeip(s: dict, arg: str) -> None:
    prof = s["profile"]
    if not prof:
        raise ValueError("找不到当前订阅文件")
    text = prof.read_text(encoding="utf-8", errors="replace")
    if arg == "on":
        new = yaml_set(text, "dns", "enhanced-mode", "fake-ip")
        new = yaml_set(new, "dns", "fake-ip-range", "198.18.0.1/16")
        if "fallback:" not in (E._section(new, "dns") or ""):
            new = yaml_append_block(new, "dns", (
                f"{TAB}fallback:\n"
                f"{TAB}{TAB}- https://1.1.1.1/dns-query\n"
                f"{TAB}{TAB}- https://8.8.8.8/dns-query\n"
                f"{TAB}{TAB}- tls://8.8.4.4:853\n"
                f"{TAB}fallback-filter:\n"
                f"{TAB}{TAB}geoip: true\n"
                f"{TAB}{TAB}geoip-code: CN\n"
                f"{TAB}{TAB}ipcidr:\n"
                f"{TAB}{TAB}{TAB}- 240.0.0.0/4\n"
                f"{TAB}{TAB}{TAB}- 0.0.0.0/8\n"))
        what = "fake-ip + 境外 fallback"
    else:
        new = yaml_remove_key(text, "dns", "enhanced-mode")
        new = yaml_remove_key(new, "dns", "fake-ip-range")
        what = "移除 fake-ip"
    def apply(previous):
        if previous != text:
            raise RuntimeError("订阅已被其他程序更新，请重试")
        return new
    edit(s, prof, apply, backup_unchanged=True)
    cmd_reload(s, save_inputs=False)
    actual = E._section(prof.read_text(encoding="utf-8"), "dns") or ""
    if ("enhanced-mode: fake-ip" in actual) != (arg == "on"):
        raise RuntimeError("DNS 配置文件复检失败")
    print(f"  复检：{what}，内核已接受配置")


def cmd_sysproxy(s, action):
    E.PLAT.configure_proxy(action, s["mixed_port"] or 7897, s,
                            lambda ctx, value: verge_flag(ctx, "enable_system_proxy", value))


def cmd_reload(s, save_inputs=True):
    vd, prof = s["verge_dir"], s["profile"]
    if not vd or not prof or not (vd / "config.yaml").is_file():
        raise ValueError("找不到配置目录或当前订阅")
    base = vd / "config.yaml"
    inputs = [base] if base.samefile(prof) else [base, prof]
    if save_inputs:
        for path in inputs:
            backup(path)
    body = "\n".join(path.read_text(encoding="utf-8-sig") for path in inputs)
    ok, result = E.api_ok("/configs?force=true", method="PUT", body={"payload": body}, timeout=45, s=s)
    if not ok:
        raise RuntimeError(f"热载失败：{result}。请检查 config.yaml 和订阅是否含重复顶层键")
    ok, cfg = E.api_ok("/configs", s=s)
    if not ok:
        raise RuntimeError("内核已接受热载，运行状态复检失败")
    tun = cfg.get("tun") or {}
    print(f"  热载复检：tun.mtu={tun.get('mtu')}  stack={tun.get('stack')}")


def main():
    if len(sys.argv) == 1 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    import argparse
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    commands = {"show": cmd_show, "reload": cmd_reload, "mtu": cmd_mtu, "tun": cmd_tun,
                "stack": cmd_stack, "sniffer": cmd_sniffer, "fakeip": cmd_fakeip, "sysproxy": cmd_sysproxy}
    for name in commands:
        child = sub.add_parser(name)
        if name == "mtu":
            child.add_argument("value")
        elif name not in ("show", "reload"):
            choices = ("on", "off", "restore") if name == "sysproxy" else ("on", "off")
            if name == "stack":
                choices = ("default", "gvisor", "system", "mixed")
            child.add_argument("value", choices=choices)
    args = parser.parse_args()
    settings = E.settings()
    try:
        handler = commands[args.command]
        if hasattr(args, "value"):
            handler(settings, args.value)
        else:
            handler(settings)
    except (OSError, ValueError, RuntimeError) as exc:
        rollback(settings)
        print(f"  失败：{E.public_text(exc, settings['secret'])}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

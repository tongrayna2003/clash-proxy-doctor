#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""区域画像：每个节点声称在哪、实际在哪、出口 IS 谁家的机器。

三个数据源，按能拿到的层数逐级增强，全程不切换节点：

  声明层  节点名称（国旗 / 中文 / 两字母代码）         —— 只要控制器活着就有
  地理层  订阅文件里的 server 域名 → IP → 离线 mmdb   —— 需要 --config 或能自动找到订阅
  实测层  让流量走当前出口，读 cdn-cgi/trace          —— 只对当前选中的节点成立

用法：
  python region.py                    区域分布（声明层）
  python region.py --verify           追加「名称 vs 实际落地」核对（需订阅文件）
  python region.py --config a.yaml    指定订阅文件
  python region.py --trace            追加当前出口实测（会发一次真实请求）
  python region.py --json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import quote

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _env as E          # noqa: E402
import _geo as G          # noqa: E402

TRACE_URL = "https://www.cloudflare.com/cdn-cgi/trace"
IDC_HINTS = ("cloudflare", "digitalocean", "vultr", "choopa", "amazon", "aws",
             "ovh", "hetzner", "oracle", "linode", "akamai", "google", "microsoft",
             "alibaba", "aliyun", "tencent", "contabo", "leaseweb", "psychz",
             "hosthatch", "bandwagon", "colocrossing", "netlab", "gcore", "m247")


# ---------------------------------------------------------------- 订阅文件解析

def parse_proxy_servers(text: str) -> dict[str, str]:
    """从 mihomo 配置里取出 {节点名: server}。只认 proxies 段，flow / block 两种写法都吃。"""
    out: dict[str, str] = {}
    lines = text.splitlines()
    inside, indent = False, 0
    for i, line in enumerate(lines):
        raw = line.rstrip()
        if not inside:
            if re.match(r"^proxies:\s*$", raw):
                inside, indent = True, -1
            elif re.match(r"^proxies:\s*\[", raw):
                break                     # 内联空数组
            continue
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        cur = len(raw) - len(raw.lstrip())
        if indent < 0:
            indent = cur
        if cur < indent and not raw.lstrip().startswith("-"):
            break                         # 段落结束
        if raw.lstrip().startswith("-"):
            item = raw.lstrip()[1:].strip()
            if item.startswith("{"):
                name = _flow_field(item, "name")
                server = _flow_field(item, "server")
            else:
                name = _flow_field(item, "name")
                server = _flow_field(item, "server")
                for nxt in lines[i + 1:i + 40]:   # block 风格往下找 server
                    if not nxt.strip():
                        continue
                    if len(nxt) - len(nxt.lstrip()) <= cur and nxt.lstrip().startswith("-"):
                        break
                    if re.match(r"^\s*server:\s*", nxt):
                        server = _flow_field(nxt.strip().lstrip("- ").strip(), "server")
                        break
            if name and server:
                out[name] = server
    return out


def _flow_field(text: str, key: str) -> str | None:
    m = re.search(rf"(?:^|[,{{]\s*){re.escape(key)}\s*:\s*(['\"]?)([^,}}\n]+)\1", text)
    return m[2].strip() if m else None


def load_config_servers(explicit: str | None, s: dict) -> tuple[dict[str, str], str]:
    paths: list[Path] = []
    if explicit:
        paths.append(Path(explicit).expanduser())
    elif s.get("profile"):
        paths.append(s["profile"])
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        servers = parse_proxy_servers(text)
        if servers:
            return servers, path.name
    return {}, ""


# ---------------------------------------------------------------- 控制器发现

def _is_mihomo(api: str, s: dict) -> bool:
    """控制器指纹：/proxies 必须返回 proxies 字典。

    只认 /version 会误判 —— 本机很多服务（编辑器、IDE、Agent 守护进程）
    都回一个 {"version": ...}，但根本没有 /proxies。
    """
    ok, data = E.api_ok("/proxies", timeout=3, s=dict(s, api=api))
    return bool(ok and isinstance(data, dict) and isinstance(data.get("proxies"), dict))


def find_controller(s: dict) -> tuple[bool, str, bool]:
    """先按常规发现；不通再扫本机回环监听端口，用 /proxies 指纹核实。

    这类客户端的内核常以 root 运行且跑在 stdio 模式，lsof 看不到、也没开控制器，
    所以这里必须能干净地失败，而不是把别的本地服务当成 Clash。
    """
    ok, ver, corrected = E.discover_controller(s)
    if ok and _is_mihomo(s["api"], s):
        return True, ver, corrected
    if ver in ("HTTP 401", "HTTP 403") and not corrected:
        # 配置里写的地址确实是个要密钥的控制器，这不是噪声
        s["_locked"] = E.endpoint(s["api"])
    for port in _loopback_listen_ports():
        cand = f"http://127.0.0.1:{port}"
        if cand == s["api"]:
            continue
        probe = dict(s, api=cand)
        found, version = E.ping_api(probe)
        if found and _is_mihomo(cand, s):
            s["api"] = cand
            return True, version, True
    return False, ver if ver not in (None, "") else "无", False


def _loopback_listen_ports() -> list[int]:
    ports: set[int] = set()
    try:
        text = E.PLAT.listening_ports()
        ports.update(text or [])
    except Exception:
        pass
    try:
        import subprocess
        out = subprocess.run(["netstat", "-an", "-p", "tcp"], capture_output=True,
                             text=True, timeout=8, env=E.proxy_env()).stdout
        for line in out.splitlines():
            if "LISTEN" not in line:
                continue
            m = re.search(r"(?:^|[\s.])(?:127\.0\.0\.1|0\.0\.0\.0|\*|\[::1\]|::)\.(\d+)\s", line)
            if m:
                ports.add(int(m[1]))
    except Exception:
        pass
    return sorted(p for p in ports if 1024 <= p <= 65535)


# ---------------------------------------------------------------- 出口实测

def trace_exit(proxy: str | None) -> dict:
    """经当前出口打一次 cdn-cgi/trace，拿真实落地。这是唯一可信的"落地"证据。"""
    import subprocess
    cmd = ["curl", "-q", "-s", "-m", "12", "-A", E.UA]
    if proxy:
        cmd += ["-x", proxy]
    cmd.append(TRACE_URL)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=E.proxy_env())
    except OSError:
        return {}
    data = {}
    for line in (r.stdout or "").splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


# ---------------------------------------------------------------- 主流程

def collect_nodes(s: dict) -> tuple[dict, Counter, dict]:
    """返回 (节点→所在组列表, 区域计数, 节点→ISO)。"""
    px = E.all_proxies(s)
    if not px:
        return {}, Counter(), {}
    groups = {k: v for k, v in px.items() if v.get("all")}
    selected: dict[str, list[str]] = defaultdict(list)
    for gname, g in groups.items():
        now = g.get("now")
        if now:
            selected[now].append(gname)
    nodes = {}
    for name, v in px.items():
        if not G.is_node(name, v):
            continue
        nodes[name] = selected.get(name, [])
    regions = Counter()
    isos = {}
    for name in nodes:
        iso, _ = G.parse_region(name)
        isos[name] = iso
        regions[G.region_label(iso)] += 1
    return nodes, regions, isos


def report(args) -> int:
    s = E.settings()
    ok, ver, corrected = find_controller(s)
    if corrected and not args.json:
        print(f"已自动定位控制器 {E.endpoint(s['api'])}")

    print("区域画像  —— 只读，不切换节点、不改配置")
    print()
    print(f"  控制器    " + (f"{E.endpoint(s['api'])}  v{str(ver).lstrip('v')}" if ok
                            else "没有可用的 HTTP 控制器（客户端可能跑在 stdio 模式）"))
    if s.get("_locked"):
        print(f"  注意      {s['_locked']} 是 mihomo 控制器但要密钥，用 CLASH_SECRET=xxx 重跑")

    db = G.GeoDB()
    print(f"  地理库    {db.sources()}")

    servers, source = load_config_servers(args.config, s)

    # 节点清单优先取控制器；没有控制器就退回订阅文件，能力不减只是少了"当前选中"
    if ok:
        nodes, regions, isos = collect_nodes(s)
        origin = f"控制器 {E.endpoint(s['api'])}"
    else:
        names = [n for n in servers if not any(b in n for b in G.AD_WORDS)]
        isos = {n: G.parse_region(n)[0] for n in names}
        regions = Counter(G.region_label(i) for i in isos.values())
        nodes = {n: [] for n in names}
        origin = f"订阅文件 {source}" if source else None
    print(f"  节点来源  " + (origin or "无（既没有控制器，也没有订阅文件）"))

    cur = None
    if ok:
        _chain, cur = E.chain(s=s)
    if cur:
        iso = isos.get(cur) or G.parse_region(cur)[0]
        label = f"{G.flag_of(iso)} {G.region_label(iso)}" if iso else "地区未识别"
        print(f"  当前节点  {E.public_text(cur, s['secret'])}  {label}")

    if not origin:
        print()
        print("  当前拿不到节点清单。给一份订阅就能继续（区域分布、落地核对、出口实测都不需要控制器）：")
        print("    region.py --config ~/Downloads/sub.yaml --trace")
        print("  这类客户端把配置生成在内存里，磁盘上没有 YAML，"
              "需要从面板导出订阅或下载订阅链接内容。")

    if regions:
        print()
        print("地区分布（按节点名声明）")
        width = max(G.width(k) for k in regions)
        cur_label = G.region_label(isos.get(cur)) if cur else None
        for label, count in regions.most_common():
            bar = "▇" * min(count, 28)
            hot = "  ← 当前在这" if label == cur_label else ""
            print(f"  {G.pad(label, width)}  {count:3d}  {bar}{hot}")
        covered = len([k for k in regions if k != "未知"])
        print(f"  共 {sum(regions.values())} 个节点，覆盖 {covered} 个地区")

    if not servers and args.verify:
        print()
        print("名称 vs 实际落地：没有订阅文件，核对不了。")
        print("  名称只是声明，验不了；要验就给一份 YAML：region.py --config <订阅文件> --verify")

    if servers:
        print()
        print(f"名称 vs 实际落地（服务器地址来自 {source}）")
        print(f"  {G.pad('节点', 26)}{G.pad('声明', 12)}{G.pad('服务器 IP', 17)}"
              f"{G.pad('实际落地', 14)}{G.pad('机房 / ASN', 24)}判定")
        bad, cn_entry, unknown = [], [], []
        shown = 0
        for name, server in servers.items():
            if any(b in name for b in G.AD_WORDS):
                continue
            shown += 1
            declared, _ = G.parse_region(name)
            ip = G.resolve_ip(server)
            c_iso, c_zh = db.country_of(ip)
            num, org = db.asn_of(ip)
            short = f"AS{num} {org}" if num else "—"
            verdict = "✓"
            if c_iso == "CN" and declared != "CN":
                verdict = "~ 入口在国内"          # 中转入口，出口另算
                cn_entry.append(name)
            elif c_iso and declared and c_iso != declared:
                verdict = "✗ 名不副实"
                bad.append((name, declared, c_iso))
            elif not c_iso:
                verdict = "? 无法判定"
                unknown.append(name)
            land = f"{G.flag_of(c_iso)} {c_zh}" if c_iso else c_zh
            print(f"  {G.pad(G.clip(E.public_text(name, s['secret']), 25), 26)}"
                  f"{G.pad(G.region_label(declared) if declared else '未识别', 12)}"
                  f"{G.pad(ip or server, 17)}"
                  f"{G.pad(G.clip(land, 13), 14)}"
                  f"{G.pad(G.clip(short, 23), 24)}{verdict}")
        print(f"  合计 {shown} 条：名不副实 {len(bad)}，入口在国内 {len(cn_entry)}，"
              f"无法判定 {len(unknown)}")
        if bad:
            print("  名不副实意味着：名称只是营销标签，实际落地在别的国家。")
            print("  对 AI 站点影响最直接 —— 你以为在日本，服务器却在美国，风控和延迟都按美国算。")
        idc = [n for n, srv in servers.items()
               if (org := db.asn_of(G.resolve_ip(srv))[1])
               and any(h in org.lower() for h in IDC_HINTS)]
        if idc:
            print(f"  机房 IP {len(idc)} 个（云厂商段）：OpenAI / Anthropic 对机房段的验证更严，"
                  f"聊天偶发人机验证多半是这个原因。")

    if args.trace:
        label, proxy, _meta = E.egress(s)
        print()
        print(f"当前出口实测（cdn-cgi/trace，链路：{label}）")
        t = trace_exit(proxy)
        if not t:
            print("  取不到 trace，可能是节点不通或该段被墙")
        else:
            loc = t.get("loc", "")
            c_iso, c_zh = db.country_of(t.get("ip"))
            num, org = db.asn_of(t.get("ip"))
            print(f"  出口 IP   {t.get('ip', '?')}   落地 {G.flag_of(loc)} {G.region_label(loc)}"
                  f"（{t.get('colo', '?')} 入口）")
            if c_zh:
                print(f"  库比对    {G.flag_of(c_iso)} {c_zh}" +
                      (f"  AS{num} {org[:30]}" if num else ""))
            if loc and cur:
                declared = isos.get(cur)
                if declared and declared != loc:
                    print(f"  注意      节点名说 {G.region_label(declared)}，"
                          f"实际落地 {G.region_label(loc)} —— 名称不可信")
            print(f"  网络      {t.get('warp', 'off')} 方式  HTTP {t.get('http', '?')}")

    if args.json:
        out = {"api": E.endpoint(s["api"]), "core": str(ver) if ok else None,
               "current": cur, "regions": dict(regions),
               "nodes": {n: {"iso": isos.get(n), "groups": g} for n, g in nodes.items()},
               "config": source or None}
        print(json.dumps(E.public_data(out, s["secret"]), ensure_ascii=False, indent=1),
              file=args._out)
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="节点区域画像：声明 / 实际 / 出口实测")
    p.add_argument("--config", help="订阅 YAML 路径，用于核对 server 实际落地")
    p.add_argument("--verify", action="store_true", help="显式要求做 server 落地核对")
    p.add_argument("--trace", action="store_true", help="实测当前出口 IP 与落地国家")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    real = sys.stdout
    if args.json:
        sys.stdout = sys.stderr        # 人类可读部分走 stderr，stdout 只留 JSON
        args._out = real
    try:
        return report(args)
    except (RuntimeError, OSError) as exc:
        print(f"失败：{E.public_text(exc)}", file=sys.stderr)
        return 1
    finally:
        sys.stdout = real


if __name__ == "__main__":
    raise SystemExit(main())

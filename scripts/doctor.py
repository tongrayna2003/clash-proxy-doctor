#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一次性体检：把"卡了"拆成可判定的几个事实，最后给出结论。

用法：
  python doctor.py            完整体检（约 60-90 秒，含带宽）
  python doctor.py --quick    跳过带宽（约 20 秒）
  python doctor.py --json     输出 JSON，便于二次处理

全程只读：不切换任何节点，不改任何配置，不断开现有连接。
唯一的网络开销是探测请求和两次测速下载。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
import _env as E  # noqa: E402

SITES = [
    ("gstatic204", "https://www.gstatic.com/generate_204"),
    ("chatgpt", "https://chatgpt.com/"),
    ("github", "https://github.com/"),
    ("api.openai", "https://api.openai.com/v1/models"),
    ("cf 小文件", "https://speed.cloudflare.com/__down?bytes=200000"),
]
OK_CODES = {"200", "204", "301", "302", "307", "401", "403", "404", "405"}


def hr(title: str) -> None:
    print(f"\n{'=' * 58}\n{title}\n{'=' * 58}")


def fmt_probe(p: dict) -> str:
    if p["code"] == "000":
        return "超时/失败"
    return f"{p['code']}  {p['ttfb']:.2f}s"


# ------------------------------------------------------------------ 各段检查

def check_env(s: dict) -> dict:
    hr("1. 环境")
    ok, ver, corrected = E.discover_controller(s)
    if corrected:
        print(f"  已自动纠正控制器地址为 {E.endpoint(s['api'])}")
    print(f"  Verge 目录   {s['verge_dir'] or '未找到（可设 CLASH_VERGE_DIR）'}")
    print(f"  当前订阅     {E.public_text(s['profile'].name, s['secret']) if s['profile'] else '未找到'}")
    print(f"  控制器       {E.endpoint(s['api'])}   (secret {'已设置' if s['secret'] else '为空'})")
    print(f"  混合端口     {s['mixed_port'] or '未识别'}")
    print(f"  内核         {'v' + str(ver).lstrip('v') if ok else '不通 —— ' + ver}")
    tun = E.tun_config(s)
    print(f"  TUN          {s['tun']}  "
          f"stack={tun.get('stack', '?')}  mtu={tun.get('mtu', '默认(9000)')}")
    drift = []
    want = str(s["tun"]).lower() == "true"
    have = bool(tun.get("enable"))
    if "enable" in tun and s["tun"] in ("true", "false") and want != have:
        drift.append(f"verge.yaml 要求 TUN={want}，运行中是 {have}")
        print(f"  ！配置漂移   verge.yaml 要求 TUN={want}，运行中却是 {have}")
    print(f"  系统代理     {s['sysproxy']}")
    route = E.PLAT.default_route()
    gateway = route.get("gateway")
    gateway_ping = E.ping_host(gateway, count=1, timeout=3) if gateway else {}
    link_mtu = E.PLAT.link_mtu()
    print(f"  链路         网关={gateway or '?'}  接口={route.get('iface') or '?'}  "
          f"网关丢包={gateway_ping.get('loss') if gateway_ping.get('loss') is not None else '?'}%  "
          f"平均={gateway_ping.get('avg') if gateway_ping.get('avg') is not None else '?'} ms  "
          f"接口 MTU={link_mtu or '?'}")
    diagnostics = E.PLAT.tun_diagnostics_for(tun.get("device"))
    if diagnostics:
        print(f"  服务模式     helper 安装={diagnostics['helper_installed']}  "
              f"launchd 已加载={diagnostics['helper_running']}  UP 的 utun={diagnostics['utun_iface'] or '未发现'}")
    w = E.public_data(E.wifi_info(), s["secret"])
    if w.get("ssid"):
        print(f"  无线         {w['ssid']}  信号 {w.get('signal', '?')}  "
              f"速率 {w.get('rate', w.get('rx', '?'))}  信道 {w.get('channel', '?')}")
    return {"api_ok": ok, "version": str(ver), "tun": s["tun"],
            "tun_enable": tun.get("enable"), "tun_mtu": tun.get("mtu"),
            "tun_stack": tun.get("stack"), "tun_device": tun.get("device"), "drift": drift,
            "tun_diagnostics": diagnostics, "route": route, "gateway_ping": gateway_ping, "link_mtu": link_mtu,
            "sysproxy": s["sysproxy"], "wifi": w, "core_ok": ok}


def check_chain(s: dict) -> dict:
    hr("2. 主链与活跃连接")
    path, node = E.chain(s=s)
    print("  " + (E.public_text(" → ".join(path), s["secret"]) if path else "未识别到主链"))
    conn = E.connections(s)
    cs = conn.get("connections") or []
    ai = [c for c in cs
          if any(k in (c.get("metadata", {}).get("host") or "")
                 for k in ("chatgpt", "openai", "anthropic"))]
    print(f"  活跃连接     {len(cs)} 条，其中 AI 相关 {len(ai)} 条")
    if ai:
        from collections import Counter
        for k, v in Counter(" > ".join(reversed(c.get("chains", []))) for c in ai).most_common(3):
            print(f"    {v:3d} 条走  {E.public_text(k, s['secret'])}")
    print(f"  累计流量     上行 {conn.get('uploadTotal', 0) / 1e9:.1f} GB / "
          f"下行 {conn.get('downloadTotal', 0) / 1e9:.1f} GB")
    return {"chain": path, "node": node, "conns": len(cs), "ai_conns": len(ai)}


def check_dns(s: dict) -> dict:
    hr("3. DNS")
    prof = s["profile"]
    source = "config.yaml" if prof and prof == s["verge_dir"] / "config.yaml" else "订阅"
    fakeip = False
    if prof and prof.exists():
        t = prof.read_text(encoding="utf-8", errors="replace")
        fakeip = bool(re.search(r"enhanced-mode:\s*fake-ip", t))
        has_fb = "fallback:" in t
        print(f"  {source} 内配置   fake-ip={'开' if fakeip else '关'}  "
              f"境外 fallback={'有' if has_fb else '无'}")
    out = {}
    for d in ("chatgpt.com", "github.com", "speed.cloudflare.com"):
        ip = E.resolve(d)
        v = E.ip_verdict(ip)
        out[d] = {"ip": ip, "verdict": v}
        print(f"  {d:22s} {str(ip):18s} {v}")
    return {"source": source if prof else None, "fakeip": fakeip, "domains": out}


LADDER_FULL = [1472, 1400, 1352, 1300, 1252, 1200, 1100, 1000]


def _mtu_probe(size: int, tries: int = 2, quick=False) -> dict:
    """拍一次不分片 ping。丢包可能是随机丢包，不是 MTU 限制，所以重试；
    「需要分片(DF)」是明确信号，立即返回不重试。"""
    last = None
    for _ in range(tries):
        r = E.ping_host("8.8.8.8", count=2 if quick else 3, size=size, nofrag=True, timeout=4 if quick else 12)
        if r["df"]:
            return r
        if r["loss"] == 0:
            return r
        last = r
    return last or {"loss": 100, "df": False}


def check_mtu(cur_tun_mtu: int | None, quick=False) -> dict:
    hr("4. 路径 MTU 与丢包")
    dom = E.ping_host("223.5.5.5", count=3 if quick else 10, timeout=5 if quick else 15)
    if dom.get("error"):
        print(f"  系统无法执行 ping（{dom['error']}），跳过 ICMP 和路径 MTU。")
        return {"domestic": dom, "intl": {}, "ladder": {}, "best": None, "ideal": None,
                "probe_usable": False, "noisy": False, "icmp_blocked": True}
    dom_ok = dom["loss"] is not None and dom["loss"] < 50 and dom["avg"] is not None
    if dom_ok:
        print(f"  国内 223.5.5.5     丢包 {dom['loss']}%  平均 {dom['avg']} ms")
    else:
        print("  国内 223.5.5.5     未取得可用的 ICMP 回包证据")
    intl = E.ping_host("8.8.8.8", count=3 if quick else 10, size=1000, timeout=5 if quick else 15)
    if intl["avg"] is not None and intl["loss"] is not None and intl["loss"] < 100:
        print(f"  国际 8.8.8.8(1KB)  丢包 {intl['loss']}%  平均 {intl['avg']} ms")
    else:
        print("  国际 8.8.8.8(1KB)  不通")

    # 优先验证"当前 tun.mtu 到底行不行"，只有它不行才往下找
    cur = cur_tun_mtu or 9000
    ladder = [cur - 28] if cur <= 1328 else LADDER_FULL
    results: dict[int, dict] = {}
    best = None
    reported = None
    noisy = False
    print("  不分片阶梯（优先验证当前 MTU，再由大到小降级）：")
    if quick:
        ladder = ladder[:2]
    for size in ladder:
        r = _mtu_probe(size, tries=1, quick=True) if quick else _mtu_probe(size)
        results[size] = r
        if r.get("df") and r.get("reported_mtu"):
            reported = r["reported_mtu"]
            print(f"    payload {size:5d} → 系统报告路径 MTU {reported}，结束阶梯探测")
            break
        if r["loss"] == 0 and not r["df"]:
            tag, best = "通过 ←", size
        elif r["df"]:
            tag = "需要分片" + (f"（报告 MTU {r['reported_mtu']}）" if r.get("reported_mtu") else "")
        elif r["loss"] is None:
            tag = "无可用测量"
        elif r["loss"] == 100:
            tag = "全丢"
        else:
            tag, noisy = f"丢包 {r['loss']}%（可能是随机丢包）", True
        print(f"    payload {size:5d} → {tag}")
        if best:
            break

    ideal = reported or ((best + 28) // 8 * 8 if best else None)
    if ideal:
        target = max(1280, ideal)
        print(f"  路径可用 MTU  {ideal}" + ("（系统报告）" if reported else f"（payload {best} + 28 后向下取整）"))
        if cur > target + 50:
            print(f"  当前 TUN MTU  {cur}  → 偏大，建议降到 {target}")
        elif cur > target + 8:
            print(f"  当前 TUN MTU  {cur}  → 略大，可降到 {target}")
        else:
            print(f"  当前 TUN MTU  {cur}  → 合适")
        if ideal < 1280:
            print("  注意：低于 IPv6 下限 1280，再降没有空间")
    else:
        print("  路径可用 MTU  未能测出（丢包干扰或 ICMP 受限，此项不作数）")
    if noisy:
        print("  提示：本段有丢包干扰，MTU 数值仅供参考；以第 5 段 HTTP 成功率为准")
    return {"domestic": dom, "intl": intl, "ladder": results, "best": best,
            "ideal": ideal, "reported_mtu": reported, "probe_usable": bool(reported or (best and not noisy)), "noisy": noisy,
            "icmp_blocked": not dom_ok}


def check_matrix(s: dict) -> dict:
    hr("5. 连通性矩阵（显式代理 vs 裸连/TUN）")
    jobs = []
    with ThreadPoolExecutor(max_workers=10) as ex:
        for name, url in SITES:
            jobs.append((name, "proxy", ex.submit(E.http_probe, url, "auto", 10, None, None, s)))
            jobs.append((name, "direct", ex.submit(E.http_probe, url, None, 10, None, None, s)))
    res: dict = {}
    print(f"  {'站点':12s} {'显式代理':>18s} {'裸连/TUN':>18s}")
    for name, mode, fut in jobs:
        res.setdefault(name, {})[mode] = fut.result()
    for name, _ in SITES:
        a = res[name]["proxy"]
        b = res[name]["direct"]
        print(f"  {name:12s} {fmt_probe(a):>18s} {fmt_probe(b):>18s}")
    return res


def check_bandwidth(s: dict) -> dict:
    hr("6. 带宽（10MB，串行避免互相干扰）")
    out = {}
    for tag, proxy in (("本地直连", None), ("经节点", "auto")):
        p = E.bandwidth(10, proxy=proxy, timeout=45, s=s)
        kbps = p["kbps"] if p["code"] == "200" else 0
        out[tag] = {"kbps": round(kbps), "code": p["code"], "secs": round(p["total"], 1)}
        print(f"  {tag:8s} {kbps:7.0f} KB/s   ({p['total']:.1f}s, code={p['code']})")
        time.sleep(1)
    return out


# ------------------------------------------------------------------ 判读

def verdict(f: dict) -> list[tuple[str, str]]:
    """按优先级给出结论。每条 = (严重度, 说明)。"""
    v: list[tuple[str, str]] = []
    env, dns = f["env"], f["dns"]
    mx = f.get("matrix") or {}
    bw = f.get("bandwidth") or {}
    mtu = f.get("mtu") or {}

    def code(site, mode):
        return mx.get(site, {}).get(mode, {}).get("code", "000")

    if not env["api_ok"]:
        return [("阻断", "控制器连不上：内核没启动，或端口/密钥不对（设 CLASH_API / CLASH_SECRET）")]

    diag = env.get("tun_diagnostics") or {}
    helper_issue = (env.get("tun") == "true" and env.get("tun_enable") is False and diag
                    and (not diag["helper_installed"] or not diag["helper_running"]))
    if helper_issue:
        remedy = "打开 Clash Verge → 设置 → 服务模式，按提示安装并授权。"
        if diag["helper_installed"]:
            remedy += f" 如已安装，可执行 sudo launchctl kickstart -k system/{diag['helper_label']}。"
        v.append(("严重", "Verge 要求开启 TUN，内核报告关闭，特权 helper 未安装或未加载。"
                  "当前流量依赖应用代理或直连。" + remedy))
    elif env.get("drift"):
        v.append(("严重", "配置漂移：" + "；".join(env["drift"]) +
                  " —— 用 `fix.py tun on` 恢复。只 PATCH 部分 tun 字段会静默把 enable 置 false"))

    if not mx:
        v.append(("提示", "本次跳过了连通性矩阵（--quick），故障形态判定不完整，卡顿请跑一次完整版"))

    proxy_codes = [code(n, "proxy") for n, _ in SITES]
    direct_codes = [code(n, "direct") for n, _ in SITES]
    all_dead = bool(mx) and all(c == "000" for c in proxy_codes)
    gstatic_dead = bool(mx) and code("gstatic204", "proxy") == "000"

    if all_dead and gstatic_dead:
        v.append(("致命", "所有站点（含 gstatic）全部超时 —— 典型套餐到期/机场无流量，先查订阅状态"))
    elif gstatic_dead:
        v.append(("严重", "gstatic 都不通但其他站点有响应 —— 先看内核日志，可能是规则误伤"))

    bwl = bw.get("本地直连", {}).get("kbps", 0)
    bwp = bw.get("经节点", {}).get("kbps", 0)
    if bw:
        if bwl and bwp and bwl < 300 and bwp <= bwl * 1.5:
            v.append(("严重", f"本地直连只有 {bwl} KB/s，比节点还慢 —— 瓶颈在上游网络（公共 WiFi/热点限速），换节点无用"))
        elif bwl and bwp and bwp <= bwl * 1.15 and bwl < 1500:
            v.append(("注意", f"节点吞吐 {bwp} KB/s ≈ 本地直连 {bwl} KB/s —— "
                             "瓶颈是上游接入带宽，不是机场。换节点提升有限，换网络才有效"))
        elif bwp == 0 and not all_dead:
            v.append(("严重", "小请求能通但 10MB 下载为 0 —— 大流量被掐或 MTU 不足，先看第 4 段"))

    if mtu.get("probe_usable") and mtu.get("ideal"):
        cur = env.get("tun_mtu")
        cur = 9000 if cur in (None, 0) else cur
        target = max(1280, mtu["ideal"])
        if cur > target + 50:
            evidence = "系统报告" if mtu.get("reported_mtu") else f"payload {mtu['best']} 通过"
            v.append(("严重", f"路径 MTU 只有 {mtu['ideal']}（{evidence}），"
                             f"而 TUN 设的是 {cur} —— 小请求正常、大文件卡死，"
                             f"执行 `fix.py mtu {target}`"))
        elif mtu["ideal"] < 1280:
            v.append(("注意", f"路径 MTU 只有 {mtu['ideal']}，已低于 IPv6 下限 1280，"
                             "再降 MTU 没空间了 —— 说明上游在丢弃大包，属链路质量，换网络比调参有效"))

    polluted = [d for d, r in dns.get("domains", {}).items() if "污染" in r["verdict"]]
    if polluted and not dns.get("fakeip"):
        v.append(("严重", f"DNS 解析被污染（{'、'.join(polluted)}）且未开 fake-ip —— "
                         "TUN 下会按错误 IP 匹配规则，表现为随机的精确 5 秒超时"))

    tun_dead = sum(1 for c in direct_codes if c == "000")
    proxy_alive = sum(1 for c in proxy_codes if c in OK_CODES)
    if tun_dead >= 3 and proxy_alive >= 3:
        v.append(("严重", f"裸连/TUN 有 {tun_dead} 个站点失败，但显式代理正常 —— "
                         "TUN 的 fake-ip/DNS 缓存损坏，重载配置即可恢复"))

    if code("api.openai", "proxy") == "000" and code("chatgpt", "proxy") in OK_CODES:
        v.append(("注意", "chatgpt 通但 api.openai 握手失败 —— 对该域名的定向 SNI 阻断或 IP 段被风控，换个节点或机场"))

    intl_loss = mtu.get("intl", {}).get("loss", 0)
    dom_loss = mtu.get("domestic", {}).get("loss", 0)
    if mtu.get("icmp_blocked"):
        v.append(("提示", "国内 ICMP 不通（网络拦了 ping），MTU 与丢包这段结论不可信，"
                         "改看第 5、6 段的实际 HTTP 成功率"))
    elif intl_loss is not None and dom_loss is not None and 5 <= intl_loss < 100 and dom_loss <= 1:
        v.append(("注意", f"国内 {dom_loss}% 丢包但国际 {intl_loss}% —— TLS 握手要多次往返，"
                         "这就是「三次里挂一次」的来源，属无线/国际出口质量，配置改不动"))
    elif intl_loss is not None and intl_loss >= 100:
        v.append(("提示", "国际 ICMP 全丢但国内正常 —— 多半是机场/运营商限了 ping，"
                         "丢包这段不作数，只看第 5 段 HTTP 成功率"))

    if bwp and 0 < bwp < 200 and code("chatgpt", "proxy") in OK_CODES:
        v.append(("注意", f"节点吞吐只有 {bwp} KB/s（延迟正常）—— 典型节点限速或大流量被掐"))

    if not v:
        v.append(("正常", "各项均通过：主链稳定、DNS 正常、MTU 合适、带宽可用"))
    levels = ("致命", "阻断", "严重", "注意", "提示", "正常")
    return sorted(v, key=lambda entry: levels.index(entry[0]))


def main() -> int:
    parser = argparse.ArgumentParser(description="只读检查环境、主链、DNS、路径 MTU、连通性和带宽")
    parser.add_argument("--quick", action="store_true", help="缩短 ICMP 采样，跳过连通性矩阵和带宽")
    parser.add_argument("--json", action="store_true", help="将 JSON 写入 stdout，将检查详情写入 stderr")
    args = parser.parse_args()
    quick, as_json = args.quick, args.json
    s = E.settings()

    real_out = sys.stdout
    if as_json:
        sys.stdout = sys.stderr        # 各段的人类可读输出走 stderr，stdout 只留 JSON
    try:
        print("Clash 链路体检  —— 全程只读，不切换节点、不改配置")
        facts = {"time": time.strftime("%Y-%m-%d %H:%M:%S")}
        facts["env"] = check_env(s)
        if facts["env"]["api_ok"]:
            facts["chain"] = check_chain(s)
            facts["dns"] = check_dns(s)
            facts["mtu"] = check_mtu(facts["env"].get("tun_mtu"), quick=quick)
            if not quick:
                facts["matrix"] = check_matrix(s)
                facts["bandwidth"] = check_bandwidth(s)
            else:
                hr("5. 连通性矩阵（--quick 跳过）")
                hr("6. 带宽（--quick 跳过）")
        else:
            facts.update(chain={}, dns={}, mtu={})
            for section in ("2. 主链与活跃连接", "3. DNS", "4. 路径 MTU", "5. 连通性矩阵", "6. 带宽"):
                hr(section + "（控制器不可达，跳过）")
        facts["verdict"] = verdict(facts)
    finally:
        sys.stdout = real_out

    if as_json:
        print(json.dumps(E.public_data(facts, s["secret"]), ensure_ascii=False, indent=1))
        return 0

    hr("结论")
    icon = {"致命": "✗", "严重": "✗", "阻断": "✗", "注意": "!", "提示": "i", "正常": "✓"}
    for level, msg in facts["verdict"]:
        print(f"  [{icon.get(level, '?')}] {level}：{msg}")
    print("\n  详细判读依据与修法：references/playbook.md 第 2、5 章")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

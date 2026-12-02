#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真实体感：按浏览器实际走的那条路测，而不是按参数想当然地测。

为什么单独做一个：
  doctor.py 的第 6 段只给一个 10MB 吞吐，bench.py 只给 ping 式延迟。
  但"打开 ChatGPT 卡不卡"由三件事决定 —— 首字节多久到、抖动多大、几次里失败几次，
  跟带宽基本无关。这里把这三件事分开测，并按场景给评级。

macOS 特有的坑（这是 Windows 版没有的）：
  curl 不读 macOS 的系统代理设置。系统代理开着时，不加 -x 测出来的其实是裸连，
  数字会好看得离谱。所以先读 SystemConfiguration / verge.yaml 判断当前姿态：
    系统代理开 → 用该代理地址测（= 浏览器行为）
    TUN 开     → 不加 -x（透明接管）
    都关       → 裸连（此时"体感"就是不用代理的体感）

两种模式：
  feel.py            当前链路的体感分档（发真实请求）
  feel.py --matrix   全组 × 场景的零切换矩阵（GET delay，不动任何 Selector）

用法：
  python feel.py                        当前链路，4 个场景 × 3 次
  python feel.py --times 5 --json
  python feel.py --matrix --times 1     全组扫描，每节点每场景 1 次
  python feel.py --matrix --group AI    只看某个组
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _env as E          # noqa: E402
import _geo as G          # noqa: E402

# 场景 → (站点, 阈值[秒开, 流畅, 有延迟])。阈值按"人眼能不能察觉"定，不是按带宽。
SCENES: list[tuple[str, str, str, tuple[float, float, float]]] = [
    ("ai",    "对话 AI",  "https://chatgpt.com/",                  (0.4, 0.9, 1.8)),
    ("ai2",   "对话 AI",  "https://claude.ai/",                     (0.4, 0.9, 1.8)),
    ("dev",   "开发",     "https://github.com/",                    (0.6, 1.2, 2.5)),
    ("base",  "基线",     "https://www.gstatic.com/generate_204",   (0.2, 0.5, 1.0)),
    ("cn",    "国内对照", "https://www.baidu.com/",                 (0.3, 0.7, 1.5)),
]

# matrix 模式只取三类代表，控制总请求数
MATRIX_SCENES = [("ai", "对话 AI", "https://chatgpt.com/"),
                 ("dev", "开发", "https://github.com/"),
                 ("base", "基线", "https://www.gstatic.com/generate_204")]

GRADES = ("秒开", "流畅", "有延迟感", "明显卡", "不可用")


# ---------------------------------------------------------------- 链路姿态

def path_mode(s: dict) -> tuple[str, str | None, dict]:
    """当前姿态 + 等价的 curl 参数。逻辑放在 _env.egress，region 也要用同一份。"""
    return E.egress(s)


# ---------------------------------------------------------------- 分阶段计时

def timed_probe(url: str, proxy: str | None, timeout: float = 12) -> dict:
    """一次请求，拆出 DNS / TCP / TLS / 首字节四段。"""
    fmt = "%{http_code} %{time_namelookup} %{time_connect} %{time_appconnect} " \
          "%{time_starttransfer} %{time_total} %{size_download}"
    cmd = ["curl", "-q", "-s", "-o", os.devnull, "-m", str(timeout), "-A", E.UA, "-w", fmt]
    if proxy:
        cmd += ["-x", proxy]
    cmd.append(url)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=E.proxy_env())
    except OSError:
        return {"code": "000"}
    parts = (r.stdout or "").split()
    if len(parts) != 7:
        return {"code": "000"}
    code, dns, conn, app, ttfb, total, size = parts
    dns, conn, app = float(dns), float(conn), float(app)
    ttfb, total = float(ttfb), float(total)
    return {
        "code": code,
        "dns": dns,
        "tcp": max(0.0, conn - dns),
        "tls": max(0.0, app - conn) if app else 0.0,
        "ttfb": ttfb,
        "total": total,
        "bytes": int(float(size)),
    }


def measure(url: str, proxy: str | None, times: int) -> dict:
    rows = []
    for _ in range(times):
        rows.append(timed_probe(url, proxy))
        time.sleep(0.25)
    good = [r for r in rows if r.get("code") not in (None, "000")]
    out = {"ok": len(good), "times": times, "samples": rows}
    if not good:
        return out
    for key in ("ttfb", "dns", "tcp", "tls", "total"):
        vals = sorted(r[key] for r in good)
        out[key] = statistics.median(vals)
        out[key + "_p90"] = vals[min(len(vals) - 1, int(round(0.9 * (len(vals) - 1))))]
    out["code"] = good[-1]["code"]
    out["jitter"] = max(0.0, out["ttfb_p90"] - out["ttfb"])
    return out


def grade_ttfb(sec: float | None, thresholds: tuple[float, float, float]) -> str:
    if sec is None:
        return "不可用"
    a, b, c = thresholds
    if sec <= a:
        return "秒开"
    if sec <= b:
        return "流畅"
    if sec <= c:
        return "有延迟感"
    return "明显卡"


# ---------------------------------------------------------------- 当前链路体感

def run_now(args) -> int:
    s = E.settings()
    ok, ver, _ = E.discover_controller(s)
    path, proxy, meta = path_mode(s)
    chain, node = (E.chain(s=s) if ok else ([], None))
    times = args.times

    print("真实体感  —— 只读，不切换节点、不改配置")
    print()
    print(f"  链路姿态  {path}")
    print(f"  当前节点  {E.public_text(node, s['secret']) if node else '未识别'}")
    if node:
        iso, _ = G.parse_region(node)
        if iso:
            print(f"  节点地区  {G.flag_of(iso)} {G.region_label(iso)}（按名称）")
    elif proxy:
        # 没有控制器拿不到节点名，但出口是实测的：这是唯一不会骗人的地区信息
        from region import trace_exit
        t = trace_exit(proxy)
        if t.get("ip"):
            loc = t.get("loc", "")
            print(f"  出口实测  {t['ip']}  落地 {G.flag_of(loc)} {G.region_label(loc)}"
                  f"（Cloudflare 判定，{t.get('colo', '?')} 入口）")
    print(f"  采样      每站 {times} 次，取中位；抖动 = P90 − 中位")
    print()

    scenes = SCENES if not args.sites else [x for x in SCENES if x[0] in args.sites.split(",")]
    header = (f"  {G.pad('站点', 22)}{G.pad('场景', 11)}{G.pad('成功', 7)}"
              f"{G.pad('DNS', 7)}{G.pad('TCP', 7)}{G.pad('TLS', 8)}"
              f"{G.pad('首字节', 9)}{G.pad('抖动', 8)}评级")
    print(header)
    results = []
    for key, label, url, th in scenes:
        m = measure(url, proxy, times)
        host = url.split("//")[1].split("/")[0]
        if m["ok"] == 0:
            print(f"  {G.pad(host, 22)}{G.pad(label, 11)}{G.pad('0/' + str(times), 7)}"
                  f"{'—':<36}{'不可用'}")
            results.append({"key": key, "host": host, "scene": label, "ok": 0,
                            "grade": "不可用"})
            continue
        grade = grade_ttfb(m["ttfb"], th)
        cells = (f"{m['ok']}/{times}", f"{m['dns'] * 1000:.0f}ms", f"{m['tcp'] * 1000:.0f}ms",
                 f"{m['tls'] * 1000:.0f}ms", f"{m['ttfb'] * 1000:.0f}ms",
                 f"±{m['jitter'] * 1000:.0f}ms")
        widths = (7, 7, 7, 8, 9, 8)
        line = f"  {G.pad(host, 22)}{G.pad(label, 11)}"
        line += "".join(G.pad(c, w) for c, w in zip(cells, widths))
        print(line + grade)
        results.append({"key": key, "host": host, "scene": label, "ok": m["ok"],
                        "times": times, "ttfb_ms": round(m["ttfb"] * 1000),
                        "p90_ms": round(m["ttfb_p90"] * 1000),
                        "dns_ms": round(m["dns"] * 1000), "tcp_ms": round(m["tcp"] * 1000),
                        "tls_ms": round(m["tls"] * 1000),
                        "jitter_ms": round(m["jitter"] * 1000), "grade": grade})

    print()
    print("判读")
    for line in interpret(results, meta):
        print(f"  {line}")

    if args.json:
        out = {"path": meta, "node": node, "results": results}
        print(json.dumps(E.public_data(out, s["secret"]), ensure_ascii=False, indent=1),
              file=args._out)
    return 0


def interpret(results: list[dict], meta: dict) -> list[str]:
    if not results:
        return ["没有可测站点"]
    out: list[str] = []
    ai = [r for r in results if r["key"] in ("ai", "ai2") and r["ok"]]
    bad = [r for r in results if r["grade"] in ("明显卡", "不可用")]
    jumpy = [r for r in results if r.get("jitter_ms", 0) > 300 and r["ok"]]
    slowdns = [r for r in results if r.get("dns_ms", 0) > 120 and r["ok"]]
    slowtls = [r for r in results if r.get("tls_ms", 0) > 500 and r["ok"]]

    if ai:
        med = statistics.median(r["ttfb_ms"] for r in ai)
        grade = grade_ttfb(med / 1000, (0.4, 0.9, 1.8))
        note = {"秒开": "打字机基本不卡", "流畅": "能用，长回复会顿一下",
                "有延迟感": "每次提问有可感知等待", "明显卡": "会明显等待，建议换节点"}[grade]
        out.append(f"✓ 对话 AI 首字节中位 {med:.0f}ms（{grade}）—— {note}")
    for r in bad:
        out.append(f"✗ {r['host']} {r['grade']}" +
                   ("（全部请求失败，节点可能不可用）" if not r["ok"] else
                    f"（首字节 {r.get('p90_ms', 0)}ms P90）"))
    for r in jumpy:
        out.append(f"! {r['host']} 抖动 ±{r['jitter_ms']}ms —— 时快时慢，"
                   f"体感比中位数更差")
    for r in slowdns:
        out.append(f"! {r['host']} 域名解析 {r['dns_ms']}ms —— DNS 走了慢链路或未命中缓存")
    for r in slowtls:
        out.append(f"! {r['host']} TLS 握手 {r['tls_ms']}ms —— 握手要多次往返，"
                   f"丢包会被放大成「三次里挂一次」")
    if meta.get("mode") == "direct":
        out.append("i 当前是裸连：上面的数字是「不用代理」的体感，不是节点体感")
    if not out:
        out.append("✓ 各站点首字节都在阈值内，链路健康")
    return out


# ---------------------------------------------------------------- 零切换矩阵

def run_matrix(args) -> int:
    s = E.settings()
    ok, ver, _ = E.discover_controller(s)
    if ok:
        return _matrix_live(args, s)

    # 没有控制器时走影子内核：拿订阅另起一个 mihomo，只借它的 delay 接口
    print("零切换矩阵  —— 当前客户端没有对外开控制器")
    print()
    config = args.config or (str(s["profile"]) if s.get("profile") else None)
    if not config:
        print("  两条路，任选其一：")
        print("  1) 用支持控制器的客户端（Clash Verge Rev / Mihomo Party），"
              "工具会自动找到 127.0.0.1 的控制器")
        print("  2) 给一份订阅 YAML，工具用「影子内核」另起一个 mihomo 自己测：")
        print("     feel.py --matrix --config ~/Downloads/sub.yaml")
        print("     （需要本机有 mihomo：brew install mihomo）")
        return 2
    import _shadow
    binary = _shadow.find_binary(args.mihomo)
    if not binary:
        print(_shadow.hint_for_missing_binary())
        return 2
    try:
        block, names = _shadow.extract_proxies(Path(config).read_text(encoding="utf-8",
                                                                    errors="replace"))
    except (OSError, ValueError) as exc:
        print(f"读取订阅失败：{exc}")
        return 2
    if not names:
        print("订阅里没解析出节点")
        return 2
    print(f"  订阅      {Path(config).name}（{len(names)} 个节点）")
    print(f"  影子内核  {binary}")
    print("  说明      独立进程 + 独立端口，不开 TUN、不改系统代理；"
          "你当前的连接完全不受影响")
    print()
    try:
        with _shadow.ShadowCore(binary, block) as core:
            return _matrix_run(args, s, core.names(), core.delay, "影子内核")
    except RuntimeError as exc:
        print(f"失败：{exc}")
        return 1


def _matrix_live(args, s: dict) -> int:
    group = E.pick_group(args.group, s)
    if not group:
        print("找不到可测组，用 --group 指定")
        return 2
    nodes = E.leaves(group, s)
    if not nodes:
        g2, nodes = E.node_group(group, s)
        if g2:
            group = g2
    if not nodes:
        print("该组里没有可测节点")
        return 2
    print(f"矩阵来源  控制器 {E.endpoint(s['api'])}  组 {E.public_text(group, s['secret'])}")
    return _matrix_run(args, s, nodes, lambda n, u, t: E.node_delay(n, u, t, s=s), "实时控制器")


def _matrix_run(args, s: dict, nodes: list[str], delay, source: str) -> int:
    if args.limit and len(nodes) > args.limit:
        nodes = nodes[:args.limit]

    print()
    print(f"  节点      {len(nodes)} 个 × {len(MATRIX_SCENES)} 个场景 × {args.times} 次")
    print(f"  说明      delay 值约等于该节点到目标的「首字节耗时」，不是 ping")
    print()

    table: dict[str, dict] = {}
    for i, n in enumerate(nodes, 1):
        row = {}
        for key, label, url in MATRIX_SCENES:
            vals = [delay(n, url, 8000) for _ in range(args.times)]
            vals = [v for v in vals if v is not None]
            row[key] = statistics.median(vals) if vals else None
            row[key + "_ok"] = len(vals)
        table[n] = row
        shown = " ".join(f"{k}={row[k] or '--'}" for k, _, _ in MATRIX_SCENES)
        print(f"  [{i:3d}/{len(nodes)}] {E.public_text(n, s['secret'])[:34]:36s}{shown}")

    print()
    head = f"  {G.pad('节点', 30)}{G.pad('地区', 14)}"
    for _, label, _ in MATRIX_SCENES:
        head += G.pad(label, 10)
    head += "综合"
    print(head)
    rows = sorted(table.items(),
                  key=lambda kv: (kv[1]["ai"] is None, kv[1]["ai"] or 99999))
    best = {k: min((r[k] for r in table.values() if r[k] is not None), default=None)
            for k, _, _ in MATRIX_SCENES}
    for name, row in rows:
        iso, _ = G.parse_region(name)
        line = f"  {G.pad(G.clip(E.public_text(name, s['secret']), 29), 30)}" \
               f"{G.pad((G.flag_of(iso) + ' ' + G.region_label(iso)) if iso else '未知', 14)}"
        for k, label, _ in MATRIX_SCENES:
            v = row[k]
            cell = "超时" if v is None else (f"{v}ms" + ("*" if v == best[k] else ""))
            line += G.pad(cell, 10)
        alive = sum(1 for k, _, _ in MATRIX_SCENES if row[k] is not None)
        line += f"{alive}/{len(MATRIX_SCENES)} 通"
        print(line)

    print()
    print("判读")
    for k, label, _ in MATRIX_SCENES:
        cand = [(n, r[k]) for n, r in table.items() if r[k] is not None]
        if not cand:
            print(f"  ✗ {label}：没有任何节点通")
            continue
        cand.sort(key=lambda x: x[1])
        name, ms = cand[0]
        iso, _ = G.parse_region(name)
        print(f"  ✓ {label} 最快：{G.flag_of(iso)} {G.region_label(iso)} "
              f"{E.public_text(name, s['secret'])}  {ms}ms")
        if k == "ai" and ms > 900:
            print(f"    注意：最快的节点首字节也要 {ms}ms，"
                  f"这已经是线路问题，不只是选节点的问题")
    dead = [n for n, r in table.items() if all(r[k] is None for k, _, _ in MATRIX_SCENES)]
    if dead:
        print(f"  ✗ 完全不通 {len(dead)} 个：" +
              "、".join(E.public_text(d, s["secret"]) for d in dead[:5]))
    print("  * 标记为该场景最快。延迟低不等于能打开页面，最终以 feel.py 的实测为准。")

    if args.json:
        out = {"source": source,
               "table": {E.public_text(n, s["secret"]): r for n, r in table.items()}}
        print(json.dumps(E.public_data(out, s["secret"]), ensure_ascii=False, indent=1))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="真实体感：分阶段计时 + 零切换场景矩阵")
    p.add_argument("--matrix", action="store_true", help="全组零切换扫描")
    p.add_argument("--group", help="matrix 模式下指定组")
    p.add_argument("--config", help="矩阵用的订阅 YAML（客户端没有控制器时走影子内核）")
    p.add_argument("--mihomo", help="影子内核用的 mihomo 路径")
    p.add_argument("--times", type=int, default=3)
    p.add_argument("--limit", type=int, default=80, help="matrix 最多测多少个节点")
    p.add_argument("--sites", help="逗号分隔的场景 key：ai,ai2,dev,base,cn")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    if args.times < 1:
        p.error("--times 必须为正数")
    real = sys.stdout
    if args.json:
        sys.stdout = sys.stderr        # 人类可读部分走 stderr，stdout 只留 JSON
        args._out = real
    try:
        return run_matrix(args) if args.matrix else run_now(args)
    except (RuntimeError, OSError) as exc:
        print(f"失败：{E.public_text(exc)}", file=sys.stderr)
        return 1
    finally:
        sys.stdout = real


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""节点测速。区分两种模式，绝不偷偷切换：

  零干扰（默认）  用 GET /proxies/<node>/delay 临时拨测，不改变任何 selector，
                  正在跑的连接完全不受影响。适合"看看哪个节点好"。
  实切实测        --all --bw 时必须显式加 --yes：会真的切换节点、打断现有连接，
                  测完自动还原到原节点。

用法：
  python bench.py                  当前节点：3 次目标站点延迟 + 10 MB 带宽
  python bench.py --all            全组零干扰延迟扫描并排名（不切换）
  python bench.py --all --bw --yes 全组实测带宽（切换！结束还原）
  python bench.py --times 5 --json 输出 JSON
"""
from __future__ import annotations

import json
import argparse
from collections import deque
from contextlib import redirect_stdout
from urllib.parse import quote
import statistics
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _env as E  # noqa: E402

DEFAULT_URL = "https://chatgpt.com/"
BASE_URL = "https://www.gstatic.com/generate_204"


def scan_delay(nodes: list[str], url: str, times: int, s: dict) -> list[dict]:
    """零干扰：每节点拨测 times 次，统计成功率与中位延迟。"""
    rows = []
    for i, n in enumerate(nodes, 1):
        lat = []
        for _ in range(times):
            v = E.node_delay(n, url, 5000, s=s)
            if v is not None:
                lat.append(v)
            time.sleep(0.15)
        med = statistics.median(lat) if lat else None
        rows.append({"node": n, "ok": len(lat), "times": times,
                     "median": med, "min": min(lat) if lat else None,
                     "max": max(lat) if lat else None})
        mark = "✓" if len(lat) == times else ("~" if lat else "×")
        print(f"  [{i:2d}/{len(nodes)}] {mark} {E.public_text(n, s['secret'])[:34]:36s} "
              f"{f'{len(lat)}/{times} 次  中位 {med:.0f}ms' if lat else '全部失败'}")
    rows.sort(key=lambda r: (-r["ok"], r["median"] if r["median"] is not None else 1e9))
    return rows


def bench_switching(nodes: list[str], group: str, s: dict, times: int,
                    bw_mb: int, restore: tuple[str, str | None], url=DEFAULT_URL) -> list[dict]:
    """实切实测：切换 → 预热 → 延迟 times 次 + 10MB 下载 → 记录。"""
    gname, orig = restore
    rows = []
    try:
        for i, n in enumerate(nodes, 1):
            if not E.set_node(group, n, s):
                print(f"  [{i}] 切换未确认 {E.public_text(n, s['secret'])}")
                continue
            time.sleep(1.5)
            E.http_probe(url, "auto", 10, s=s)          # 预热：首请求是冷启动
            lat = []
            for _ in range(times):
                p = E.http_probe(url, "auto", 10, s=s)
                if p["code"] != "000":
                    lat.append(round(p["ttfb"] * 1000))
                time.sleep(0.3)
            b = E.bandwidth(bw_mb, "auto", 40, s=s)
            kbps = round(b["kbps"]) if b["code"] == "200" else 0
            rows.append({"node": n, "ok": len(lat), "times": times,
                         "median": statistics.median(lat) if lat else None,
                         "kbps": kbps})
            print(f"  [{i}/{len(nodes)}] {E.public_text(n, s['secret'])[:32]:34s} "
                  f"延迟 {f'{len(lat)}/{times} 中位 {statistics.median(lat):.0f}ms' if lat else '全失败'}"
                  f"   带宽 {kbps} KB/s")
    finally:
        if orig:
            if not E.set_node(gname, orig, s):
                raise RuntimeError("无法确认原选择已还原，请检查组的 now")
            print(f"\n  已还原并复检：{E.public_text(gname, s['secret'])} → {E.public_text(orig, s['secret'])}")
    return rows


def selector_route(root, target, proxies):
    """Find a group path, preserving original selections for every required change."""
    pending = deque([(root, [])])
    visited = set()
    while pending:
        name, changes = pending.popleft()
        if name == target:
            return changes
        if name in visited:
            continue
        visited.add(name)
        entry = proxies.get(name, {})
        now, choices = entry.get("now"), entry.get("all", [])
        if now not in choices:
            continue
        for child in [now] + [c for c in choices if c != now and entry.get("type") == "Selector"]:
            if child == target or proxies.get(child, {}).get("all"):
                next_changes = changes if child == now else changes + [(name, child, now)]
                pending.append((child, next_changes))
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="节点延迟与带宽测量")
    for flag in ("all", "bw", "yes", "json"):
        parser.add_argument("--" + flag, action="store_true")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--times", type=int, default=3)
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--group")
    args = parser.parse_args()
    if args.bw and not args.yes:
        print("拒绝执行：带宽测试需要 --yes；--all --bw 会切换节点", file=sys.stderr)
        return 3
    if args.times < 1 or args.top < 1:
        parser.error("--times 和 --top 必须为正数")
    output = sys.stdout
    with redirect_stdout(sys.stderr if args.json else output):
        try:
            return run(args, output)
        except (RuntimeError, OSError) as exc:
            print(f"失败：{E.public_text(exc)}", file=sys.stderr)
            return 1


def run(args, output):
    s = E.settings()
    group = E.pick_group(args.group, s)
    if not group:
        print("找不到可选择的组，用 --group 指定")
        return 2
    path, node = E.chain(group, s)
    if not node:
        print("未识别当前节点")
        return 2
    url, times = args.url, args.times
    do_all, do_bw, as_json = args.all, args.bw, args.json
    if not as_json:
        print(f"组: {E.public_text(group, s['secret'])}    链路: {E.public_text(' → '.join(path), s['secret'])}")
        print(f"测点: {E.endpoint(url)}\n")

    out: dict = {"group": group, "chain": path, "url": E.endpoint(url)}

    if not do_all:
        # 只测当前链路，零干扰
        lat = []
        for _ in range(times):
            v = E.node_delay(node, url, 5000, s=s)
            if v is not None:
                lat.append(v)
            time.sleep(0.2)
        out["current"] = {"node": node, "ok": len(lat), "times": times,
                          "median": statistics.median(lat) if lat else None}
        if not as_json:
            print(f"当前节点 {E.public_text(node, s['secret'])}")
            print(f"  延迟 {len(lat)}/{times} 次成功"
                  + (f"，中位 {statistics.median(lat):.0f}ms（{min(lat)}-{max(lat)}）" if lat else "（全失败）"))
        b = E.bandwidth(10, "auto", 45, s=s)
        kbps = round(b["kbps"]) if b["code"] == "200" else 0
        out["current"]["kbps"] = kbps
        if not as_json:
            print(f"  带宽 {kbps} KB/s（10MB，{b['total']:.1f}s）")
        if as_json:
            print(json.dumps(E.public_data(out, s["secret"]), ensure_ascii=False, indent=1), file=output)
        return 0

    nodes = E.leaves(group, s)
    if not nodes:
        # 组里装的是子组（组→子组→节点），下钻到真正承载节点的那层
        grp2, nodes = E.node_group(group, s)
        if grp2 and grp2 != group:
            group = grp2
            if not as_json:
                print(f"（{E.public_text(grp2, s['secret'])} 才承载节点，已下钻）\n")
    if not nodes:
        print("该组里没有可测节点")
        return 2

    if not do_bw:
        if not as_json:
            print(f"零干扰扫描 {len(nodes)} 个节点 × {times} 次（不切换，不影响现有连接）\n")
        rows = scan_delay(nodes, url, times, s)
        out["rows"] = rows
        if not as_json:
            print(f"\n{'排名':<4}{'成功率':<8}{'中位':<8}节点")
            for i, r in enumerate(rows, 1):
                med = f"{r['median']:.0f}ms" if r["median"] is not None else "-"
                print(f"{i:<4}{r['ok']}/{r['times']:<6}{med:<8}{E.public_text(r['node'], s['secret'])}")
            dead = [r["node"] for r in rows if r["ok"] == 0]
            if dead:
                print(f"\n对 {E.endpoint(url)} 完全不通 {len(dead)} 个：")
                for d in dead:
                    print(f"  {E.public_text(d, s['secret'])}")
            print("\n注意：延迟低 ≠ 能用。选节点请看成功率，再看延迟；带宽要 --bw 实测。")
        if as_json:
            print(json.dumps(E.public_data(out, s["secret"]), ensure_ascii=False, indent=1), file=output)
        return 0

    # 实切实测
    primary, _ = E.chain(s=s)
    ok, current = E.api_ok("/proxies/" + quote(group, safe=""), s=s)
    if not ok or current.get("type") != "Selector" or current.get("now") not in current.get("all", []):
        print("无法确认目标 Selector 的原选择，已停止测速")
        return 2
    changes = []
    if group not in primary:
        changes = selector_route(primary[0], group, E.all_proxies(s)) if primary else None
    if changes is None:
        print("主链上没有能到达目标组的可切换路径，已停止测速")
        return 2
    original = current["now"]
    top = args.top
    if not as_json:
        print(f"零干扰筛选 → 取前 {top} 个实切测带宽（会打断连接，结束自动还原）\n")
    rows = scan_delay(nodes, url, times, s)
    cands = [r["node"] for r in rows if r["ok"] > 0][:top]
    if not cands:
        print("没有可用节点，放弃实切")
        return 1
    print()
    touched = []
    try:
        for parent, target, saved in changes:
            touched.append((parent, saved))
            if not E.set_node(parent, target, s):
                raise RuntimeError("主组未指向待测组")
        if group not in E.chain(s=s)[0]:
            raise RuntimeError("主链未经过待测组，已停止实切")
        bwrows = bench_switching(cands, group, s, times, 10, (group, original), url)
    finally:
        failed = [name for name, saved in reversed(touched) if not E.set_node(name, saved, s)]
        if failed:
            raise RuntimeError("原选择未能还原，请核对：" + "、".join(E.public_text(n, s["secret"]) for n in failed))
    if not bwrows:
        raise RuntimeError("未确认任何节点切换")
    bwrows.sort(key=lambda r: (-r["ok"], r["median"] if r["median"] is not None else float("inf"), -r["kbps"]))
    out["bw_rows"] = bwrows
    if not as_json:
        print(f"\n{'带宽':<12}{'延迟':<10}节点")
        for r in bwrows:
            med = f"{r['median']:.0f}ms" if r["median"] is not None else "-"
            print(f"{str(r['kbps']) + ' KB/s':<12}{med:<10}{E.public_text(r['node'], s['secret'])}")
    if as_json:
        print(json.dumps(E.public_data(out, s["secret"]), ensure_ascii=False, indent=1), file=output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

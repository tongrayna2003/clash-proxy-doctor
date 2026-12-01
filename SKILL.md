---
name: clash-proxy-doctor
description: Diagnose Clash Verge Rev or mihomo connectivity, DNS, path MTU, TUN, system proxy and node performance on macOS, Windows and Linux. 用户提到代理卡顿、节点测速、目标站点打不开、TUN 配置漂移或系统代理恢复时使用。
---

# Clash 链路体检与修复

## 三条操作边界

1. 实切节点前取得用户明确同意。日常扫描使用 `GET /proxies/<node>/delay`。带宽参数 `--bw` 要求 `--yes`，其中 `--all --bw` 会切换节点并影响活跃连接。
2. 运行只读体检后再选修复项。文件写入前保留备份。系统代理修改使用对应平台后端，macOS 使用可复原的快照。
3. 密钥只报告「已设置」或「为空」。保留订阅 URL、访问令牌和本机私有配置的机密性。

## 第一步　体检

```sh
python3 scripts/doctor.py --quick
python3 scripts/doctor.py
python3 scripts/doctor.py --json
```

快速体检覆盖环境、出口链、DNS、MTU。完整体检另外比较目标站点矩阵和两次 10 MB 下载。按致命、阻断、严重、注意、提示的顺序处理。

## 第二步　核对症状

| 症状 | 先看 |
| --- | --- |
| 基础站点和目标站点全部超时 | 控制器、混合端口、订阅有效期 |
| 小请求成功，大文件失败 | 路径 MTU、分片提示和吞吐 |
| 浏览器失败，显式代理成功 | 系统服务代理、TUN 运行值、DNS |
| 延迟低，目标站点失败 | 对目标域名的多次拨测和成功率 |
| 本地直连与代理都慢 | 接入网络带宽与丢包 |

## 第三步　修复并复检

```sh
python3 scripts/fix.py show
python3 scripts/fix.py mtu auto
python3 scripts/fix.py stack default
python3 scripts/fix.py tun on
python3 scripts/fix.py sniffer off
python3 scripts/fix.py fakeip on
python3 scripts/fix.py reload
```

先备份，再改文件、应用运行值、读回复检。TUN 修改须通过 `patch_tun()` 合并完整运行配置。macOS 可运行 `fix.py sysproxy on`、`off` 或 `restore`。操作前先核对 Verge 管理权、活动网络服务和快照。

## 第四步　测速选节点

```sh
python3 scripts/bench.py --all
python3 scripts/bench.py --all --times 5 --json
python3 scripts/bench.py --all --bw --yes
```

先按目标站点成功率，再按中位延迟，最后参考带宽。实切需要确认，测完读回原组选择。默认命令测量当前出口的延迟和 10 MB 带宽，保持节点选择。

平台目录、安装步骤和参数见 README。排障判断和 20 个历史案例见手册。[使用说明](README.md) · [实战手册](references/playbook.md)

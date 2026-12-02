# clash-proxy-doctor

Clash Verge Rev 和 mihomo 的只读体检、节点测速与按需修复工具。它把「代理卡」拆成六组证据，分别检查环境、主链、DNS、路径 MTU、目标站点和带宽。先按严重度看结论，再决定是否修复。

A standard-library diagnostic tool for Clash Verge Rev and mihomo. It measures the active route, compares nodes without changing the selected exit, and reads back configuration changes after a repair.

## 安装 / Install

需要 Python 3.9+、系统 curl 和 ping。运行中的 mihomo 提供 HTTP 控制器，可由 Clash Verge Rev、Mihomo Party 或 ClashX Meta 启动。诊断和测速使用当前用户权限。macOS TUN 的系统权限由客户端 helper 提供。

```sh
git clone https://github.com/wulie0508-gif/clash-proxy-doctor.git
cd clash-proxy-doctor
./install.sh
python3 ~/.workbuddy/skills/clash-proxy-doctor/scripts/doctor.py --quick
```

默认安装到 `~/.workbuddy/skills/clash-proxy-doctor`。运行 `./install.sh --bin` 还能在 `~/.local/bin` 建立 `clash-doctor`、`clash-bench`、`clash-fix`。Windows 运行 `py -3 install.py`，或者直接用 `py -3 scripts/doctor.py --quick`。安装到 Codex 或其他位置时使用 `python3 install.py --dest <目标目录>`。已有不同版本时先备份，再选择新的安装目录。

The default install creates a WorkBuddy skill under your home directory. Use `--bin` for shell commands on macOS and Linux, or run the scripts directly from a checkout. Runtime requirements are Python 3.9 or later, curl, ping, and a reachable mihomo HTTP controller. An authorized client helper handles TUN on macOS.

## 使用 / Commands

| 目的 / Goal | 在仓库内运行 / Command | 行为 / Effect |
| --- | --- | --- |
| 快速体检 / Quick report | `python3 scripts/doctor.py --quick` | 展示六段，缩短 ICMP 采样，标明跳过的矩阵和带宽。 |
| 完整体检 / Full report | `python3 scripts/doctor.py` | 比较显式代理与裸连/TUN。本地和代理各下载 10 MB。 |
| 当前出口 / Current exit | `python3 scripts/bench.py` | 当前链路延迟和一次 10 MB 带宽，保持所选节点。 |
| 全组延迟 / Rank nodes | `python3 scripts/bench.py --all` | 仅用 GET delay 扫描，可指定 `--url`、`--times`、`--group`。 |
| 实切带宽 / Switch and measure | `python3 scripts/bench.py --all --bw --yes` | 确认后切换、预热、下载，结束还原并读回原选择。 |
| 核对设置 / Inspect state | `python3 scripts/fix.py show` | 对照运行值、config.yaml、Merge.yaml 和客户端开关。 |
| 修复并复检 / Apply a repair | `python3 scripts/fix.py mtu auto` | 先备份，按实测修改，读回 MTU 和 TUN 启用值。 |
| 系统代理 / System proxy | `python3 scripts/fix.py sysproxy on` | 在活动网络服务启用代理。用 `off` 关闭、`restore` 还原。 |
| 区域画像 / Regions | `python3 scripts/region.py --trace` | 节点声明地区、server 实际落地、当前出口实测。 |
| 真实体感 / Real feel | `python3 scripts/feel.py` | 按浏览器实际链路分阶段计时，给场景评级。 |
| 场景矩阵 / Scene matrix | `python3 scripts/feel.py --matrix` | 零切换：每个节点对 ChatGPT / GitHub / 基线的首字节。 |

`doctor.py` 和 `bench.py` 可加 `--json`。stdout 输出 JSON，过程信息写入 stderr。使用 `python3 scripts/fix.py --help` 查看 TUN、栈、嗅探、DNS 和热载命令。MTU、栈及 TUN 开关更新前，fix 会备份文件，读取并合并完整的运行时 TUN 配置，再验证结果。

### 会打断连接或改配置吗？

体检和全组延迟扫描保持所有 Selector 的 `now`。扫描用 `GET /proxies/<node>/delay` 暂借该节点发请求。显式 `--bw` 必须同时提供 `--yes`。`--all --bw --yes` 会切换节点，活跃连接可能中断。默认当前出口的 10 MB 下载会占用带宽。修复操作会写配置，写入前在原目录生成带唯一后缀的备份。

A quick or full diagnosis reads configuration and sends test traffic. A group latency scan leaves every selection in place. The bandwidth comparison switches selectors and may interrupt existing connections. It requires `--all --bw --yes` and verifies restoration afterward. File repairs create backups first.

### 怎样读结果？

先看成功率，再看成功请求的中位延迟，最后看 10 MB 吞吐。在严重度相同的情况下，优先核对本地网关和直连结果。401 或 403 表示目标服务器作出了 HTTP 响应，业务是否可用还要看浏览器页面。系统无法提供可靠的 ping 观测时，丢包率呈现为 `null`。[常见误判 / FAQ](docs/faq.md)

### 区域与体感 / Regions and real feel

`region.py` 把「这个节点到底在哪」拆成三层，能拿到几层就报几层：

| 层 | 数据来源 | 局限 |
| --- | --- | --- |
| 声明 | 节点名里的国旗、中文、两字母代码 | 只是标签，机场写错你也看不出 |
| 地理 | 订阅里的 `server` → IP → 离线 `Country.mmdb` / `ASN.mmdb` | 需要一份订阅 YAML；只反映入口机位置 |
| 实测 | 当前出口打 `cdn-cgi/trace` | 只对当前选中的节点成立 |

控制器的 `/proxies` 与 `/configs` 都不返回服务器地址，所以「全组真实落地」只能靠订阅文件。地理库解析为纯标准库实现，断网可用。[区域判定口径](docs/macos.md#区域与体感)

`feel.py` 按浏览器实际走的链路测量：系统代理开着就用该代理，TUN 开着就不加代理，都关才算裸连。经代理测时 DNS 与 TCP 列接近 0（那是到本地代理的耗时），有效信息在 TLS 与首字节两列。评级阈值按人眼可感知程度定：首字节 ≤0.4 s 秒开、≤0.9 s 流畅、≤1.8 s 有延迟感。

客户端不开 HTTP 控制器时（部分客户端把 mihomo 跑在 stdio 管道模式），`feel.py --matrix` 会启用影子内核：用订阅另起一个 mihomo，独立端口、独立目录、不开 TUN、不改系统代理，只借它的 `delay` 接口拨测，当前连接全程不受影响。需要本机有 `mihomo`（`brew install mihomo`），客户端内置的那个不能用。

```sh
python3 scripts/feel.py --matrix --config ~/Downloads/sub.yaml --times 1
```

### 扫描前后的主链 / Evidence of zero switching

以下是 Intel Mac 上两次真实的 `E.chain()` 返回值。mihomo 的 AI 组含两个可拨测的测试出口，扫描前后都选择 DIRECT。两个候选均返回一次有效延迟。随后用显式确认的带宽模式实切 Local-A，测量结束后也读回了原选择。[原始运行记录](https://github.com/wulie0508-gif/clash-proxy-doctor/actions/runs/46692692245/job/142804145916)

```text
Before bench.py --all   (['AI', 'DIRECT'], 'DIRECT')
After  bench.py --all   (['AI', 'DIRECT'], 'DIRECT')
```

![macOS 快速体检的实际终端输出，显示控制器、配置漂移和当前主链](docs/doctor-macos.png)

截图节选自 Intel Mac 的 `doctor.py --quick` 实际输出。配置要求启用 TUN，内核当时报告关闭。示例隐藏了网关地址，展示的是安装 helper 前的状态。[截图运行记录](https://github.com/wulie0508-gif/clash-proxy-doctor/actions/runs/46690155697/job/142795018606)

## 配置 / Configuration

| 变量 | 用途 / Purpose |
| --- | --- |
| `CLASH_VERGE_DIR` | 优先读取的客户端配置目录 / client directory override. |
| `CLASH_API` | 控制器地址 / HTTP controller. Default `http://127.0.0.1:9097`. |
| `CLASH_SECRET` | 控制器密钥 / bearer credential. Output reports whether a value is set. |
| `CLASH_PROXY` | 显式代理地址 / proxy for comparison requests. Defaults to the configured mixed port, or 7897. |

macOS 自动查找五种客户端目录布局。本机控制器不可达时，体检尝试 9090、9097、6170。遇到认证错误会报告原端点的问题。macOS TUN 无法启用时先查 Verge 服务模式、helper、launchd 和内核实际设备。系统代理快照和授权步骤见平台说明。[macOS 使用说明](docs/macos.md)

## 验证 / Verification

完整清单通过 17/17 项。图形界面 Chrome 通过系统代理、显式代理和 utun 打开 ChatGPT。[17 项验收与浏览器对照](references/macos-validation.md)

离线测试只使用固定样本、临时目录和环回服务。安装 pytest 后可以断网执行。同一版本在 macOS、Windows、Ubuntu 各通过 35 项离线测试。

All 17 native macOS acceptance checks passed. A separate Mac run exercised the documented commands with their default target and sample count. [Default CLI run](https://github.com/wulie0508-gif/clash-proxy-doctor/actions/runs/46693592632/job/142807375405)

```sh
python3 -m pip install pytest
python3 -m pytest tests/ -q
python3 -m py_compile scripts/*.py
```

## 架构 / Architecture

```mermaid
flowchart TB
    subgraph Local["本机 / Local machine"]
        CLI["doctor.py · bench.py · fix.py"] --> Env["_env.py · 配置、链路与探测"]
        Env --> Core["mihomo HTTP controller"]
        Core -->|运行状态和拨测结果| Env
        Env --> Host["_plat.py · Platform"]
        Host --> Win["Windows · WinINET / netsh"]
        Host --> Mac["macOS · SystemConfiguration / launchd / networksetup"]
        Host --> Linux["Linux · iputils / GNOME gsettings"]
    end
    Core -->|节点拨测| Target["外部目标 / Test destinations"]
    Env -->|直连与显式代理比较| Target
```

实现其他系统时，可按 `scripts/_plat_base.py` 的接口添加后端。测量依据和历史案例保存在手册，版本变化见更新记录。[实战手册](references/playbook.md) · [Changelog](CHANGELOG.md) · [MIT License](LICENSE)

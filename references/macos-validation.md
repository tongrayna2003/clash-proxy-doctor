# macOS 原生验收

完整清单通过 17/17 项。图形界面 Chrome 通过系统代理、显式代理和 utun 打开 ChatGPT。运行时间为北京时间 2026 年 12 月 2 日，环境为 Intel Mac、macOS 15.7.9、mihomo v1.19.34、Clash Verge Rev 2.5.10。浏览器验收核对主文档状态、页面标题、最终域名和内核记录的入站类型。[完整运行记录](https://github.com/wulie0508-gif/clash-proxy-doctor/actions/runs/46692692245/job/142804145916)

| # | 验收项 | 结果 | 实际观测 |
| --- | --- | --- | --- |
| 1 | 环境发现 | 通过 | 临时 HOME 中识别五种目录布局。找到当前订阅、9090 控制器、17897 混合端口和 AI → DIRECT。空密钥的独立内核通过 6170 发现。 |
| 2 | 快速体检 | 通过 | 六段均有标题，矩阵和带宽注明跳过，耗时 8.95 秒。配置目录执行前后哈希一致。 |
| 3 | 完整体检 | 通过 | 五个目标分别测显式代理和直连/TUN。串行运行两次 10 MB 下载，生成含严重度的结论。 |
| 4 | 当前节点测速 | 通过 | 延迟探测成功，当前出口 10 MB 实测速率 62,134 KB/s，主链保持原值。 |
| 5 | 全组零切换 | 通过 | 两个测试节点均取得有效延迟。扫描前后两次 E.chain() 完全一致，原始返回值见下方。 |
| 6 | 未确认实切 | 通过 | bench.py --all --bw 以退出码 3 拒绝执行，提示 --yes。 |
| 7 | 已确认实切 | 通过 | 实切 Local-A，测得 60,368 KB/s。结束时读取选择组，已还原 AI → DIRECT。 |
| 8 | fix.py show | 通过 | 运行时、config.yaml 和 profiles/Merge.yaml 各自读出 MTU 1500。 |
| 9 | 自动 MTU | 通过 | fix.py mtu auto 写入 1496，内核与两份文件一致。运行时 enable=true。 |
| 10 | 系统代理浏览器 | 通过 | Chrome 主文档返回 200，内核入站类型为 HTTPS。 |
| 11 | 精确还原 | 通过 | 重复 on 保留首份快照，off 保留端点。还原了原本空置的端点，也还原了预设代理的混合开关、服务器、端口和自定义绕过列表。 |
| 12 | 热载 | 通过 | 实际内核接受合并后的配置，重新读取运行状态成功。 |
| 13 | TUN 与显式代理浏览器 | 通过 | 目标主机路由指向真实 UP 的 utun，Chrome 主文档返回 200。显式代理返回 200。 |
| 14 | 无内核 | 通过 | 内核启动前用 CLASH_API=http://127.0.0.1:1 运行两个入口。doctor 报告「阻断」，fix show 提示检查内核、端口和密钥。 |
| 15 | 离线测试与编译 | 通过 | macOS、Ubuntu、Windows 各通过 35 项 pytest 测试。CI 编译全部运行脚本。测试只用样本、临时目录和环回服务。 |
| 16 | 脱敏 | 通过 | 敏感标识、私人路径与凭据模式扫描通过。保留原手册全部标题层级、表格行和历史测量，公开手册共 1,416 行。 |
| 17 | 从零安装 | 通过 | 在全新 HOME 运行 ./install.sh，使用默认安装的 doctor。再运行 --bin 并验证三个命令入口。 |

## 默认命令复跑

在另一台 Intel Mac 上直接执行 README 中的命令，保留默认目标 chatgpt.com 和三次延迟采样。终端版快速体检耗时 9.41 秒，输出六段和结论。完整版输出带宽与结论。当前出口的 10 MB 下载成功，全组扫描保持原选择，确认实切后两个测试节点都测得带宽，最终选择回到 AI → DIRECT。[默认命令原始记录](https://github.com/wulie0508-gif/clash-proxy-doctor/actions/runs/46693592632/job/142807375405)

## 零切换证据

全套验收的 AI 组含两个连接同一测试上游的 HTTP 出口。全组延迟扫描对同一环回目标各测一次，带宽从外部端点下载 10 MB。默认命令复跑另行使用真实网站目标。表中的吞吐用于核对测速过程。

```text
E.chain() before: (['AI', 'DIRECT'], 'DIRECT')
E.chain() after:  (['AI', 'DIRECT'], 'DIRECT')
```

离线控制器用例逐条核对了 API 方法。扫描中的所有请求均为 GET，每个节点对应一次 delay 调用。已确认的实切测试另行验证还原。[离线回归](../tests/test_regressions.py)

## 浏览器与路由

| 浏览器设置 | example.com 主文档 HTTP | 内核入站 | chatgpt.com 主文档 HTTP | 内核入站 |
| --- | --- | --- | --- | --- |
| macOS 系统代理 | 200 | HTTPS | 200 | HTTPS |
| 显式混合端口 | 200 | HTTPS | 200 | HTTPS |
| TUN 主机路由 | 200 | Tun | 200 | Tun |

系统代理取当前活动网络服务的配置。显式代理使用 127.0.0.1:17897。TUN 测试关闭浏览器的应用层代理，将两个测试域名分别映射到该内核分配的 fake IP，只为这两个地址创建临时 utun 路由。每个目标分别核对系统路由和内核连接，随后删除测试路由。前一轮无头 Chrome 在同样三条路径均收到 ChatGPT 的 HTTP 403，同轮两个 curl 请求均收到 HTTP 200。[无头 Chrome 与 curl 的原始对照](https://github.com/wulie0508-gif/clash-proxy-doctor/actions/runs/46691319319/job/142799220206)

## 平台边界与复现

- Apple Silicon 在 macOS 15.8.2 上通过早期 30 项原生断言，覆盖实际 helper、服务加载、utun、代理原样还原、控制器和配置操作。[Apple Silicon 原生记录](https://github.com/wulie0508-gif/clash-proxy-doctor/actions/runs/46679770072/job/142757598382)
- 托管 Mac 的活动接口为 Ethernet/en0、物理 MTU 为 1500。实际有线连接省略 SSID。无线的 SSID、信号、速率和系统隐藏 SSID 分支使用命令输出样本验证。托管环境未覆盖物理 Wi-Fi、已有认证代理的钥匙串交互，以及用户手动点击授权窗口。
- 主机运行官方 Verge GUI 和签名 helper。缺少 helper 时，doctor 实际给出「严重」。安装后通过 launchctl print 和 kickstart 核对实际服务，再与内核报告的 utun 设备名比对。无交互运行器使用预授权管理员上下文做精确还原，其余 CLI 验收调用使用普通用户权限。
- Windows 对照了移植前后 18 组 ping 命令参数及 netsh 无线查询，两次环回实测均为 3 发 3 收。新增的网关、设备和密钥状态提示会改变部分终端文本。Linux 另用两个本地真实内核验证了 DNS、当前出口测速和实切还原。
- 三份 Darwin ping 原始样本保留系统格式，网关统一替换为文档示例地址。Windows 中文样本保留 CP936 字节。官方发布包在运行前检查 SHA-256。[ping 样本回归](../tests/test_ping_parse.py) · [原生验收脚本](../tests/macos_acceptance.py)
- 在仓库 Actions 的 Platform verification 中选择 full 和 Mac 镜像，可重做全套验收。cli-defaults 复跑上述原样命令。inventory 读取系统环境。为修改代理和创建可回收的测试 utun，原生写入脚本仅在一次性 GitHub 托管 Mac 上执行。[工作流](../.github/workflows/verify.yml) · [使用说明](../docs/macos.md)

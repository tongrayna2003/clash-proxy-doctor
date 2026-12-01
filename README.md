# clash-proxy-doctor

诊断 Clash Verge Rev 和 mihomo 的代理链路。一次体检分别检查控制器、当前出口、DNS、路径 MTU、目标站点和带宽。日常扫描用控制器的 delay 接口，保留当前选择的节点。

## 开始使用

需要 Python 3.9 或更高版本、curl 和系统 ping。Clash 客户端或 mihomo 应已启动，并开放 HTTP 控制器。可直接在仓库目录运行。

```sh
python3 scripts/doctor.py --quick
python3 scripts/fix.py show
python3 scripts/bench.py --all
```

Windows 使用 `py -3` 或 `python` 代替 `python3`。要安装成 Codex Skill，可运行以下命令。默认目录为 `~/.codex/skills/clash-proxy-doctor`，也可用 `--dest` 指定安装目录。安装只复制脚本和文档；检测到已有不同版本时会提示选择目录。

```sh
python3 install.py
# macOS 或 Linux 也可运行 sh install.sh
```

## 选择命令

| 目标 | 命令 | 行为 |
| --- | --- | --- |
| 快速检查 | `python3 scripts/doctor.py --quick` | 读取环境、主链、DNS 和 MTU。 |
| 完整体检 | `python3 scripts/doctor.py` | 增加目标站点矩阵，以及本地与代理各一次 10 MB 下载。加 `--json` 可读取结构化结果。 |
| 比较候选节点 | `python3 scripts/bench.py --all` | 对每个节点请求同一目标，按成功次数和中位延迟排序。可用 `--url`、`--times`、`--group` 调整。 |
| 测当前节点带宽 | `python3 scripts/bench.py --bw --yes` | 在当前链路下载 10 MB。 |
| 实切测带宽 | `python3 scripts/bench.py --all --bw --yes` | 先零切换筛选，再切换当前链路的 Selector 测候选。实切会影响现有连接，结束时读回原选择。 |
| 查看生效值 | `python3 scripts/fix.py show` | 读取文件和内核中的 TUN 启用状态、设备、栈与 MTU。 |
| 改 TUN | `python3 scripts/fix.py mtu auto`、`tun on`、`stack default` | 同步写入基础配置及已有 Merge 模板，读取完整运行时 TUN、合并、PATCH 并复检。 |
| 改 DNS 或嗅探 | `python3 scripts/fix.py fakeip on`、`sniffer off` | 备份后编辑，分别通过热载或运行时 PATCH 生效。 |
| 开关系统代理 | `python3 scripts/fix.py sysproxy on`、`sysproxy off` | macOS 按默认路由对应的网络服务操作，修改前记录快照。 |
| 还原 Mac 原代理 | `python3 scripts/fix.py sysproxy restore` | 恢复原服务的三个代理端点、启用状态、绕过列表和 Verge 原开关。 |

上表省略的前缀均为 `python3 scripts/fix.py`。手动 MTU 的例子是 `fix.py mtu 1280`。TUN 栈可选 `gvisor`、`system`、`mixed` 或 `default`。macOS 的 `default` 选 gvisor，其他两种平台选 mixed。诊断过程只读。修复前创建同目录的 `.bak-<时间戳>-<唯一后缀>`，写入后核对运行结果。DNS 热载可确认内核接受配置，实际域名解析效果由 DNS 体检核对。

## 读懂结果

按「致命、阻断、严重、注意、提示」顺序处理。先改一项，再复检。选择节点先看对目标站点的成功率，再看成功请求的中位延迟，最后参考实测带宽。一次 401 或 403 表示收到了 HTTP 响应；目标业务是否可用，还取决于响应内容。未得到 ping 统计时，JSON 中的丢包率为 `null`。

## 配置发现

| 环境变量 | 用途 |
| --- | --- |
| `CLASH_VERGE_DIR` | 优先查找此目录的 `config.yaml` 或 `verge.yaml`。 |
| `CLASH_API` | HTTP 控制器地址，内置默认值为 `http://127.0.0.1:9097`。 |
| `CLASH_SECRET` | 控制器 Bearer 密钥。报告只显示是否已设置。 |
| `CLASH_PROXY` | curl 显式探测的代理地址。默认使用配置中的混合端口，缺省为 7897。 |

macOS 依次查找 Verge Rev 的 Application Support 目录、`~/.config/clash-verge`、Mihomo Party、`~/.config/clash.meta`、`~/.config/clash`。有订阅索引时按 current UID 找同一条目的 file。没有索引时直接读取单文件 `config.yaml`。

诊断发现本机控制器不可达时，会按 9090、9097、6170 的顺序请求 `/version`。命中后只更新本次体检的地址。收到 401 或 403 时保留原地址并报告认证失败。后续独立运行的修复命令如需使用该地址，可显式设置 `CLASH_API`。

## macOS 系统代理与 TUN

系统代理快照位于 `~/.cache/clash-proxy-doctor/sysproxy-snapshot.json`。首次改动保存快照，连续执行 on/off 保留最初的设置。off 只关闭启用状态，restore 恢复原来的服务器和端口，包括原本留空的字段。认证代理的凭据由系统钥匙串管理。macOS 可能弹出系统授权提示。

还原时会先尝试当前权限。系统要求额外授权时，在已登录的桌面会话中按系统提示操作。无交互的 CI 必须具有相应网络偏好写权限，快照会一直保留到复检成功。

Verge 运行且已开启系统代理时，on 只核对系统状态。off 先更新 Verge 开关，并核对应用是否已接手。若运行中的 Verge 仍掌管与快照不同的代理，退出 Verge 后可执行 restore。找不到与默认接口唯一对应的已启用网络服务时，工具会停止修改并给出原因。

TUN 诊断分别列出 helper 文件、launchd 服务和 UP 状态的 utun。其他 VPN 也可能创建 utun。应同时核对内核报告的设备和启用值。缺少 helper 时，在 Clash Verge 的设置中安装服务模式并授权。已安装但服务未加载时，按体检结果核对对应的 launchd label。

## 平台与验证

```mermaid
flowchart TB
    subgraph Local["本机"]
        CLI["doctor.py / bench.py / fix.py"] --> Env["_env.py · 配置与探测"]
        Env --> Core["mihomo HTTP 控制器"]
        Core -->|运行状态、选择组、拨测结果| Env
        Env --> Host["_platforms.py · 平台选择"]
        Host --> Win["_plat_win.py · WinINET / netsh"]
        Host --> Mac["_plat_mac.py · networksetup / launchd / SystemConfiguration"]
        Host --> Linux["_plat_linux.py · iputils / GNOME gsettings"]
    end
    Core --> Target["外部目标站点"]
```

新增平台时，添加 `scripts/_plat_<sys.platform>.py`，实现与现有后端相同的目录、ping、Wi-Fi、TUN 诊断和系统代理接口。Windows 和 Linux 保留各自的系统代理实现。Linux 代理设置用于 GNOME 桌面会话。

```sh
python3 -B -m unittest discover -s tests -v
```

离线回归使用本地 HTTP 控制器和固定的操作系统输出样本。仓库内的手动 GitHub Actions 工作流还可在一次性 macOS 运行器上安装指定版本的上游软件、修改系统代理、创建测试 utun 并复原。[macOS 验收矩阵](references/macos-validation.md) · [实战手册与 20 个案例](references/playbook.md)

项目采用 [MIT 许可证](LICENSE)。

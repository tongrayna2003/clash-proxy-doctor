# macOS 使用说明

## 配置与权限

使用 Python 3.9 或更新版本、系统自带的 curl、ping 和运行中的 mihomo。体检、读取内核、日常测速均以当前用户身份运行。Clash Verge Rev、Mihomo Party 或 ClashX Meta 可以提供本地控制器。不同发行版的客户端配置和服务模式支持范围见验收记录。

查找配置时优先使用 `CLASH_VERGE_DIR`，随后按顺序检查以下目录。

1. `~/Library/Application Support/io.github.clash-verge-rev.clash-verge-rev`
2. `~/.config/clash-verge`
3. `~/Library/Application Support/mihomo-party`
4. `~/.config/clash.meta`
5. `~/.config/clash`

Verge 从 `profiles.yaml` 的 current UID 读取所选订阅。单文件客户端从 `config.yaml` 读取 DNS。运行 `python3 scripts/_env.py` 可核对命中的目录、配置文件和端口。本机控制器失联时，体检尝试 9090、9097、6170。遇到认证错误时保留原端点。需要给后续修复进程指定端口时设置 `CLASH_API`。

## Helper 与 TUN

Verge 的服务模式需要安装并授权其特权 helper。打开 **Clash Verge → 设置 → 服务模式**，完成安装和系统授权，然后运行 `python3 scripts/doctor.py --quick` 与 `python3 scripts/fix.py show`。对照文件里的启用意图、内核实际的 enable、设备名及 ifconfig 的 UP 状态。已安装的其他 VPN 也会创建 utun。

诊断会根据安装布局核对 launchd 服务。已经安装但尚未加载时，按 doctor 给出的实际标签操作。Verge Rev 2.5.10 的验收实例为 `io.github.clash-verge-rev.clash-verge-rev.service`。系统管理员可用 `launchctl print system/<实际标签>` 检查服务，用 `sudo launchctl kickstart -k system/<实际标签>` 重新启动已加载的服务。首次安装和授权在 Verge 内完成。

`fix.py stack default` 在 macOS 使用 gvisor。改栈、MTU、启用状态时，fix 先从内核读取完整 tun，合并目标值、应用并读回。修改后再次核对 enable 与设备。手动 MTU 示例为 `python3 scripts/fix.py mtu 1400`。

## 系统代理与还原

`fix.py sysproxy on` 从默认路由取得接口，并反查唯一启用的网络服务。程序记录该服务的原始代理字段、HTTP/HTTPS/SOCKS、绕过列表和 Verge 开关。端口来自混合端口配置。已有绕过项会保留。修改可能触发 macOS 授权窗口。

`off` 关闭启用标志。`restore` 复原首次修改前的服务器、端口、启用标志和绕过列表。连续 on/off 共享同一个快照，位置为 `~/.cache/clash-proxy-doctor/sysproxy-snapshot.json`。已登录桌面按系统提示授权。运行中的 Verge 已接管系统代理时，on 只核对系统实际状态。还原遇到管理权冲突时，请先退出 Verge，再运行 restore。

## 物理接口与无线

环境段读出默认网络接口、网关、网关的一次 ping 和接口 MTU。在无线网络下，程序先读取 `ipconfig getsummary <iface>`，再按需调用 `networksetup -getairportnetwork` 与 `system_profiler SPAirPortDataType`。有线接口或系统隐藏 SSID 时省略无线行。BSD ping 的禁止分片参数为 `-D`，单包等待时间以毫秒计。

## Reproduce a diagnosis

Run `python3 scripts/_env.py`, then `python3 scripts/doctor.py --quick`. Match the reported utun name to the device returned by the running core. To test a repair, change one setting and read it back with `python3 scripts/fix.py show`. The native acceptance record identifies the client version, commands, measurements and hardware limits. [原生验收记录](../references/macos-validation.md)

## 区域与体感

`region.py` 与 `feel.py` 是 macOS 定向补充，两块都不切换节点、不改配置，也不要求控制器在线。

**区域三层取证。** 声明层解析节点名（国旗 emoji 优先，其次中文关键词，最后大写两字母代码），只能代表机场的标签；地理层把订阅里的 `server` 解析成 IP，用离线的 `Country.mmdb` 与 `ASN.mmdb` 判定实际国家与机房，能识别「名称写日本、服务器在洛杉矶」；实测层经当前出口读 `cdn-cgi/trace` 的 `loc`，只有它对当前节点成立。控制器的 `/proxies` 与 `/configs` 都不返回服务器地址，所以全组真实落地必须有订阅文件。地理库位置按已知客户端目录自动查找，也可用 `--country` / `--asn` 指定；解析器为纯标准库实现，断网可用。

**体感先定姿态。** macOS 的 curl 不读取系统代理设置：系统代理开着却不加 `-x`，测到的是裸连。`_env.egress()` 先读 SystemConfiguration 与内核 tun 状态，确定当前是系统代理、TUN 还是裸连，再按该姿态测量。经代理时 DNS 与 TCP 两列接近 0（那是到本地代理的耗时），有效信息在 TLS 与首字节两列。评级阈值按人眼可感知程度定，不按带宽。

**控制器不在时的零切换。** 部分客户端把 mihomo 跑在 stdio 管道模式，本机没有任何 `/proxies` 端点，`bench.py --all` 与 `feel.py --matrix` 会直接失败。此时用影子内核：拿订阅另起一个 mihomo，随机空闲端口、临时目录、`dns.enable: false`、不开 TUN、不碰系统代理，只借它的 `delay` 接口拨测；退出时回收进程与目录。影子内核需要独立的 `mihomo` 可执行文件（`brew install mihomo`），客户端内置的那个是 stdio 模式，不能用。没有可执行文件时脚本只打印安装提示，不会下载二进制。

**控制器发现。** 除了 9090 / 9097 / 6170，还会扫本机回环监听端口，但用 `/proxies` 返回 `proxies` 字典作为指纹。只认 `/version` 会把编辑器、IDE、Agent 守护进程等本地服务误判成 Clash 控制器。

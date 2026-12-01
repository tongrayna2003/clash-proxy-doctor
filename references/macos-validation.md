# macOS 验收矩阵

2026 年 12 月 1 日，原生验收在 Apple Silicon、macOS 15.8.2（24H232）上通过。测试使用 mihomo v1.19.34 和 Clash Verge Rev 2.5.10。30 项集成断言通过，macOS、Windows 和 Ubuntu 各通过 21 项离线回归。[三平台运行记录](https://github.com/wulie0508-gif/clash-proxy-doctor/actions/runs/46679770072)

### 实际观测

| 对象 | 运行结果 |
| --- | --- |
| 目录和控制器 | 隔离 HOME 中的五种目录按优先级命中。带密钥的 9090 内核、空密钥的 6170 内核均通过真实 HTTP 请求。体检复用了纠正后的地址，执行前后配置文件哈希一致。 |
| 系统代理 | 默认路由 en0 对应 Ethernet。on/off 后分别读回 HTTP、HTTPS、SOCKS 和绕过列表。两个起点均精确还原：端点原本为空，以及已有服务器、混合启用状态与自定义绕过列表。重复 on 保留首次快照。 |
| 授权与应用管理 | on/off 由运行器普通用户执行。精确写回系统偏好时，运行器使用了预授权的管理员上下文。真实 Clash Verge 进程配合隔离的已开启偏好，触发「由 Verge 管理」分支，配置未被改写，也未创建快照。 |
| 网络可达 | 当次对 chatgpt.com 的普通 curl 请求和显式指定混合端口的请求均返回 HTTP 200。系统代理生效依据来自 networksetup 的读回值。 |
| helper 和 utun | 缺少 helper 时得到「严重」结论。随后安装官方 helper，验证 `system/io.github.clash-verge-rev.clash-verge-rev.service` 已加载且可 kickstart。独立的特权测试内核创建了与运行配置同名的 UP utun；切换到 gvisor 和修改 MTU 后均已读回。 |
| ping 与运行配置 | Darwin 环回 ping 返回了小数百分比和 RTT。超过出口 MTU 的实际 DF 探测被识别为需要分片。冷启动后开启嗅探、读取实际 sniffing，以及订阅热载均通过。 |

宿主机提供有线接口。无线识别和隐藏 SSID 使用命令输出样本覆盖，实际无线网络与用户点击授权弹窗的体验仍需在个人 Mac 上验证。五种客户端目录使用受控配置样本，安装包与应用进程测试使用 Clash Verge Rev。集成脚本在临时 HOME 中生成本次使用的密钥，并校验官方发行包的 SHA-256。

| 项目 | 原实现和问题 | 移植后的行为 | 验证入口 |
| --- | --- | --- | --- |
| 配置目录 | 各系统共用候选列表，ClashX 单文件没有 DNS 输入。 | 按五种 Mac 客户端的约定顺序查找。Verge 根据同一条目的 UID 和 file 选订阅，单文件客户端从 config.yaml 读取 DNS，热载时只载入一次。 | 在独立 HOME 逐一创建五种目录，运行 `python3 scripts/_env.py` 和 `doctor.py --quick --json`。 |
| 控制器 | 配置端口失效时报告不通；原体检的 TUN 读取还会丢失本次设置。 | 读取本地 `/version` 后在当前体检内复用纠正的端口。认证失败保留原服务，HTTP 响应正文和密钥不写入报告。 | 对真实内核运行 `curl /version`，再用 `CLASH_API=http://127.0.0.1:1 python3 scripts/doctor.py --quick --json`，核对当前订阅、运行 TUN 和出口组。 |
| 系统代理 | 取服务列表的第二行，可能选中停用或非活动服务。只改了两种代理。 | 完整匹配默认路由接口与启用的服务名。先保存原始字段和 Verge 开关，分别改 HTTP、HTTPS、SOCKS 与绕过列表，读回复检。restore 使用服务 ID，能够恢复原来留空的字段。 | 运行 `fix.py sysproxy on`、重复 on、off、restore。对同一服务执行三个 networksetup getter 和 `-getproxybypassdomains`，比对快照与系统原始偏好。 |
| TUN 与 helper | 仅对比文件和运行值，无法定位已缺失或未加载的服务。 | 检查 helper 路径、实际 launchd label、UP 的 utun 和内核设备。通过 `stack default` 选择 gvisor，读取完整 tun 后 PATCH，再读回。 | 先在缺少 helper 时运行 doctor；安装官方 helper 后用 `launchctl print`、`launchctl kickstart` 和 `ifconfig` 验证。用隔离的特权内核创建无默认路由的 utun，再运行 `fix.py show`。 |
| ping 与 MTU | 小数丢包率误读成 0，macOS 等待时间错用 Linux 的单位，Linux 上的 -D 也不表示禁止分片。 | macOS 使用 `-D -W 2000`，Linux 使用 `-M do -W 2`。解析完整百分数、RTT、分片和报告 MTU。缺少观测时丢包率为 null。 | 实发本地不分片 ping 和超过出口 MTU 的报文，另用原始格式样本验证 100.0%、40.0% 与 `mtu=1492`。 |
| 无线信息 | 固定调用 en0，可能把未连接提示当作 SSID。 | 从默认路由发现活动接口并读取 ipconfig、networksetup 和 system_profiler；有线、权限限制或系统隐藏 SSID 时返回空值。 | 在托管 Mac 核对实际硬件端口，在离线样本中验证带空格的服务名与已停用服务。 |

在仓库的 **Actions → Platform verification → Run workflow** 中选择 `full`，可在一次性运行器重做验收。选择 `inventory` 只检查系统工具、活动网络服务和环回 ping。集成脚本限定在 GitHub 托管的临时 Mac 上执行。

### 在 Mac 上复核

在仓库目录打开终端。以下命令读取当前状态。服务名由默认路由反查，可包含空格。

```sh
python3 scripts/_env.py
python3 scripts/fix.py show
svc=$(python3 -B -c 'import sys; sys.path.insert(0, "scripts"); import _plat_mac as m; print(m.active_service())')
networksetup -getwebproxy "$svc"
networksetup -getsecurewebproxy "$svc"
networksetup -getsocksfirewallproxy "$svc"
networksetup -getproxybypassdomains "$svc"
ifconfig -l
ping -n -D -c 3 -W 2000 -s 1200 127.0.0.1
```

要复核系统代理写入，先记录上述四项服务设置。在测试网络上依次执行以下命令，并在每次操作后重新读取四项设置。最后一次应恢复第一次读到的启用标志、服务器、端口及绕过列表。

```sh
python3 scripts/fix.py sysproxy on
python3 scripts/fix.py sysproxy off
python3 scripts/fix.py sysproxy restore
```

### 验收依据

Apple 的 BSD ping 手册规定 `-D` 设置禁止分片位，`-W` 使用毫秒。不同 Clash Verge 版本的服务标签和 helper 布局存在差异，诊断按实际安装与加载状态选择。mihomo 的状态读取和修改使用其控制器 API。[Apple ping 手册](https://github.com/apple-oss-distributions/network_cmds/blob/main/ping.tproj/ping.8) · [Clash Verge 服务源码](https://github.com/clash-verge-rev/clash-verge-service/blob/main/src/service/mod.rs) · [mihomo API](https://wiki.metacubex.one/api/)

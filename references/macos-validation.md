# macOS 验收矩阵

验证分为系统命令、真实内核和离线回归。集成脚本使用临时 HOME、生成的短期控制器密钥和一次性网络服务设置。每次运行都会验证下载的 mihomo 与 Clash Verge 磁盘映像的 SHA-256。宿主机为 GitHub 托管的 Apple Silicon Mac。

| 项目 | 原实现和问题 | 移植后的行为 | 验证入口 |
| --- | --- | --- | --- |
| 配置目录 | 各系统共用候选列表，ClashX 单文件没有 DNS 输入。 | 按五种 Mac 客户端的约定顺序查找。Verge 根据同一条目的 UID 和 file 选订阅，单文件客户端从 config.yaml 读取 DNS，热载时只载入一次。 | 在独立 HOME 逐一创建五种目录，运行 `python3 scripts/_env.py` 和 `doctor.py --quick --json`。 |
| 控制器 | 配置端口失效时报告不通；原体检的 TUN 读取还会丢失本次设置。 | 读取本地 `/version` 后在当前体检内复用纠正的端口。认证失败保留原服务，HTTP 响应正文和密钥不写入报告。 | 对真实内核运行 `curl /version`，再用 `CLASH_API=http://127.0.0.1:1 python3 scripts/doctor.py --quick --json`，核对当前订阅、运行 TUN 和出口组。 |
| 系统代理 | 取服务列表的第二行，可能选中停用或非活动服务。只改了两种代理。 | 完整匹配默认路由接口与启用的服务名。先保存原始字段和 Verge 开关，分别改 HTTP、HTTPS、SOCKS 与绕过列表，读回复检。restore 使用服务 ID，能够恢复原来留空的字段。 | 运行 `fix.py sysproxy on`、重复 on、off、restore。对同一服务执行三个 networksetup getter 和 `-getproxybypassdomains`，比对快照与系统原始偏好。 |
| TUN 与 helper | 仅对比文件和运行值，无法定位已缺失或未加载的服务。 | 检查 helper 路径、实际 launchd label、UP 的 utun 和内核设备。通过 `stack default` 选择 gvisor，读取完整 tun 后 PATCH，再读回。 | 先在缺少 helper 时运行 doctor；安装官方 helper 后用 `launchctl print`、`launchctl kickstart` 和 `ifconfig` 验证。用隔离的特权内核创建无默认路由的 utun，再运行 `fix.py show`。 |
| ping 与 MTU | 小数丢包率误读成 0，macOS 等待时间错用 Linux 的单位，Linux 上的 -D 也不表示禁止分片。 | macOS 使用 `-D -W 2000`，Linux 使用 `-M do -W 2`。解析完整百分数、RTT、分片和报告 MTU。缺少观测时丢包率为 null。 | 实发本地不分片 ping 和超过出口 MTU 的报文，另用原始格式样本验证 100.0%、40.0% 与 `mtu=1492`。 |
| 无线信息 | 固定调用 en0，可能把未连接提示当作 SSID。 | 从硬件端口发现 Wi-Fi 接口；有线、权限限制或系统隐藏 SSID 时返回空值。 | 在托管 Mac 核对实际硬件端口，在离线样本中验证带空格的服务名与已停用服务。 |

在仓库的 **Actions → Platform verification → Run workflow** 中选择 `full`，可在一次性运行器重做验收。选择 `inventory` 只检查系统工具、活动网络服务和环回 ping。集成脚本限定在 GitHub 托管的临时 Mac 上执行。

### 验收依据

Apple 的 BSD ping 手册规定 `-D` 设置禁止分片位，`-W` 使用毫秒。不同 Clash Verge 版本的服务标签和 helper 布局存在差异，诊断按实际安装与加载状态选择。mihomo 的状态读取和修改使用其控制器 API。[Apple ping 手册](https://github.com/apple-oss-distributions/network_cmds/blob/main/ping.tproj/ping.8) · [Clash Verge 服务源码](https://github.com/clash-verge-rev/clash-verge-service/blob/main/src/service/mod.rs) · [mihomo API](https://wiki.metacubex.one/api/)

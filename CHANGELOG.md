# Changelog

## 0.3.0 · 区域画像与真实体感（macOS 定向改造）

- 新增 `region.py`：节点区域三层取证（名称声明 → 订阅 server 的离线 mmdb 落地 → 出口 trace 实测），能识别「名不副实」和机房 IP。mmdb 为纯标准库解析，不依赖 maxminddb。
- 新增 `feel.py`：分阶段计时（DNS / TCP / TLS / 首字节）与场景评级；不经控制器即可运行。
- 修正 macOS 测量姿态：curl 不读系统代理，新增 `_env.egress()` 判断系统代理 / TUN / 裸连后再测，避免把裸连数字当成节点体感。
- 新增 `_shadow.py` 影子内核：客户端不开 HTTP 控制器时（内核跑在 stdio 模式），用订阅另起一个 mihomo 做零切换拨测，不碰当前连接。
- 控制器发现改用 `/proxies` 指纹，避免把本机其他带 `version` 字段的服务误认成 Clash 控制器。

## 0.2.0 · macOS 移植

- Intel macOS 15.7.9 清单通过 17/17 项，快速体检实测 8.95 秒。完整表记录每个命令、浏览器主文档 HTTP 状态和内核入站，另附 Apple Silicon 的 30 项原生断言。[验收表](references/macos-validation.md)
- 新增 Darwin、Windows、Linux 平台接口。macOS 从默认路由发现网络服务、网关和物理 MTU，按活动接口读取 Wi-Fi。有线连接省略 SSID。
- Darwin ping 解析小数丢包率、RTT 和分片信息，系统报告路径 MTU 时结束阶梯探测。Linux 使用 iputils 的禁止分片参数。
- macOS 系统代理支持 HTTP、HTTPS、SOCKS、绕过列表、首份快照和精确还原。TUN 诊断读取 helper、launchd 和内核运行设备。macOS 默认栈为 gvisor。
- 体检保持只读。测速支持按当前出口和组比较，组带宽测试需要显式确认。配置变更先备份，TUN 更新合并运行中的完整配置。
- 提供两种安装入口、结构化输出、脱敏实战手册、离线测试及一次性 macOS 集成验收。每项原生命令的实测记录及物理 Wi-Fi 验证边界均列于验收表。[macOS 验收](references/macos-validation.md)

## 0.1.0 · Windows 实战版

- 建立六段检查、按严重度排列的结论、零切换延迟扫描，以及按需备份和修复。
- 收录多个接入网络下的测量，包含低延迟与业务可用性差异、TCP 慢启动、路径 MTU 和配置漂移案例。[实战记录](references/playbook.md)

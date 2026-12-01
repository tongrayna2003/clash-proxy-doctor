# 常见问题 / FAQ

### 为什么延迟榜第一的节点仍打不开目标网站？

控制器的 delay 测量指定 URL 的一次往返。先针对实际站点重复拨测，比较成功次数、成功请求的中位延迟，再看带宽。HTTP 401 表示服务要求认证，403 表示服务拒绝了这次请求。浏览器能否打开业务页面需要单独验证。

### 为什么用 10 MB？

连接刚建立时，TCP 慢启动和 TLS 握手占据较大比例，5 MB 样本容易低估稳定吞吐。当前节点测试下载 10 MB，全组实切测试在切换后先预热。完整体检按顺序测本地直连和显式代理，两次下载各 10 MB。

### 为什么浏览器、显式代理和直连结果不同？

浏览器可以读取系统代理设置。显式代理直接把流量发到混合端口。关闭应用层代理后，操作系统仍可能把目的地址路由到 TUN。先用 `fix.py show` 核对内核和设备，再看目标地址的实际路由。DNS 缓存、规则和默认网络服务也会影响路径。

### 双 NAT 会导致代理卡顿吗？

家庭路由器和上游光猫都提供地址转换时，终端看到的是最近一跳的默认网关。仅凭私有地址或两跳 NAT 无法确定故障。分别记录本地网关的丢包和延迟、外部目标的成功率，以及本地与代理吞吐。这样可以区分 Wi-Fi、上游接入与节点异常。

### 网关 ping 全丢，还能判断 MTU 吗？

先检查 HTTP 连通性。系统拒绝 ICMP 或目标过滤回包时，体检会提示证据不足。明确的禁止分片反馈可证明该包太大。带有 MTU 数值的系统反馈会终止阶梯探测。IPv6 的最低 MTU 为 1280。

### 控制器显示 401，怎样检查？

核对服务端口及本进程的 `CLASH_SECRET`。程序只报告密钥是否已设置。错误认证会保留原端点，以免误用同机的另一个内核。反馈问题时可附系统版本、CLI 命令、状态码和已匿名化的结果。

### Why can a low-latency node fail at a website?

Repeat the delay probe against the actual website. A successful handshake, a usable page and a sustained 10 MB download answer different questions. Compare the hit rate first, then median latency and throughput.

### Where should I look when both direct and proxied downloads are slow?

Inspect the link to the default gateway, then test the upstream internet connection. Double NAT introduces a second translation boundary. The presence of that boundary alone does not establish the cause of packet loss.

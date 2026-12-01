<!--
本文件是原始实战记录（2026-11-21 ~ 12-01，5 个网络环境）。
文中出现的 codex-watch/*.py 是当初的临时脚本，已整理为本 skill 的 scripts/：
  lib_check.py / noint_check.py  →  scripts/_env.py + scripts/doctor.py + scripts/bench.py
  reload.py                      →  scripts/fix.py reload
  各种 probe_*.py / bench_e2e.py →  scripts/bench.py
路径 /path/to/user//... 仅为当时环境示例，脚本已改为自动探测，无需照抄。
-->

# 代理链路运维手册

本手册保留原有 12 章、历史测量和结论。机场、节点、Wi-Fi、个人路径和可定位出口已替换为示例标识。历史脚本和部分 PATCH 片段记录当时的操作。当前修复入口为官方仓库中的 `scripts/fix.py`，调整 TUN 时须读取完整配置后合并。

> Clash Verge Rev + mihomo 的实战排障与调优全记录
>
> 环境：Windows 11 / `/path/to/user`　｜　内核：mihomo v1.19.33　｜　端口：混合 7897、控制器 9097
>
> 覆盖时段：2026-11-21 ~ 2026-12-01，跨越 5 个不同网络环境（图书馆 2.4G、手机热点、家宽、公共咖啡店公共 WiFi）

---

## 0. 导读

### 0.1 这份文档解决什么问题

它不是"Clash 怎么装"的入门教程，而是一份**踩过坑之后的判断手册**。

核心价值在于：**当用户说"卡了"，如何在 10 分钟内区分是本地网络、机场节点、DNS、MTU、还是套餐到期**——而不是像大多数人那样反复换节点，换了 25 个还是卡。

全文的每一条结论都有实测数据支撑，每个"不要这样做"都对应一次真实的误判。

### 0.2 什么时候看哪一章

| 你的处境 | 直接跳转 |
|---|---|
| 用户说"卡了"，不知道从哪下手 | [第 2 章 十秒定位法](#2-十秒定位法) |
| 想知道为什么不能只看 ping 选节点 | [3.3 延迟≠带宽](#33-延迟带宽两个独立维度) |
| 准备换节点，想用对方法 | [第 4 章 测速方法论](#4-测速方法论) |
| 遇到一个诡异问题 | [第 5 章 踩坑全集](#5-踩坑全集20-条) |
| 要按流程走一遍 | [第 6 章 SOP](#6-标准作业流程-sop) |
| 要改配置文件 | [第 7 章 配置详解](#7-配置详解)（**先看 7.2 三个不能碰的地方**） |
| 想用现成脚本 | [第 8 章 脚本手册](#8-脚本手册) |
| 查某个节点历史上行不行 | [第 9 章 节点实测数据库](#9-节点实测数据库) |

### 0.3 术语表

| 术语 | 含义 |
|---|---|
| **组（group / proxy-group）** | mihomo 里的节点集合，流量按规则命中组，组再选出一个节点 |
| **selector / select** | 手动选择型组，不会自动跳 |
| **url-test** | 自动测速型组，按延迟自动选最优，**会周期性覆盖手动选择** |
| **fallback** | 故障转移型组，按顺序取第一个可用的 |
| **两条链** | 本项目把流量分成 `AI 固定` 链和 `手动选择` 链，各自独立固定 |
| **fake-ip** | mihomo 给域名分配假 IP（198.18.x.x），收到连接时反查真实域名 |
| **sniffer** | 从 TLS ClientHello 的 SNI 字段还原域名，不依赖 DNS |
| **TUN** | 虚拟网卡接管，网卡层拦截所有流量 |
| **显式代理** | 程序主动连 `127.0.0.1:7897`，只影响配置了代理的程序 |
| **零干扰测法** | 用 `/proxies/{name}/delay` 拨测，不改变当前选择、不断开连接 |

---

## 1. 系统总览

### 1.1 软件与端口清单

```
Clash Verge Rev
├─ clash-verge.exe             GUI 主程序
├─ clash-verge-service.exe     服务模式（TUN 需要管理员权限，靠它）
└─ verge-mihomo.exe            内核（真正干活的那个）

端口
├─ 7897    混合端口（HTTP + SOCKS5）  ← 浏览器/命令行都走这个
├─ 7898    SOCKS5 专用
├─ 7899    HTTP 专用
└─ 9097    外部控制器（RESTful API）  secret: set-your-secret

TUN
├─ 网卡名  Meta
├─ 地址    198.18.0.1/30
├─ 网关    198.18.0.2（注意：TUN 开启时 `Get-NetRoute` 查到的"网关"就是它，不是真实网关）
└─ 栈      mixed（gvisor + system）
```

**重要**：查真实局域网网关必须指定物理网卡，否则永远看到 198.18.0.2：

```powershell
(Get-NetRoute -DestinationPrefix 0.0.0.0/0 -InterfaceAlias WLAN).NextHop
```

### 1.2 两条链的架构

这是整套配置的核心设计——**AI 流量和普通流量分开固定，互不干扰**：

```
                    ┌─────────────────────────────────────┐
   浏览器/ChatGPT ──►│  AI 固定 (select)                    │
                    │    ├─ AirportA AI (select)  ← 首选      │
                    │    │    ├─ US-01         │
                    │    │    ├─ JP-02         │
                    │    │    └─ ...（25 个）               │
                    │    ├─ AirportB AI (select) ← 兜底      │
                    │    └─ DIRECT                         │
                    └─────────────────────────────────────┘
                                    │
   其他代理流量  ──────────────────►│  手动选择 (select) → 具体节点
                                    │
   国内流量      ──────────────────►│  DIRECT（109 条连接里的绝大多数）
```

**为什么要两条链**：

- ChatGPT / Codex 对 IP 极其敏感，节点必须稳定，不能自动跳
- 看视频 / 下载需要带宽，容忍度低但不要稳定
- 一条链挂了不影响另一条；一条链在测速也不会干扰另一条

**验证当前链路**（必会技能）：

```bash
curl -s -H "Authorization: Bearer set-your-secret" \
  "http://127.0.0.1:9097/proxies/AI%20%E5%9B%BA%E5%AE%9A" | python -c "import sys,json;print(json.load(sys.stdin)['now'])"
# 输出：AirportA AI

curl -s -H "Authorization: Bearer set-your-secret" \
  "http://127.0.0.1:9097/proxies/AirportA%20AI" | python -c "import sys,json;print(json.load(sys.stdin)['now'])"
# 输出：US-01
```

注意 `AI 固定` 这个名字要 URL 编码成 `AI%20%E5%9B%BA%E5%AE%9A`。

### 1.3 请求怎么走（三个入口）

同一个网站，三种访问方式走三条不同的路，**测试时必须说清是哪条**：

```
① TUN 路径（浏览器默认）
   程序 → 198.18.x.x（fake-ip）→ Meta 虚拟网卡 → mihomo → 节点

② 显式代理路径（curl -x / 命令行程序）
   程序 → 127.0.0.1:7897（TCP loopback）→ mihomo → 节点
   ↑ 不经过 TUN 网卡，性能通常更好

③ 系统代理路径（Chrome/Edge 走 WinINET 设置）
   程序 → 读注册表 → 127.0.0.1:7897 → mihomo → 节点
   ↑ 本质同 ②，但需要 ProxyEnable=1
```

**关键认知**：三条路径的**性能和成功率不一样**。2026-12-01 在公共咖啡店实测：

| 路径 | 10MB 下载 |
|---|---|
| TUN | 200-500 KB/s |
| 显式代理 | 1532-2454 KB/s（峰值），波动大 |
| 系统代理 | 能完整下载 780KB 页面 |

**所以**：TUN 慢不代表梯子坏；显式代理快也不代表浏览器快，得看浏览器走哪条。

### 1.4 关键文件地图

```
/path/to/user\AppData\Roaming\io.github.clash-verge-rev.clash-verge-rev\
├─ config.yaml          ← Verge 生成的运行时配置（端口/TUN/sniffer 都在这）
│                         ⚠ Verge 重启会重写，手改会丢
├─ verge.yaml           ← Verge 自己的设置（TUN 开关、系统代理开关、自启）
├─ runtime-merged.yaml  ← reload.py 拼出来的临时文件
└─ profiles\
   ├─ profile.yaml     ← 主 profile（节点 + 规则 + DNS）
   ├─ Merge.yaml        ← Verge 的合并模板（⚠ reload.py 不读它）
   └─ *.bak-*           ← 每次改动前的备份

/path/to/user\projects\codex-watch\
├─ noint_check.py       ← 零干扰体检（首选工具）
├─ lib_check.py         ← 完整链路体检（会切换节点）
├─ reload.py            ← 热载配置，不断连接
├─ probe_strict.py      ← 严格测速（中位数 + 三站点门槛）
├─ autopilot.py         ← 自动救援守护（当前未启用）
└─ logs\                ← 守护日志
```

---

## 2. 十秒定位法

**核心原则：先定性，再定量。** 在不知道是本地还是节点之前，任何换节点操作都是碰运气。

### 2.1 症状对照表

| 症状 | 大概率病因 | 验证命令 | 跳转 |
|---|---|---|---|
| 所有站点同时 000，但带宽测试还有速度 | **套餐到期/被限流** | 看计费后台；`curl -x 7897` 各站点 | [5.1](#51-套餐到期伪装成节点全挂) |
| 能开网页，图片/视频转圈 | **带宽不足**（延迟没问题） | `curl -w` 分解 DNS/TCP/TLS/首包 | [2.2](#22-一条命令分出延迟问题和带宽问题) |
| 精确 5.0 秒超时，时好时坏 | **DNS 污染/解析失败** 或 **链路丢包** | `nslookup` + `ping -l` | [5.6](#56-dns-只配国内-dot境外域名集体趴窝) |
| 精确 10.0 秒超时 | 大包被丢，**MTU 不足** | `ping -l 1472 -f` | [5.7](#57-mtu-陷阱双-nat-下的隐形杀手) |
| 完全打不开，本地测网关也慢 | **本地 WiFi 拥塞** | `ping 网关` 看延迟/丢包 | [2.3](#23-五种故障形态签名速查) |
| 浏览器全挂但 `curl -x 7897` 正常 | **TUN 和系统代理同时关闭** | 查 `ProxyEnable` + `tun.enable` | [5.4](#54-tun-和系统代理同时关闭浏览器裸连) |
| 换了节点 18 次都没变化 | 组类型是 `fallback`，**手动选择被忽略** | 切完读 `now` 看变没变 | [5.2](#52-fallback-组不接受手动选节点) |
| 手动固定 10 分钟后又跳走 | 组类型是 `url-test`，**周期性覆盖** | 读组的 `type` 字段 | [5.3](#53-url-test-周期性覆盖手动选择) |
| ChatGPT 打不开但 google/github 正常 | 节点对该域名 **TLS/SNI 干扰** | `curl -sv` 看 `SEC_E_INVALID_TOKEN` | [5.5](#55-tls-隧道通了但握手失败) |
| 显示"请求超时"但其他都正常 | 单个站点问题，不是链路 | 换 URL 测试 | — |

### 2.2 一条命令分出"延迟问题"和"带宽问题"

这是最高频的场景，也是最容易误判的地方。

```bash
curl -s -o /dev/null -x http://127.0.0.1:7897 -m 30 \
  -w "dns=%{time_namelookup}s tcp=%{time_connect}s tls=%{time_appconnect}s 首包=%{time_starttransfer}s 总=%{time_total}s\n" \
  https://chatgpt.com/
```

读法：

| 哪个数字大 | 含义 | 对策 |
|---|---|---|
| `tls` 大（>0.5s） | 链路 RTT 高 | 换近的节点（香港/日本/台湾） |
| `首包` - `tls` 大 | 服务器处理慢 | 正常，ChatGPT 本身慢 |
| `总` - `首包` 大 | **正文传输慢 = 带宽不足** | 这就是"能开但卡"的真相 |
| `dns` 大（>0.3s） | DNS 有问题 | 查 fake-ip / fallback |
| `tcp` 大（>1s） | TCP 握手都慢 | 链路质量差 |

**2026-11-29 的实例**：`dns=0.004s, tcp=0.005s, tls=0.67s, 首包=1.23s, 总=2.3-4.1s`。DNS/TCP 因为 fake-ip 秒回，TLS 0.67s 对应 200ms RTT 在合理范围，**但首包后还要 1-3s 才传完 → 瓶颈是带宽，不是延迟**。据此直接筛带宽，不去折腾延迟。

### 2.3 五种故障形态签名速查

这五种形态**必须能从症状直接认出来**，否则会走大量弯路：

```
① 套餐到期
   所有站点（含 google）同时 000/20s
   但 cloudflare 带宽测试仍有 300-480KB/s（部分节点）
   → 别换节点，去续费

② TUN fake-ip 缓存损坏
   所有 HTTPS rc=35 或 failed to receive handshake
   但 curl -x 7897 一切正常
   google 解析到 Twitter 段、chatgpt 解析到 118.184.78.78
   → python reload.py 一次就好

③ 本地 WiFi 拥塞
   网关延迟 314ms、0% 丢包（排队不丢包）
   本地带宽 20 分钟内从 2560 掉到 537 KB/s
   → 换 AP 或换 5GHz，别动节点

④ DNS 污染/解析失败
   精确 5.0 秒超时，时好时坏
   nslookup 返回 Facebook 段 IP 或空结果
   → 改 fake-ip + 境外 fallback

⑤ MTU 不足
   小请求通、大文件卡死
   ping -l 1472 -f 被网关回"需要拆分"
   → 压 MTU 到 1280-1400
```

---

## 3. 核心概念

### 3.1 组类型：四种类型决定行为

| 类型 | 行为 | 能否手动固定 | 本项目用途 |
|---|---|---|---|
| `select` | 完全听手动 | ✅ 能 | `AI 固定`、`AirportA AI`、`AirportB AI`、`手动选择` |
| `url-test` | 定期测延迟自动选最低 | ❌ 会被覆盖 | **不用** |
| `fallback` | 按顺序取第一个可用 | ❌ **PUT 返回 200 但被忽略** | **不用** |
| `load-balance` | 按权重分流 | ❌ | **不用** |

**一句话结论：这个项目里所有需要"固定"的组，必须是 `select`。**

踩坑细节见 [5.2](#52-fallback-组不接受手动选节点) 和 [5.3](#53-url-test-周期性覆盖手动选择)。

### 3.2 健康检查 URL 的语义陷阱

组的 `url` / `testUrl` 字段决定了这条链怎么判断"节点是否可用"。

**试过三个选项，只有第三个可用**：

| URL | 结果 | 问题 |
|---|---|---|
| `https://gstatic.com/generate_204` | 到处都"可用" | 3 字节响应，测不出带宽，也测不出 ChatGPT 能不能用 |
| `https://chatgpt.com/cdn-cgi/trace` | 大量误判 | Cloudflare 返回非 2xx 被 mihomo 判死，JP-07 也 FAIL |
| `https://chatgpt.com/backend-api/models` | ✅ 保留 | 返回 401，但 mihomo 认为"有响应=可达"；对新加坡节点能正确判 FAIL |

**关键认知**：mihomo 判断的是"有没有响应"而非"状态码是否 2xx"。所以 401 是好的健康信号，反而是 403 挑战页会让节点看起来活着但实际不能用。

### 3.3 延迟≠带宽，两个独立维度

这是**最容易犯的错**，也是历史上误判最多的地方。

实测反例（全部真实数据）：

| 节点 | 延迟 | 带宽 | 可用性 |
|---|---|---|---|
| SG-03 | 178-202ms（榜首） | 637KB/s（最高） | **chatgpt 0/3 全挂** |
| JP-03 | 8.03s | 942KB/s | 延迟太高，交互体验极差 |
| US-02 | 452KB/s | chatgpt **0/2** | 看着不错实际不能用 |
| TW-01 | 1.98s avg（优秀） | 337-381KB/s | 可用 |
| AU-01 | 3.22s | 1113KB/s（最高） | 有失败 |

**结论**：
1. 交互式 AI（ChatGPT/Codex）→ **延迟优先，带宽够用即可**（500KB/s 以上足够，文字流很轻）
2. 视频/下载 → **带宽优先，延迟可以忍**
3. 但两者都必须先过"能不能连上 chatgpt"这一关，否则指标再好也白搭

### 3.4 探测接口的三重谎言

`/proxies/{name}/delay` 这个接口方便（零干扰），但**它说的"成功"不可全信**：

**谎言 1：探测成功 ≠ 目标站点可用**

```
JP-05（下载专用）：探测 149ms 成功 / 实际 chatgpt 000 超时 5s
SG-01：探测 178-202ms 成功 / 实际 chatgpt 000，只有 google 204 通
```

原因：探测走的是节点自己的拨测（Go 的 TLS 实现），真实请求走的是 Windows schannel，**两者 TLS 指纹不同，被拦的结果不同**。

**谎言 2：探测失败 ≠ 节点死了**

```
AirportB JP-B1：逐节点探测全部 FAIL / 实际第一次 1.2s 成功
US-01：首轮全组扫描 HTTPError / 复测 gstatic 79ms、chatgpt 424ms 全通
```

原因：节点负载高时拨测会 504，但那只是瞬时拥塞。

**谎言 3：延迟数字不代表用户体验**

```
JP-02：gstatic 延迟 124ms（优秀）/ 换成 chatgpt 域名直接 504
```

**正确用法**：探测接口只用来**粗筛**（排除彻底不通的），最终结论必须靠"真实切换 + 真实 GET 两个不同站点"。

### 3.5 DNS 三种模式与污染

mihomo 的 DNS 有三条路，选错就是满地坑：

```
① real-ip（默认之一）
   DNS 返回真实 IP
   → 国内 DoT 对境外域名返回污染结果
   → chatgpt.com 解析到 69.171.227.37（Facebook 段！）
   → speed.cloudflare.com 解析失败返回空
   → 只能靠 sniffer 从 SNI 还原，但大流量时常失效

② fake-ip（推荐）
   DNS 返回 198.18.x.x 假地址
   → mihomo 内部维护 假IP ↔ 真实域名 映射表
   → 收到连接直接查表，不依赖 DNS 结果
   → 污染完全无效

③ redir-host
   老方案，已不推荐
```

**2026-12-01 的实测对比**：

```
real-ip 模式：
  chatgpt.com          → 69.171.227.37（污染，Facebook 段）
  speed.cloudflare.com → 空（解析失败）
  → TUN 下随机 5.0 秒超时，chatgpt 成功率 1/3

fake-ip 模式：
  chatgpt.com          → 198.18.0.7
  speed.cloudflare.com → 198.18.0.6
  → 各域名独立 IP，成功率提升到 2/3-8/10
```

**fake-ip 完整配置**（放在 profile 的 dns 段）：

```yaml
dns:
  enable: true
  use-hosts: true
  enhanced-mode: fake-ip
  fake-ip-range: 198.18.0.1/16
  fake-ip-filter:          # 这些域名不用 fake-ip，走真实解析
    - "*.lan"
    - "*.local"
    - "localhost.ptlogin2.qq.com"
    - "+.msftconnecttest.com"
    - "+.msftncsi.com"
    - "time.*.com"
    - "stun.*.*"
    - "+.qq.com"
    - "+.weixin.qq.com"
    - "+.baidu.com"
  nameserver:              # 国内域名用这些
    - tls://223.5.5.5
    - tls://223.6.6.6
    - tls://dot.pub
    - tls://1.12.12.12
    - tls://120.53.53.53
  fallback:                # 境外域名用这些
    - https://1.1.1.1/dns-query
    - https://8.8.8.8/dns-query
    - tls://8.8.4.4
  fallback-filter:
    geoip: true
    geoip-code: CN
    ipcidr:
      - 240.0.0.0/4
```

**fake-ip-filter 必须包含的项目**（否则会出奇怪问题）：
- `*.lan` / `*.local` —— 局域网设备发现
- `+.qq.com` / `+.weixin.qq.com` —— 微信语音/文件传输会挂
- `time.*.com` —— 系统时间同步
- `stun.*.*` —— 音视频通话

### 3.6 MTU：被忽视的隐形杀手

**症状**：小请求（HTML 头、TLS 握手）全部正常，但一传大文件就卡死或精确超时。

**原理**：MTU 超过链路能力时，路由器会回 ICMP "需要分片但设置了 DF"，或者直接静默丢弃大包。表现就是"能开网页看不了视频"。

**诊断命令**（Windows，`-f` = 不分片）：

```bash
ping -l 1472 -f 8.8.8.8    # 1472 + 28 = 1500，标准以太网 MTU
ping -l 1450 -f 8.8.8.8
ping -l 1200 -f 8.8.8.8
```

输出解读：
- "需要拆分数据包但已设置 DF" → **这个尺寸过不去**
- 正常回显 → 能过
- 部分丢包 → 临界区，不可靠

**2026-12-01 公共咖啡店实测**（双 NAT 环境）：

```
-l 1472 -f  → 192.168.1.1 回"需要拆分"，75% 丢包
-l 1450 -f  → 能过，但 25% 丢包（临界）
-l 1200 -f  → 0% 丢包（安全）
```

**结论：设 1280**（1280 是 IPv6 最小 MTU，最保守）。

**修改方法**（必须改 config.yaml，profile 里改会撞键）：

```bash
curl -X PATCH -H "Authorization: Bearer set-your-secret" \
  -H "Content-Type: application/json" \
  -d '{"tun":{"mtu":1280}}' http://127.0.0.1:9097/configs
```

**注意**：Verge 重启会丢这个设置（config.yaml 被重写），需要重设或重跑 reload.py。

### 3.7 TUN / 系统代理 / 显式代理 的取舍

| 方式 | 覆盖范围 | 性能 | 适用 |
|---|---|---|---|
| **TUN** | 所有流量（网卡层） | 中等（Windows 上 gvisor 栈有性能损失） | 需要全局接管、程序不认代理 |
| **系统代理** | 读 WinINET 的程序（浏览器、部分桌面应用） | 好 | 浏览器为主 |
| **显式代理** | 只有主动配了的程序 | 最好 | 命令行、调试 |

**最坑的状态：TUN 和系统代理同时关闭。**

此时浏览器读 WinINET → 系统代理关着 → **裸连**。只有写死 7897 的程序才能翻墙。
2026-11-26 晚高峰的"卡"就是这个原因，排查了两小时才在 `verge.yaml` 里找到 `enable_tun_mode: false`。

**推荐的组合**：

```
TUN: 开启（兜底，保证所有程序至少能用）
系统代理: 开启，指向 127.0.0.1:7897（让浏览器走快路径）
```

这样浏览器走系统代理（快），其他程序走 TUN（能用）。

**检查当前状态**：

```powershell
# 系统代理
(Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings").ProxyEnable
(Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings").ProxyServer

# TUN
Select-String -Path "$env:APPDATA\io.github.clash-verge-rev.clash-verge-rev\verge.yaml" -Pattern "enable_tun_mode"
```

**注册表里的代理地址可能是失效的**！2026-12-01 发现写着 `127.0.0.1:10793`，而那个端口根本没监听（真正的混合端口是 7897）。幸好 ProxyEnable=0 所以没造成故障，但一旦打开就是死路。

### 3.8 sniffer：什么时候需要

sniffer 从 TLS 握手的 ClientHello 里读 SNI 字段，还原出真实域名。

**需要它的场景**：
- 用 real-ip 模式，DNS 结果被污染
- 程序直连 IP（不走 DNS）

**不需要它的场景**：
- 已经用了 fake-ip（映射表已经能还原域名）
- 两者同时开可能冲突，尤其 MTU 小的时候 ClientHello 被分片，sniffer 解析失败

**判断方法**：如果 fake-ip 已经生效（各域名有不同的 198.18.x.x），sniffer 可以关掉减少变量。

---

## 4. 测速方法论

**口径错了，结论全废。** 这一章是历史教训的浓缩。

### 4.1 七个原则

**1. 文件至少 10MB**
5MB 太小，TCP 慢启动还没结束。实测同一节点：5MB 458KB/s vs 10MB 714-934KB/s。

**2. 切节点后必须预热**
切完第一个请求是冷启动，必然慢。先发一个请求丢掉，再开始计时。

**3. 取中位数，不取单次**
同一节点单次能测出 855KB/s，复测只剩 131-424KB/s。至少 3 次取中位。

**4. 双指标同时看**
延迟 + 带宽。只有延迟会选出"ping 好看但传不动"的节点，只有带宽会选出"788KB/s 但 8 秒延迟"的节点。

**5. 必须先验目标站点，再看性能**
chatgpt 不通的节点，带宽再高也是 0 分。硬门槛：chatgpt ≥1/2 通。

**6. 清除代理环境变量**
见 [5.8](#58-环境变量里的死端口让-25-个节点全部阵亡)。每次测试前：

```bash
unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY
```

**7. 区分"零干扰"和"切换式"**
见下。

### 4.2 零干扰测法（首选）

**原理**：`GET /proxies/{name}/delay` 只是让 mihomo 用该节点发一次探测请求，**不改变任何组的 now 值**，因此正在跑的连接不会断。

```python
# 核心调用
GET http://127.0.0.1:9097/proxies/{urlencoded_node_name}/delay
    ?timeout=6000
    &url={urlencoded_target_url}
```

**验证零干扰**（重要，每次改脚本后跑一次）：

```python
before = api(GROUP)["now"]
# ... 测几个节点 ...
after = api(GROUP)["now"]
assert before == after   # 必须相等
```

实测：连续测 3 个节点后，`AI 固定` 和 `AirportA AI` 的 now 均未变。

**能力边界**：
- ✅ 能测：可达性、延迟、成功率
- ❌ 不能测：真实带宽（探测只发一个小请求）

**为什么这个很重要**：2026-11-30 用户问"你的探测是不是会先把我的断开"。查 `/connections` 发现 **26 条 chatgpt 连接全部挂在 `AirportA AI` 组上**，而旧脚本逐个 `PUT` 切换——**扫 25 个节点就等于打断用户 25 次**。这本身就是"卡"的来源之一。

### 4.3 切换式测法（只在必须测带宽时用）

**必须用它的场景**：真实带宽、大文件传输能力。

**流程**：

```python
orig = api(GROUP)["now"]          # 1. 快照
for node in candidates:
    api(GROUP, "PUT", {"name": node})   # 2. 真实切换
    time.sleep(1.2)                      # 3. 等生效
    probe("https://chatgpt.com/")        # 4. 预热，丢弃结果
    measure_bandwidth(10MB)              # 5. 正式计时
api(GROUP, "PUT", {"name": orig})   # 6. 还原（包括提前 return 的分支）
```

**必须遵守的三条**：
1. **结束时一定还原**，包括异常退出路径（用 try/finally）
2. **测前确认 `AI 固定` 指向被测组**，否则测的是别的组的流量
3. **测之前告诉用户会断**，尤其在他正在用 ChatGPT 的时候

### 4.4 带宽口径的演进史（踩过的坑）

| 阶段 | 用的口径 | 结论 | 问题 |
|---|---|---|---|
| 早期 | 5MB | 458KB/s | 系统性低估（TCP 慢启动未完成） |
| 中期 | 10MB 单次 | 714-934KB/s | 单次噪声大 |
| 现在 | 10MB × 3 取中位 | 可靠 | 耗时约 30s |
| 并发验证 | 4×3MB 并发 | 1135KB/s | 能区分"单连接限速"和"总出口小" |

**并发测试的用途**：如果单路 300KB/s 但 4 路合计 1135KB/s，说明**总出口够，是单连接限速**（机场限制）；如果 4 路合计也只有 300KB/s，说明总带宽就这么大。

---

## 5. 踩坑全集（20 条）

按"坑 → 现象 → 误判 → 真因 → 修法"组织。**这一章是全文最有价值的部分。**

### 5.1 套餐到期伪装成"节点全挂"

**现象**：所有站点同时 000/20s，25 个节点 chatgpt 全挂。
**误判**：机场整体故障、TUN 坏了、DNS 坏了。逐个换节点，换了 25 个依然全挂。
**真因**：**套餐到期**。机场侧切断了境外转发，但节点本身仍在线。
**识别特征**：
```
① 所有站点同时挂（包括 google）
② 但 cloudflare 带宽测试在部分节点仍有 300-480KB/s
   ← 这个矛盾是关键：隧道通、出口断了
③ 续费后 reload.py 一次就全好
```
**教训**：看到"所有站点同时 000"就去查账户状态，别浪费时间换节点。

---

### 5.2 `fallback` 组不接受手动选节点

**现象**：给 `AirportB AI` 组手动切节点，切了 18 次全部无效，`now` 永远是 `JP-B1`。
**误判**：以为 API 调用失败、以为节点名不匹配。
**真因**：`fallback` 类型的组**不支持手动选择**。`PUT /proxies/{name}` 返回 **200**（不是报错！），但内核直接忽略。
**修法**：改 `type: select`。
**教训**：切换后必须**读回 `now` 确认**，不能只看 HTTP 状态码。

---

### 5.3 `url-test` 周期性覆盖手动选择

**现象**：手动固定节点，10 分钟后又跳走；"固定"从未真正成立。
**误判**：以为是自己记错、或者配置没保存。
**真因**：`url-test` 每隔 `interval`（当时是 600s）自动测延迟选最低，覆盖手动选择。
**更深一层**：`url-test` 用 `gstatic/generate_204`（3 字节）测，**只测延迟不测带宽**，永远选延迟最低的——而那往往是最差的节点。
**修法**：改 `type: select`，`interval` 不再生效。
**教训**：需要"固定"的组，用 `select`；需要"自动择优"的，必须配能测出真实质量的 URL。

---

### 5.4 TUN 和系统代理同时关闭 → 浏览器裸连

**现象**：晚高峰用户说"卡"，但各节点测起来还行。
**误判**：以为机场限速。
**真因**：
```
tun.enable = False（PATCH /configs 查到）
ProxyEnable = 0（注册表）
verge.yaml: enable_tun_mode: false
→ 浏览器读 WinINET → 系统代理关着 → 裸连
→ 只有写死 7897 的程序才翻墙
```
**修法**：
```bash
PATCH /configs {"tun":{"enable":true}}
# 并把 verge.yaml 的 enable_tun_mode 改为 true（持久化，原为 false）
```
**判断方法**：浏览器全挂但 `curl -x 7897` 正常 → 一定是这个原因。

---

### 5.5 TLS：隧道通了但握手失败

**现象**：google/youtube/github 全 000，用户看到 `ERR_SSL_PROTOCOL_ERROR`。
**误判**：本机证书问题、系统时间不对、curl 版本问题。
**真因**：`curl -sv` 显示：
```
CONNECT tunnel established, response 200        ← 隧道通了
schannel: next InitializeSecurityContext failed: SEC_E_INVALID_TOKEN (0x80090308)
```
即**节点在 TLS 层注入非法记录**（SNI 过滤）。

**两种表现要分清**：
```
SEC_E_INVALID_TOKEN        → 节点主动干扰（注入非法 TLS 记录）
failed to receive handshake → 握手包没回应（链路丢包 or 目标侧阻断）
```
**2026-12-01 补充**：`api.openai.com` / `auth.openai.com` 在多个节点上都是第二种表现——隧道 200、握手无响应。而 chatgpt.com 正常。这是**针对特定域名的定向阻断**，不是节点整体坏。

**修法**：换节点。AirportB 18/18 节点对 chatgpt 全部如此，所以AirportB只能做视频/下载，不能做 AI 链。

---

### 5.6 DNS 只配国内 DoT，境外域名集体趴窝

**现象**：精确 5.0 秒超时，时好时坏；大文件经常传一半断。
**误判**：节点限速、WiFi 丢包（部分正确，但不是主因）。
**真因**：profile 的 dns 只有国内 DoT（223.5.5.5 等），没有 fallback：
```
chatgpt.com          → 69.171.227.37（Facebook 段，污染）
speed.cloudflare.com → 空（直接解析失败）
```
**关键细节**：`nslookup` 输出里第一个 Address 是 **DNS 服务器地址**（198.18.0.2，TUN 自身），不是解析结果。我第一次误读成"所有域名都解析到 198.18.0.2"，差点走错方向。

**修法**：改 fake-ip + 境外 fallback（见 [3.5](#35-dns-三种模式与污染)）。

**验证**：
```bash
nslookup chatgpt.com
# 期望：198.18.x.y（fake-ip），且不同域名拿到不同 IP
nslookup speed.cloudflare.com
# 期望：198.18.x.z（不再为空）
```

---

### 5.7 MTU 陷阱：双 NAT 下的隐形杀手

**现象**：能开网页，视频/下载卡死；`curl` 精确 5.0 或 10.0 秒失败。
**误判**：节点带宽不够、DNS 问题。
**真因**：公共咖啡店公共 WiFi 是**双 NAT**（本地 192.168.1.1 → 上游 192.168.1.1），实际 MTU 远小于 1500。而 TUN 用默认 9000。

**诊断**：
```bash
ping -l 1472 -f 8.8.8.8    # 75% 丢包，回"需要拆分"
ping -l 1450 -f 8.8.8.8    # 25% 丢包（临界）
ping -l 1200 -f 8.8.8.8    # 0% 丢包
```
**修法**：`PATCH /configs {"tun":{"mtu":1280}}`
**效果**：`ping -l 1400 -f` 从 25% 丢包 → **0% 丢包**

**同样的症状，不同的位置**：丢包也可能发生在节点出口（本地网关 0%，但经节点到 1.1.1.1 丢 15%）。这种情况压 MTU 没用，只能换节点或换网络。

**区分方法**：
```
ping 本地网关  0% 丢包 + ping 经节点 5-15% 丢包 → 节点侧问题
ping 本地网关  也丢包                          → 本地 WiFi 问题
ping 大包丢、小包不丢                          → MTU
```

---

### 5.8 环境变量里的死端口，让 25 个节点全部阵亡

**现象**：测试脚本报"25 节点全 000，0/25 可用"。
**误判**：**我一度判断成机场全挂**，准备让用户去查套餐。
**真因**：命令环境里有 harness 注入的 `https_proxy=http://127.0.0.1:35195`（死端口）。curl 不加 `-x` 时用它 → 握手失败 → 所有节点看起来都死了。

**证据**：清空代理环境变量后，**23/25 节点立即恢复**。

**修法**：每次测试前
```bash
unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY
```

**扩展**：同一个坑还有 `10818` 变体——进程环境里 `http_proxy` 和 `HTTP_PROXY` 同时存在（大小写各一份，指向 10818），导致 PowerShell 复制环境字典时报"已添加项…关键字重复"直接失败。解法：
```powershell
[System.Environment]::SetEnvironmentVariable('http_proxy',$null)
```

---

### 5.9 `curl -o /dev/null` 在 Windows 上返回 rc=23

**现象**：所有测速静默为 0 KB/s，没有任何报错。
**真因**：Windows 的 `NUL` 设备与 `/dev/null` 语义不同，`curl -o /dev/null` 写入失败返回 rc=23（write error），但 `-w` 仍输出 0。
**修法**：Python 里用 `os.devnull`，shell 里用 `NUL` 或 `-o nul`。

---

### 5.10 测速时流量还走在别的组

**现象**：测"AirportB"节点，得到一堆数字，但结论完全不对。
**真因**：脚本只切了 sub-group（`AirportB AI`），但 `AI 固定` 还指向 `AirportA AI`，所以**实际流量根本没走被测组**。
**后果**：历史上所有"AirportB实测"数字其实是 AirportA 节点的，**历史对比数据全部不可信**。
**修法**：测前先 `switch(GROUP_MAIN, group)`，把 `AI 固定` 切到被测组。

---

### 5.11 API 返回 204 无 body，被当成"失败"

**现象**：`PUT /proxies/{name}` 明明生效了，脚本却打印"固定失败"。
**真因**：旧 `api()` 无条件 `json.loads(response)`，204 返回空 body → `JSONDecodeError` → 返回 False。
**修法**：空 body 返回 `{}`。
**教训**：切换节点这类操作，**以读回 `now` 为准**，不以返回值为准。

---

### 5.12 格式串占位符数量不匹配

**现象**：成功的 chatgpt 测试全被打成 `ERR`。
**真因**：`-w` 格式串有 3 个占位符，解析代码按 2 个字段判断，第 3 个字段混进状态码。
**教训**：测速脚本改完格式串，先跑单节点看输出，别直接批量跑。

---

### 5.13 常驻进程被会话清理

**现象**：`pythonw` / 计划任务 / WMI 启动的 autopilot，每次在下一条命令查询前就消失，日志时间戳正好停在上一次工具调用结束的时刻。
**真因**：Windows Job Object 会在会话结束时清理子进程。
**试过 4 种方式全部失败**：
```
pythonw.exe                → 被杀
Start-Process              → 被杀
Register-ScheduledTask     → 拒绝访问
WMI Win32_Process.Create   → 被杀
```
**唯一可行**：**用户手动双击 .cmd**，或放进启动文件夹。

**另一个坑**：`pythonw.exe` 下 `sys.stdout is None`，`print()` 会 AttributeError 直接搞死进程。守护脚本里必须：
```python
if sys.stdout is not None:
    print(...)
```
**结论**：常驻守护一律用 `python.exe` + 隐藏窗口，不用 `pythonw`。

---

### 5.14 健康检查 URL 选错的连锁反应

**现象**：`AI 固定` 的 fallback 判定错乱——把"全 FAIL 的AirportB"判为可用，把"实测 2.2s 的 AirportA"判为不可用，自动选中AirportB → AI 链直接断。
**真因**：健康检查 URL 的语义与实际可用性脱节。
**试错记录**：
```
gstatic/generate_204        → 到处"可用"，测不出 AI 可用性
chatgpt/cdn-cgi/trace       → CF 返回非 2xx，造成全线误判（已回滚）
backend-api/models          → 401 但被判可达，且对新加坡节点能正确判 FAIL ✅
```
**教训**：401 是好信号（说明服务在），403 挑战页才是陷阱。

---

### 5.15 fake-ip 与 sniffer 冲突

**现象**：开了 sniffer 后，TUN 下大流量依然失败，小请求忽好忽坏。
**真因**：fake-ip 已经有完整的 IP↔域名映射表，sniffer 再去解析 ClientHello 纯属多余；而 MTU 小时 ClientHello 会被分片，sniffer 解析失败率更高。
**结论**：**二选一**。用 fake-ip 就够，sniffer 可以关。

---

### 5.16 `Merge.yaml` 改了等于白改

**现象**：在 Clash Verge 的 Merge 模板里加了 `tun.mtu` 和 `sniffer`，reload 后 `/configs` 显示仍然是 `None`。
**真因**：`reload.py` 只读 `config.yaml` + `profiles/profile.yaml`，**完全不读 Merge.yaml**。
**教训**：改之前先看工具读的是哪个文件。

---

### 5.17 重复的 YAML 键让 reload 直接 400

**现象**：在 profile 里加 `tun:` 段后，`reload.py` 报"连不上内核：Bad Request"。
**真因**：`reload.py` 是 `config.yaml + profile` **简单字符串拼接**。两边都有 `tun:` 键 → 合并后的 YAML 有重复键 → mihomo 拒绝解析 → 400。
**修法**：配置只能放在一处（`config.yaml`）。
**代价**：`config.yaml` 由 Verge 生成，**Verge 重启会丢 MTU/sniffer**，需要重设。

---

### 5.18 误读 nslookup 输出

**现象**：看到所有域名都解析到 `198.18.0.2`，判断成"fake-ip 池配错了，所有域名共用一个 IP"。
**真因**：`nslookup` 输出里**第一个 Address 是 DNS 服务器地址**，第二个才是解析结果。198.18.0.2 是 TUN 网关，不是解析结果。
**教训**：解析异常时，先确认读的是哪一行。

---

### 5.19 延迟榜选节点，选到一堆死节点

**现象**：按延迟排序选前几名，结果 AI 链频繁挂。
**实测证据**（2026-12-01 全组扫描）：
```
JP-01 JP-02 JP-03 JP-07 JP-08 JP-10   对 gstatic 63-144ms（全优）
                                    对 chatgpt 全部失败或 504
SG-03    178-202ms（榜首）    chatgpt 0/3 全挂
DE-01      1576ms（最差）       实际可用
```
**教训**：延迟榜只能用来排除"彻底不通"的，不能用来选"最好的"。必须用目标域名实测。

---

### 5.20 用户说"不要频繁切换"

**背景**：用户连续多天反馈"卡"，于是每次都用"扫描 + 换节点"应对。
**问题**：
```
① 用户正在用 ChatGPT（26 条活跃连接）
② 扫描需要逐个切换节点
③ 每切一次，26 条连接全部重连
④ 25 个节点 = 25 次打断
→ 用户体感的"卡"，有一半是排查动作本身造成的
```
**教训**：
1. 优先用**零干扰测法**
2. 必须切换时，先看 `/connections` 有几个活跃连接，告诉用户会断
3. 用户明确要求"固定一个"时，就固定，不要再扫
4. 扫描完一定要还原到用户原来的节点

---

## 6. 标准作业流程 SOP

### 6.1 日常体检（约 30 秒，零干扰）

```bash
cd ~/WorkBuddy/example-project/codex-watch
python noint_check.py --ai
```

输出示例：
```
主链: AirportA AI -> US-01
当前节点 US-01   818ms
主链未变: 是 ✓
```

判断：
- <1000ms → 健康
- 1000-2000ms → 可用但偏慢
- 连续失败 → 进 6.2

### 6.2 用户说"卡"（10 分钟流程）

```
第 1 步：确认现象（30 秒）
  ├─ 完全打不开？        → 6.3 全断流程
  ├─ 能开但慢？          → 第 2 步
  └─ 时好时坏？          → 第 2 步（重点查丢包）

第 2 步：一条命令分延迟/带宽（1 分钟）
  curl -w "dns/tcp/tls/首包/总"
  ├─ tls 大     → 延迟问题 → 换近节点
  ├─ 总-首包 大 → 带宽问题 → 测带宽、换大带宽节点
  └─ dns 大     → DNS 问题 → 查 fake-ip

第 3 步：确认本地没问题（1 分钟）
  ping 网关（物理网卡）   → 延迟/丢包
  netsh wlan show interfaces → 信号/协商速率
  下载国内文件（清华镜像） → 真实带宽
  ├─ 本地就差 → 换 WiFi/AP，别动节点
  └─ 本地好   → 进第 4 步

第 4 步：零干扰扫节点（2 分钟）
  python noint_check.py --all
  看 chatgpt 列，选成功率高的

第 5 步：如果候选都不行（3 分钟）
  ├─ 检查 ping 大包 → MTU
  ├─ 检查 nslookup → DNS
  └─ 检查活跃连接数 → 是否自己测太猛把节点打限速

第 6 步：切换并验收（必经）
  切完必须验证：chatgpt 200 + models 200 + 带宽
```

### 6.3 全断流程（20 分钟）

```
① 看是哪种全断
   ├─ 所有站点含 google 全 000
   │   └─ 但带宽测试还有速度 → 套餐到期 → 去续费（别换节点！）
   │   └─ 带宽也 0         → 进 ②
   └─ 只有部分站点挂
       └─ 看是不是 DNS/MTU/定向阻断

② 区分 TUN 层 vs 代理层
   curl -x 127.0.0.1:7897 https://gstatic.com/generate_204
   ├─ -x 正常、TUN 全挂  → TUN 层坏了 → reload.py
   └─ 两边都挂          → 进 ③

③ 区分本地 vs 节点
   ping 物理网关 + 下载国内文件
   ├─ 本地就挂 → 换网络
   └─ 本地正常 → 节点/机场问题

④ TUN 层修复
   python reload.py
   # reload 会把组指向重置为列表第一个，必须重新固定节点

⑤ 仍不通 → 查 verge.yaml
   enable_tun_mode / enable_system_proxy
```

### 6.4 换网络后必做（重要）

**换了 WiFi / 换了地方，MTU 和 DNS 必须重验**，不能沿用上一个环境的参数。

```
① 记录新环境
   netsh wlan show interfaces        → SSID、频段、RSSI、协商速率
   物理网关延迟/丢包

② 重测 MTU
   ping -l 1472 -f 8.8.8.8
   ping -l 1450 -f 8.8.8.8
   ping -l 1200 -f 8.8.8.8
   → 取能 0% 丢包的最大值 - 28，作为 TUN MTU
   → 双 NAT 环境（上游还有一层内网 IP）直接给 1280

③ 重测 DNS
   nslookup chatgpt.com
   → 如果是污染 IP（Facebook/Twitter 段）或空 → 确认 fake-ip 生效

④ 重测节点
   同一个节点在不同环境表现差异极大，**必须当日实测**
   python noint_check.py --all

⑤ 检查系统代理
   ProxyEnable 是否为 1，ProxyServer 是否为 127.0.0.1:7897
```

**历史验证**：5 个环境，同一个节点（US-01）的表现：

| 环境 | 本地带宽 | 节点带宽 | chatgpt |
|---|---|---|---|
| 图书馆 2.4G | 537-766KB/s | 510KB/s | 4.1s |
| 手机热点 | 1769KB/s | 785KB/s | 6-7.9s |
| 家宽 | 3119KB/s | 615KB/s | 2.2s |
| 公共咖啡店 | 2152KB/s（国内） | 200-2454KB/s（波动） | 1/3 成功 |

### 6.5 选节点决策树

```
开始
 │
 ├─ 目标是什么？
 │   ├─ ChatGPT / Codex（交互式）
 │   │   └─ 硬门槛：chatgpt ≥1/2 通
 │   │       ├─ 过了 → 按「延迟」排序，取最低
 │   │       │         但带宽必须 >300KB/s
 │   │       └─ 没过 → 换下一个，别管带宽多高
 │   │
 │   └─ 视频 / 下载（吞吐式）
 │       └─ 硬门槛：目标站点 ≥2/3 通
 │           └─ 过了 → 按「带宽中位数」排序
 │
 ├─ 通用排除项（不要选）
 │   ├─ 名字含「下载专用」「剩余流量」「过期」「官网」「套餐」
 │   ├─ 倍率高的（x2 消耗流量翻倍，除非确实快很多）
 │   └─ 同 IP 段的多个名字（HostA/HostA 段被多个节点共用，
 │       看起来是 3 个备选，实际是同一个落地）
 │
 └─ 最终确认（必经）
     ├─ chatgpt 200（真实 GET，不是探测接口）
     ├─ models 接口 200（Codex 用）
     └─ 10MB 带宽 ×2 次
```

---

## 7. 配置详解

### 7.1 文件关系图

```
verge.yaml                        ← Verge GUI 的设置
  ├─ enable_tun_mode: true           (TUN 开关)
  ├─ enable_system_proxy: true       (系统代理开关)
  ├─ enable_auto_launch: true        (开机自启)
  └─ tun_tray_icon: false
        │
        ▼ Verge 启动时读取并生成
config.yaml                       ← 运行时配置（Verge 生成，会被覆盖）
  ├─ mixed-port: 7897
  ├─ external-controller: 127.0.0.1:9097
  ├─ tun: {enable, stack, mtu, dns-hijack}
  └─ sniffer: {enable, sniff}
        │
        ▼ reload.py 拼接
runtime-merged.yaml               ← config.yaml + profile
        │
        ▼ PUT /configs?force=true
      内核
        ▲
        │
profiles/profile.yaml            ← 主 profile（订阅 + 自定义）
  ├─ hosts
  ├─ dns: {fake-ip, nameserver, fallback}
  ├─ proxies: [25+ 节点]
  ├─ proxy-groups: [AI 固定, AirportA AI, AirportB AI, 手动选择]
  └─ rules: [1200+ 条]
```

### 7.2 三个不能碰的地方

**① 不能只在 `Merge.yaml` 里改配置**
`reload.py` 不读它。改了等于白改。

**② 不能在 profile 里写 `tun:` 或 `sniffer:`**
会和 `config.yaml` 的键重复，拼接后 YAML 非法，`PUT /configs` 返回 400。
**正确做法**：只改 `config.yaml`。

**③ 不能假设 `config.yaml` 的改动会持久**
它是 Verge 生成的。Verge 重启后，`mtu` 和 `sniffer` 会丢，需要重新 PATCH 或重跑 reload.py。

**唯一持久的配置**：`profiles/profile.yaml` 里的 `dns` 段（reload 会带上）。

### 7.3 当前关键配置

**profile dns 段**（持久）：
```yaml
dns:
  enable: true
  use-hosts: true
  enhanced-mode: fake-ip
  fake-ip-range: 198.18.0.1/16
  fake-ip-filter: [...]
  nameserver: [tls://223.5.5.5, ...]
  fallback: [https://1.1.1.1/dns-query, https://8.8.8.8/dns-query, tls://8.8.4.4]
  fallback-filter: {geoip: true, geoip-code: CN, ipcidr: [240.0.0.0/4]}
```

**config.yaml tun 段**（临时，会丢）：
```yaml
tun:
  enable: true
  stack: mixed
  auto-route: true
  strict-route: false
  auto-detect-interface: true
  dns-hijack: [any:53]
  mtu: 1280        # ← 公共咖啡店双 NAT 专用，换网络要重测
```

**组配置**：
```yaml
- name: AI 固定
  type: select
  proxies: [AirportA AI, AirportB AI, DIRECT]

- name: AirportA AI
  type: select
  proxies: [25 个节点]

- name: AirportB AI
  type: select
  proxies: [18 个节点]
```

**规则示例**：
```yaml
- DOMAIN-SUFFIX,openai.com,AI 固定
- DOMAIN-SUFFIX,openai.org,AI 固定
```

### 7.4 备份与回滚

**改动前必须备份**，命名带时间戳和原因：

```
profile.yaml.bak-20261121-1137-urltest-to-select
profile.yaml.bak-20261126-1605-provider-b-to-select
profile.yaml.bak-20261201-1511-before-fakeip
Merge.yaml.bak-20261201-1511
```

**回滚**：
```bash
cp profiles/profile.yaml.bak-20261201-1511-before-fakeip profiles/profile.yaml
python reload.py
```

---

## 8. 脚本手册

### 8.1 清单

| 脚本 | 用途 | 会断连接 | 推荐度 |
|---|---|---|---|
| `noint_check.py` | **零干扰体检**（首选） | ❌ 不会 | ⭐⭐⭐⭐⭐ |
| `reload.py` | 热载配置，不断连接 | ❌ 不会 | ⭐⭐⭐⭐⭐ |
| `probe_strict.py` | 严格测速（中位数+三站点门槛） | ✅ 会 | ⭐⭐⭐⭐ |
| `lib_check.py` | 完整链路体检 | ✅ 会 | ⭐⭐⭐ |
| `probe_wide.py` | 宽口径测速（会高估） | ✅ 会 | ⭐⭐ |
| `probe_ai.py` | 按 chatgpt 后端可用性筛节点 | ✅ 会 | ⭐⭐⭐ |
| `probe_quality.py` | AI 节点质量评分 | ✅ 会 | ⭐⭐⭐ |
| `probe_ip.py` | 查出口 IP 纯净度 | ❌ 不会 | ⭐⭐⭐ |
| `snapshot_nodes.py` | 给每个节点开独立端口实测 | ❌ 不会 | ⭐⭐⭐ |
| `autopilot.py` | 自动救援守护 | — | 当前未启用 |
| `bench_e2e.py` | Codex 端到端对比 | ✅ 会 | ⭐⭐ |

### 8.2 `noint_check.py`（核心工具）

```bash
python noint_check.py          # 只查当前节点（最快）
python noint_check.py --ai     # 用 chatgpt 域名测（推荐）
python noint_check.py --all    # 扫全组，仍不切换
python noint_check.py --bw     # 加测带宽（走当前节点，约 10s）
```

**原理**：`GET /proxies/{name}/delay`，只拨测不改 selector。

**优势**：
- 用户正在用 ChatGPT 时可以安全执行
- 测完自动校验主链未变
- 不会打断任何连接

**局限**：测不出真实带宽。

### 8.3 `reload.py`

```bash
python reload.py
```

**作用**：`config.yaml` + `profiles/profile.yaml` → 拼接 → `PUT /configs?force=true` → 热载。

**特点**：
- 不断连接（port 不变）
- 会把组的指向重置为列表第一个，**reload 后需重新固定节点**
- 不读 `Merge.yaml`

**注意**：如果 profile 里出现 `config.yaml` 已有的顶层键（如 `tun`、`sniffer`），会 400。

### 8.4 已停用：`autopilot.py`

**为什么停用**：
1. 用户明确说"不需要自动救援"
2. 常驻进程会被会话清理，只能靠用户双击启动
3. 自动切换会在用户不知情时打断连接

**如果要重新启用**：
- 阈值：轻探测 3.5s / 带宽 300KB/s / chatgpt 8s
- 连续 2 次异常 + 冷却 10 分钟才动手
- 动手前先量本地带宽，<600KB/s 直接放弃（本地瓶颈换节点无用）
- DS 只做最后的人话解释，不参与决策

**当前自启状态**：已确认干净（无计划任务、无启动项、无注册表项）。

---

## 9. 节点实测数据库

**重要警告**：机场节点质量**按小时变化**，下表只反映测量时刻的状态，不能当永久结论。用前必须当日实测。

### 9.1 AirportA（主用机场）

| 日期 | 环境 | 节点 | 带宽 | chatgpt | 备注 |
|---|---|---|---|---|---|
| 11-21 | 图书馆 2.4G | JP-07 | 376KB/s | 2.90s | 当时最优 |
| 11-21 | 图书馆 2.4G | SG-03 | 637KB/s | **0/3 全挂** | 带宽最高但 AI 不可用 |
| 11-21 | 图书馆 2.4G | TW-01 | 381KB/s | 3.74s | github 14.3s |
| 11-25 | 手机热点 | JP-07 | 785KB/s | 2.2s | → 7 分钟后掉到 214KB/s |
| 11-25 | 手机热点 | DE-01 | **1050KB/s** | 2.9-4.5s | 当晚最优 |
| 11-25 | 手机热点 | KR-01 | 165KB/s | 9.9s | 差 |
| 11-26 | 家宽 | US-02 | 615KB/s | 2.2s | 当日最快 |
| 11-26 | 家宽 | TW-01 | 337KB/s | 1.98s avg(4/4) | 延迟最好 |
| 11-26 | 家宽 | JP-01 | — | 1/5 | 不稳定，弃用 |
| 11-29 | 家宽 | CA-01 | 916KB/s（稳） | 1.8-2.3s | 当日最优 |
| 11-29 | 家宽 | AU-01 | 1113KB/s（最高） | 2/3 | 有失败 |
| 11-29 | 家宽 | JP-03 | 942KB/s | 8.03s | 带宽好但太慢 |
| 11-29 | 家宽 | US-02 | 452KB/s | **0/2** | 延迟好带宽差 |
| 11-30 | 手机热点 | JP-02 | 1174KB/s（首轮） | — | 复测直接失败 |
| 11-30 | 手机热点 | FR-01 | 997→326KB/s | — | 波动巨大 |
| 12-01 | 公共咖啡店 | US-01 | 420KB/s | 8/10 成功 | **当前固定** |
| 12-01 | 公共咖啡店 | US-02 | 748KB/s | 5/10 | |
| 12-01 | 公共咖啡店 | TW-01 | 2156KB/s（一次） | 5/10 | 快但成功率低 |
| 12-01 | 公共咖啡店 | KR-01 | — | 2/10 | 探测好实际差 |
| 12-01 | 公共咖啡店 | 日本全系 | — | **全挂** | 7 个节点对 chatgpt 全部失败 |

### 9.2 AirportB（备用机场）

| 日期 | 状态 | 说明 |
|---|---|---|
| 11-21 | 可用 | 台湾 TW-B1 580KB/s，chatgpt 5.7s |
| 11-25 | 全线不稳 | JP-B1 单次 1.2s，连测 13.8/11.0/4.4s |
| 11-26 16:10 | 可用 | 美国 US-B0 500-1000KB/s，出口 192.0.2.24 |
| 11-26 16:25 | **全灭** | 连 google/github 都 000 |
| 11-26 21:26 | 恢复 | 美国 US-B0 1310KB/s（带宽是 AirportA 的 3-4 倍） |
| 11-26 | **chatgpt 永远不可用** | 18/18 节点全是 TLS/SNI 干扰 |

**结论**：AirportB做视频/下载落地，AirportA 做 AI 链。**两家分工，不要混用。**

### 9.3 出口 IP 重合现象

```
UA-01 / DE-01 / CA-01
→ 出口 IP 相同：HostA, AS64496 HostA
→ proxy=true, hosting=true
→ 三个名字背后是同一台落地，只是入口线路不同
→ claude.ai 走它会返回 403 挑战
```

**教训**：看起来是 3 个备选，实际是 1 个。选节点时要查出口 IP。

---

## 10. 已知限制

### 10.1 环境类

| 限制 | 影响 | 能否解决 |
|---|---|---|
| 机场节点质量按小时波动 | 上午好用下午挂，无长期稳定解 | ❌ 只能当日实测 |
| AirportB对 chatgpt 全线 TLS 干扰 | AI 链无法使用 | ❌ 机场侧问题 |
| 公共咖啡店类公共 WiFi 双 NAT | MTU 被迫压到 1280，损失吞吐 | ❌ 换网络才行 |
| 公共 WiFi 国际链路丢包 5-15% | 成功率 1/3-2/3，大文件会断 | ❌ 换有线/热点 |
| 手机热点流量限制 | 高速流量用完降速 | ❌ 看套餐 |

### 10.2 配置类

| 限制 | 说明 | 缓解 |
|---|---|---|
| `config.yaml` 的 mtu/sniffer 不持久 | Verge 重启会丢 | 重启后重跑 reload.py 或 PATCH |
| 控制器密码默认 | `set-your-secret` | 未改（本地监听，风险低） |
| TUN 栈在 Windows 上性能损失 | 200-500KB/s vs 显式代理 2.4MB/s | 让浏览器走系统代理 |
| 5 并发请求瞬间失败 | 疑似机场限制并发数 | 串行测试 |

### 10.3 方法论类

| 限制 | 说明 |
|---|---|
| 探测接口测不出真实带宽 | 只能真实切换 + 10MB 下载 |
| 延迟榜不能用来选节点 | 必须用目标域名实测 |
| 单次测量不可信 | 至少 3 次取中位 |
| 历史数据会过期 | 节点质量按小时变 |

---

## 11. 速查卡

### 11.1 最重要的三条命令

```bash
# ① 零干扰体检
python noint_check.py --ai

# ② 分解延迟和带宽
curl -s -o /dev/null -x http://127.0.0.1:7897 -w "dns=%{time_namelookup} tcp=%{time_connect} tls=%{time_appconnect} 首包=%{time_starttransfer} 总=%{time_total}\n" https://chatgpt.com/

# ③ 测 MTU
ping -l 1472 -f 8.8.8.8
```

### 11.2 五种故障一句话识别

```
所有站点全挂 + 带宽还有速度     → 套餐到期
精确 5 秒超时 + 时好时坏        → DNS 污染
精确 10 秒 / 大文件卡死          → MTU 不足
浏览器全挂 + curl -x 正常        → TUN 和系统代理都关了
换节点无效 + PUT 返回 200        → 组类型是 fallback
```

### 11.3 测速铁律

```
① 至少 10MB         ② 先预热
③ 取中位数          ④ 双指标
⑤ 先验目标站点      ⑥ 清代理环境变量
⑦ 零干扰优先
```

### 11.4 改配置铁律

```
① 改前备份
② 只改 config.yaml（不碰 Merge、不在 profile 写 tun/sniffer）
③ 改完 reload.py
④ reload 后重新固定节点
⑤ Verge 重启后重设 mtu
```

### 11.5 不要做的事

```
❌ 用 gstatic 延迟榜选 AI 节点
❌ 在用户用着 ChatGPT 时逐个切节点测速
❌ 看到"全挂"就换节点（先查套餐）
❌ 相信探测接口的"成功"
❌ 在 Merge.yaml 里改配置
❌ 单次测速就下结论
❌ 用 pythonw 跑守护进程
```

---

## 附录 A：常用 API

```bash
SEC="set-your-secret"
BASE="http://127.0.0.1:9097"

# 版本
curl -s -H "Authorization: Bearer $SEC" $BASE/version

# 当前配置
curl -s -H "Authorization: Bearer $SEC" $BASE/configs

# 所有代理与组
curl -s -H "Authorization: Bearer $SEC" $BASE/proxies

# 单个组（看 now / type / all）
curl -s -H "Authorization: Bearer $SEC" "$BASE/proxies/AI%20%E5%9B%BA%E5%AE%9A"

# 切换节点
curl -X PUT -H "Authorization: Bearer $SEC" -H "Content-Type: application/json" \
  -d '{"name":"节点名"}' "$BASE/proxies/AirportA%20AI"

# 零干扰测延迟
curl -s -H "Authorization: Bearer $SEC" \
  "$BASE/proxies/节点名/delay?timeout=5000&url=https%3A%2F%2Fchatgpt.com%2F"

# 改 TUN 参数
curl -X PATCH -H "Authorization: Bearer $SEC" -H "Content-Type: application/json" \
  -d '{"tun":{"mtu":1280}}' $BASE/configs

# 活跃连接
curl -s -H "Authorization: Bearer $SEC" $BASE/connections

# 热载配置（payload 方式，因 SAFE_PATHS 限制不能传 path）
# 见 reload.py
```

## 附录 B：环境清单（截至 2026-12-01）

```
系统      Windows 11
内核      mihomo v1.19.33 (meta)
GUI       Clash Verge Rev
网卡      示例 Wi-Fi 6 网卡
工作目录  /path/to/user\projects\codex-watch
Codex     本地命令行客户端
认证       本机凭据存储
```

---

**文档版本**：2026-12-01 22:00
**覆盖范围**：2026-11-21 ~ 2026-12-01，5 个网络环境，约 20 次完整排查
**数据来源**：全部为实测记录，非推测

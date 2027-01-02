# AKsignal V2.1.1 本地 Web 服务

状态：Active（2026-12-29 起，V2.1.1 每日生产零 Git 变更）。固定地址：<http://localhost:8765/>

V2.1 把 AKsignal 的展示面从“每天重建 `dashboards/index.html`”改为常驻只读本地 Web 服务。三个系统各司其职，互不接管：

| 角色 | 负责 | 不负责 |
|---|---|---|
| **DSH 调度** | ETF 观察池数据生产触发。五条 active 投递任务：上海时间周一至周五 20:30、21:05、21:35、22:30，周二至周六 08:40；有效窗口内每次真实投递只运行当前托管版本的 scheduler 单次 poll，交易日及执行条件交由 scheduler 判断 | 不启动、重启或监督 Web 进程；不渲染页面；不决定产品定义 |
| **svc** | 服务生命周期：`up` / `down` / `restart` / `enable` / `disable` / `logs` / 端口健康 | 不采集数据，不生成研究产品，不改 Registry |
| **AKsignal Web** | 只读展示 Registry 定义、派生新鲜度与当前产物；提供 JSON API | 不调度、不采集、不写数据资产、不切换版本指针、不执行命令 |
| **AKsignal 数据资产 / 研究产品** | 采集、清洗、验收、版本、Manifest 与产物 | 不因网页请求而改变任何事实 |

## 一次请求的链路

```text
浏览器 → http://localhost:8765/
         → src.webapp.catalog.build_snapshot()
             → src.research.product_registry.load_registry()      # 稳定定义，唯一真源
             → src.research.product_registry.evaluate_products()  # 从真实证据派生新鲜度
         → src.webapp.render.render_catalog()                     # 服务端渲染 HTML
```

没有缓存，也没有落盘：**每次请求**重新读取 Registry 与当前产物指针。DSH 发布把 `latest`
切到新版本后，下一次刷新页面即可看到新数据日与新鲜度，不需要静态首页，
不需要重启服务，也没有需要同步的首页文件。

## 路由

| 路径 | 说明 |
|---|---|
| `GET /` | 研究产品目录，服务端按请求实时渲染 |
| `GET /api/health` | 健康检查：`ok`、版本、`expected_as_of`、产品计数 |
| `GET /api/products` | 全部产品的稳定定义 + 当前新鲜度（JSON） |
| `GET /api/products/<id>` | 单产品：generation、数据依赖、算子依赖、freshness 定义 |
| `GET /api/products/etf-volume-watch/progress` | 观察池只读进度投影：目标日、正式数据日、新浪抽查、下次检查/待人工处理 |
| `GET /products/<id>/` | 当前已解析的 Registry 产物（HTML） |
| `GET /products/<id>/<path>` | 该产物同目录内的附属文件（如 `audit.html`、CSV、PNG） |

未登记产品或文件返回 404；除 `GET` / `HEAD` 外返回 405。API 响应带 `api_contract: "v1"`。
ETF 观察池的目录卡片另显示一行只读进度（正式数据日 · 目标日 · 新浪抽查 · 下一次
检查或待人工处理），数据来自已有的 daily/scheduler JSON 回执，不在请求时采集或写盘。
V2.2.1 候选中，错过 20:30 且从未执行的目标显示 `WAITING_FIRST` 和下一候选槽位；
所有晚间槽位错过后仍可显示次自然日 08:40。当前 10 分钟窗口尚有效时不会提前提示人工处理。
仅在窗口耗尽或已有阻断状态时提示“待人工处理”；已有失败继续展示重试冷却与检查时间。
2026-12-31 用 `schedule_list` 只读核实，五条 DSH 任务已 active，均从 `current.json` 动态读取托管 SHA；
启用 V2.2.1 无需调整这些任务。当前托管 runtime 仍为 2.2.0（`adefbeef`），错过 20:30
后后续槽位仍无法首次补跑；V2.2.1 等待另行授权切换托管 runtime。候选时间由代码计算，
不保证实际投递，本次只读核验也未验证 live delivery；页面不会发起补跑。
非交易日不生产，迟到/窗口外不运行，不在任意唤醒时补跑，全槽位错过仍需人工。

## 运行与检查

```bash
svc status                      # aksignal 一行：agent / enabled / running / 8765 / 200
svc restart aksignal            # 改动 src/webapp 代码后重启
svc down aksignal && svc up aksignal   # 重新生成 plist 后重载 launchd 定义
svc logs aksignal -f            # 访问日志与错误
svc down aksignal               # 仅本次停止
svc up aksignal                 # 重新启动
svc disable aksignal            # 停止并禁止登录自启

curl -s http://localhost:8765/api/health
make web-check                  # 等价于 .venv/bin/python -m src.webapp --check http://localhost:8765
make web-serve                  # 前台调试（先停掉 svc 托管实例，或换 --port）
```

服务日志：`~/Library/Logs/svc/aksignal-web.log`。

### 首次在新主机登记

```bash
.venv/bin/python scripts/maintenance/aksignal_web_service.py          # 先看 dry-run
.venv/bin/python scripts/maintenance/aksignal_web_service.py --apply  # 写 plist 与 svc 清单块
svc enable aksignal
```

脚本写入 `~/.config/svc/services.toml` 的 `[services.aksignal]` 块（`kind = "agent"`,
`label = "local.aksignal.web"`, `port = 8765`, `health = "/api/health"`, `groups = ["work"]`）
以及 `~/Library/LaunchAgents/local.aksignal.web.plist`。plist 以 `/bin/bash
scripts/maintenance/aksignal_web_runner.sh` 启动，runner 再 `exec` 交付根的 `.venv/bin/python -m
src.webapp --host 127.0.0.1 --port 8765` —— launchd 会把 symlink 解释器解析成基础 Python 而丢掉
venv，runner 保证 `sys.prefix` 仍是交付根 `.venv`。工作目录为交付根。移除：先
`svc disable aksignal`，再运行脚本 `remove --apply`。

`svc restart` 只 `kickstart -k`，不会重读 plist；重新运行登记脚本改了 plist（例如换了 runner）
后要用 `svc down aksignal && svc up aksignal` 重新 bootstrap。只有 `src/webapp` 代码变化时
`svc restart` 足够。

## 边界与安全

- 只读：没有表单、没有写接口、不调用采集或发布入口；请求不会修改数据资产、指针、Registry
  或任何报告文件。
- 默认只绑定 `127.0.0.1`，并校验 `Host` 只接受回环主机名（`localhost` / `127.0.0.1` /
  `[::1]`）；没有认证，**不要**把它暴露到局域网或公网，也不要用隧道转发。
- 产物路径来自 Registry 解析结果；附属文件必须经 `Path.resolve()` 后仍位于该产物所在目录，
  目录穿越返回 404。产物路径解析/摘要校验规则仍由 `product_registry` 负责。
- 全部响应 `Cache-Control: no-store`（页面与 API 必须反映最新的 `latest` 指针）。
- V2.1.1 起没有任何静态 `dashboards/` 页面；Web 服务是唯一展示入口。

## 每日生产零 Git 变更（V2.1.1）

`dashboards/` 整个目录（`index.html`、`update_catalog.py`、README、旧 `etf_volume_watch.html`）
与 `make dashboards-index` 已删除。ETF daily 的交付验收不再读写或校验首页，而是由
`src/research/etf_watchlist_delivery.py::verify_published(state, version)` 直接校验发布面：

- `latest` 必须指向该版本；
- 该版本 `release.json` 的 `status` 必须是 `ACCEPTED`；
- `etf_volume_watch.html` 的 SHA-256 必须等于 `release.files` 中的登记值；
- 报告 `<title>75万手 ETF 均线观察 · <trade_date></title>` 的日期必须与 release 一致。

通过后返回 `report_sha256` / `release_sha256`，写入被 Git 忽略的 `data/.../watchlist_daily_750k/delivery/<版本>.json`
（`delivery_verified`、`delivered_at` 等）。`delivery.complete` 不再获取 catalog 锁；
`health` 的 `catalog_synced` 字段改为 `delivery_verified`，scheduler 的交付校验失败类由
`CATALOG_SYNC` 改为 `DELIVERY_VERIFY`（仍 2 分钟重试）。

因此每日 DSH 生产只改 `data/` 下被 `.gitignore` 忽略的状态（`versions/`、`delivery/`、`runs/`、
`scheduler/`、`captures/`、`last_run.json` 等），**不产生 Git 变更**；需要提交的只剩人工的源码、
配置与文档改动。`validate_delivery` 也不再要求 `dashboards/` 或 `.catalog.lock`。

历史 V2.1.0 的静态快照只保留在 Git 历史中，不再存在或可打开。

## 已知限制

- 仅面向本机单用户的只读研究入口，不做多用户、权限、审计日志或公网部署。
- 服务读取的是交付根的 Registry 与数据；不自动跟随 watchlist 的独立代码 release。
  升级 `src/webapp` 后需要 `svc restart aksignal`（plist 变更则需 down/up 重载）。
- `expected_as_of` 依赖有界交易日历；超出覆盖期时产品状态会如实显示 `UNKNOWN`，不猜测。

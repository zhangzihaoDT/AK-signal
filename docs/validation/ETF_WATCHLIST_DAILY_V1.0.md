# ETF 观察池每日增量 V1.0

观察池冻结在 2026-11-27 的 `p33a-watchlist-02`，涵盖 258 只 ETF。首次运行复核冻结 Manifest、历史原始收盘、官方披露分页、公司行为台账和停复牌原件。已有市场日报和全市场 ETF 发布沿用原入口。

## 统一入口

```bash
make watchlist-daily WATCHLIST_FLAGS="--date 2026-11-30 --dry-run"
make watchlist-daily WATCHLIST_FLAGS="--date 2026-11-30"
make watchlist-daily WATCHLIST_FLAGS="--date 2026-11-30 --offline"
make watchlist-daily WATCHLIST_FLAGS="--replay <release-version>"
make watchlist-daily WATCHLIST_FLAGS="--publish-version <release-version>"
make watchlist-daily WATCHLIST_FLAGS="--status"
make watchlist-daily WATCHLIST_FLAGS="--rollback"
```

默认运行生成影子版本。验收后，`--publish` 允许采集并切换发布指针，也可以用 `--publish-version` 显式提升已验收且延续当前发布的影子版本。回滚只切换至已验收的直接前驱。历史重放从版本约定的前驱和归档重建，核对逐只价格 CSV、看板指标及 HPR，产生独立版本。

不指定日期时使用上海当日。交易日历判定非交易日和收盘时点，从上次发布时点至目标日检查全部交易日，目标日需同时具备全部 258 只腾讯及新浪收盘。日历目前覆盖至 2026-12-31，超范围时退出并保留上一发布。

## 数据和质量

- 每次采集复查上次发布前的五个交易日并取得之后全部待补日。原始响应、SHA-256、时间、请求参数及重试记录留在忽略的本地数据目录。限速和预算分别使用 `--interval`、`--max-requests`。可用 `--review-from` 复核更早历史，覆盖窗口内的收盘变化、消失或新增均阻止发布。历史修订需要独立解释和核验。
- 官方披露按上次发布日前 30 个自然日至目标日重放分页。更早日期可用 `--review-from` 扩大范围。已核验的公告按身份及 URL 复用。新增公告按公告日、实际生效日、获取时间与 PDF 摘要留档。新公告可重新调整历史累积因子。撤销、更正及条款冲突须查证后才能发布。
- 复用 P3.3-A 证据校验器和仿射复权引擎。版本记录目标日锚点、事件台账、日历与算法摘要。历史缺口必须有全天停牌证据，正成交量冲突阻止发布。HPR 保留 `PARTIAL` 和 `GAPPED`，均线窗口仍按连续有效交易日检查。
- 新浪独立收盘使用现有适配器串行采集并绑定快照摘要。候选读取器与看板对同一只的新浪未复权收盘和自主复权锚点逐只精确核对。HPR 公式、看板布局和交互沿用现有实现。

## 发布契约

本地状态目录为 `data/sources/etf_adjusted/v1.1/watchlist_daily/`。捕获记录按目标日与前驱日分区。每个 `versions/<release-version>/` 含行情资产、指标、看板、HPR、逐标的差异与证据审计，以及绑定文件摘要的发布回执。Release V1.1 增加 `hpr_7d.json`：以当前批次同一自主前复权行情，按原 HPR 引擎逐交易日回算近 7 个交易日的滚动两年赔率；折线是当前数据版本的回溯值，不代表当时已发布的点时快照。发布前复核版本清单和源归档，随后在同一文件系统原子替换 `latest` 符号链接。发布入口再同步静态首页，校验排序、版本链接、报告日期和摘要，在 `delivery/<版本>.json` 保存交付回执。

每日看板入口为 `latest/etf_volume_watch.html`。实际数据日位于标题下方，`--status` 及 `last_run.json` 给出已发布数据日、应有数据日、过期状态、请求统计及失败原因。失败后的现有版本仍可打开。原始行情和旧版本用于重放与回滚，应按引用保留。

定时运行应使用相同入口，在上海收盘后执行 `make watchlist-daily WATCHLIST_FLAGS=--publish`，并在影子和故障回归通过后启用。

## 首次影子验收

2026-11-27 至 2026-11-30 使用真实腾讯收盘、官方披露及新浪独立收盘。258 只全量匹配锚点，MA30/50/200/250 可计算数分别为 258/253/248/245。HPR 保留 FULL 195、PARTIAL 59、GAPPED 4。完整离线重放逐字节匹配行情 CSV、指标和 HPR。

从 2026-11-27 追至 2026-12-01 的实际采集覆盖两个待补交易日。当天验收时新浪样本最新仍为 2026-11-30，缺少目标日收盘，因此该次尝试未发布。隔离演练验证了证据损坏拦截、重复发布幂等及回滚。现金分红、折算、迟到事件、历史收盘修订和渲染失败通过故障注入检验。

## 最终放行与调度

2026-12-01 的新浪原始响应已归档，并与此前的 258 份已校验快照逐只对照。路径 A 在隔离状态由 11 月 27 日追至 12 月 1 日。路径 B 从已发布的 11 月 30 日续跑，复用覆盖更广的腾讯和公告归档。两条路径的 258 份价格 CSV、事件、适用事件和覆盖、MA、偏离率、状态、HPR 均一致。HPR 窗口从 2024-12-01 至 2026-12-01，FULL 195、PARTIAL 59、GAPPED 4。

```bash
.venv/bin/python -m scripts.validation.compare_watchlist_releases /path/to/path-a-version /path/to/path-b-version
make watchlist-daily WATCHLIST_FLAGS="--replay <release-version>"
```

新浪原始响应与获取回执保存在 `sina/raw/`，成功检查点只接受单一目标日记录及正确证券、来源、未复权口径和正收盘。旧的无效快照移入同一归档的 `rejected/`。历史快照若只存标准化记录，回执显示 `LEGACY_NORMALIZED`。

公告更正或撤销先阻止发布。审核后可将核验文件通过 `--event-resolutions <json>` 交给原捕获窗口。文件以新公告 URL 为键，各条记录含 `replacement_sha256`、`supersedes_url`、`supersedes_sha256`、`kind`、`operation`（`REPLACE` 或 `WITHDRAW`）和 `review_note`。程序用原文解析更正条款，保留旧事件和审核记录。涉及已联合排序的事件须另行复核，避免拆散已验收的联合规则。

## 最新市场状态交付

macOS LaunchAgent `com.aksignal.etf-watchlist-daily` 按上海时间轮询，选择已收盘且已进入 20:30 窗口的最新交易日。跨日直接推进当前目标，补齐中间日行情。历史漏交由启用日以后的交易日历和交付回执计算。调度尝试保存在 `scheduler/YYYY-MM-DD/`，实际业务运行保存在 `runs/YYYY-MM-DD/`。来源暂缺或网络中断时从本轮启动起等待 30 分钟，目录失败等待 2 分钟。按 21:45 评估交付时效，22:30 逾期记录在本地 `scheduler/alerts/`。首次启用前的历史交付时间无法从新回执推断。

- `make watchlist-daily WATCHLIST_FLAGS=--status` 查看当前目标、行情新鲜度、质量、首页一致性、时效、漏交和运行记录。已发布日与当前目标相同但目录失效时，重跑同日 `--publish` 复核版本并修复首页。
- 新浪、腾讯和官方披露分别准备，临时故障允许其他来源继续。复权、停牌证据、历史修订及 258 个锚点继续全量检查。版本化回放沿用原输入清单的生成时间，重放回执记录本次时间。
- 历史价格修订保存在 `issues/<摘要>.json`。审核原始响应和前驱版本后，为同一采集窗口提供 JSON 文件，字段为 `id`（事件摘要）、`decision`（ACCEPT）、`reviewer` 和 `reason`。运行 `--date YYYY-MM-DD --price-review 文件路径` 生成影子版本，审阅差异后通过 `--publish-version 版本号` 提升。同日修订须显式指定 `--review-from YYYY-MM-DD`，用相同窗口构建候选后审阅并提升。仅支持已有价格的纠错。新增或消失的历史记录需要另核停牌证据。公告裁决沿用 `--event-resolutions`。
- 回滚后 `rollback.json` 暂停自动推进。手工明确发布并完成交付后恢复调度。未解决的价格冲突需要先完成复核。

交易日历有效期和距到期天数由 `--status` 及运行回执给出，剩余 30 天以内标记 `calendar_expiry_alert`。当前版本覆盖至 2026-12-31。下一年度规则库支持后，可用 `make watchlist-calendar-stage CALENDAR_YEAR=2027 CALENDAR_OUT=/path/to/staging` 生成候选。规则库尚无下一年数据时，从上交所与深交所正式休市资料人工核对，提供 `CALENDAR_SESSIONS=/path/to/reviewed.json`，字段为 `year`、`source` 和交易日到带时区收盘时间的 `closes` 映射。候选必须保留旧年度全部交易日和收盘时间。复核后将候选提交配置，已捕获批次保留各自的日历快照。 [上交所休市安排](https://www.sse.com.cn/disclosure/dealinstruc/closed/)

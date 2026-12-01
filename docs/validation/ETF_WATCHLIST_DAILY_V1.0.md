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

本地状态目录为 `data/sources/etf_adjusted/v1.1/watchlist_daily/`。捕获记录按目标日与前驱日分区。每个 `versions/<release-version>/` 含行情资产、指标、看板、HPR、逐标的差异与证据审计，以及绑定文件摘要的发布回执。发布前复核版本清单和源归档，随后仅在同一文件系统原子替换 `latest` 符号链接。

每日看板入口为 `latest/etf_volume_watch.html`。实际数据日位于标题下方，`--status` 及 `last_run.json` 给出已发布数据日、应有数据日、过期状态、请求统计及失败原因。失败后的现有版本仍可打开。原始行情和旧版本用于重放与回滚，应按引用保留。

定时运行应使用相同入口，在上海收盘后执行 `make watchlist-daily WATCHLIST_FLAGS=--publish`，并在影子和故障回归通过后启用。

## 首次影子验收

2026-11-27 至 2026-11-30 使用真实腾讯收盘、官方披露及新浪独立收盘。258 只全量匹配锚点，MA30/50/200/250 可计算数分别为 258/253/248/245。HPR 保留 FULL 195、PARTIAL 59、GAPPED 4。完整离线重放逐字节匹配行情 CSV、指标和 HPR。

从 2026-11-27 追至 2026-12-01 的实际采集覆盖两个待补交易日。当天验收时新浪样本最新仍为 2026-11-30，缺少目标日收盘，因此该次尝试未发布。隔离演练验证了证据损坏拦截、重复发布幂等及回滚。现金分红、折算、迟到事件、历史收盘修订和渲染失败通过故障注入检验。

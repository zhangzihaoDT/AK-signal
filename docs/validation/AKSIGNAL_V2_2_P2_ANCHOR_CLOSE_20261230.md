# AKsignal V2.2 P2 · 按日批量行情、第二校验源与双版本看板

2026-12-30 · 基于 P1（`v2.2/p1-conditional-retry`）· 影子通道，未迁移正式来源

## 交付

- 新增 [`src/research/etf_watchlist_anchor.py`](../../src/research/etf_watchlist_anchor.py)：
  - 版本化 `anchor_close/v1` 契约：provider、endpoint、trade_date、price_basis、
    observed_at、raw_sha256、codes/code_set_sha256、closes/closes_sha256、
    row_count、preview_only 与覆盖/请求数字段；规范化排序、十进制收盘文本与摘要校验。
  - TuShare `fund_daily`：一个按交易日的批量请求、4 个字段校验、5,000 行截断拒绝、
    重码/交易所/混日拒绝、API 错误分类；token 只来自环境变量，不写日志/批次。
  - 通达信盘后日线包：`vipdoc/<sh|sz>/lday/<market><code>.day` 32 字节记录解析，
    ETF 价格单位显式传入（默认 0.001 元），不套用行业指数除数；日期重复/乱序拒绝；
    本地文件零网络请求，原始文件摘要聚合。
  - 东财快照仅 `preview_only=true`、`price_basis=snapshot_last_price`，保留真实日期
    分布/抓取时间/覆盖；`compare_anchor_batch` 直接 `NOT_COMPARABLE` 并阻断。
  - 与同交易日已验收 `sina_daily.parquet` 的未复权新浪锚点逐只精确 Decimal 比价；
    缺失/额外/口径不同 → `INCOMPLETE`/`NOT_COMPARABLE`；完整样本全等 → `PASS`，
    任一差异 → `CONFLICT`，均带 `publish_blocked`。不投票、不拼价。
  - 影子树只写 `anchor_close/shadow/<date>/<provider>/.../{batch.json,raw,comparison.json}`，
    同路径不覆盖不同内容；`validation.html` / `validation.json` 生成独立看板。
  - `study_summary` 汇总首个齐套时间、21:45 前齐套、请求数、次日修订、
    分红/拆分日差异、冲突与通过天数；缺失日期不算通过。
- 新增 [`scripts/validation/etf_watchlist_anchor_shadow.py`](../../scripts/validation/etf_watchlist_anchor_shadow.py)
  只读操作入口：`tushare-raw` / `tushare-online` / `tdx` / `report`；只写 state 的
  `anchor_close/`，绝不写 `versions/`、`latest`、`delivery/`。
- 双版本看板：旧版新浪锚定 `latest/etf_volume_watch.html` 保持不变；影子看板为
  `/products/etf-volume-watch/anchor-close/`，数据为
  `/api/products/etf-volume-watch/anchor-close`，目录卡片在报告存在时显示
  “锚定校验看板”链接。Web 只读已有文件，不开页采集、不切换版本。
- 契约与操作文档：[`docs/ETF_WATCHLIST_ANCHOR_CLOSE.md`](../ETF_WATCHLIST_ANCHOR_CLOSE.md)。

## 真实验证边界

1. 2026-12-30 08:55 实测 TuShare API：HTTP 200，API `code=40203`，
   “没有接口(fund_daily)访问权限”。证据见
   [`AKSIGNAL_V2_2_P2_TUSHARE_PROBE_20261230.json`](AKSIGNAL_V2_2_P2_TUSHARE_PROBE_20261230.json)。
   本机 `.env` 有 token，但该账号没权限；**真实 20 日并行比对没有执行**。
2. 本机 `data/sources/tdx/raw/day` 只有行业指数 `.day`，没有合规 ETF 日线包；
   TDX 适配器只做记录格式与合成样本测试，**没有真实 TDX 对比结果**。
3. 因此本 PR 只建立“可实测、会阻断”的影子通道；不宣称准时率提升、不迁移新浪、
   不改正式看板、Dashboard/Registry 新鲜度或 GridTrading。

## 回归与验收

`tests/research/test_etf_watchlist_anchor.py` 覆盖：

- 契约字段/摘要/代码集合校验；预览和非 `unadjusted` 不得走正式路径；
- TuShare 完整批次 `PASS`、任一差异 `CONFLICT` 与 `delta` 证据、缺失 `INCOMPLETE`；
- 权限错误 40203、5000 行截断、重码、交易所后缀、混日期的拒绝；
- 一次 `fund_daily` 请求的 URL/参数/字段（token 不进 params/证据）；
- TDX 日期/重复/长度、缺失覆盖、显式 0.001 价格单位、零请求；
- 东财快照只预览、真实日期分布、绝不正式比价；
- 新浪锚点读取要求 `sina`/`fund_etf_hist_sina`/`unadjusted`；
- 影子树不可变、与 `latest` 分离、HTML 看板生成；
- 20 日研究的 21:45 门槛、次日修订、请求数、公司行为日冲突与首齐窗口。

`tests/webapp/test_webapp.py` 覆盖影子看板与 API 的独立只读路由及目录链接。

## 上线前统计修正（P2 独立分支）

- **同日互斥归类**：每日只给一个 `status`，按 `CONFLICT` > `INCOMPLETE` >
  `NOT_COMPARABLE` > `PASS` 归并；同日先 PASS 后 CONFLICT 只计冲突日，
  `pass_days` 与 `conflict_days` 不再重叠。原始 `comparison_statuses` 明细保留。
- **供应商隔离**：`study_summary` 以 `by_provider` 分组；混合供应商时顶层不提供
  汇总 `dates`/`totals`，必须按 provider 读取或显式传 `provider=`。`revised`、
  收盘摘要、请求数等也不会跨供应商合并。
- **连续交易日覆盖**：新增 `calendar` 与 `required_sessions` 参数；提供日历后，
  20 日窗口固定为最新观测日往前 20 个连续交易日，缺日、非交易日、重复日期、
  无完整记录日都列在 `coverage` 中；无日历则明确 `contiguous_sessions=null`、
  `complete=false`。`report` 已接入本机 XSHG 日历。
- 回归新增 `test_study_summary_keeps_providers_separate_and_never_double_counts`
  与 `test_study_summary_requires_a_contiguous_calendar_window`。
- 本分支合并了 P0+P1 的 RC 修复，但**不随 V2.2.0 发布候选合入**，也未新增付费数据源。

## 后续（未在本 PR）

以有 `fund_daily` 权限的账户或合规 TDX ETF 包补齐真实 20 个交易日样本 →
检查完整同口径零差异、首次齐套时间、请求量、次日修订与分红拆分差异 → 人工审核后
另立 PR 讨论正式来源迁移与回退；当前 P2 不提供自动切换开关。

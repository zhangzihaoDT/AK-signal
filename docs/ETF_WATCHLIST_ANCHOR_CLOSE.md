# ETF 观察池 `anchor_close/v1` 影子校验契约（V2.2 P2）

2026-12-30 · 基线（V2.1.1 + P0 + P1）· **影子能力，尚未迁移正式来源**

## 边界

现有正式产物、指标计算、文件名、回执、审计页和离线回放继续绑定新浪未复权收盘
（`sina:fund_etf_hist_sina`）。`anchor_close/v1` 是独立的版本化影子契约：

- 只写 `data/sources/etf_adjusted/v1.1/watchlist_daily_750k/anchor_close/`；
- 不写 `versions/`、`latest`、`delivery/`、正式 freshness 或回执；
- 不触发 GridTrading；不改变 317/317 质量门和腾讯/公告复权；
- 新来源不冒用 `price_provider="sina"` 等旧字段，只在本契约中记录 provider；
- 预览与正式产物分路径；Web 只读取已生成结果，不因访问页面采集或切换版本。

## 字段

`anchor_close/v1` 批次是排序、可校验的 JSON：

| 字段 | 含义 |
|---|---|
| `contract` | 固定 `anchor_close/v1` |
| `provider` / `endpoint` | 实际供应商与接口（如 `tushare` / `fund_daily`） |
| `trade_date` | 目标交易日（`YYYY-MM-DD`） |
| `price_basis` | 正式候选固定 `unadjusted`；预览另记 `snapshot_last_price` |
| `observed_at` | 带时区的抓取完成时间，统一投影到 Asia/Shanghai |
| `raw_sha256` | 原始响应/文件集合的 SHA-256；TDX 是逐文件摘要的聚合摘要 |
| `codes` / `code_set_sha256` | 按字典序去重的 6 位代码集合及其摘要 |
| `closes` / `closes_sha256` | 代码 → 正数十进制收盘文本（保留原精度）及其摘要 |
| `row_count` | 代码数 |
| `preview_only` | 东财快照必须为 `true`，不得作为正式锚点 |
| 适配器附加 | `expected_code_count`、`complete`、`request_count`、`price_scale` 等覆盖/审计字段 |

`validate_anchor_batch` 检查契约版本、时区、代码集合/摘要、价格、代码数与收盘摘要；
`validate_anchor_batch(require_formal=True)` 还会拒绝 `preview_only` 和非
`unadjusted` 价格口径。

## 影子目录（均在 state 的 anchor_close 下）

```text
anchor_close/
  shadow/<trade_date>/<provider>/<observed_at>-<batch_digest>/
      batch.json                   # anchor_close/v1 标准化批次（不可变）
      raw                          # 可选原始字节，落盘前核对 raw_sha256
      comparison.json              # 与已验收新浪锚点的比对
  validation.html                  # 独立影子校验看板（双版本中的“校验版”）
  validation.json                  # 研究汇总 + 全部 comparison
```

同一路径再次写入只接受相同内容；`latest` 始终指向旧版新浪锚定产物。
Web 入口：`/products/etf-volume-watch/anchor-close/` 与
`/api/products/etf-volume-watch/anchor-close`。目录卡片只在影子报告存在时显示
“锚定校验看板”链接。

## 候选与校验

### TuShare `fund_daily`

- 已有权限时优先；一次按 `trade_date` 的 HTTP POST（`api_name=fund_daily`），
  只请求 `ts_code,trade_date,close`。token 只从环境变量 `TUSHARE_TOKEN` 读取，
  不写进批次、日志或回执。
- 单次响应达到 5,000 行即视为可能截断并拒绝；检查重码、代码与交易所后缀、
  批次中混入其它交易日、缺失代码；缺失只是 `complete=false`，不能按完整样本比价。
- `TUSHARE_TOKEN` 当前存在但 **没有 `fund_daily` 权限**：2026-12-30 实测
  HTTP 200 / API code `40203`，见
  [`docs/validation/AKSIGNAL_V2_2_P2_TUSHARE_PROBE_20261230.json`](validation/AKSIGNAL_V2_2_P2_TUSHARE_PROBE_20261230.json)。
  因此真实 20 日并行比对尚未完成，不能宣称时效/可靠性提升。

### 通达信盘后日线包

- 读取本地合规包：`<root>/vipdoc/<sh|sz>/lday/<market><code>.day`（也接受
  `<root>/<market>/lday/...` 等常见根下的同一文件）。
- 按官方 32 字节小端记录解析；日期重复/乱序、长度不对、空文件或价格非法即报错。
- **价格单位显式传入**（`--price-scale`，ETF 默认 `0.001` 元，需先核对样本）；
  不套用行业指数的除数约定。`request_count=0`，仍保留逐文件摘要聚合。
- 本机目前只有行业指数 `.day`，没有合规 ETF 日线包，因此未做真实 TDX 比对。

### 东方财富快照（仅预览）

- `eastmoney_preview` 使用快照 `最新价`，`price_basis="snapshot_last_price"`、
  `preview_only=true`，保留 `observed_at`、实际日期分布和缺失代码。
- `compare_anchor_batch` 对其返回 `NOT_COMPARABLE`，`publish_blocked=true`；
  它不是最终收盘证明，不进入任何正式新鲜度。

## 比价规则

`compare_anchor_batch(batch, sina_closes, expected_codes)`：

1. 非 `unadjusted`/预览 → `NOT_COMPARABLE`。
2. 任一缺失、额外或新浪锚点缺失 → `INCOMPLETE`，不进入逐只比价（`differences=[]`）。
3. 完整同口径时逐只按十进制精确比较：全部相等 → `PASS`；任一差异 →
   `CONFLICT`（列出 code、sina_close、anchor_close、delta、max_abs_diff）。
4. `PASS` 才 `publish_blocked=false`；`CONFLICT`/`INCOMPLETE`/`NOT_COMPARABLE`
   一律 `publish_blocked=true`，无自动投票、无静默拼价。

## 20 个交易日并行研究

`study_summary` 按 `provider` 独立汇总，**不混合供应商**：`by_provider` 每个供应
商一份；`mixed_providers=true` 时不提供顶层 `dates`/`totals`，须读取
`by_provider[provider]` 或显式传 `provider=`。每天只有一个互斥的 `status`
（`CONFLICT` > `INCOMPLETE` > `NOT_COMPARABLE` > `PASS` > `NO_COMPARISON`），
所以同一天先 PASS 后 CONFLICT 只计 `conflict_days`，不会同时计入 `pass_days`；
`comparison_statuses` 仅保留明细。`revised`/`closes_digests`/`request_count`
也都按供应商独立计算。

每个供应商的明细包含 `first_complete_at`、`ready_before_deadline`（≤ 当日 21:45）、
`request_count`、`revised`/`next_day_revised`、`status`、`corporate_action_date`/
`corporate_action_conflict`，以及 `totals` 与 `first_complete_window`。
`action_dates` 可由已接受 release 的 `state.json` 事件生效日提供。

连续交易日覆盖必须用 `calendar=` 验证：`coverage` 给出 `window_sessions`、
`contiguous_sessions`、`missing_session_dates`、`missing_observation_dates`、
`missing_complete_dates`、`duplicate_dates`、`non_session_dates` 与 `complete`。
`dates=None` 且有 `calendar` 时窗口固定为最新观测日往前 20 个连续交易日，不会
把“实际出现的几天”当成完整研究；没有 `calendar` 时 `contiguous_sessions=null`、
`complete=false`（未验证，不算通过）。CLI `report` 传入本机 XSHG 日历。

达到 20 个交易日后，只有在完整同口径样本上通过逐只零差异检查、确认首次齐套时间
确有改善、并完成人工审核，才可讨论新的正式来源。本 PR 不提供迁移开关，也不改变
正式新浪锚定链。

## 操作

只读复查（不刷新、不改 `latest`）：

```bash
# 已保存的 TuShare 原始响应；或 tushare-online（需要环境变量 TUSHARE_TOKEN 权限）
.venv/bin/python -m scripts.validation.etf_watchlist_anchor_shadow tushare-raw \
  --date 2026-12-29 --raw /path/to/fund_daily.json

# 合法本地 TDX 包；ETF 价格单位必须显式核对
.venv/bin/python -m scripts.validation.etf_watchlist_anchor_shadow tdx \
  --date 2026-12-29 --root /path/to/tdx-package --price-scale 0.001

# 重建影子看板与汇总 JSON
.venv/bin/python -m scripts.validation.etf_watchlist_anchor_shadow report
```

脚本自动寻找同日 `ACCEPTED` 且非 bootstrap 的新浪 release 作为旧锚点；找不到则
记录 `NO_SINA_ANCHOR`，不报通过。测试与验收记录见
[`docs/validation/AKSIGNAL_V2_2_P2_ANCHOR_CLOSE_20261230.md`](validation/AKSIGNAL_V2_2_P2_ANCHOR_CLOSE_20261230.md)。

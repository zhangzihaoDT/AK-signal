# ETF Risk Calculator 首次产品独立更新验收报告

日期：2026-12-18（Asia/Shanghai） · 基线：`f2168fd25e564363a6d2ad4cad1388048b46ceee` · 隔离分支：`codex/p3.1-risk-calculator-update`

**结论：隔离候选验证通过；尚未正式发布，等待确认后合并 main。** 本轮未联网刷新行情、未修改正式资产指针、未启动/重载调度、未改 Risk Profile V1.3 算法或统计口径。

## 更新结果

| 项 | 更新前 | 隔离候选 |
|---|---|---|
| `products-status` | `STALE_PRODUCT` | **`FRESH`** |
| 页面 `data-date` / 数据截止 | 2026-12-14 | **2026-12-17** |
| 来源资产 | 2026-12-14 mixed（含 2 个隔离候选） | **2026-12-17 正式 latest（317 只全部 published）** |
| HTML SHA-256 | `70695e8a1e680aa509dd6eaa0b696954df4b85dfdf83f93608bdb2458b5c7b99` | **`3462a6947fad415b8684dfeab04277a8c07692dfbad2487b2b47fb6b6e47c4e6`** |
| HTML 大小 | 1,178,227 bytes | 1,179,209 bytes |

候选生成时间：`2026-12-18T15:00:57+08:00`（页面显示 `2026-12-18 15:00 CST`）。候选产物只存在于隔离工作树的 `data/audits/etf_risk_calculator/`；main 的正式产物在确认前仍为旧版本。

## 输入资产核验

- 正式 750k latest 指向 `data/sources/etf_adjusted/v1.1/watchlist_daily_750k/versions/20261217-3a22a39869fe86f1`；release `status=ACCEPTED`，`trade_date=2026-12-17`。
- 输入 Manifest：`data/sources/etf_adjusted/v1.1/watchlist_daily_750k/versions/20261217-3a22a39869fe86f1/asset/manifest.json`
  - SHA-256 `1b4fbf0663fe6970bb24e29f6f0445f2f070ba40a02e32beaa469adc8e144232`
  - `as_of = completed_through = 2026-12-17`；317 个 instruments。
- 本轮实际消费的 317 只全部为 `published`；`candidateAssetCount = 0`。产品 `asOf` 与输入 Manifest 的 `completed_through` 相同，页面所有窗口的 `effectiveEnd` 均为 2026-12-17。

### 两只已验收全历史候选的选择规则

`build_payload` 先用 `check_coverage(code, root=root)` 检查候选；只有同时满足 `covered=true`、`source.kind=accepted_full_history_candidate`、`source.published=false` 才覆盖该代码的计算（1y/2y/listing 三窗口一致）。正式 latest 能覆盖请求窗口时优先 latest。

本轮候选状态：

| 代码 | 候选资产 | 候选截止 | 当前判定 |
|---|---|---|---|
| 159545 | `data/sources/etf_adjusted/v1.1/full_history_candidates/20261214/159545/manifest.json` | 2026-12-14 | `INCOMPLETE / FILL_HISTORY`，未选中 |
| 159611 | `data/sources/etf_adjusted/v1.1/full_history_candidates/20261214/159611/manifest.json` | 2026-12-14 | `INCOMPLETE / FILL_HISTORY`，未选中 |

两只候选回执仍为 `ACCEPTED` / `full_history_status=COMPLETE`（159611：1,195 行、159545：648 行/10 次分红），但其日历 `end=2026-12-14` 不能覆盖当前目标 `2026-12-17`，`check_coverage` 报 `asset trading calendar does not cover requested window`。因此本轮没有把旧候选快照当作当前全历史输入，而是 317 只使用正式 latest；候选文件本身未修改。选择决策和问题文本已写入回执。

## 算法与计算范围

- `profileVersion = ETF Risk Profile V1.3`；`operatorVersion = 1.3.0`；`calculatorVersion = 1.3.0`；`HPLR-40D`、`hplrHorizonDays=40` 不变。
- 未改 `src/common/indicators/risk_profile.py`、`src/research/etf_risk_calculator.py` 或任何统计口径；只给产品报告生成器增加完整回执/证据字段。
- 标准离线入口仍登记为 `config/research_products.yaml` 中的 `etf-risk-calculator.generation`：`scripts/exploration/etf_risk_calculator_report.py`，`standard: true`，命令 `.venv/bin/python scripts/exploration/etf_risk_calculator_report.py && make dashboards-index`。
- 生成时只读本地已验收资产；额外用 socket 禁止连接复跑通过，未触发网络。

三窗口均 317 只、计算状态均为 `OK`；未定义指标记录数为 0（无缺失值补零）：

| 窗口 | ETF | 计算状态 | 数据质量状态 | 有效起点最早 | 有效终点 | 观测数最小–最大 |
|---|---:|---|---|---|---|---:|
| 近1年 | 317 | OK 317 | FULL 298 / PARTIAL 19 | 2025-12-17 | 2026-12-17 | 45–243 |
| 近2年 | 317 | OK 317 | FULL 227 / PARTIAL 81 / GAPPED 9 | 2024-12-17 | 2026-12-17 | 45–486 |
| 全部可用历史 | 317 | OK 317 | FULL 82 / TRUNCATED 235 | 2024-11-27 | 2026-12-17 | 45–500 |

## 回执与目录

- 完整更新回执：隔离工作树 `data/audits/etf_risk_calculator/etf_risk_calculator_update_receipt.json`
  - receipt SHA-256 `c5b41ec42d827f25072bcd6b4d889d3982f7448230f8f7d9ef2628e7b0b37b6e`
  - 记录：输入资产版本/Manifest/摘要、三候选选择决策、算法版本、三窗口覆盖与计数、生成时间、HTML 路径/字节数/SHA-256。
- 候选 HTML：隔离工作树 `data/audits/etf_risk_calculator/etf_risk_calculator.html`，SHA-256 `3462a6947fad415b8684dfeab04277a8c07692dfbad2487b2b47fb6b6e47c4e6`。
- `dashboards/index.html` 已按候选产物刷新：9 张卡片、9/9 链接存在、无 Market Facts 卡片；`etf-risk-calculator` 数据日 2026-12-17；其余八项产物哈希与状态未变。
- 用固定生成时间 `2026-12-18T15:00:57+08:00` 重复 `build_payload` + `render`，payload 与 HTML 字节完全一致。

## 回归与状态

- `make products-check`：通过，9 products；`FRESH=3`、`FIXED_SNAPSHOT=2`、`MANUAL_INPUT_PENDING=1`、`STALE_DATA_ASSET=2`、`STALE_PRODUCT=1`。
- `make products-status`：`etf-risk-calculator` 为 `FRESH`，data/source/expected 均为 2026-12-17；其余八个产品的状态、数据日和产物 SHA 与基线一致。
- 全量回归：**705 passed, 17 subtests passed**。
- 正式 main 的旧 HTML、指针与调度状态保持基线：ETF latest 仍为 `versions/20261217-3a22a39869fe86f1`；旧 `watchlist_daily/latest` 仍为 `versions/20261214-9277c2cd648fda84`；`outputs` 指针未变；scheduler 状态文件哈希、plist 哈希未变。
- 未运行 `make watchlist-daily`、未 `ensure_coverage`、未调用任何在线采集入口。

## 待确认

1. 正式发布：将隔离工作树中已验收的 HTML 与更新回执写入 main 的 `data/audits/etf_risk_calculator/`（仅替换该产品产物，不切换数据资产指针）。
2. 将 `codex/p3.1-risk-calculator-update` 合入 main 并推送；之后重新跑 `make products-status` / `products-check`。

# ashare-cycle 独立数据刷新与产品生成验收报告

日期：2026-12-18（Asia/Shanghai） · 基线：`b86745ce5f0deecb70614f0e23e861a18d3486e7` · 隔离分支：`codex/p4.1-ashare-cycle-refresh`

**结论：隔离候选验证通过；等待确认后再正式发布及合并 main。** 未切换正式资产指针、未覆盖 main 的产品、未合入 main。真实行情刷新仅限本专题候选数据。

## 结果

| 项 | 基线（main） | 隔离候选 |
|---|---|---|
| `products-status` | `STALE_DATA_ASSET`（data/source 2026-12-04） | **`FRESH`**（data/source/expected 2026-12-17） |
| 数据 Manifest | `research-20261204-608a42097d52` | **`research-20261217-53f0fa59cdc1`** |
| 数据 `updated_at` | 2026-12-07 | **2026-12-18T15:13:28.105802+08:00** |
| `sources.json` SHA-256 | `c2fb308eae62b2439807d9116375597560df01eb354e194cc61ad74c8ecbe6cf` | **`740ea3ce92acca1b3936e4bae2f998ba36c3bc5ed5b5fb3f3e13da3bb73d600b`** |
| 产品 HTML SHA-256 | `fa2579115667d4aaa7541ae1b09cf156fce3fb0ce07ebf6fdf92ec8e56d268dc` | **`92a1f59e7677fa4f387a7f8fe0a5bf6d53a84057d64ed63dfd2f8f86aa646c4b`** |
| 产品 ZIP SHA-256 | `7dc5e8e97a9c19ad9c2af60580ec6942fa03952ddef21f496dea0397daaa3960` | **`86de824e67b881956f348f8bfc275d91c71ce240dcb91012fb224a42be1611fb`** |

## 数据源核验（逐序列）

数据刷新只覆盖 `sources.json` 中的 ashare-cycle 资产：5 个中证官方指数、2 个新浪未复权 ETF overlay、9 行核心宽基卡片，以及双创50专题卡片；没有扩大为全市场刷新。所有序列都从 2026-12-04 延伸到 2026-12-17，各新增 9 个交易日。

| 序列 | 价格口径 / 来源 | 起始 | 截止（基线 → 候选） | bars（基线 → 候选） | 候选 SHA-256 |
|---|---|---|---|---:|---|
| 000905 中证500 | 中证官方 / index_level | 2007-01-15 | 2026-12-04 → 2026-12-17 | 4834 → 4843 | `e7d92faeee8f5703f77a567a006f4a2fda2c971a72ceb57e9160940d5d46c780` |
| 000852 中证1000 | 中证官方 / index_level | 2014-10-17 | 2026-12-04 → 2026-12-17 | 2951 → 2960 | `026913297ef4f9d92ffb09efbdf8b3f6b249853cbb73775cf6bbaffb496d0ceb` |
| 000300 沪深300 | 中证官方 / index_level | 2005-04-08 | 2026-12-04 → 2026-12-17 | 5263 → 5272 | `5dde25fc69a43bb7a6beff24be672e3db9f185afd5568f8bf6a9b10fb9cd3534` |
| 931643 科创创业50 | 中证官方 / index_level | 2021-06-01 | 2026-12-04 → 2026-12-17 | 1338 → 1347 | `a769d8ab9e1a4007de4f81e6075593f5d720ff449fdfe4305491eab1529d38f3` |
| 000688 科创50 | 中证官方 / index_level | 2020-07-23 | 2026-12-04 → 2026-12-17 | 1545 → 1554 | `dce9b688d4f6169c2c5856a468496a27e6e6e4849138da02a89bc1bce9ca715d` |
| 588000.SH | 新浪 / fund_etf_hist_sina / unadjusted | 2020-11-16 | 2026-12-04 → 2026-12-17 | 1469 → 1478 | `b785b8981483e7c509b7d4bcf6492cc365d0389dc7e4113dbee5d5751bdddfe8` |
| 159781.SZ | 新浪 / fund_etf_hist_sina / unadjusted | 2021-07-05 | 2026-12-04 → 2026-12-17 | 1315 → 1324 | `1aedb97115b57cf382a34c1e9049cbf76fab0edea6b6a36604207fa9fcef4111` |

- 每个指数的 5 个 CSV 均通过 SHA-256、逐行日期/数量、`index_code`、`source=csindex`、`price_basis=index_level` 和正价格校验；同时核对 `audit.json` 的 `outputs_sha256`，证据文件 SHA 记录在刷新回执中。
- 核心宽基卡片：`trade_date=20261217`，9/9 行为 `AVAILABLE`、MA200 状态均为 `OK`。既有来源定义（7 个 Longbridge 宽基 + 2 个中证官方）先执行；本轮 Longbridge 获取为 `FETCH_FAILED`，随后沿用既有的显式 `--tencent-fallback` 路径，由腾讯补齐 7 行；其中 000300、000905、000852、000688 与中证官方收盘逐项交叉核对，绝对差为 0。932000、H30269 仍直接来自中证官方。
- 双创50专题卡片 `dual_innovation_20261217.json` 为 `AVAILABLE`、MA200 `OK`；核心卡片文档与原始/来源回执已用既有 fallback validator 复核通过。
- 核心卡片 Manifest 内的 `input_receipt` 路径已改为 root-relative（逐项确认不存在残留的隔离工作树绝对路径）；`core_indices.json` SHA-256 为 `0f8f7c4d801a54149d3c9b23a46ffc3c927492a8333d6ff6f4b3b21e128fb10d`。

## 独立入口与证据

新增 [`scripts/exploration/a_share_index_technical_analysis/pipeline.py`](../../scripts/exploration/a_share_index_technical_analysis/pipeline.py)，并在 Product Registry 的 `csi500-price-channel` 记录中登记了 `data_refresh`、`product_build` 两个入口：

```bash
make ashare-cycle-refresh ASHARE_AS_OF=2026-12-18 ASHARE_REFRESH_FLAGS=--tencent-fallback
make ashare-cycle-build
```

- **Data Refresh** 只调用既有 `updater.update`，不在其中生成 HTML/ZIP 或刷新目录。成功后才原子更新 `sources.json`，并写 `data/audits/a_share_index_technical_analysis/ashare_cycle_data_refresh_receipt.json`。失败时保留上一有效 `sources.json` 及其引用数据。
- **Product Build** 只读取已验收 `sources.json` 和刷新回执，校验 Manifest/回执 SHA、全部输入摘要与日期后，通过 `generate.py --manifest ... --package` 离线重建；不调用 updater 或外部行情接口。输出先写临时目录，成功后整体替换 HTML/ZIP/回执；失败时保留上一有效产物。
- `generate.py` 新增显式 `--manifest`，打包时使用实际消费的 Manifest 内容，而不是固定重读目录里的 `sources.json`；HTML/ZIP 改为临时文件生成后原子替换。
- Product Build 在 `socket.socket.connect`/`create_connection` 被阻止的环境下再次运行成功，HTML 哈希与上一次构建完全一致。
- 两条既有失败保护回归通过：`test_data_refresh_failure_preserves_previous_asset_and_acceptance`（刷新失败保持旧 Manifest、旧资产和旧验收回执）与 `test_product_build_uses_acceptance_and_preserves_old_output_on_failure`（生成失败保持旧 HTML、ZIP、构建回执）。另测未接受的 Manifest 会被构建拒绝。

### 候选证据文件（隔离工作树）

- `scripts/exploration/a_share_index_technical_analysis/sources.json`：SHA-256 `740ea3ce92acca1b3936e4bae2f998ba36c3bc5ed5b5fb3f3e13da3bb73d600b`
- `data/audits/a_share_index_technical_analysis/ashare_cycle_data_refresh_receipt.json`：SHA-256 `7df7bf42730d0e790f3395cfbbb63c25e84e3865d5b53a72728ba16d6ae207bf`，7,611 bytes
- `data/audits/a_share_index_technical_analysis/ashare_cycle_product_build_receipt.json`：SHA-256 `e59fe1186bc8f1068e6f7de9de64d5fb772367c39e4d8b14645b0f232ab16727`，1,563 bytes
- `data/audits/a_share_index_technical_analysis/csi500_price_channel.html`：SHA-256 `92a1f59e7677fa4f387a7f8fe0a5bf6d53a84057d64ed63dfd2f8f86aa646c4b`，5,764,901 bytes
- `data/audits/a_share_index_technical_analysis/ashare-cycle.zip`：SHA-256 `86de824e67b881956f348f8bfc275d91c71ce240dcb91012fb224a42be1611fb`，1,764,119 bytes

刷新回执的 `generatedAt` 为 `2026-12-18T15:16:38+08:00`；最后离线重建回执的 `generatedAt` 为 `2026-12-18T15:18:05+08:00`，`asOf` 为 `2026-12-17`。回执记录输入 Manifest、逐序列哈希、核心卡片/双创50来源证据、审计摘要、构建时 Manifest/验收回执 SHA 与输出摘要。`dashboards/index.html` 的候选已刷新为 ashare-cycle 数据日 2026-12-17，并显示新的两步标准命令。

## 回归与边界

- 全量回归：**710 passed, 17 subtests passed**；ruff 与 `git diff --check` 通过。
- `make products-check`：通过，9 products；`FRESH=4`、`FIXED_SNAPSHOT=2`、`MANUAL_INPUT_PENDING=1`、`STALE_DATA_ASSET=1`、`STALE_PRODUCT=1`。
- `make products-status`：`csi500-price-channel` 为 `FRESH`，data/source/expected 均为 2026-12-17。
- 其他八个产品的状态、数据日、产物哈希与基线一致；ETF 正式 latest、旧 cohort、`outputs` 指针、ETF scheduler 状态文件及 plist 哈希未变；没有重新引入 Market Facts 日报依赖。
- 未执行全市场行情刷新、未切换正式资产或产品指针、未覆盖 main 的正式产品或调度、未合并 main；候选数据与候选产品只存在于隔离工作树，待确认后正式发布。

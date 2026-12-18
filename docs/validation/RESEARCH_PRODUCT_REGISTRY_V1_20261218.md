# Research Product Registry V1.0 验收报告

日期：2026-12-18（Asia/Shanghai） · 基线：`ef09ccf2ed82b95d397969784c9cabfda86c300b` · 隔离分支：`codex/p2.2-research-product-registry`

**结论：通过，等待 main 合并确认。** 未运行真实行情刷新、未切换正式数据资产指针、未修改生产调度。

## 交付物

- [`config/research_products.yaml`](../../config/research_products.yaml)：九个活跃研究产品的唯一权威稳定定义；无实时数据日期或质量状态字段。
- [`config/research_products.schema.json`](../../config/research_products.schema.json)：最小 JSON Schema（结构、必需字段、枚举、附加字段约束）。
- [`src/research/product_registry.py`](../../src/research/product_registry.py)：确定性校验器、证据 probe、只读状态查询和看板目录投影；不写数据、不发请求。
- [`docs/RESEARCH_PRODUCTS.md`](../../docs/RESEARCH_PRODUCTS.md)：Agent 产品发现最短路径、状态语义与维护边界。
- `Makefile`：新增 `products-list`、`products-status`、`products-check`；`products-status` 支持 `PRODUCT_IDS=...`。
- [`dashboards/update_catalog.py`](../../dashboards/update_catalog.py)：删去九个逐产品硬编码入口，改为从 Registry 投影看板条目；`make dashboards-index` 生成九卡目录。
- [`dashboards/index.html`](../../dashboards/index.html)：按 Registry 重建；仅手动命令中的 A-Shape 说明更精确、页脚刷新时间变化，九张卡片的数据日/链接/排序与基线一致。
- [`tests/research/test_product_registry.py`](../../tests/research/test_product_registry.py)：覆盖九产品、Schema/重复 ID/无效路径、rolling、fixed、manual input、UNKNOWN 与 mtime 禁用。
- [`tests/research/test_dashboard_catalog.py`](../../tests/research/test_dashboard_catalog.py)：适配 Registry 驱动的目录与 ETF 发布回归。

## 校验结果

| 项 | 结果 |
|---|---|
| 全量回归 | **702 passed, 17 subtests passed** |
| `make products-check` | 通过：`Registry check OK: 9 products; FIXED_SNAPSHOT=2, FRESH=2, MANUAL_INPUT_PENDING=1, STALE_DATA_ASSET=2, STALE_PRODUCT=2` |
| Registry 实际路径/算子依赖校验 | 0 errors（含 `src/common/indicators/registry.yaml` 的 stable HPR 1.4.1、RISK_PROFILE 1.3.0） |
| 九产品登记 | 9 个唯一 `active` ID，无重复；Schema 校验无违规 |
| 看板目录 | 9 卡、9/9 链接存在；`market-facts-daily` 不存在 |
| 确定性重建 | 两次重建除页脚分钟时间外字节一致（归一化 SHA-256 `4f1d7b211b0dcbc7ca353ba88e7a5bf9ee6aeb8232e9754d2d90e09aa1ce0242`） |
| 非标准生成入口 | AZ、Holdings、A-Shape 均 `generation.standard: false` 并写入限制；没有伪造统一入口 |
| 代码质量 | `git diff --check` 和 `ruff check`（变更 Python 文件）通过 |
| 数据日期来源 | 从 release/meta/manifest/snapshot 等真实证据派生；不使用 mtime；验证测试把 artifact mtime 设为不同日期仍得到证据日期 |

### 当前证据派生状态（评估时刻 `2026-12-18T14:00:00+08:00`）

| 产品 | 模式 | data as of | source as of | expected | 结果 |
|---|---|---|---:|---:|---|
| az-position-watch | manual_input | 2026-12-17 | — | 2026-12-17 | `FRESH` |
| etf-volume-watch | rolling | 2026-12-17 | 2026-12-17 | 2026-12-17 | `FRESH` |
| etf-risk-calculator | rolling | 2026-12-14 | 2026-12-17 | 2026-12-17 | `STALE_PRODUCT` |
| new-energy-industry-watch | rolling | 2026-12-14 | 2026-12-17 | 2026-12-17 | `STALE_PRODUCT` |
| csi500-price-channel | rolling | 2026-12-04 | 2026-12-04 | 2026-12-17 | `STALE_DATA_ASSET` |
| holdings-dashboard | manual_input | 2026-11-26 | — | 2026-12-17 | `MANUAL_INPUT_PENDING` |
| ic500-trend-full | fixed | 2026-11-23 | — | — | `FIXED_SNAPSHOT` |
| a-shape-v2 | fixed | 2026-11-20 | — | — | `FIXED_SNAPSHOT` |
| basket-compare-v2 | rolling | 2026-11-17 | 2026-11-17 | 2026-12-17 | `STALE_DATA_ASSET` |

状态只来自真实证据；`expected` 是 `config/a_share_calendar.json` 的最近完整交易日，不是文件生成时间。`STALE_*` 是合法状态（产品按需更新）；`UNKNOWN` 表示无法核验并会使 `products-check` 失败。

## 语义与边界

- Registry 的 `status` 是生命周期稳定状态（九个均为 `active`）；实时新鲜度结果只在查询时输出，不写回 YAML。
- 五种区分：`STALE_DATA_ASSET`（上游资产落后）／`STALE_PRODUCT`（资产已更新、产物未重生）／`FIXED_SNAPSHOT`（固定研究）／`MANUAL_INPUT_PENDING`（人工输入待更新）／`UNKNOWN`（无法核验），另有 `FRESH`。
- `dashboards/update_catalog.py` 只消费 Registry 的定义、解析入口与证据，再投影既有的卡片字段；九产品定义不再有第二份代码清单。
- 不新增调度器、Web 服务或编排；没有执行行情刷新或指针切换。本次临时只读核验未改变资产 `latest` 与历史产物。
- 退役的 Market Facts 仅保留在历史退役记录，不进入 `products`。

## 复现

```bash
make products-list
make products-status
make products-check
make dashboards-index
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest tests -q -p no:cacheprovider
```

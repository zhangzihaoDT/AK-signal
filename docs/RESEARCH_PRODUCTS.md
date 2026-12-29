# Research Product Registry V1.0 与 Agent 产品发现指引

**先读这里，不要为了找研究产品而全仓扫描。** 九个活跃研究产品的唯一权威注册定义是 [`config/research_products.yaml`](../config/research_products.yaml)；最小 Schema 是 [`config/research_products.schema.json`](../config/research_products.schema.json)。

V2.1 的主入口是 [`http://localhost:8765/`](http://localhost:8765/)：`src/webapp/` 只读服务在每次请求时调用本 Registry 的 `list`/`status` 逻辑并投影为页面与 `/api/products`。它不写 Registry，也不需要重建静态目录；运行方式见 [LOCAL_WEB_SERVICE.md](LOCAL_WEB_SERVICE.md)。

## Agent 的最短路径

1. `make products-list`：只看产品 ID、名称、状态、入口、更新/新鲜度模式；也可 `--json`。
2. `make products-status`：只读地按真实证据查询当前数据日与新鲜度；可加 `PRODUCT_IDS="etf-volume-watch etf-risk-calculator"`，或直接 `python -m src.research.product_registry status --json`。
3. `make products-check`：验证 Schema/语义、ID 唯一性、路径存在性、算子版本和证据可核验性；失败返回非零。状态为 `STALE_*`、`MANUAL_INPUT_PENDING` 或 `FIXED_SNAPSHOT` 是合法状态，不代表 check 失败；`UNKNOWN` 表示无法核验，会使 check 失败。
4. 只在需要生成/查看产物时，按 `artifact.path` 和 `generation.command` 定位；不要在代码里另存一份产品路径表。

`dashboards/index.html` 是离线快照，仍由该 Registry 驱动：运行 `make dashboards-index` 可从定义与现有产物重建；`update_catalog.py` 不再维护逐产品定义。V2.1 主入口 Web 服务不读取它。`make products-check` 不会写文件、不会刷新行情、不会切换正式数据资产/产品指针。

## 稳定定义 vs 派生状态

`config/research_products.yaml` **只登记稳定定义**：ID、名称、状态、业务用途、看板展示字段、产物定位、生成入口/限制、数据依赖、算子依赖、更新策略和新鲜度策略。**不要手写实时数据日期、质量或新鲜度结果。** YAML 中的 `data_as_of`、`expected_as_of`、`freshness_status` 等实时字段会被 validator 当未知字段拒绝。

数据日期由 `src/research/product_registry.py` 的命名 probe 从真实证据派生：例如 release receipt 的 `trade_date`、HTML meta、专题 `sources.json`、snapshot 的 `trade_date`、`comparison_manifest.json` 的 `end`。**文件 mtime 只用于看板的“页面生成”显示，不用于推断数据截止日期。**

## 新鲜度结果

状态参照 `config/a_share_calendar.json` 的最近完整交易日，不是“文件是否刚被改过”。

| 状态 | 含义 |
|---|---|
| `FRESH` | rolling 产品的数据日与上游资产及最近完整交易日一致；或人工输入已更新到该交易日 |
| `FIXED_SNAPSHOT` | 固定研究快照；不按交易日滚动，不要求更新 |
| `MANUAL_INPUT_PENDING` | 人工输入（如持仓/估值）仍停留在旧交易日，等待人更新 |
| `STALE_DATA_ASSET` | 产品依赖的数据资产本身落后于最近完整交易日 |
| `STALE_PRODUCT` | 上游数据已更新，但产品产物尚未重新生成 |
| `UNKNOWN` | 缺少/无法读取证据或时钟日历不足；不猜测、不伪造新鲜度 |

`products-status --json` 同时给出 `data_as_of`、`source_as_of`、`expected_as_of`、`artifact` 和 `reason`，使上述区别可复核。`FIXED_SNAPSHOT` 的 `expected_as_of` 为空，不参与滚动比较。

## 更新与边界

- 改变稳定定义（名称、产物 locator、依赖、生成方式）时改 YAML，并运行 `make products-check`、`make dashboards-index`。
- `etf-risk-calculator` 的标准离线入口（`scripts/exploration/etf_risk_calculator_report.py`）在生成 HTML 的同目录写 `etf_risk_calculator_update_receipt.json`，记录输入资产版本/Manifest SHA、算法版本、三窗口覆盖计数、生成时间与 HTML SHA-256。入口只读本地已验收资产，不联网、不切换指针。
- `ashare-cycle` 的 `data_refresh` / `product_build` 分别登记为 `make ashare-cycle-refresh ASHARE_AS_OF=YYYY-MM-DD` 与 `make ashare-cycle-build`。刷新只写本专题精选指数/ETF/核心卡片数据与 `ashare_cycle_data_refresh_receipt.json`；构建只读该验收 Manifest 与回执，离线重建 HTML/ZIP，写 `ashare_cycle_product_build_receipt.json`，不隐式联网或调用刷新入口。
- 新增数据源证据时，更新 YAML 的 probe 引用并实现确定性 `PROBES` 适配；不要直接抓取数据或使用 mtime。
- 某个产品没有标准生成入口时，`generation.standard: false`，并在 `generation.limitation` 如实说明（当前 Holdings Dashboard、A-Shape V2、AZ 仓位观察均如此）。
- 临时数据状态用 `make products-status` 查询，不写回 YAML；`make products-check` 只读。
- 本 Registry 不新增调度器、服务或编排；它描述既有九产品及入口，不改变数据口径、算法、产品内容或生产调度。
- 历史已退役的 Market Facts 日报不属于 `products`，仅见 [日报退役记录](MARKET_FACTS_DAILY_RETIREMENT.md)。

## Holdings Dashboard 持仓资产维护

Holdings Dashboard 维护者负责按日期归档构建输入（`holdings-inputs`），核对手工转录的日期、口径和来源，并维护对应的只读快照（`holdings-snapshot`）。两者应能按同一日期追溯。GridTrading 负责外部私有持仓，资产发现仅登记来源，不读取或复制私有文件。

`data/audits/holdings_dashboard/<date>/build_snapshot.py` 仅记录该日期的构建方式，不能作为跨日期通用入口。缺少输入时保留缺失状态，不用旧快照替代。

# ETF 复权行情资产与生命周期管理

## 唯一归属

`src/market_facts/etf_adjusted/` 是 AKsignal ETF 复权行情公共数据资产及生命周期管理的**唯一归属**。

该包负责：

- 复权行情资产的只读校验与读取；
- 腾讯未复权/前复权行情、CNINFO/SSE 披露和 PDF 原文采集；
- 公司行为条款解析、事件识别、年度报告证据核验；
- 自主仿射复权算法与候选资产重建；
- 公共数据覆盖检查（`check_coverage`）与显式按需生产（`ensure_coverage`）；
- 隔离候选验收与已有资产回归校验。

该包不负责：

- 交易策略、回测、信号或执行；
- 研究报告、看板、日报或产品发布；
- 自动切换正式 `latest` 指针；
- 调用 Financial Operators（包括 HPR、ETF Risk Profile）作为资产生产必要条件。

## 目录结构

```text
src/market_facts/etf_adjusted/
├── __init__.py              # 既有只读 API 兼容 + 生命周期公共 API
├── readers.py               # 原 etf_adjusted.py 的只读读取与质量校验
├── identity.py              # 代码解析、最新资产 Manifest、名册与上市证据
├── io.py                    # 摘要、原子 JSON/CSV、归档路径校验
├── adjustment.py            # Action / adjust_affine / decimal_value 等纯算法
├── publishing.py            # Data/Product Publishing 所有权元数据
├── sources/
│   ├── tencent.py           # 腾讯 raw/qfq 采集、读取与差异扫描
│   ├── cninfo.py            # CNINFO 基金身份、公告索引、PDF 获取
│   ├── sse.py               # SSE 公告索引
│   ├── http.py              # 归档 HTTP 请求与离线会话
│   └── pdf.py               # PDF 文本提取与批量重放
├── corporate_actions/
│   ├── terms.py             # 分红/拆分/折算条款解析、候选筛选
│   ├── recognition.py       # 公告事实识别、联合规则、事件到 Action
│   ├── disclosures.py       # 披露采集与事件处置
│   ├── annual_reports.py    # 年报发现、份额勾稽、利润分配核验
│   └── evidence.py          # 披露归档重放、停复牌事实识别
├── admission.py              # 候选回执 / 正式 release 的统一准入校验
└── lifecycle/
    ├── backfill.py          # run_backfill / scan_history_code
    ├── acceptance.py        # 新候选与正式资产的重叠回归
    ├── coverage.py          # check_coverage / ensure_coverage
    └── cli.py               # 生命周期命令行入口
```

`src/market_facts/etf_adjusted.py` 已移除，原导入路径通过包 `__init__.py` 保持兼容，不存在两套同名实现。

## 现有模块审查结论

| 模块/能力 | 处理 | 归属与说明 |
|---|---|---|
| `src/research/etf_full_history/` | 迁移并移除 | 编排、采集、披露/年报复核、覆盖校验、候选验收迁入 `etf_adjusted`；不保留研究层实现 |
| `scripts/validation/etf_adjustment_engine.py` | 核心迁入，脚本保留历史回放 | `Action / adjust / adjust_affine / decimal_value / additive_cash / compare` 迁入 `adjustment.py`；V0.1 研究回放 CLI 留在脚本并导入新核心 |
| `scripts/validation/etf_watchlist_price_store.py` | 拆分公共能力，保留观察池验证 CLI | 腾讯/CNINFO/SSE/PDF 采集、公告识别、条款解析、事件应用迁入包；冻结观察池批次构建/验证 CLI 留在脚本 |
| `scripts/validation/etf_watchlist_evidence.py` | 公共归档能力迁入，兼容导出 | `checked_archive`、`DisclosureArchive`、停复牌识别迁入包；仅观察池窗口/台账匹配规则留在研究层辅助模块 |
| `scripts/validation/etf_corporate_action_store.py` | 仅调整依赖 | V0.1 历史研究回放保留；复用新的调整引擎与解析能力，不另建生产实现 |
| `src/market_facts/etf_watchlist.py` | 仅调整依赖 | 公司行为条款解析迁入 `corporate_actions/terms.py`，观察池封存与均线指标逻辑保留并从新位置导入 |
| `src/research/etf_watchlist_archive.py` | 新增研究层辅助 | 仅保存冻结观察池归档验证语义，供观察池每日更新与旧验证脚本复用，不属于公共资产生命周期 |
| `src/market_facts/etf_adjusted_build.py` 等 Longbridge 构建模块 | 保留 | 已在 Market Facts，不迁移；继续维护独立长桥批次契约 |
| `src/research/etf_watchlist_daily.py` | 调整依赖，发布代码暂留 | 移除对 `scripts.validation` 的依赖；Data Publishing 与 Product Publishing 当前仍共处一处，后续按发布契约分阶段迁移 |

## 依赖方向

```text
scripts/validation/* ──▶ src/market_facts/etf_adjusted/
scripts/*            ──▶ src/market_facts/etf_adjusted/
src/research/*       ──▶ src/market_facts/etf_adjusted/
src/market_facts/etf_adjusted/ ──▶ stdlib / requests / 同层 Market Facts
```

硬性门禁（`tests/market_facts/test_etf_adjusted_architecture.py`）：

1. 整个 `src/` 不得导入 `scripts.validation`。
2. `src/market_facts/etf_adjusted/` 不得导入 `scripts`、`src.research`、`src.observation`、`src.etf_signal`、`src.common.indicators`、`.agents`、`dashboards` 或 `tests`。
3. `src/` 中其他既有非 `scripts.validation` 脚本依赖必须显式登记；当前登记项为 `src/research/etf_watchlist_daily.py` 动态调用 `scripts.exploration.etf_volume_watch` 渲染看板，不在本次迁移范围。
4. 调整引擎脚本只能作为历史回放门面，核心算法仅保留在 `src/market_facts/etf_adjusted/adjustment.py`。

其他既有依赖观察（不在本次迁移/门禁范围，未扩大改造）：`src/market_facts/stock_universe.py` 与 `src/market_facts/group_activity.py` 存在对 `src.research.baskets` 的既有导入；`src/research/etf_watchlist_daily.py` 动态导入 `scripts.exploration.etf_volume_watch` 渲染看板。均保留原状并在此登记。

## 公共接口

### 只读读取

沿用既有 API，不触发采集、生产或发布：

```python
from datetime import date
from src.market_facts.etf_adjusted import (
    read_watchlist_adjusted_batch,
    read_watchlist_adjusted_manifest,
    read_adjusted_manifest,
    read_adjusted_closes,
)
```

### 生产与诊断

```bash
# 单只 ETF 隔离回填与验收（不改 latest）
python -m src.market_facts.etf_adjusted.lifecycle.cli run --code 159611

# 离线重放已有归档
python -m src.market_facts.etf_adjusted.lifecycle.cli run --code 159611 --offline

# raw/qfq 差异扫描
python -m src.market_facts.etf_adjusted.lifecycle.cli scan --code 159611
```

### 覆盖检查与按需生产

研究应用声明代码与所需日期窗口，资产层只读判断覆盖状态并决定动作：

```python
from src.market_facts.etf_adjusted import check_coverage, ensure_coverage

# 只读：绝不联网、写文件或切换发布指针
coverage = check_coverage(
    {"symbols": ["159611"], "start": "2022-01-07", "end": "2026-12-14"}
)
# status: COVERED / ACTION_REQUIRED / UNAVAILABLE
# action: NONE / INITIALIZE / FILL_HISTORY / UPDATE / REPAIR / WAIT_FOR_CALENDAR / UNIDENTIFIED

# 显式按需生产：只在有需要时生产被请求的代码，输出隔离已验收候选，不发布 latest
result = ensure_coverage(
    {"symbols": ["159611"], "start": "2022-01-07", "end": "2026-12-14"},
    execute=True,  # False 或 dry_run=True 只返回计划
)
```

语义：

- `check_coverage` 只读校验正式 `latest` 与已验收隔离候选：若正式资产已覆盖则优先返回 `published=true`；已验收全历史候选可标记 `published=false` 满足研究需求。
- 正式资产必须通过 Market Facts 的统一准入检查：`latest` 指向版本的 `release.json` 必须为 `ACCEPTED`，且 `files["asset/manifest.json"]` 与 Manifest 摘要一致。隔离候选必须有 `acceptance_receipt.json`，状态为 `ACCEPTED`、`full_history_status=COMPLETE`；回执中的 Manifest、价格文件与 evidence audit 摘要及资产摘要均须匹配。无回执、失败/不完整回执、生产中断后的半成品、旧回执残留或摘要不一致一律拒绝。
- 覆盖窗口按资产日历逐交易日核对价格行，而不是仅检查首尾交易日期。窗口起止可落在非交易日；窗口内缺价仅在 Manifest 绑定了对应日期、`FULL_SESSION` 和 `OFFICIAL_FULL_DAY_SUSPENSION` 停牌证据时计为已解释缺席。超出 Manifest 日历声明范围、内部缺价无有效停牌证据或日历不足均不算覆盖。
- `ensure_coverage` 对 `INITIALIZE / FILL_HISTORY / UPDATE / REPAIR` 逐只调用 `run_backfill`，只写隔离候选；即使生产成功，`published` 仍为 `false`，`data_publishing` 为 `NOT_PERFORMED`。
- 证据未决、日历不足、名称/代码无法核验或生产失败时 fail closed，返回失败状态与原因，不修改已有资产。
- 读取接口永远不隐式调用 `ensure_coverage` 或任何生产/发布逻辑。

命令行等价入口：

```bash
python -m src.market_facts.etf_adjusted.lifecycle.cli check-coverage \
  --code 159611 --start 2022-01-07 --end 2026-12-14

python -m src.market_facts.etf_adjusted.lifecycle.cli ensure-coverage \
  --code 159611 --start 2022-01-07 --end 2026-12-14 --plan
```

## 发布边界

Data Publishing 与 Product Publishing 的职责和契约见 [ETF Adjusted Publishing Contract](ETF_ADJUSTED_PUBLISHING_CONTRACT.md)。

当前 `run_backfill`、`ensure_coverage` 只生成/验收隔离候选，不切换正式 `data/sources/etf_adjusted/v1.1/watchlist_daily_750k/latest`。观察池每日发布代码仍在 `src/research/etf_watchlist_daily.py` 中过渡保留，后续按契约迁移其 Data Publishing 部分。

## 已知架构约束（本轮不扩围）

- **身份与日历依赖**：ETF 身份、上市日和目标日仍由观察池 `latest` Manifest、固定 roster/上市证据解析；交易日集合来自被校验资产携带的日历。覆盖检查可验证日历文件摘要、声明边界及窗口内价格完整性，但不构成交易所全历史日历的独立认证，也不替代身份数据源迁移。
- **发布过渡实现**：观察池每日 Data Publishing 仍暂留在 `src/research/etf_watchlist_daily.py`，与产品发布逻辑尚未彻底拆分；保持现状，不在本轮迁移。
- **生命周期执行限制**：按需生产是逐代码同步执行，候选目录按目标日/代码复用；没有全池队列、并行协调或原子构建/续跑保证。并发生产同一代码和目标日不属于支持场景，部分产物只能依靠回执与摘要校验 fail closed。资产生产不自动发布，也不因此启动全量补全。

## 回归基线

- `159611`：1,195 行完整历史，无事件，raw/qfq 一致，候选 Manifest 摘要迁移前后一致。
- `159545`：648 行完整历史，10 次现金分红事件，候选 Manifest 摘要迁移前后一致。
- 本轮消费闭环：本地 `check_coverage` 选择上述两只已验收候选，再由 ETF Risk Calculator 以显式可信 Manifest 执行全历史计算；无联网采集，正式 `latest` 摘要保持不变。
- 观察池离线增量重放（2026-11-27 → 2026-12-14 归档捕获）：317 只 ETF，282 条事件；价格 CSV、指标、HPR、覆盖率与已验收版本一致；正式 `latest` 未被修改。
- 原有测试全部通过；新增架构、生命周期覆盖与按需生产测试。

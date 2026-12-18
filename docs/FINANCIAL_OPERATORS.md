# AKsignal Financial Operators V1.0.0

**状态：正式建立。** 本版本以 HPR V1.4.1 作为首个正式公共金融计算算子；ETF Risk Profile V1.3（算法版本 `1.3.0`，四项核心风险：MDD 幅度、DDR 频率、Longest Drawdown Duration（LDD）时间、HPLR-40D 持有亏损频率）为第二个正式算子。

## 定位

Financial Operators（公共金融计算算子库）是 AKsignal 的公共计算层，负责对显式声明的金融价格序列执行可复现的确定性计算。它位于可信 Market Facts 与具体 Research & Applications 之间：

```text
Data Sources
    ↓
Market Facts          公共行情资产、身份、日期、价格口径与质量状态
    ↓
Financial Operators  基于明确输入契约的通用金融计算
    ↓
Research & Applications
                      ETF Watchlist、ashare-cycle 等业务分析与展示
```

Serving 负责以版本化文件、Manifest 和质量回执交付资产及算子产物；它不是 Financial Operators 的替代层。

## 职责与边界

Financial Operators：

- 提供可由多个研究项目复用的计算实现和稳定 Python API。
- 明确数学定义、参数、输入口径、边界行为、质量状态及输出结构。
- 对相同输入和版本给出确定性结果；保留足以复核的窗口、状态和诊断信息。
- 验证计算所需的基础输入条件，不负责证明上游数据来源真实或完整。

Financial Operators **不负责**：

- 采集行情、调用供应商、确定资产身份或构造交易日历。
- 为不同供应商静默转换价格口径、复权价格或填补缺口。
- 组织业务研究、分类资产、制作看板或输出交易信号、买卖建议及仓位动作。
- 复制 Market Facts 的来源适配、质量治理或数据发布职责。

操作者可读取调用者明确提供的文件输入；不得自行联网、写生产行情、修改 Market Facts 资产或更新发布指针。缺失和质量问题应按各算子的契约显式返回，不得用隐式回退掩盖。

## 依赖方向

```text
src/market_facts/ ──产出或验证数据资产──▶
                                         src/common/indicators/
src/research/ ─────适配输入并调用算子───▶       │
scripts/ ──────────离线研究/验收调用────▶       ▼
                                    Research & Applications
```

依赖约束：

1. `src/common/indicators/` 不得导入 `src/research/`、`scripts/`、`.agents/skills/`、看板代码或供应商 SDK。
2. 业务适配层可以依赖 Market Facts 的只读读取接口和 Financial Operators；算子不得反向依赖适配层。
3. Agent Skill 可以说明和包装算子，但不得成为生产计算实现的唯一来源。
4. 共享算子只接收契约明确的价格序列与参数。供应商字段、业务身份及市场特有口径转换留在调用方适配层，并保留转换依据。

## 算子准入标准

一个实现只有满足以下条件，才可登记为正式公共算子：

- 对多个消费者有明确复用价值，且不包含单一看板或业务流程专属规则。
- 有可审阅的数学定义、输入/输出契约、适用范围及边界状态。
- 对缺失、非法、短历史、口径不匹配等情况有明确行为；不静默补造数据。
- 具有针对公式边界、质量状态和失败路径的自动化测试。
- 版本及结果可追溯；消费方不必导入其他研究项目的内部模块。

候选项可登记在算子目录中，但候选状态不构成稳定 API，也不表示已迁移或获准上线。准入时须补齐实现、契约、测试与文档。

## 版本治理

Financial Operators 同时维护三个彼此独立的版本维度：

| 版本 | 本次基线 | 管理内容 | 变更原则 |
|---|---|---|---|
| 架构版本 | `Financial Operators 1.0.0` | 公共计算层的定位、边界、依赖规则与准入治理 | 改变层职责或兼容性治理时更新；不随单个公式升级 |
| 算法版本 | HPR `1.4.1`；Risk Profile `1.3.0` | 具体算子的数学语义、质量判断及边界行为 | 各算子使用自身 `ENGINE_VERSION` / `algorithm_version`；结果变化须升级对应算法版本 |
| 输入/输出契约版本 | HPR 输入 `1.0.0`、输出 `1.0.0`；Risk Profile 输入 `2.0.0`、输出 `2.0.0` | Manifest、价格 CSV、结果字段与状态集合 | 破坏兼容时升级主版本；向后兼容的可选扩展升级次版本；仅澄清不改语义时升级修订版本 |

契约版本登记在本库文档和 `registry.yaml`，**不额外写入 HPR 既有 JSON 字段**，以保持当前 V1.4.1 输出契约不变。算法版本、契约版本或架构版本不得互相替代，也不要求同步递增。

## 当前算子与候选

- 机器可读目录：[`src/common/indicators/registry.yaml`](../src/common/indicators/registry.yaml)
- 开发者入口：[`src/common/indicators/README.md`](../src/common/indicators/README.md)

HPR V1.4.1 为首个正式算子；ETF Risk Profile V1.3（算法 `1.3.0`）为第二个正式算子，公开 API 为 `calculate()` 和 `scan()`，围绕四个独立风险观察维度收敛为四项核心指标：风险幅度 MDD、风险频率 DDR、风险时间 Longest Drawdown Duration（LDD）、持有亏损频率 HPLR-40D（固定 40 个交易日滚动持有亏损率）；原 R02 TUW 已移出核心指标体系。MA、RPS 和 Portfolio Risk 当前仅登记为候选，本次不迁移、不授予公共 API 状态。

## 消费者接入规范

消费者应从 Market Facts 或其经核验的资产版本读取价格，显式构造 HPR Manifest，再调用共享 API：

```python
import json
from pathlib import Path

from src.common.indicators.hpr import scan

manifest_path = Path("candidate/manifest.json")
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
result = scan(manifest, base_dir=manifest_path.parent)
```

ETF `series_mode="etf"` 只接受 `adjusted_etf_close`；不应把未复权 ETF 历史价标记为复权价。指数/基准序列须显式声明 `series_mode="benchmark"`，并选择 `price_index` 或 `total_return_index`，不得混合排序。

`ashare-cycle` 等消费者可采用相同算子，但必须先将其 Market Facts 序列适配到 HPR 输入契约。比如来源记录中的 `index_level` 不会由 HPR 自动推断为 `price_index`；映射必须由调用方依据指数来源契约显式声明并留痕。本版本提供调用规范，不实施 ashare-cycle 接入。

指数消费者的适配逻辑应先验证源 Manifest 中确为价格指数，再生成隔离的算子输入投影（`trade_date,close`），并显式声明 `series_mode="benchmark"`、`price_basis="price_index"`、来源、目标日与日历。不得直接把 `index_level` 字符串改名后丢弃原来源证据；转换关系、源 Manifest 摘要及投影摘要应由消费者保留。

HPR 的完整数学与质量语义见 [Historical Payoff Ratio Skill](../.agents/skills/historical-payoff-ratio/SKILL.md)；技能 CLI 仅为兼容包装入口。

## ETF Risk Profile 消费者接入

ETF Risk Profile V1.3 算子位于 `src/common/indicators/risk_profile.py`，只接受 `series_mode="etf"` 与 `price_basis="adjusted_etf_close"`，默认使用截至目标日的全部可用历史，可选 `lookback_years` 固定共同窗口。四项核心指标按 幅度（MDD）× 频率（DDR）× 时间（Longest Drawdown Duration / LDD）× 持有亏损频率（HPLR-40D）组织；R05 固定为 40 个交易日滚动持有亏损率，`holding_days` 参数已移除，传入旧参数会显式拒绝；原 R02 TUW 不再输出。完整公式、状态和质量语义见 [ETF Risk Profile Skill](../.agents/skills/etf-risk-profile/SKILL.md)。

Manifest 模式：

```python
from src.common.indicators.risk_profile import calculate, scan

batch = scan(manifest, base_dir=manifest_directory, as_of="2026-12-14",
             lookback_years=2)
```

按 ETF 代码查询的统一入口由适配层 `src/research/etf_risk_calculator.py` 提供：单只代码先通过 Market Facts `check_coverage` 检查完整上市历史，优先使用覆盖完整且已验收的隔离候选；否则使用已验收正式观察池复权资产（`data/sources/etf_adjusted/v1.1/watchlist_daily_750k/latest`）。显式 Manifest 也必须通过候选回执或正式 release 准入。批量/全观察池计算仍读取正式 latest，不拼接多份隔离候选。适配层不自行复权、不插值、不回退到未复权或其他来源。默认观察窗口为 2 年（与 HPR / ETF Watchlist 对齐），支持近 1 年与全部可用历史；明确请求全历史但来源覆盖不足时拒绝将部分历史描述为完整历史。命令行入口见 [ETF Risk Calculator Skill](../.agents/skills/etf-risk-calculator/SKILL.md)：

```bash
.venv/bin/python .agents/skills/etf-risk-calculator/scripts/calculate.py --code 510300
.venv/bin/python .agents/skills/etf-risk-calculator/scripts/calculate.py --code 510300 --lookback-years 1
.venv/bin/python .agents/skills/etf-risk-calculator/scripts/calculate.py --code 510300 --full-history
```

批量产品生成入口 `scripts/exploration/etf_risk_calculator_report.py` 只读本地已验收资产，并在同一目录写 `etf_risk_calculator_update_receipt.json`，记录输入资产/Manifest、算法版本、计算范围、生成时间与 HTML SHA-256。

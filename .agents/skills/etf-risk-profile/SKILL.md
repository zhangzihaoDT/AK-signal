---
name: etf-risk-profile
description: Calculate deterministic ETF Risk Profile V1.3 metrics from an ETF's own adjusted close series across four core risk dimensions: max drawdown (MDD, magnitude), down-day ratio (DDR, frequency), longest drawdown duration (duration), and fixed rolling 40-trading-day holding-period loss ratio (HPLR-40D, loss frequency). Use for ETF风险画像、最大回撤、下跌交易日占比、最长回撤持续时间、滚动持有亏损率 HPLR-40D 计算；按 ETF 代码查询使用 etf-risk-calculator。
---

# ETF Risk Profile V1.3（四项核心风险 · HPLR-40D）

## 1. 目标与边界

对单一 ETF 的自身复权收盘价序列计算四项确定性核心历史风险指标，分别对应四个独立风险观察维度：

```text
幅度（Magnitude）× 频率（Frequency）× 时间（Duration）× 持有亏损频率（Loss Frequency）
```

只描述已经发生的历史价格路径，不预测未来收益、不估计概率分布、不输出买卖或仓位指令。

ETF Risk Profile V1.3 与 `etf-portfolio-risk-metrics` 的区别：

- 本指标组针对**单一 ETF 自身复权收盘价**，不是多资产加权组合，不需要权重或基准。
- 本指标组关注回撤路径与历史亏损频率，不包含波动率、夏普、索提诺、Calmar、Beta 或相关性。
- V1.3 收敛为四个核心风险指标：R01 MDD（幅度）、R04 DDR（频率）、R03 Longest Drawdown Duration / LDD（时间）、R05 HPLR-40D（持有亏损频率）。原 R02 TUW 移出核心指标体系。
- 术语约定：R03 中文名保持「最长回撤持续时间」，英文名使用 **Longest Drawdown Duration**，简称 **LDD**，编号 R03 与输出字段 `longest_drawdown_duration_trading_days` 保持不变；不使用可能被误解为“最大回撤事件持续时间”的旧称。
- R05 固定为 40 个交易日滚动持有亏损率（HPLR-40D），不接受持有期限参数；算法版本为 `1.3.0`。

四个核心指标共用同一份有效价格序列、同一观察窗口和同一复权口径。

## 2. 指标定义

| 编号 | 风险维度 | 指标 | 英文缩写 | 输出字段 | 衡量的风险 | 单位与方向 |
|---|---|---|---|---|---|---|
| R01 | 幅度 Magnitude | 最大回撤幅度 | MDD | `max_drawdown` | 极端损失 / 最多会跌多少 | 非负小数，`0.25` 表示最大回撤 25% |
| R04 | 频率 Frequency | 下跌交易日占比 | DDR | `down_day_ratio` | 日度下跌频率 / 下跌有多频繁 | `[0,1]` 小数 |
| R03 | 时间 Duration | 最长回撤持续时间 | Longest Drawdown Duration（LDD） | `longest_drawdown_duration_trading_days` | 资本修复时间 / 最长多久无法收复前高 | 非负整数，交易日 |
| R05 | 持有亏损频率 Loss Frequency | 滚动持有亏损率（40D） | HPLR-40D | `rolling_holding_loss_ratio` | 特定持有周期的亏损频率 / 持有 40 日有多容易亏损 | `[0,1]` 小数 |

所有比率为小数而不是百分数；展示时可乘 100。`null` 表示未定义，不能当作 0。原 R02 回撤时间占比（TUW）已在 V1.3 移出核心指标，不再出现在 `metrics` 或 `details` 中。

设有效观察窗口内按交易日升序排列的复权收盘价为 `P_0, ..., P_{n-1}`，`n` 为有效交易日数：

```text
M_t = max(P_0, ..., P_t)                      # 截至 t 的滚动最高收盘价
D_t = (M_t - P_t) / M_t                       # t 日回撤幅度，>= 0
```

### R01 最大回撤幅度（MDD · 幅度）

```text
MDD = max_t D_t = max_t (M_t - P_t) / M_t
```

- 以非负幅度表示“最坏能亏多少”，不返回负数。
- 只用收盘价，不使用盘中最高/最低价。
- 无回撤（单调不降或恒定）时为 `0.0`，峰谷日期为 `null`。
- 最深回撤并列时取最早出现的谷底；`details.max_drawdown_peak_date` 为谷底之前最近一次达到该峰值的日期，`details.max_drawdown_trough_date` 为谷底日期。

### R04 下跌交易日占比（DDR · 频率）

```text
DDR = count(P_t < P_{t-1}) / (n - 1),  t = 1, ..., n-1
```

- 只统计严格下跌日；平盘（`P_t = P_{t-1}`）不算下跌日。
- 分母为日收益观测数 `n - 1`；`n < 2` 时未定义。
- 衡量日度下跌发生频率，V1.3 提升其优先级，在四项核心风险中紧随 MDD 展示。

### R03 最长回撤持续时间（Longest Drawdown Duration / LDD · 时间）

- 一次回撤事件：从某个处于滚动高点的峰值日开始，到之后首次收盘价 `P >= 该峰值` 的恢复日为止。
- 持续时间为峰值日到恢复日的交易日间隔数：`恢复日序号 - 峰值日序号`。
- 若窗口结束时仍未恢复，持续时间计算到窗口最后一个有效交易日，并在 `details.longest_drawdown_ongoing` 标记 `true`。这是右删失的已知下限，不代表回撤已经结束。
- 取所有回撤事件中最长的持续时间；并列时取峰值日更早的事件。无回撤事件时为 `0`。
- `details.longest_drawdown_duration_calendar_days` 同时给出自然日跨度；主指标以交易日计。
- R03 是“最长被套多久”，取所有回撤事件中持续时间最长的一次，不是 R01 最深回撤事件的专属持续时间；英文名 Longest Drawdown Duration，简称 LDD。

### R05 滚动持有亏损率（HPLR-40D · 持有亏损频率）

持有期固定为 `H = 40` 个交易日，不接受 `holding_days` 参数：

```text
HPLR-40D = count(P_{t+40} < P_t) / (n - 40),  t = 0, ..., n-41
```

- 在有效窗口内枚举所有长度为 40 个交易日的滚动买入并持有窗口。
- 期末复权收盘价低于期初复权收盘价视为亏损窗口；持平不算亏损。
- 当 `n - 40 < 1`（即有效交易日少于 41 个）时，`rolling_holding_loss_ratio = null`，列入 `undefined_metrics` 并给出警告。
- 滚动窗口相互重叠，样本并非独立观测；HPLR-40D 是历史频率描述，不是概率估计。
- 不年化，不扣交易费用、税费、滑点或跟踪误差；使用复权价意味着假设分红再投资。

## 3. 输入契约

### 参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `symbol` | 必填 | ETF 代码或标的标识 |
| `as_of` | 必填或可信的 `completed_through` | 不从 CSV 最后一行推断目标日 |
| `lookback_years` | `null`（全部可用历史） | 可选正整数；自目标日起回溯的自然年窗口，闰日映射到目标月末 |
| `price_basis` | `adjusted_etf_close` | 只接受复权收盘价 |
| `adjustment_method` | 建议提供 | 例如 `qfq` 或 `hfq`；同一序列不得混用 |
| `source` | 建议提供 | 实际行情供应方；缺失只影响质量状态 |

默认窗口为**截至目标日的全部有效复权历史**（`window_mode=full_history`）。指定 `lookback_years` 时窗口为 `[as_of - lookback_years, as_of]`（`window_mode=lookback`）。不同 ETF 的历史长度可能不同；横向比较时建议固定 `lookback_years`，并同时展示 `effective_window_start`、`effective_window_end` 和数据覆盖状态（`data_quality_status`）。

### 价格 CSV

至少包含 `trade_date,close`，可额外包含 `series_price_basis` 和 `adjustment_method`（也接受 `price_basis` 列）。规则与 HPR 一致：

- 只使用目标日及以前、且在所选窗口内的记录；未来记录不进入计算。
- 价格必须为有限正数；完全相同的重复日期可去重，同日价格冲突返回 `INVALID_DATA`。
- 只接受 `adjusted_etf_close`（含 `qfq`/`hfq` 别名映射）；未复权价格、指数口径或同序列复权方式混用返回 `INVALID_DATA`。
- 若提供可信交易日历且声明覆盖请求日，请求日休市时映射到此前最近交易日；未提供可信日历时使用请求日字面值并标记 `UNVERIFIED`。
- 目标日缺价时返回 `STALE`，不用旧价冒充当前价。

### Manifest 示例

路径相对于 manifest 文件所在目录。`calendar_csv`、`calendar_start/end`、`listing_date`、`source_window_start` 均可选；来源、复权方式或日历覆盖缺失会影响 `data_quality_status`，但不会覆盖有效计算值。

```json
{
  "as_of": "2025-11-28",
  "completed_through": "2025-11-28",
  "instruments": [
    {
      "symbol": "EXAMPLE_ETF",
      "series_mode": "etf",
      "price_basis": "adjusted_etf_close",
      "adjustment_method": "qfq",
      "source": "synthetic_fixture",
      "source_endpoint": "fixture_csv",
      "prices_csv": "prices.csv",
      "calendar_csv": "calendar.csv",
      "calendar_start": "2025-09-01",
      "calendar_end": "2025-11-28",
      "source_window_start": "2025-09-01",
      "listing_date": "2025-09-01",
      "listing_date_verified": true,
      "history_start_reason": "listing",
      "point_in_time_verified": true
    }
  ]
}
```

示例使用足够覆盖 40 个交易日持有期的合成 fixture，展示 R05=HPLR-40D。`examples/` 中所有价格和日历均为人工构造的验收 fixture，不代表真实行情；任何带 `holding_days` 的旧 manifest 将被显式拒绝。

## 4. 状态与质量语义

### `calculation_status`

| 状态 | 含义 |
|---|---|
| `OK` | 至少 2 个有效收盘价；R01 MDD、R04 DDR、R03 Duration 有定义，R05 HPLR-40D 在至少 41 个有效交易日时定义 |
| `INSUFFICIENT_HISTORY` | 有效收盘价少于 2 个，四项核心指标均为 `null` |
| `STALE` | 窗口内有历史价格但目标交易日缺价 |
| `INVALID_DATA` | 价格非法、同日冲突、复权口径不符或输入契约校验失败 |
| `UNAVAILABLE` | 无可用价格序列或必要输入缺失 |

`calculation_status=OK` 但有效交易日少于 41 个时，R01、R04、R03 正常输出，R05（HPLR-40D）为 `null` 并列入 `undefined_metrics`。

### `data_quality_status`

页面展示中文名称与解释；API / JSON 仍保留状态代码以维持机器契约：

| 状态代码 | 中文名称（数据覆盖状态） | 中文解释 |
|---|---|---|
| `FULL` | 完整覆盖 | 所选时间范围内的应有交易日行情全部齐备。 |
| `PARTIAL` | 上市不足 | 基金上市时间晚于所选窗口起点，但上市后的行情完整。 |
| `TRUNCATED` | 历史受限 | 基金实际上市时间更早，但现有数据资产未覆盖全部历史。 |
| `GAPPED` | 行情缺失 | 应有行情的交易日存在数据缺失，可能影响指标准确性。 |
| `UNVERIFIED` | 尚未核验 | 数据完整性、交易日历或复权信息尚无法确认。 |
| `UNAVAILABLE` | 无可用行情 | 没有可用于目标窗口的行情。 |
| `INVALID_DATA` | 数据无效 | 行情或口径校验失败。 |

默认全历史模式下，若未声明 `source_window_start` 或经核验的 `listing_date`，历史起点由数据本身决定，会标记 `HISTORY_START_UNVERIFIED` 并归为 `UNVERIFIED`。`data_quality_status` 不覆盖 `calculation_status`。

## 5. 输出契约

每个输入标的保留一条结果，缺失、不可计算或无效记录不删除。JSON 不输出 NaN/Infinity。完整示例见 [`examples/result.json`](examples/result.json)。

```json
{
  "algorithm_version": "1.3.0",
  "profile_version": "ETF Risk Profile V1.3",
  "symbol": "EXAMPLE_ETF",
  "requested_as_of": "2025-11-28",
  "as_of": "2025-11-28",
  "window_mode": "full_history",
  "lookback_years": null,
  "holding_period_trading_days": 40,
  "window_start": "2025-09-01",
  "window_end": "2025-11-28",
  "effective_window_start": "2025-09-01",
  "effective_window_end": "2025-11-28",
  "price_basis": "adjusted_etf_close",
  "adjustment_method": "qfq",
  "n_observations": 65,
  "metrics": {
    "max_drawdown": 0.14186431737629673,
    "down_day_ratio": 0.53125,
    "longest_drawdown_duration_trading_days": 37,
    "rolling_holding_loss_ratio": 0.24
  },
  "details": {
    "max_drawdown_peak_date": "2025-09-09",
    "max_drawdown_trough_date": "2025-10-07",
    "drawdown_episode_count": 2,
    "longest_drawdown_peak_date": "2025-09-09",
    "longest_drawdown_recovery_date": "2025-10-30",
    "longest_drawdown_duration_calendar_days": 51,
    "longest_drawdown_ongoing": false,
    "return_observations": 64,
    "down_observations": 34,
    "holding_window_count": 25,
    "loss_window_count": 6
  },
  "undefined_metrics": [],
  "calculation_status": "OK",
  "data_quality_status": "FULL",
  "data_quality_flags": [],
  "warnings": []
}
```

上述仅为结构示例，具体数值与示例文件 [`examples/result.json`](examples/result.json) 由共享算子生成。批量 JSON 顶层包含 `engine_version`、`profile_version`、`requested_as_of`、`lookback_years`、`holding_period_trading_days`（固定 40）、`summary` 和 `results`；`summary` 包含总数、可计算数、四项核心指标齐全数、数据覆盖状态计数和计算状态计数。

## 6. Python 共享算子与 CLI

ETF Risk Profile V1.3（算法版本 `1.3.0`）是 AKsignal Financial Operators 的正式公共算子，共享实现唯一位于 `src/common/indicators/risk_profile.py`，公开 API 为 `calculate()` 和 `scan()`。本 Skill 负责说明公式、口径与解释边界；技能目录中的 `scripts/calculate.py` 仅保留兼容 CLI 包装，不维护第二份算法。算子使用 Python 3.10+ 标准库，不联网、不依赖 LLM、不写生产数据库。行情获取、复权、来源声明和交易日历由上游负责。

按 ETF 代码直接查询（无需手写 Manifest）使用 [ETF Risk Calculator](../etf-risk-calculator/SKILL.md)：

```bash
.venv/bin/python .agents/skills/etf-risk-calculator/scripts/calculate.py --code 510300
```

Manifest 模式在 Skill 根目录执行：

```bash
python scripts/calculate.py --manifest examples/manifest.json --output outputs/risk_profile.json
python scripts/calculate.py --manifest /path/to/manifest.json \
  --as-of 2026-12-11 --lookback-years 1 \
  --output outputs/risk_profile.json
.venv/bin/python -m unittest discover -s .agents/skills/etf-risk-profile/tests -v
.venv/bin/python -m pytest tests/common/test_risk_profile.py -q
```

Python API：

```python
from pathlib import Path
import json

from src.common.indicators.risk_profile import calculate, scan

manifest = json.loads(Path("examples/manifest.json").read_text(encoding="utf-8"))
batch = scan(manifest, base_dir="examples")
single = calculate(manifest["instruments"][0], "2025-11-28",
                   lookback_years=None, base_dir="examples")
```

## 7. 验收测试

测试覆盖：四项核心指标公式与边界（无回撤、持续回撤右删失、平盘、并列最长回撤最早峰值）、R02 TUW 不再出现在输出中、R05 固定 HPLR-40D 窗口与不足 41 个交易日时 `null`、拒绝 `holding_days` 参数、历史不足与 `undefined_metrics`、价格缩放不变性、未来与窗口外记录忽略、闰日/窗口映射、`FULL/PARTIAL/TRUNCATED/GAPPED/UNVERIFIED/UNAVAILABLE/INVALID_DATA` 质量状态、未复权/复权混用/非法价格/日期冲突拒绝、批量 `scan()` 以及 CLI JSON 序列化。

## 8. 解释约束

- 所有指标是历史样本描述；窗口选择、上市时间、复权方式和数据质量会改变数值，窗口较短的 ETF 不应与长历史 ETF 被解读为严格同口径。
- MDD 只说明历史收盘价路径上的最深跌幅，不保证未来最大损失不超过该值，也不代表可成交的止损幅度。
- R03 和 DDR 对交易频率敏感；R05 固定为 40 个交易日滚动持有（HPLR-40D），滚动窗口重叠、非独立。
- 计算不包含交易成本、税费、滑点、流动性、跟踪偏离、折溢价或跨币种影响。
- 禁止仅依据本指标组自动生成买入、卖出、仓位或择时信号；需要与数据质量、估值/位置指标和实际约束结合阅读。
- 公共算子定位、契约与版本治理见 [`docs/FINANCIAL_OPERATORS.md`](../../../docs/FINANCIAL_OPERATORS.md)；目录登记见 [`src/common/indicators/registry.yaml`](../../../src/common/indicators/registry.yaml)。

---
name: historical-payoff-ratio
description: Calculate deterministic historical price-range payoff ratios from an ETF's own adjusted close series. Uses the latest two-year window by default and shorter available listing history when necessary. Not an expected-return, probability, valuation, or trading-signal model.
---

# Historical Payoff Ratio（历史价格区间赔率）V1.4.1

## 1. 目标与边界

HPR 是对单一价格序列执行的确定性数学算子。ETF 默认使用其自身复权收盘价；计算不依赖 Benchmark Master、Benchmark Verified、FAF 分类、比较组或资产类别。

HPR 仅描述当前价格在所选历史价格区间中的位置，不估计胜率、预期收益或真实最大损失，不输出买卖或仓位指令。切换至 ETF 自身行情后，价格会包含 ETF 自身的复权、费用、跟踪偏离、折溢价及跨币种交易影响；结果不等同于底层指数 HPR。

## 2. 计算公式

```text
HPR = (H - P) / (P - L)
```

- `P`：目标交易日的复权收盘价。
- `H`、`L`：实际观察窗口内同一复权收盘序列的最高价和最低价。
- 公式、价格比较和边界判断使用原始精度，不提前舍入。
- 赔率越大表示当前价格相对该历史区间的位置越低；不得解释为上涨概率。

## 3. 参数与价格序列契约

| 参数 | 默认值 | 说明 |
|---|---|---|
| `symbol` | 必填 | ETF 或其他单一价格序列的代码 |
| `as_of` | 必填或可信的 `completed_through` | 不从 CSV 最后一行推断目标日 |
| `lookback_years` | 2 | 自目标日起回溯的自然年数 |
| `series_mode` | `etf` | `etf` 为默认；可选 `benchmark`，但无需映射核验 |
| `price_basis` | `adjusted_etf_close` | ETF 模式只接受一致的复权收盘价 |
| `source` | 建议提供 | 实际行情供应方；AKShare 等适配器不冒充供应商 |

价格 CSV 至少包含 `trade_date,close`。可额外包含 `series_price_basis` 和 `adjustment_method`；若存在，必须与 manifest 声明一致。ETF 复权方式（如 qfq/hfq）不能在同一序列中混用。未复权价格不得静默当作复权价格使用。

`benchmark_id`、`benchmark_verified`、FAF 分类、`comparison_group` 均为可选外部元数据，不参与 HPR 的计算准入或排序准入。若显式计算指数序列，必须声明 `series_mode=benchmark` 以及 `price_index` 或 `total_return_index` 口径；不同价格口径分开排序。

### 观察窗口与短历史

- 名义窗口为 `[as_of - lookback_years, as_of]`，含目标日；闰日减年映射到目标月末。
- HPR 使用名义窗口内所有有效价格；目标日必须有有效收盘价。
- 不要求两年历史，不设最低历史年限。若已核验的上市日落在窗口内，使用上市日至目标日的有效序列。
- `source_window_start` 记录本次行情采集实际请求起点；可信日历完整覆盖窗口时，以首个应有交易日（考虑上市日）判定采集截断，而非自然日边界。若采集起点晚于首个应有交易日，质量标记为 `TRUNCATED`；无完整日历时保留原有保守判定。
- `listing_date` 只有同时声明 `listing_date_verified=true` 才用于确认短历史确由上市时间造成。未核验的上市日只作为原始元数据输出，不改变实际观察范围。若缺少可信上市日/采集范围，不能臆断历史较短的原因，应标记 `UNVERIFIED`。
- 历史覆盖不足、缺口、日历缺失和时点来源未核验只影响数据质量状态，不阻止可计算的 HPR 值。

### 目标日和数据校验

- 只使用目标日及以前的记录；未来记录不进入计算。
- 若提供可信交易日历且请求日为休市日，映射到此前最近交易日；没有可信日历时使用请求日字面值并标记 `UNVERIFIED`。
- 目标日缺价时不把旧价冒充当前价。
- 价格必须为有限正数。完全相同的重复日期可去重；同日价格冲突、复权口径冲突或非法值返回 `INVALID_DATA`。
- 交易日历只用于映射目标日和识别窗口覆盖/缺口，不是计算准入条件。

## 4. 状态分离

### `calculation_status`：数学计算结果

| 条件 | `hpr` | 状态 |
|---|---:|---|
| `L < P < H` | `(H-P)/(P-L)` | `OK` |
| `P == H` 且 `H > L` | 0 | `AT_HIGH` |
| `P == L` 且 `H > L` | null | `AT_LOW` |
| `H == L` | null | `FLAT_RANGE` |
| 目标日无行情 | null | `STALE` |
| 价格非法、日期冲突、复权口径冲突 | null | `INVALID_DATA` |
| 无可读价格序列/必要输入 | null | `UNAVAILABLE` |

`AT_LOW` 是数学上的正无穷极限，以 `null` 表示并单独标记；不得填入人为上限或解释为无风险。`FLAT_RANGE` 的 0/0 未定义。

### `data_quality_status`：历史覆盖质量

| 状态 | 含义 |
|---|---|
| `FULL` | 名义窗口及目标日有可核验日历覆盖，窗口内应有价格均存在 |
| `PARTIAL` | 有可信上市日证明历史在两年内才开始，且上市后数据连续至目标日 |
| `TRUNCATED` | 已知本次采集起点晚于应有历史起点 |
| `GAPPED` | 可核验日历显示应有交易日缺少行情 |
| `UNVERIFIED` | 日历覆盖或历史起点原因无法核验；仍可计算并排序 |
| `UNAVAILABLE` | 没有可用于目标窗口的行情 |
| `INVALID_DATA` | 行情或口径校验失败 |

质量状态不覆盖计算状态。例如，短历史可同时是 `calculation_status=OK`、`data_quality_status=PARTIAL`；计算值保留并参与排序。若不同质量问题并存，使用首要状态并在 `data_quality_flags`、`warnings` 和缺失日期字段中列出其余问题。

`point_in_time_verified` 是独立的来源审计元数据，不阻止计算或排序。后续修订过的复权数据无法还原历史版本时，必须标记为 `false`。

## 5. 输出契约

每个输入标的保留一条结果；缺失、不可计算或无效记录不从输出中删除。JSON 不输出 NaN/Infinity。

```json
{
  "algorithm_version": "1.4.1",
  "symbol": "EXAMPLE_ETF",
  "requested_as_of": "2026-11-27",
  "as_of": "2026-11-27",
  "lookback_years": 2,
  "window_start": "2024-11-27",
  "window_end": "2026-11-27",
  "effective_window_start": "2025-06-01",
  "effective_window_end": "2026-11-27",
  "effective_lookback_days": 545,
  "effective_lookback_years": 1.4894,
  "series_mode": "etf",
  "price_basis": "adjusted_etf_close",
  "adjustment_method": "qfq",
  "source": "eastmoney",
  "source_endpoint": "fund_etf_hist_em",
  "first_observed_date": "2025-06-01",
  "last_observed_date": "2026-11-27",
  "n_observations": 360,
  "expected_observations": 360,
  "missing_observations": 0,
  "missing_dates": [],
  "point_in_time_verified": false,
  "current_close": 120,
  "window_high": 200,
  "window_high_date": "2025-12-01",
  "window_low": 100,
  "window_low_date": "2025-06-01",
  "hpr": 4.0,
  "calculation_status": "OK",
  "data_quality_status": "PARTIAL",
  "data_quality_flags": ["SHORTER_HISTORY_CONFIRMED_BY_LISTING_DATE"],
  "rank": 1,
  "warnings": ["history window shortened by declared listing date"]
}
```

上述仅为结构示例，不代表真实行情。实际窗口由观察到的有效记录决定；`effective_lookback_years` 按首末观察日之间的自然日跨度计算。

汇总至少包括总数、有效计算数、有限 HPR 数、排名数、计算状态计数及数据质量状态计数。
批量 JSON 顶层还包含 `engine_version`、请求日期、窗口长度、`summary` 和 `results`。

## 6. 排序

- 排序不依赖 Benchmark Master、FAF、资产类别、`comparison_group`、完整两年覆盖或时点核验状态。
- 同一目标日、窗口长度、序列模式、价格口径和复权方法内，所有 `OK`、`AT_HIGH`、`AT_LOW` 结果均参与排序。`AT_LOW` 排在有限赔率之前；有限 HPR 按未舍入值降序；平局按代码升序。
- `PARTIAL`、`TRUNCATED`、`GAPPED`、`UNVERIFIED` 结果可以排名，但必须同时展示实际窗口与质量状态。不同有效历史长度的赔率不应被解读为严格同口径比较。
- `FLAT_RANGE`、`STALE`、`INVALID_DATA`、`UNAVAILABLE` 不参与排名，但保留在结果和汇总中。

## 7. 验收测试

必须覆盖以下情况：

- 公式边界：`OK`、`AT_HIGH`、`AT_LOW`、`FLAT_RANGE`。
- 无 Benchmark Master、无 `benchmark_verified`、无 FAF 分类和无 `comparison_group` 仍能计算/排序。
- 默认两年；短历史按现有有效记录计算，明确输出实际起止日、实际长度及质量状态。
- 缺采集起点、缺上市日时不得把短数据自动标为上市历史短。
- `FULL`、`PARTIAL`、`TRUNCATED`、`GAPPED`、`UNVERIFIED` 的判定及质量状态不阻止有效值排名。
- 未复权行情拒绝作为 `adjusted_etf_close`；同序列内 qfq/hfq 不得混合。
- 目标日缺失、周末映射、窗口起点休市但应有交易日齐全、首个应有交易日真实缺失、闰日、重复冲突、非法价格、未来行情和 JSON 序列化。
- 序列整体乘以任意正常数后 HPR 不变；固定 H/L 时 P 上升，HPR 严格下降。

## 8. 解释约束

HPR 是选定价格序列和窗口下的区间位置变换，不是概率模型、估值模型或止损模型。窗口、复权口径、上市历史长度和 ETF 交易价格特征都会影响结果。历史高低点不保证可达或不会突破；禁止依据 HPR 自动买入、卖出或确定仓位。

## 9. Python 共享算子与 CLI

HPR 是 AKsignal Financial Operators V1.0.0 的首个正式公共算子。共享实现唯一位于 `src/common/indicators/hpr.py`，提供 `calculate()` 和 `scan()` API；本 Skill 负责说明公式、口径与解释边界，技能目录中的 `scripts/calculate.py` 仅保留兼容 CLI 包装，不维护第二份算法。算子使用 Python 3.10+ 标准库，不联网、不依赖 LLM、不写生产数据库。行情获取、复权、来源声明和交易日历由上游负责。

AKsignal 项目内可直接导入：

```python
from src.common.indicators.hpr import calculate, scan
```

HPR 的公共算子定位、契约与版本治理见 [`docs/FINANCIAL_OPERATORS.md`](../../../docs/FINANCIAL_OPERATORS.md)；目录登记见 [`src/common/indicators/registry.yaml`](../../../src/common/indicators/registry.yaml)。

```bash
python scripts/calculate.py --manifest examples/manifest.json --output outputs/hpr.json
python scripts/calculate.py --manifest /path/to/manifest.json --as-of 2026-11-27 --lookback-years 2 --output outputs/hpr.json
.venv/bin/python -m pytest tests/common/test_hpr.py -q
.venv/bin/python -m unittest discover -s .agents/skills/historical-payoff-ratio/tests -v
```

### Manifest 示例

路径相对于 manifest 文件所在目录。`calendar_csv`、`calendar_start/end`、`listing_date`、`source_window_start` 均可选；来源缺失或日历不可核验会影响 `data_quality_status`，但不会覆盖有效计算值。

`examples/` 中的价格和日历为人工构造的稀疏验收 fixture，不代表真实行情或完整交易日历。

```json
{
  "as_of": "2026-11-27",
  "completed_through": "2026-11-27",
  "lookback_years": 2,
  "instruments": [
    {
      "symbol": "EXAMPLE_ETF",
      "series_mode": "etf",
      "price_basis": "adjusted_etf_close",
      "adjustment_method": "qfq",
      "source": "eastmoney",
      "source_endpoint": "fund_etf_hist_em",
      "prices_csv": "prices.csv",
      "calendar_csv": "calendar.csv",
      "calendar_start": "2024-11-27",
      "calendar_end": "2026-11-27",
      "listing_date": "2025-06-01",
      "listing_date_verified": true,
      "source_window_start": "2024-11-27",
      "history_start_reason": "listing",
      "point_in_time_verified": false
    }
  ]
}
```

## 10. AKsignal 集成约定

- 看板缺少 HPR manifest 时明确显示 HPR `UNAVAILABLE` 及“缺少复权行情输入”，不得退回旧的未复权 200 日行情，也不得要求 Benchmark/FAF 字段。
- 优先复用已存在、复权口径已知且覆盖目标日的行情文件；否则只采集所需观察窗口与可获得的上市后历史，不为凑齐两年而补造数据。
- HPR 输出应与原行情、manifest、交易日历版本及文件摘要一并保存；来源与复权口径应可追溯。

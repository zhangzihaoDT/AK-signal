# Financial Operators

`src/common/indicators/` 是 AKsignal 的公共金融计算算子目录。架构定义与治理见 [`docs/FINANCIAL_OPERATORS.md`](../../../docs/FINANCIAL_OPERATORS.md)，机器可读目录见 [`registry.yaml`](registry.yaml)。

## 依赖边界

- 算子消费明确声明的价格序列和参数，不采集行情、不负责复权，也不生成业务研究或交易动作。
- 调用方适配 Market Facts 输入；算子仅验证自己的计算契约并返回计算结果和质量状态。
- 本目录不得依赖 `src/research/`、`scripts/`、`.agents/skills/`、看板模块或供应商接口。
- 每个正式算子必须有明确算法版本、输入/输出契约版本、数学定义、质量规则和对应测试。

## 当前正式算子：HPR

HPR（Historical Payoff Ratio，历史价格区间赔率）V1.4.1 是本目录首个正式算子。

```python
from src.common.indicators.hpr import calculate, scan

# 一个序列
result = calculate(
    instrument_spec,
    requested_as_of="2026-12-03",
    lookback_years=2,
    base_dir=manifest_directory,
)

# Manifest 中的多个序列
batch = scan(
    manifest,
    base_dir=manifest_directory,
    as_of="2026-12-03",  # 可省略，使用可信的 as_of/completed_through
)
```

- `calculate()` 返回一个序列的结果；`scan()` 返回每条输入记录及批次汇总。
- HPR 算子契约为输入 V1.0.0 / 输出 V1.0.0；算法版本为 `1.4.1`。契约版本作为目录元数据管理，不新增到既有 JSON 输出中。
- ETF 输入必须为其自身 `adjusted_etf_close`；benchmark 输入显式使用 `price_index` 或 `total_return_index`。日期、来源、日历和价格口径应由调用方明确声明。
- 公式、状态、短历史与缺口质量语义见 [HPR Skill](../../../.agents/skills/historical-payoff-ratio/SKILL.md)。

核心回归测试：`tests/common/test_hpr.py`。技能目录中的 `scripts/calculate.py` 保留原 CLI 参数与输出格式，并由 `.agents/skills/historical-payoff-ratio/tests/` 验证兼容性。

## 开发流程

1. 先更新输入/输出契约与 `registry.yaml`，明确新算子适用范围。
2. 在本目录实现确定性计算，不把行情来源或项目特定策略带入算子。
3. 在 `tests/common/` 覆盖公式边界、数据质量状态和失败输入。
4. 更新本 README 与 `docs/FINANCIAL_OPERATORS.md`，记录版本关系。
5. 确认消费者只通过公开 API 调用；不要让消费者导入其他研究项目的内部实现。

## 候选能力

MA、RPS、Risk 已登记为候选研究能力，尚未迁移为公共算子；其现有业务实现、适用范围和语义在完成独立契约审查前保持原状。

# FAF V1.2 输出契约

## 输入与证据

| 字段 | 口径 |
|---|---|
| symbol / exchange | Longbridge 六位代码及 SH 或 SZ 后缀。保留原始行，交易所必须与 symbol 一致 |
| name_cn / name_en / short_name | Longbridge 名称及交易所简称。缺失可从有来源的历史名称或披露补充 |
| benchmark_index / benchmark_code | 实际跟踪或策略参照指数，保留原值和口径。未查证字段留空 |
| product_type / asset_class / investment_strategy | 产品结构、主要资产与策略。策略字段应使用经证据核验的简短摘要 |
| identity_source | 可定位的产品身份来源，如交易所 ETF 名册或产品文件 |
| metadata_source / metadata_status / evidence_date | 来源文档定位、证据状态、ISO 核验日期 |
| evidence_conflict | `true` 指存在尚未处理的证据矛盾 |
| name_source / evidence_name | 名称来源与所查披露中的产品称谓 |

`verified` 由证据维护者在能定位产品原始披露时录入。分类脚本验证结构和规则，证据摘录需复核。`identity_only` 来自 ETF 名册，`name_only` 只有名称线索，`missing` 表示没有相关元数据。普通名称、指数别名和行情无法将证据升级为 `verified`。基金文件中的辅助资产须区别于主要敞口。

## 输出状态及字段

| 状态 | 含义 |
|---|---|
| classified | ETF 身份已确认，已核验的基准、策略或主要资产独立命中有效规则，且无未解决冲突 |
| pending_review | 身份、跟踪关系、证据或规则优先级有待核验 |
| unclassified | ETF 身份明确，已有信息未产生适用分类。原因区分简称未匹配与已确认超出 FAF |
| out_of_scope | 有已核验的非 ETF 产品证据 |

分类 CSV 为完整事实表，复核 CSV 收录 `pending_review` 和 `unclassified`。两表保留原始输入字段。候选主类和子类在 `proposed_category`、`proposed_subcategory`。正式主类和子类在 `functional_category`、`functional_subcategory`。附带 `functional_tags`、`exposure_type`、`matched_rule_id`、`alternative_rule_ids`、`normalized_benchmark`、`classification_reason`、`classification_confidence`、`classification_status`、`classification_version` 和 `verified_at`。

`reason_code` 可以是 `missing_metadata`、`alias_not_matched`、`benchmark_not_mapped`、`rule_conflict`、`pending_verification`、`outside_faf_taxonomy` 或 `not_etf`。正式确认后为空。核验日期来自证据快照，重跑时保留。审计包含覆盖率、分母、质量门和逐字段完整度。

## 可复现重建

从原始候选、交易所名册、历史名称、Longbridge 静态快照和复核证据生成 `metadata_snapshot.csv`，再运行分类。输入、规则、别名和实现的摘要用于重建及增量。规则变更会重新计算全池以检查影响，输出分类仍由各条证据决定。增量基线使用同一工具生成并保存在可信的事实目录中。

历史 `mapping_rules.v1.1.json` 是固定快照，旧看板仍引用其路径。V1.2 分类只加载 V1.2 规则及别名。V1.1 无正式自动确认路径，曾把部分身份未知的名称未匹配项标记为未归类。

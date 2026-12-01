---
name: etf-faf-classifier
description: 按 FAF V1.2（5+1）维护 ETF 功能分类事实和待核验清单。含 5+2 行业扩展候选版 V1.3。适用于沪深 Longbridge 候选池、基金身份与跟踪指数核验、分类覆盖率审计和全量或增量分类。
---

# ETF 功能分类 FAF V1.2

FAF 依据资产配置功能区分现金流、科技、多策略、利率对冲、商品和独立宽基。候选资产池允许包含未归类行业、身份待查产品和已证实的非 ETF。以 Longbridge Symbol 保留快照的每条记录。分类供研究使用，独立于 ETF Master、日报和行情采集。

## 维护流程

1. 冻结候选清单及来源摘要。按 `证券代码.交易所` 关联同一批次可追溯的交易所 ETF 名册和 Longbridge 中英文名称。名册确认 ETF 身份，名称只提供匹配线索。跨来源按 symbol 合并，校验交易所、唯一性、行数及数据日期。
2. 优先复用已核验的产品事实。缺失时查基金管理人或交易所披露的合同、产品资料概要及指数机构编制规则。记录实际跟踪指数或明确的主动、增强、商品期货等主要投资策略。基准名称与指数代码分别存储，空缺留空。以 `references/reviewed-products.v1.2.csv` 为证据录入示例，保留直达文档的定位和核验日期。
3. 用 `scripts/prepare_snapshot.py --help` 查看标准来源合并参数。用 `python scripts/classify.py --input metadata_snapshot.csv --output-dir <新快照目录>` 全量输出。增量更新仍传入完整当前快照，并通过 `--previous <旧分类CSV>` 复用输入和规则签名一致的已处理行。新增、证据变化、历史待核验和实现签名变化时重新验收。
4. 核对分类表、复核清单和审计。运行 `python scripts/test_classifier.py`。跟踪身份未知、候选未确认、已确认及非目标的各自规模。保存输入和规则摘要，并在同一证据快照上复跑比对。正式覆盖率按已确认 ETF 计算时同时说明分母，另报全池覆盖率。

## 判定边界

依次执行 P0 身份、P1 直接商品及债券货币、P2 增强和主动策略、P3 现金流、P4 因子、P5 宽基白名单、P6 科技、P7 资源权益。生效规则与别名分别见 `references/mapping_rules.v1.2.json` 和 `references/benchmark_aliases.v1.2.json`。有来源的已核验身份和基准、策略或主要资产支持正式结论。交叉命中先检查已定义优先级，证据矛盾进入复核。机构确认的跟踪关系也须通过 FAF 规则。简称、代码前缀和关键词仅供候选发现。

增强优先于其宽基基准；科创债归利率对冲；科技红利、红利低波归现金流。恒生科技归科技，恒生指数归宽基；纳斯达克100 归宽基并附科技偏重。直接商品使用 `commodity_direct`，资源企业权益使用 `commodity_equity`。普通银行、消费、医疗及地产等可保留在六类范围之外。对生物医药、军工、电网、新材料等名称核对指数实际范围及主要技术敞口。

字段、状态、证据门控、重建及历史兼容见 [输出契约](references/output-contract.md)。

## V1.3 候选验收

用 `python scripts/classify_v13.py --input metadata_snapshot.csv --output-dir <候选目录>` 运行 5+2 行业扩展。候选规则见 `references/mapping_rules.v1.3.json`。P8 只匹配明确的行业权益主题，排列在 P0–P7 之后。生物医药和国防产业新增命中仅作为待核验候选。正式确认这两个扩展规则还需 `technology_scope_verified=true` 及 `technology_scope_source`，来源应明确支持指数的技术创新筛选范围。综合医疗健康等通常使用行业映射。返回未分类的记录继续进入复核清单。默认入口沿用 V1.2，候选产物单独保存。

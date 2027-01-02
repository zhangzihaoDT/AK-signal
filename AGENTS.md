# AKsignal — 当前操作手册

更新：2026-12-31 · v2.2.1 Scheduler Catch-up 代码候选（未部署）；沿用每日生产零 Git 变更与本地 Web 服务。Market Facts 统一日报已于 2026-12-18 退役；活跃产品定义以 `config/research_products.yaml` 为准，主入口为 `http://localhost:8765/` 本地只读 Web 服务（按请求由 Registry 实时投影），静态 `dashboards/` 首页已退役删除，退役范围见 `docs/MARKET_FACTS_DAILY_RETIREMENT.md`。业务架构思考与调整记录在 `config/decisions/`；工程历史与迁移过程见 `docs/archive/`，不作为当前运行规范。能力总览真源为 `docs/ARCHITECTURE_MAP.md`，通用来源策略见 `config/observation_sources.yaml`，观察池复权链按资产契约和版本 Manifest 核验。

## 定位与边界

AKsignal = **Financial Data Assets & Research Platform（金融数据资产与专题研究平台）**。核心职责是 Collection（采集）、Data Assets（清洗、标准化、质量治理与长期沉淀）、Serving（可信、稳定、可复现的数据文件供给）和 Research（市场观察与专题研究）。

## 研究产品发现（先读 Registry）

不要为寻找研究产品而全仓扫描。唯一权威注册定义是 `config/research_products.yaml`：先运行 `make products-list`（固定定义）或 `make products-status`（从真实证据派生的只读新鲜度）；`make products-check` 校验定义、路径、算子版本和证据可核验性。`http://localhost:8765/` 是当前推荐入口：只读本地 Web 服务每次请求都从 Registry 与真实证据实时投影（`/api/products`、`/products/<id>/`），无需静态首页。生命周期归 svc（`svc up aksignal` / `svc restart aksignal` / `svc logs aksignal`），数据生产调度仍归 DSH；见 `docs/LOCAL_WEB_SERVICE.md`。Registry 只存稳定定义，不写实时数据日期或质量状态；详见 `docs/RESEARCH_PRODUCTS.md`。

GridTrading 独立承担策略开发、参数优化、策略回测、交易信号、交易账本和策略自动化。AKsignal **不新增或维护独立交易策略运行体系**，不将废弃的 ETF Rotation、SW 行业 RPS、Selection、账户映射或旧回测链重新包装成正式能力，也不把退役代码迁移到 GridTrading。

ETF 复权与未复权行情、HPR 历史赔率、ETF Risk Profile V1.3 风险画像（MDD/DDR/LDD 最长回撤持续时间/HPLR-40D 四项核心风险）、MA200 / MA250 趋势指标、历史价格通道及通用组合风险指标归 AKsignal。NTWR-A、等额网格、SMA200 趋势交易策略及其回测与绩效评估归 GridTrading。MA200 是研究指标，GridTrading 可以复用其计算结果，自行维护 SMA200 策略规则。

新增跨项目供给仅通过版本化 Data Serving Contract 交付标准化行情与约定的指标产物，附带 Manifest、版本和质量状态。双方不得直接依赖对方内部代码或目录，不重复建设同类行情资产。历史脚本与持仓输入例外见[供给契约](docs/DATA_SERVING_CONTRACT.md)。完整归属见 [架构图](docs/ARCHITECTURE_MAP.md)。

AKsignal 的正式输出是带来源、交易日、价格口径、覆盖状态、质量状态、快照和 Manifest 证据的金融数据资产，以及消费这些资产的 Market Facts 与专题研究。市场事实不等同于交易信号；Holdings Dashboard 仅观察个人资产与持仓事实，不下单、不生成策略动作。

## 正式来源

- **个股**：仅长桥 OpenAPI / Longbridge ForwardAdjust，趋势、收益与位置共用同一快照；沪深300基准同源，000300.SH 为指数值。观察池为固定股票池与8个研究篮子并集，统一代码后69只；禾赛02525明确排除，当前68只有效。研究新增注册仅 monitor_only，不扩展主题确认权或策略准入。
- **ETF**：317 只观察池用腾讯原始日线及上交所、巨潮资讯公告证据自主前复权，用新浪未复权收盘校验锚点。普通 ETF 行情使用东方财富/新浪模块内部路由；AKShare 是适配器而非供应商。保留实际来源和价格依据，不拼接已知不同口径。ETF与个股/行业不互为备用。ETF 复权行情公共数据资产与生命周期管理唯一归属 `src/market_facts/etf_adjusted/`：统一提供只读读取、`run/scan`、只读 `check_coverage` 与显式按需生产 `ensure_coverage`；不依赖 Risk Profile/HPR 等 Financial Operators，不隐式切正式 `latest`。Data Publishing 与 Product Publishing 分离，依赖方向禁止 `src/` 反向导入 `scripts.validation/`；架构门禁见 `tests/market_facts/test_etf_adjusted_architecture.py`，契约见 `docs/ETF_ADJUSTED_ASSET_LIFECYCLE.md` 与 `docs/ETF_ADJUSTED_PUBLISHING_CONTRACT.md`。
- **核心指数**：`core_indices.yaml` 固定8个宽基+1个红利低波风格参照；按指数固定来源：7个宽基为长桥NoAdjust，中证2000（932000）与红利低波H30269为中证官方价格指数；不强求单一供应商，不自动跨源回退或拼接，独立于ETF产品池。观察事实固定保留全部行，映射/目标日缺失保留UNAVAILABLE，不用ETF代替；模块不完整进入PARTIAL。规范见 `docs/CORE_INDEX_OBSERVATION.md`。
- **衍生品**：`derivatives.yaml`首期注册中金所IC，使用中金所官方HTTP日行情文件；按具体到期合约记录收盘、结算、量仓及同批现货基差，不拼接连续合约。日期使用CN独立日历代理，来源文件日期与摘要独立记录。见 `docs/DERIVATIVE_OBSERVATION.md`。
- **行业**：通达信官方 .day；固定128个TDX二级研究行业，分类版本20261016，清单在 `config/tdx_research_industry_20261016.csv`。`data/sources/tdx/raw/day` 为历史基座，命中目标日零请求；缺日按官方ZIP成员做Range获取、本地仅追加。重叠历史改写必须明确报错，不静默覆盖。独立计算收益/RPS；SW2021仅历史研究，无正式备用回退。

模块独立维护历史，不强制分类映射；ETF与行业RPS横截面不同，不直接比较。来源、价格依据、分类版本、源交易日、目标交易日、生成时间及摘要保持可追溯；未知元数据不能追认为已验证。

## 日期与质量门控

统一使用最近完整交易日 `trade_date` 分区与命名；`run_date/generated_at` 只作审计。显式日期不能取代交易日历与收盘完整性验收，不使用盘中快照冒充日频收盘事实。

更新失败、目标日缺失、不完整行业横截面要标记 UNAVAILABLE，不将旧行情改名冒充新结果。历史不足为 INSUFFICIENT_HISTORY；不补造价格、收益或排名。TDX各窗口独立记录有效样本数，缺失不填0，并列排名用平均排名百分位；有效样本不足2时无RPS。

长桥公司行为算法未独立认证，price_basis_verified=false。原始OHLC异常严格拒绝；允许同源近一年有界重取，但长窗口不足仍未知并记录history_limitation。仅收盘价研究必须显式close_only，不认证或修复原始OHLC。交易日历为有界独立规则模型，不称交易所全历史认证。个股位置规则见 `docs/POSITION_OBSERVATION.md`。

## 运行、发布与研究产品

统一日报已于 2026-12-18 退役，不恢复其 Scheduler、Runner 或 Hub 入口。九产品中仅 ETF 观察池有每日调度：2026-12-31 09:45（Asia/Shanghai）用 `schedule_list` 只读核实，五条 DSH 投递任务均已 active：20:30、21:05、21:35、22:30（周一至周五）及 08:40（周二至周六），均向同一会话投递并从 `current.json` 动态读取托管 SHA。原 LaunchAgent 已停用移除。当前托管 runtime 仍为 2.2.0（`adefbeef7fb63012f45e26effe94f3270786b65a`），错过 20:30 后后续槽位仍无法首次补跑。V2.2.1 未激活，代码候选为五槽位增加首次执行能力，已有自动失败仍条件重试，已交付零行情退出；启用只需另行授权切换托管 runtime，无需新建或修改 DSH 任务。只有有效窗口内的真实投递才 poll 一次，交易日及执行条件由 scheduler 判断；非交易日不生产，迟到/窗口外不运行，不在任意唤醒时补跑，全槽位错过仍需人工。上述只读核验不代表已验证实际投递。手动-only 不能解锁自动重试。其余产品按需生成。Registry 的本地命令不授予生产权限。禁止从交付工作树直接发布或回滚观察池。调度变更与正式发布须有相应授权，先读[运行手册](docs/WATCHLIST_RUNTIME.md)。

V2.1.1 的固定展示入口是 `http://localhost:8765/`：svc 管理的只读本地 Web 服务，与数据生产解耦。页面/API 不缓存、不写盘，DSH 发布切换 `latest` 后下一次请求即可见。`dashboards/` 静态首页与 `make dashboards-index` 已退役删除；ETF delivery 用 `delivery.verify_published` 校验 `latest` / release / 报告摘要（`report_sha256`），只写被 Git 忽略的 `data/` 状态，因此每日生产零 Git 变更。

保留的通用原子写、哈希、交易日历、质量门、来源隔离与数据源适配器继续服务九个研究产品及数据资产；不得因日报退役删除 Market Facts 公共能力或历史证据。退役范围、外部 Hub 依赖与共享资产保留清单见 `docs/MARKET_FACTS_DAILY_RETIREMENT.md`。

`data/audits/` 同时存放活跃报告、生产基准与历史证据，按[资产保留规则](data/README.md)核查引用，不得整体归档。不得为清理而删除活跃研究产物、已验证来源证据或被引用快照。原统一日报的 `.run_day` 历史、检查点、日志、回执和最后的 `outputs` 作为只读证据归档；Basket Compare 等研究目录不得纳入日报归档范围。

`basket_compare` 是独立研究报告：7个研究篮子 + 高现金流参照，共8条净值/63只去重个股，长桥ForwardAdjust收盘价/同源沪深300。组间等权、组内等权 + 季度再平衡为默认结构指数，买入持有为对照；QR/BH共享同一名单、起点、快照、上市前现金规则和HS300日历，唯一差异是再平衡规则。报告同时展示RS、区间/20日参与度、集中度与重叠诊断；不含汇率/费用，不宣称真实组合收益、历史可执行策略或已验证总回报。入口及来源见 `docs/RESEARCH_BASKETS.md`。

## 工程维护

- Python 3.13.5，依赖真源为 `pyproject.toml` 和 `uv.lock`。本地与 CI 使用 `make verify`，隔离验证目录为 `.venv-verify`。生产使用运行根 `releases/<sha>/.venv`。保留工作树 `.venv` 供本地命令及首版回退，禁止同步上述两个环境或直接运行裸 `uv sync` / `uv run`。具体分组、锁文件维护和真实资产校验见 README。

- 不修改或输出 `.env` 凭证；长桥适配器仅行情接口，不交易。
- 配置真源：主题/研究分组 `theme_registry.yaml`，固定观察资产注册 `selection_universe.yaml`，研究观察 `research_observations.yaml`，研究篮子 `research_baskets.yaml`。这些配置不授予交易准入或执行权。不重复维护资产清单；未注册主题按现有观察降级规则处理。
- `indicator_spec.yaml` 只保留正式事实指标窗口和数据质量设置的 typed loader；不维护策略、执行或组合规则。
- 对变更运行有针对性的测试；涉及来源时核对日期/口径/缺失与失败路径。报告只消费事实，不为展示反向改变事实。
- 保留原始事实和输入摘要；清理先查引用。归档材料不能被当作当前规范，历史研究数据不能冒充当前正式数据。
- 详细规范：`docs/OBSERVATION_DATA_SOURCES.md`、`docs/MARKET_FACTS_CONTRACT.md`、`docs/TDX_INDUSTRY_INTEGRATION.md`、`docs/MARKET_FACTS_DAILY_RETIREMENT.md`。

## 目录职责

config是数据来源、资产身份、分类、观察契约及研究定义；docs是项目工程架构；data按来源与raw/processed/audits/state组织，存储说明见data/README.md。`src/market_facts/`维护可信行情事实，`src/common/indicators/`维护跨研究复用的 Financial Operators；算子不得依赖探索脚本、业务研究或 Agent Skill。探索/验收/审计脚本分列scripts/exploration、validation、audits。Hub通信集中src/hub，只保留正式 Basket Compare 摘要；Daily Hub 入口已退役。正式篮子链为src/research/baskets/{comparison,nav,report}；不保留 Basket legacy 实现。`src/webapp/` 是 V2.1 只读本地 Web 服务（`http://localhost:8765/`）。`dashboards/` 静态目录已随 V2.1.1 退役删除。完整布局见docs/PROJECT_STRUCTURE.md与docs/FINANCIAL_OPERATORS.md。

# AKsignal — Financial Data Assets & Research Platform

当前版本标记仍为 `VERSION`（变更记录见 [CHANGELOG.md](CHANGELOG.md)）。AKsignal 的职责是采集、治理并沉淀可追溯的金融数据资产，向下游项目提供稳定、可复现的数据文件，并基于这些资产开展市场观察与专题研究。

**V2.1.1 固定入口：[http://localhost:8765/](http://localhost:8765/)** — 由 svc 管理的只读本地 Web 服务，按请求从 Research Product Registry 实时投影产品与新鲜度。DSH 负责数据生产调度，svc 负责服务生命周期，AKsignal 负责研究产品与数据资产；静态 `dashboards/` 首页已退役，**每日生产零 Git 变更**。操作见[本地 Web 服务](docs/LOCAL_WEB_SERVICE.md)。

## 工程验证

75 万手 ETF 观察池已于 2026-12-21 切换到[独立版本化部署](docs/WATCHLIST_RUNTIME.md)。查看实际运行版本时同时核对部署记录、DSH 自动化任务和交付回执。

交易日历用 `make calendar-check` 只读检查三份配置及到期提醒，分市场续期流程见[日历治理](docs/CALENDAR_GOVERNANCE.md)。

使用 Python 3.13.5 与 uv 0.7.9，在仓库根目录执行 `make verify`。GitHub Actions 使用[同一入口](.github/workflows/verify.yml)。首次安装需要访问包索引，缓存齐备后可执行 `UV_OFFLINE=1 make verify`。

生产使用独立版本目录内的 `.venv`。工作树 `.venv` 供本地命令使用，原交付树环境还承担首版回退职责。禁止直接同步这些环境或执行裸 `uv sync`、`uv run`。`make install` 只准备 `.venv-verify`，`make verify` 在此基础上检查锁文件、包兼容性、独立 runtime 导入与内存 Parquet 往返、Ruff 和全部 pytest 测试。原有业务命令及 `make test` 保留原解释器配置。

- 依赖定义见 [pyproject.toml](pyproject.toml)，解析版本及哈希见 [uv.lock](uv.lock)。runtime 为生产运行依赖，dev 为 pytest 和 Ruff，calendar 为日历工具，research 为专题研究依赖。默认组为 runtime 和 dev，验证安装全部四组。旧 requirements 文件只保留迁移提示，不再声明依赖。
- 更新依赖时修改声明，然后执行 `UV_PROJECT_ENVIRONMENT=.venv-verify uv lock`，审阅锁文件差异并重新验证。CI 不更新锁文件。
- [Ruff 检查](pyproject.toml) 覆盖 src、scripts 和 tests。初期执行 E9 和 F，暂缓 F401、F541、F841。所有启用规则直接阻断验证，无逐项豁免。
- 离线测试通过 [Python 审计钩子](scripts/offline/sitecustomize.py) 拦截常规 socket 连接、地址查询及数据报发送。原生库网络访问仍需单独隔离。测试使用固定输入或临时资产，CI 不配置行情凭证。实际资产校验单独执行 `make products-check PYTHON=.venv-verify/bin/python`，不纳入 CI。

## 项目边界

```text
Data Sources → Market Facts / Data Assets → Serving
                       ↓
              Financial Operators
                       ↓
             Research & Applications
              ├─ ETF Watchlist
              ├─ ashare-cycle
              ├─ Holdings Dashboard
              ├─ 正式 Basket Compare
              └─ IC500 期限结构专题研究

GridTrading：策略开发、参数优化、策略回测、交易信号、交易账本与策略自动化
```

AKsignal **不新增或维护独立交易策略运行体系**，不生成交易信号，不管理交易账本，也不重复建设 GridTrading 的策略和执行能力。市场事实与交易策略分离；Holdings Dashboard 只观察个人资产及持仓事实，不负责执行交易。

## 数据资产与正式来源

先用 `make assets-list` 查询资产职责及直接消费者。用 `make assets-check` 离线检查定义，交付路径核对见[数据资产发现](docs/DATA_ASSETS.md)。

| 数据资产 | 当前来源 / 处理边界 |
|---|---|
| ETF 普通行情 | 东方财富 / 新浪模块路由；AKShare 为适配器。保留逐序列来源、日期和价格口径，不拼接已知不同口径。 |
| 317 只 ETF 观察池 | 腾讯原始日线与上交所、巨潮资讯等公告证据用于自主前复权。新浪未复权收盘用于当日锚点校验。 |
| 股票及沪深300 | Longbridge OpenAPI / ForwardAdjust；公司行为算法未独立认证时保持 `price_basis_verified=false`。 |
| 核心指数 | 按 `core_indices.yaml` 固定来源；Longbridge 与中证官方指数序列各自独立。 |
| 股指期货 | CFFEX 官方日行情；按具体到期合约记录，不拼接连续合约。 |
| 行业指数 | TDX 官方 `.day`，固定 128 个 TDX Research Industry；SW2021 仅作为保留的历史研究数据，不再是正式运行或回退来源。 |

来源、价格依据、分类版本、源交易日、目标交易日、生成时间、覆盖情况、质量状态、Manifest 与快照摘要均应可追溯。缺失或质量不足保持 `UNAVAILABLE` / `INSUFFICIENT_HISTORY`，不以旧数据冒充新数据。详见 [来源契约](docs/OBSERVATION_DATA_SOURCES.md) 与 [数据存储说明](data/README.md)。

## 公共金融计算算子

AKsignal 在公共行情事实之上建立 **Financial Operators V1.0.0**：面向多个研究项目复用的确定性计算层。Market Facts 负责数据来源、身份、价格口径和质量；算子消费明确契约并计算派生指标；Research & Applications 负责项目专属适配、分析与展示。算子不采集行情、不静默转换口径，也不生成交易动作。

首个正式算子为 HPR V1.4.1（历史价格区间赔率），公开 API 位于 `src/common/indicators/hpr.py`；第二个正式算子为 ETF Risk Profile V1.3（单只 ETF 四项核心风险画像：幅度、频率、时间、持有亏损频率，算法 `1.3.0`，HPLR 固定 40 个交易日），公开 API 位于 `src/common/indicators/risk_profile.py`，按 ETF 代码查询的计算器入口位于 `src/research/etf_risk_calculator.py` 与 `.agents/skills/etf-risk-calculator/`。算子目录与登记表见 [`src/common/indicators/README.md`](src/common/indicators/README.md) 和 [`registry.yaml`](src/common/indicators/registry.yaml)。架构、准入、依赖与版本规则见 [Financial Operators 架构定义](docs/FINANCIAL_OPERATORS.md)。MA、RPS 与 Portfolio Risk 目前仅列为候选，未迁移为公共 API。

## 研究产品与运行

Market Facts 统一日报已于 2026-12-18 退役，不再有每日总入口，也不恢复其 Scheduler / Runner / Hub 入口。仍保留九个研究产品，主入口是 [`http://localhost:8765/`](http://localhost:8765/)。V2.1.1 起 `dashboards/` 静态首页与 `make dashboards-index` 已退役。其中只有 75 万手 ETF 观察池有每日调度，其余按需生成。2026-12-31 用 `schedule_list` 只读核实，五条 DSH 投递任务均已 active：20:30、21:05、21:35、22:30（周一至周五）及 08:40（周二至周六，均为上海时间）。每次有效窗口内的真实投递只 poll 一次，执行条件由 scheduler 判断；非交易日不生产，迟到/窗口外不运行，不在任意唤醒时补跑，全槽位错过仍需人工。当前 `current.json` 仍指向 2.2.0（`adefbeef7fb63012f45e26effe94f3270786b65a`），错过 20:30 后后续槽位仍无法首次补跑。V2.2.1 代码候选增加五槽位首次执行能力（Catch-up + Retry），尚未激活；启用需另行授权切换托管 runtime，无需新建或修改现有五条 DSH 任务。只读核验不代表已验证实际投递；规则见 [运行手册](docs/WATCHLIST_RUNTIME.md)。退役范围与共享资产保留清单见 [MARKET_FACTS_DAILY_RETIREMENT.md](docs/MARKET_FACTS_DAILY_RETIREMENT.md)。

```bash
make products-list
make products-status
make products-check
```

九个研究产品的唯一权威注册定义是 [`config/research_products.yaml`](config/research_products.yaml)。`make products-list` 查看稳定定义，`make products-status` 从真实证据查询新鲜度，`make products-check` 校验定义、路径和证据；发现流程见 [Research Product Registry](docs/RESEARCH_PRODUCTS.md)。研究产品包括 AZ 仓位观察、75万手 ETF 均线观察、ETF 风险计算器、新能源汽车产业观察、ashare-cycle、Holdings Dashboard、IC500 Full Trend、A-Shape V2 与 Basket Compare V2。产物路径与数据日期由 Registry 与真实证据实时派生，Web 服务每次请求即时显示；不再生成静态卡片目录。看板 HTML 仍留在原有 `data/audits/` 或不可变版本路径。

`products-list`、`products-status` 和 `products-check` 均为只读查询。Registry 中的观察池生成命令描述本地调用方式，禁止从交付工作树直接执行正式发布。授权维护与回退见[运行手册](docs/WATCHLIST_RUNTIME.md)。

## 本地 Web 服务（V2.1）

```bash
svc status                    # aksignal: agent / running / 8765 / 200
svc restart aksignal          # 代码变更后重启
svc logs aksignal -f          # 访问日志
make web-check                # 请求 /api/health 并返回 JSON
make web-serve                # 前台调试（先停托管实例）
```

`src/webapp/` 是标准库 HTTP server 的只读服务：`/` 目录、`/api/health`、`/api/products`、`/api/products/<id>`、`/products/<id>/`（以及产物同目录附属文件）。每次请求都重新读取 Registry 并派生新鲜度，没有缓存也不写盘；DSH 切换 `latest` 后刷新页面即可见，无需重新生成首页。ETF delivery 以 `verify_published` 校验 `latest` → release → 报告摘要，回执只写被 Git 忽略的 `data/` 状态；每日生产不产生 Git 变更。默认只绑定 `127.0.0.1` 并校验 `Host`，只接受 `GET`/`HEAD`。服务登记使用 `scripts/maintenance/aksignal_web_service.py`（svc agent `local.aksignal.web`）。详见[本地 Web 服务](docs/LOCAL_WEB_SERVICE.md)。

## 项目结构

- `config/`：数据来源、资产身份、分类、市场观察和研究配置。
- `config/research_products.yaml`：九个活跃研究产品的唯一权威稳定注册定义；实时数据日期/状态不写入其中。
- `src/market_facts/`：标准化数据契约、来源适配、质量门、数据采集与市场事实计算。
- `src/common/indicators/`：Financial Operators 公共计算算子；当前正式算子为 HPR 与 ETF Risk Profile。
- `src/observation/`：已随统一日报退役；仅保留 Git 历史与归档证据。
- `src/research/baskets/`：正式 Basket Compare V2。
- `src/research/product_registry.py`：Registry 校验、证据 probe、只读产品状态与目录投影。
- `src/webapp/`：V2.1 只读本地 Web 服务（Registry 实时投影、JSON API、产物读取、安全路径校验）。
- `scripts/`：数据维护、审计、验证与独立专题研究工具。
- `data/`：raw / processed / audits / snapshots / state 等金融数据资产；受 `.gitignore` 保护，不进行未分类清理。

详细结构见 [PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md)，当前能力状态见 [ARCHITECTURE_MAP.md](docs/ARCHITECTURE_MAP.md)，跨项目数据供给边界见 [DATA_SERVING_CONTRACT.md](docs/DATA_SERVING_CONTRACT.md)。本次职责收敛与退役记录见 [RETIREMENT_20261125.md](docs/validation/RETIREMENT_20261125.md)。

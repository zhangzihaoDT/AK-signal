PYTHON = .venv/bin/python
SRC_MAIN = src/main.py

.DEFAULT_GOAL = help

.PHONY: help \
	etf-bootstrap etf-bootstrap-core etf-update etf-calculate etf-retry-uncovered \
	etf-preflight etf-backfill \
	assets-list assets-check products-list products-status products-check \
	web-serve web-check web-svc-install \
	ashare-cycle-refresh ashare-cycle-build \
	basket basket-refresh dashboards-index test install clean

help: ## 显示帮助信息
	@grep -E '^[-a-zA-Z_0-9]+:.*## ' $(MAKEFILE_LIST) | sort | \
		awk 'BEGIN {FS = ":.*## "}; {printf "  make %-20s %s\n", $$1, $$2}'

# ── 专项重试 ─────────────────────────────────────────────────

etf-retry-uncovered: ## 专项重试未覆盖 ETF（分批+熔断器重置）
	$(PYTHON) $(SRC_MAIN) etf retry-uncovered

etf-preflight: ## [保护] 数据源抽样探测：routing/viability/最新bar（30 秒判断是否 routing 层问题）
	$(PYTHON) $(SRC_MAIN) etf preflight

etf-backfill: ## [保护] 目标日缺口回填：分类 + checkpoint/resume + 耗时统计
	$(PYTHON) $(SRC_MAIN) etf backfill

# ── ETF 全市场扫描（主系统） ────────────────────────────────────

etf-bootstrap: ## 初始化 ETF Master 并拉取全量历史数据
	$(PYTHON) $(SRC_MAIN) etf bootstrap

etf-bootstrap-core: ## 核心 Universe 初始化（推荐）
	$(PYTHON) $(SRC_MAIN) etf bootstrap-core

etf-update: ## 增量更新 ETF 日行情
	$(PYTHON) $(SRC_MAIN) etf update

etf-calculate: ## 计算 ETF 技术指标与 RPS
	$(PYTHON) $(SRC_MAIN) etf calculate

etf-classify: ## 离线名称推断维护（不发布分类配置，不用于观察事实链）
	$(PYTHON) $(SRC_MAIN) etf classify

CLASSIFICATION_CANDIDATE ?=
CLASSIFICATION_VERSION ?=
CLASSIFICATION_BASE ?=
CLASSIFICATION_VALIDATOR ?= $(HOME)/.agents/skills/etf-classification/scripts/validate_evidence.py
.PHONY: etf-classification-publish
etf-classification-publish: ## 独立发布 Skill 分类候选到 config（不运行行情）
	$(PYTHON) -m scripts.maintenance.publish_etf_classification --candidate "$(CLASSIFICATION_CANDIDATE)" --version "$(CLASSIFICATION_VERSION)" --validator "$(CLASSIFICATION_VALIDATOR)" $(if $(CLASSIFICATION_BASE),--base-version "$(CLASSIFICATION_BASE)",)

START ?=
END ?=

# ── Research Basket（主题篮子对比，手动按需） ─────────────────────

BASKET_OUTPUT ?= .run_day/runs/$(END)/basket-comparison/outputs/research/baskets/comparable

basket: ## [Research] 长桥篮子离线重算（START/END/SNAPSHOT 必填）
	$(PYTHON) $(SRC_MAIN) research basket compare --start $(START) --end $(END) --snapshot $(SNAPSHOT) --output $(BASKET_OUTPUT)

basket-refresh: ## [Research] 长桥获取+篮子重算（START/END 必填）
	$(PYTHON) $(SRC_MAIN) research basket compare --start $(START) --end $(END) --allow-online-fetch --output $(BASKET_OUTPUT)

# ── Local dashboard catalog ───────────────────────────────────

dashboards-index: ## 刷新本地研究看板目录及报告入口
	$(PYTHON) dashboards/update_catalog.py

# ── ashare-cycle（独立数据刷新 / 离线产品构建） ──────────────────

ASHARE_AS_OF ?=
ASHARE_REFRESH_FLAGS ?=

ashare-cycle-refresh: ## 只刷新 ashare-cycle 候选数据（可设 ASHARE_AS_OF / ASHARE_REFRESH_FLAGS）
	$(PYTHON) -m scripts.exploration.a_share_index_technical_analysis.pipeline refresh $(if $(ASHARE_AS_OF),--as-of $(ASHARE_AS_OF)) $(ASHARE_REFRESH_FLAGS)

ashare-cycle-build: ## 只读已验收 ashare-cycle 数据，离线重建 HTML/ZIP
	$(PYTHON) -m scripts.exploration.a_share_index_technical_analysis.pipeline build

# ── Research Product Registry（只读） ─────────────────────────────

assets-list: ## 只读列出资产职责及登记的产品消费者
	$(PYTHON) -B -m src.market_facts.asset_registry list

assets-check: ## 离线校验资产定义，显式传 ASSET_DELIVERY_ROOT 时检查交付路径
	$(PYTHON) -B -m src.market_facts.asset_registry check $(if $(ASSET_DELIVERY_ROOT),--delivery-root "$(ASSET_DELIVERY_ROOT)")

PRODUCT_IDS ?=

products-list: ## 列出 Registry 中的活跃研究产品（只读）
	$(PYTHON) -m src.research.product_registry list

products-status: ## 按真实证据查询产品新鲜度（只读；可传 PRODUCT_IDS=...）
	$(PYTHON) -m src.research.product_registry status $(PRODUCT_IDS)

products-check: ## 校验 Registry 定义、路径和可核验证据（只读）
	$(PYTHON) -m src.research.product_registry check

# ── 本地 Web 服务（V2.1，固定 http://localhost:8765/） ─────────

web-serve: ## 前台启动只读本地 Web 服务（默认 127.0.0.1:8765）
	$(PYTHON) -m src.webapp --host 127.0.0.1 --port 8765

web-check: ## 请求本地 Web 服务的 /api/health 并输出 JSON
	$(PYTHON) -m src.webapp --check http://localhost:8765

web-svc-install: ## 写入 svc manifest 块与 LaunchAgent plist（随后 svc enable aksignal）
	$(PYTHON) scripts/maintenance/aksignal_web_service.py install --apply

# ── 开发维护 ──────────────────────────────────────────────────

test: ## 运行全部测试
	$(PYTHON) -m pytest tests/ -v

# Keep uv away from the LaunchAgent's .venv even with an activated environment.
.PHONY: verify
install: ## 按锁文件复建独立验证环境（不修改生产 .venv）
	@test ! -L .venv-verify || { echo "Refusing symlink .venv-verify"; exit 1; }
	UV_PROJECT_ENVIRONMENT=.venv-verify uv lock --check --python 3.13.5
	UV_PROJECT_ENVIRONMENT=.venv-verify uv sync --locked --all-groups --python 3.13.5
	uv pip check --python .venv-verify/bin/python

verify: install ## 隔离环境下运行 Ruff、架构门禁及离线回归
	UV_PROJECT_ENVIRONMENT=.venv-verify PYTHONPATH="$(CURDIR)/scripts/offline" uv run --isolated --locked --only-group runtime --python 3.13.5 python -m scripts.maintenance.check_runtime
	.venv-verify/bin/python -m ruff check src scripts tests dashboards
	PYTHONPATH="$(CURDIR)/scripts/offline" .venv-verify/bin/python -m pytest -q tests

clean: ## 清理 __pycache__ 和 .pyc
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null; \
	find . -type f -name '*.pyc' -delete

.PHONY: watchlist-daily
watchlist-daily: ## 75 万手、317 只 ETF 观察池影子更新、离线重放和独立发布
	$(PYTHON) -m src.research.etf_watchlist_daily $(WATCHLIST_FLAGS)

.PHONY: watchlist-calendar-stage
watchlist-calendar-stage: ## 在独立目录生成并校验观察池下一年度交易日历
	$(PYTHON) -m src.research.etf_watchlist_scheduler --calendar-year $(CALENDAR_YEAR) --calendar-output $(CALENDAR_OUT) $(if $(CALENDAR_SESSIONS),--reviewed-sessions $(CALENDAR_SESSIONS),)

.PHONY: calendar-check calendar-stage-hk
calendar-check: ## 只读核验三份日历、沪深一致性及 30 天到期提醒
	@$(PYTHON) -m scripts.maintenance.calendars $(if $(AS_OF),--as-of "$(AS_OF)",)

calendar-stage-hk: ## 在独立目录核验并生成香港下一年度候选，需 calendar 依赖组
	@$(PYTHON) -m scripts.maintenance.calendars --stage-hk "$(CALENDAR_YEAR)" --output "$(CALENDAR_OUT)"

# Deployment management is explicit and independent of the production .venv.
.PHONY: runtime-build runtime-check runtime-status runtime-activate runtime-rollback
runtime-build: ## 从完整提交 SHA 构建独立 runtime
runtime-check: ## 只读预检候选版本及共享输入
runtime-status: ## 读取当前部署回执及固定版本启动参数
runtime-activate: ## 持锁切换代码版本（不切产品）
runtime-rollback: ## 持锁切回上一代码版本（不切产品）
runtime-build runtime-check runtime-status runtime-activate runtime-rollback:
	@.venv-verify/bin/python -B -m scripts.maintenance.runtime $(@:runtime-%=%) --runtime "$(RUNTIME_ROOT)" --delivery "$(DELIVERY_ROOT)" --sha "$(RUNTIME_SHA)"

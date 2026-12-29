# AKsignal V2.1 本地 Web 服务验收

日期：2026-12-29（Asia/Shanghai） · 基线：`14f4dc3`（v2.0.1）

**结论：通过。** 只新增只读本地 Web 服务与 svc 登记，不刷新行情、不切换任何数据资产
/产品指针、不改 DSH 调度。

## 交付物

- [`src/webapp/catalog.py`](../../src/webapp/catalog.py)：每次请求 `load_registry(check_paths=False)`
  + `evaluate_products`，把稳定定义与派生新鲜度组成服务快照；不缓存、不写盘。
- [`src/webapp/render.py`](../../src/webapp/render.py)：服务端渲染目录（状态徽章、数据日、
  期望交易日、中文原因、产物链接）与错误页；全部值 HTML 转义。
- [`src/webapp/server.py`](../../src/webapp/server.py)：`ThreadingHTTPServer`、路由、`Host`
  校验、只读方法限制、路径包含校验、产物同目录附属文件读取、`Cache-Control: no-store`。
- [`src/webapp/__main__.py`](../../src/webapp/__main__.py)：`python -m src.webapp` 与 `--check URL`。
- [`scripts/maintenance/aksignal_web_service.py`](../../scripts/maintenance/aksignal_web_service.py)
  与 [`aksignal_web_runner.sh`](../../scripts/maintenance/aksignal_web_runner.sh)：写入 svc
  的 `[services.aksignal]`（`local.aksignal.web`，port 8765，health `/api/health`）和
  LaunchAgent plist；runner 保证 launchd 进程仍在交付根 `.venv` 中。
- [`tests/webapp/test_webapp.py`](../../tests/webapp/test_webapp.py)：9 项测试。
- [本地 Web 服务手册](../LOCAL_WEB_SERVICE.md)、[决策记录](../../config/decisions/20261229-aksignal-v2.1-local-web-service.md)
  以及 README / AGENTS / ARCHITECTURE* / PROJECT_STRUCTURE / RESEARCH_PRODUCTS / dashboards README 入口更新。
- 版本 `2.1.0`：`VERSION`、`pyproject.toml`、`uv.lock` 一致。

## 实机核验

| 项 | 结果 |
|---|---|
| `svc status --group work` | `aksignal  agent  yes  running  30122  8765  200  work` |
| `svc restart aksignal` | 成功，随后 `/api/health` = 200 |
| `svc down aksignal` → `svc up aksignal` | 端口按预期停止后恢复，`/api/health` = 200；重新 bootstrap 后加载 plist 的新 runner |
| 启动解释器 | launchd `program = /bin/bash` → runner → `.venv/bin/python`；`lsof` 显示 `.venv/lib/python3.13/site-packages/yaml`（不是系统 site-packages） |
| `svc doctor` | 与本服务相关 0 fail / 0 warn |
| `/api/health` | `ok=true`, `version=2.1.0`, `api_contract=v1`, `expected_as_of=2026-12-28`, `counts.total=9`（FRESH=1, FIXED_SNAPSHOT=2, MANUAL_INPUT_PENDING=2, STALE_DATA_ASSET=2, STALE_PRODUCT=2） |
| `/` | 200，`text/html; charset=utf-8`，9 张产品卡片，服务端渲染时间 `2026-12-29 08:58` |
| `/products/etf-volume-watch/` | 200，361 KB HTML；`audit.html`（同目录）200 |
| `/api/products/etf-risk-calculator` | 200，含 generation / data_dependencies / freshness 定义 |
| 目录穿越 `/products/<id>/../../../config/...` | 404 |
| `Host: evil.example` | 403；`POST /api/products` → 405（`Allow: GET, HEAD`）；`HEAD` → 200 空 body |
| 未知产品 / 未知路由 | 404 |

## 回归与自动化

| 项 | 结果 |
|---|---|
| `make verify`（`.venv-verify`，含离线 socket 审计钩子） | 通过：lock / uv pip check / runtime 导入与 Parquet / ruff / **833 passed, 17 subtests passed** |
| 全量 pytest（`.venv/bin/python -m pytest -q tests`） | **833 passed, 17 subtests passed**（v2.0.1 基线 824 + 新增 9） |
| `ruff check src scripts tests dashboards` | All checks passed |
| `python -m scripts.maintenance.check_runtime` | Runtime imports and Parquet round trip OK |
| `python -m src.research.product_registry check` | Registry check OK: 9 products |
| `make web-check` | `{"ok": true, "service": "aksignal", "version": "2.1.0", ...}` |
| `test_release_version.py` | 版本三处一致（已包含在全量中） |

`tests/webapp/test_webapp.py` 覆盖：Registry 投影与计数、产物改变后下一次 API 请求返回新数据日
（无需重启）、首页服务端渲染、`/products/<id>/` 与同目录附属文件、无尾斜杠 308、未知产品、
目录穿越 404、非法 Host 403、写方法 405、HEAD、健康检查身份、HTML 转义、svc 清单块与
plist/runner 约定。测试用 `socket.socketpair()` 直接驱动真实的 `RequestHandler`，不发出
`socket.connect` / `getaddrinfo`，因此在 CI 的离线 socket 审计钩子下同样通过。

## 边界

- `dashboards/index.html` 与 `make dashboards-index` 仍保留为离线快照与观察池 delivery 的
  首页校验对象；本次没有改 `etf_watchlist_delivery.py` 或 `update_catalog.py`，也没有重新
  生成 index.html（工作树中已有的 2026-12-28 数据更新不是本次改动）。
- 没有修改 DSH 自动化任务；ETF 观察池每交易日 20:30 的单次 poll 不变。
- Web 只读：没有写接口、无采集、无命令执行、无指针切换；默认仅回环监听，无认证，不可对外暴露。
- 本机 svc 清单 `~/.config/svc/services.toml`、LaunchAgent plist 和运行日志是主机运行配置，
  不属于 Git 交付；登记脚本可重放。

## 复现

```bash
.venv/bin/python -m pytest -q tests/webapp
.venv/bin/python -m pytest -q tests
ruff check src scripts tests dashboards
svc status --group work
make web-check
curl -s http://localhost:8765/api/products | head
```

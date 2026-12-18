# Market Facts 日报退休档案 · 2026-12-18

本目录是统一 Market Facts 日报的退役档案入口。日报已于 2026-12-18 经用户确认退役，不再恢复定时生产；九个研究产品及其现有产物的入口见 [dashboards/index.html](../../../dashboards/index.html)。

## 归档内容

- `documents/`：原日报展示、调度、Hub 接入和历史审查文档。`ARCHITECTURE_MAP_pre_retirement.md` 是退役前的架构图文本快照。
- `config/`：原日报专用的 `observation_snapshots.json`、`observation_identity_issues.json`。
- [ARCHIVE_MANIFEST.json](ARCHIVE_MANIFEST.json)：日报专用运行证据的 in-place 归档清单。列出 62 个不含研究产物的日报 run 目录、35 个检查点文件、70 个调度器状态/日志文件，并明确列出 **17 个被排除的含 `outputs/research` 的 run 目录**（Basket Compare 等研究资产）。

## 归档方式

`.run_day` 和 `data/` 为本地忽略目录。为保留完整证据且不扩大 Git 仓库，日报专用运行文件**原地保留、未移动、未删除**，由 `ARCHIVE_MANIFEST.json` 标记为退役只读证据。归档操作不改变这些历史文件；活动入口全部由版本库中的代码/目录修改完成。

禁止把整个 `.run_day/runs/**` 当作日报归档。所有含 `outputs/research` 的 run 目录被清单列为 `preserved_research_runs`，不属于归档范围。

## 当前运行信息

活跃研究产品为：AZ 仓位观察、75万手 ETF 均线观察、ETF 风险计算器、新能源汽车产业观察、ashare-cycle、Holdings Dashboard、IC500 Full Trend、A-Shape V2、Basket Compare V2。

- 统一日报：**retired**；无恢复入口。
- 唯一保留的定时研究/发布链：75万手 ETF 观察池；本阶段未改其调度、资产 `latest` 或已有发布产物。
- 退役说明与共享资产保留清单见 [MARKET_FACTS_DAILY_RETIREMENT.md](../../MARKET_FACTS_DAILY_RETIREMENT.md)。

## 证据完整性

- 归档清单由退役当日的主工作区 `.run_day` 读取生成；包含每个日报 run 的 `state.json` 摘要、字节数，以及每个 checkpoints/scheduler 文件的相对路径。
- 退役前的完整内容可由 Git 提交 `7b19687dd3a9e72ead49db292139a2ac9a8d9b23` 及本分支的 Git 历史追溯。
- `data/sources`、`data/legacy`、`data/audits` 中原始行情/审计数据未因日报退役删除；`.run_day/runs` 中研究产品的历史目录亦未纳入本档案。

# ETF 观察池运行与回退

生产观察池已完成独立部署和首次定时交付验收。

## 正式运行与只读检查

2026-12-21 首次切换至 `78d9fb9`。以下路径为该主机布局。后续版本以实际部署清单、已加载命令和定时回执为准。

| 对象 | 位置或入口 | 职责 |
|---|---|---|
| 运行根 | `~/.local/share/aksignal/watchlist` | `current.json` 记录激活版本，`releases/<sha>/deployment.json` 固定源码、解释器环境及交付根 |
| 交付根 | `~/Documents/github/AKsignal` | 保留资产、首页和历史证据。工作树 `.venv` 用于本地命令及首版应急回退 |
| 观察池 | svc 的 `aksignal-etf`，单一 LaunchAgent 标签见下文 | 每 30 秒轮询。上海时间 20:30 起按交易日尝试，21:45 交付截止，22:30 告警。Scheduler 直接调用同版本 daily，负责采集、验收、发布与首页同步 |
| 其余八个产品 | [产品登记](../config/research_products.yaml) | 按需、人工输入或固定快照。按各自入口更新，不接管观察池指针 |
| 原统一日报 | `aksignal-daily` | 已禁用，保留历史记录，不恢复 |

在部署主机执行以下只读检查，不启动任务。

```bash
svc status
launchctl print "gui/$(id -u)/com.aksignal.etf-watchlist-daily"
runtime="$HOME/.local/share/aksignal/watchlist"
state="$HOME/Documents/github/AKsignal/data/sources/etf_adjusted/v1.1/watchlist_daily_750k"
cat "$runtime/current.json"
readlink "$state/latest"
cat "$state/scheduler/current.json"
```

1. 核对已加载 program、`AKSIGNAL_RELEASE`、工作目录及退出码。轮询间隙进程可处于空闲状态。svc 只管理服务生命周期。
2. 对照 `scheduler/agent.log`、`scheduler/current.json`、`runs/<日期>/<attempt.id>.json` 的交易日、定时标志、运行 SHA、Python 和环境摘要。区分最近一次任务和当前激活记录。
3. 按回执版本核对 `delivery/<版本>.json`、`versions/<版本>/release.json`、文件摘要与当前指针。验收时比对固定观察池的 317 个唯一代码、日期、质量和价格锚点，以及首页、ETF 报告摘要及九个 Registry 链接。首次交付于 21:44:46 完成，次日 08:47 复验通过。

## 发布权限与回退

工作树中的 `make watchlist-daily` 和 Registry 中 75 万手 ETF 观察池的本地发布命令仅用于隔离验证。禁止从交付树直接发布、切换或回滚观察池版本。首页只展示托管说明。其余八个产品遵循各自登记的生成方式和写入授权。首页刷新也会写入文件。

### 写入边界与授权维护

本版保护运行账户下的固定交付目录及上述运行根 `current.json` 登记的交付目录。固定目录在激活记录缺失时仍受保护。开发测试使用物理隔离目录，禁止把状态目录或子目录链接到正式资产。只读入口为 `--status` 和 `--dry-run`，缺少首页锁时无法确认首页同步。

- 定时和人工写入共用身份检查。非托管进程不得在受保护目录运行写入型 daily 或轮询任务，包括影子构建、`--publish`、`--publish-version` 和 `--rollback`。`--scheduled` 和环境变量不能代替身份检查。
- 人工维护须单独获授权，按下文检查空闲窗口，核实托管版本与启动配置。使用 `scheduler_spec(runtime)` 返回的工作目录、环境及同一物理版本，通过 `src.common.watchlist_runtime.command(code, "src.research.etf_watchlist_daily", *args)` 构造隔离命令。仅传获批操作及已审核版本。结束后复核 latest、回执、首页及回滚暂停状态。身份失效时停止并恢复有效托管部署。
- 守卫仅作用于包含本次变更的入口，无法限制历史副本或操作系统文件写入。合并不会更新已部署版本、旧工作树或现有首页。下文首版应急切换只保留原机演练条件，不向新版非托管进程授予写权限。

### 空闲切换前检查

首版回退和恢复托管入口的两份 plist 均设置了 `RunAtLoad=true`，加载即启动轮询。22:30 是告警点，次日上午仍可能补跑上一交易日。切换前两个方向都要重新核对以下条件，不能仅凭进程空闲或已过交付窗口判断安全。

1. 确认操作获授权、处于交付窗口外、无在途任务，切换时所需锁均能安全取得。锁忙或配置漂移立即停止。
2. 按上海时间、收盘及 20:30 开放条件核对 `active_date`。日历须在覆盖期内，最近应交付交易日须与正式回执一致。
3. 核对该日 `DELIVERED` 回执、latest 目标、已验收版本及报告摘要一致，首页校验通过且 ETF 卡片指向同一版本。
4. 检查调度回执、重试时间、未决复核、回滚暂停及首页同步状态。确认没有待补跑、待重试、待审核或待修复任务。

这些是人工前置检查，切换脚本不会代为确认全部条件。任一项不满足或无法核实，停止空闲切换，另行制定并授权故障恢复方案。

### 托管版本变更

1. 构建并校验候选，保存旧部署记录及启动配置，确认回退能力并完成上述空闲检查。
2. 获授权后激活候选，核对 `current.json` 中的目标 SHA、交付根和部署清单摘要。托管代码回滚也须先验证 previous 版本并完成指针切换。
3. 确认指针后再调用 `scheduler_spec(runtime)`，据此生成并加载同标签 plist。提前读取会得到旧命令，指针变化也不会自动更新已加载命令。
4. 核对 launchctl 的解释器、工作目录、版本变量与退出状态，再核对下一次定时交付的运行身份。若激活后加载失败，停止正常发布流程，在授权范围内恢复经验证的旧部署及匹配的启动配置并复核两者。不能安全恢复时升级为故障处理，禁止只换回旧 plist 后继续运行。

调度入口切换和代码回滚均应保持产品 latest 不变。产品回滚单独改变交付版本，须独立授权。

### 首版调度入口应急回退

首版没有 previous。以下是 P5.2D 原机空闲窗口演练的操作，仅适用于原始配置。先核对运行根 `launch/` 下的 switch.py、original.plist、managed.plist、实际加载配置和旧工作树依赖。旧树 `b750492` 缺少后续事件摘要修复，空闲演练未验证它能交付新交易日。无法确认兼容时停止，勿将其作为正常发布入口。

仅在通过上述全部空闲检查后，才可从 `~/Documents/ChatGPT/Aksignal` 执行下列回退。该目录及脚本是本机运维材料，未随仓库分发。

```bash
manager/.venv-verify/bin/python -I -B "$HOME/.local/share/aksignal/watchlist/launch/switch.py" original p52d/restore
```

恢复同一托管入口须重新完成全部空闲检查并确认配置匹配，使用模式 `managed` 及新的证据前缀。两个方向均须复查 launchctl、运行回执和产品指针，保留切换前后的证据。不要用此脚本部署其他 SHA。


## 路径和所有权

- 管理命令从工程工作树的 `.venv-verify` 执行，先运行 `make install`。项目根目录禁止裸跑 uv sync 或 uv run。
- `RUNTIME_ROOT` 是独立、可信、仅部署用户可写的绝对物理路径，放在工程和交付目录之外。每个完整 Git SHA 对应 `releases/<sha>/`，含固定源码、配置、辅助脚本、FAF 规则、Makefile、锁文件和专属 .venv。不会复制开发树 .env、行情或首页。uv 按锁仅安装 runtime，底层 CPython 3.13.5 解释器须持续可用。部署目录不可移动或原地编辑。
- `DELIVERY_ROOT` 是稳定的交付工作区，保留 `data/`、`dashboards/` 及 Basket 所需的 `.run_day/runs/` 相对布局。数据根为此目录下的 data。部署不迁移数据，也不会创建缺失的生产状态目录。首页生成按版本读取 Registry、算子、配置和已跟踪的专题来源定义，按交付根读取报告和回执。所有新版首页写入者在 `dashboards/.catalog.lock` 上互斥。切换前必须确认旧版写入者已退出。
- 交付根下的 `data/sources/etf_adjusted/v1.1/watchlist_daily_750k/` 继续管理产品版本、latest、状态和运行锁。资产根和调度状态目录不能通过符号链接重定向。先备好两个现有锁文件、可验证的产品版本及历史输入。不能把空目录当作有效生产环境。

动态 sources.json 和报告统一读取交付根，定义、算子和日历取自版本目录。写入前检查状态目录及本次检查点路径，拒绝符号链接重定向。latest 只接受指向 versions 直接子目录的相对链接。Dashboard 校验、必要的刷新和交付回执共用 .catalog.lock。

## 临时环境操作

以下命令仅用于已准备合成资产和锁文件的隔离环境。先核对两个根目录均为临时物理目录，不得继承生产路径。

```sh
# RUNTIME_ROOT 和 DELIVERY_ROOT 指向临时目录，RUNTIME_SHA 为评审过的完整提交。
export RUNTIME_ROOT DELIVERY_ROOT RUNTIME_SHA
make runtime-build
make runtime-check
make runtime-activate
make runtime-status
```

首次激活 A 后没有 previous，单版本演练到此结束。若要验证 A → B → A，在同一临时环境将 RUNTIME_SHA 改为另一个已评审的完整提交 B，重新执行上面的构建、检查、激活和状态查询。确认当前为 B、previous 为 A 后才可执行 `make runtime-rollback`，随后用 `make runtime-status` 核对当前已恢复为 A，并确认产品指针未变。

1. build 用 git archive 读取明确提交，拒绝覆盖已有版本。构建时记录 deployment.json，含源码及配置文件摘要、uv.lock 摘要、解释器版本、依赖版本、交易日历摘要、构建时间和物理路径。构建失败清理本次新建目录，不改变当前部署。仅部署受信任的 Git 提交。
2. check 用候选自身解释器校验摘要、依赖、必要归档路径、最新产品文件清单、行情 Manifest 和观察池覆盖。缺失、版本不兼容或预检期间产品切换时停止。按上海日期核对 XSHG 覆盖，到期前 30 天内告警。核验基准 Manifest、证据审计、观察池与事件摘要、逐标的索引以及必要 CSV 和 Parquet 字段，不认证全部历史证据、Swift/PDFKit 执行能力、外部来源或完整重放一致性。
3. activate 和 rollback 依次持有 deploy.lock、scheduler/run.lock、run.lock，任何一把锁忙即失败。持锁重新预检，先归档前一份部署回执到 history，再原子替换唯一指针 current.json。切换失败以 current.json 为准。rollback 重新验证上一版本及其 Manifest 摘要，不修改产品 latest、rollback.json 或数据。首次激活没有上一版，原 LaunchAgent 的切回另行处理。
4. status 查询部署记录及启动参数，不代表服务已加载。生成固定版本启动配置时使用 `scheduler_spec(runtime)` 一次性取得物理命令、cwd 和环境。受管 Python 使用 -I -B，工作目录仅用于解释历史证据相对路径，导入路径固定为版本目录。子任务直接运行同版本 daily 模块。调度器和发布者分别取得运行锁后复核当前 SHA 与 Manifest，拒绝过期进程。持锁核对 Python 版本及已安装包名和版本摘要。运行回执附带 runtime_sha、runtime_python 和 environment_sha256。托管子任务成功须退出码为零且身份一致。没有注册第二个调度器。
5. 不将生产凭证写入部署清单或提交。管理工具不自动清除旧版本，回退窗口内保留前版及独立环境。若生产根仍位于原仓库下，禁止清理、移动或覆盖其正式资产。

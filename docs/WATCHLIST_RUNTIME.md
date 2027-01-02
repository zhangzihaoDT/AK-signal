# ETF 观察池运行与回退

> **V2.1.1（2026-12-29）**：静态 `dashboards/` 目录已退役删除。每日交付不再写首页/校验首页，改由 `delivery.verify_published` 校验 `latest` → `release.json` → `etf_volume_watch.html` 摘要与日期；回执只写被 Git 忽略的 `data/` 状态，**每日生产零 Git 变更**。下文涉及“首页/目录同步/首页锁/catalog”的历史描述不再适用；当前交付字段为 `delivery_verified` 与 `report_sha256`/`release_sha256`（见 [LOCAL_WEB_SERVICE.md](LOCAL_WEB_SERVICE.md)）。

> **V2.2.1 Scheduler Catch-up（2026-12-31，代码候选，未激活）**：五个固定槽位均可为从未执行的目标启动首次生产；已有自动失败仍按原有条件重试，已验收交付的目标零行情退出。目标不一致、回滚暂停、人工复核、非可重试失败、冷却与上限仍阻断。**五条 DSH 投递任务已 active，无需新建或修改；当前托管 runtime 仍为 2.2.0，V2.2.1 激活须另行授权。** 只读进度见 `/api/products/etf-volume-watch/progress` 与 Web 目录卡片。

**当前调度（2026-12-31 09:45 Asia/Shanghai 只读核验）**：主 Agent 已用 `schedule_list` 核实以下五条 DSH 自动化任务均为 active，均投递到同一会话 `session-4a61c231-5d5d-4d4f-92a4-a6a93fab913f`。这只证明任务配置状态，未实际触发任务，也未验证 live delivery。

| 上海时间 | 重复日期 | DSH 任务 ID | 状态 |
|---|---|---|---|
| 20:30 | 周一至周五 | `schedule-579bfcc0-56b1-4738-8654-9569aa523ebc`（「AKsignal ETF 观察池每日更新」） | active |
| 21:05 | 周一至周五 | `schedule-e39e388f-6058-4b6a-99b7-6ddd3545424b` | active |
| 21:35 | 周一至周五 | `schedule-56791765-6747-4167-862e-98dd0f6471de` | active |
| 22:30 | 周一至周五 | `schedule-9c81e379-a2fd-410a-b232-ed3040fb2af0` | active |
| 08:40 | 周二至周六 | `schedule-b9ef06f0-069f-4824-900b-8a6488bc3d80` | active |

五条任务指令均按本槽位 occurrence 与目标日只做时钟/窗口前置校验；交易日、首轮、`pending`、冷却、重试上限、人工复核、已交付等判断均交给 scheduler。均从 `~/.local/share/aksignal/watchlist/current.json` 动态读取托管 SHA，以该版本的 `etf_watchlist_scheduler` 只 poll 一次；满足执行条件时才调用同版本 `etf_watchlist_daily --date <目标日> --publish --scheduled`，完成采集、验收、发布和交付校验（`delivery.verify_published`）。

同次只读核验确认 `current.json.sha` 仍为 `adefbeef7fb63012f45e26effe94f3270786b65a`，`releases/<sha>/VERSION` 为 **2.2.0**；**2027-01-02 再次只读复核这两个本机文件，结果未变**，此次复核不代表重新核验 DSH 配置或实际投递。当前版本中，错过 20:30 首轮后，后续四槽位仍无法对从未执行的目标首次补跑；已有自动失败则按条件重试。V2.2.1 增加的是 scheduler 的首次执行能力，启用只需另行授权切换托管 runtime，无需新建、修改或手动触发既有五条 DSH 任务。

只有有效窗口内的真实 DSH 投递才 poll 一次；目标非交易日不生产，迟到或窗口外不运行，不会在任意唤醒时补跑。08:40 只对应前一自然日的交易日目标。全部槽位错过仍需人工处理；用户在本会话明确说「重跑 ETF 观察池」后才执行一次人工补跑。

原 `com.aksignal.etf-watchlist-daily` LaunchAgent 已 `bootout` 并 `disable`，plist 已删除，svc 清单的 `aksignal-etf` 条目已移除；没有 30 秒轮询，也没有唤醒后的自动补跑。下文涉及 launchd 的切换/回退步骤只作为 2026-12-21 至 2026-12-26 的历史，不再适用于当前调度。

## V2.2.1 Catch-up + Retry（代码候选，待授权激活）

五个时点的 DSH 任务均已 active；以下为 V2.2.1 激活后的行为，每个时点仍须有真正的 DSH 投递；`etf_watchlist_scheduler` 只做一次确定性 poll，
不 sleep、不注册新服务。预定窗口为计划时刻起 10 分钟，窗口之外只读退出。

| 上海时间 | 槽位 | 只处理的目标与条件 |
|---|---|---|
| 周一至周五 20:30 | `2030` | 当日交易日目标；首次执行或符合条件的重试 |
| 周一至周五 21:05 | `2105` | 当日从未执行则首次执行；已有自动失败则条件重试 |
| 周一至周五 21:35 | `2135` | 同上；已有待补状态必须绑定同一目标 |
| 周一至周五 22:30 | `2230` | 同上；沿用警戒线与一次逾期告警 |
| 周二至周六 08:40 | `0840` | 前一自然日的交易日目标，首次执行或末次条件重试；周六可补周五 |

门控顺序：本地时钟/迟到窗口 → 目标日 → 回滚暂停 → 最新交付校验 → 人工复核 →
槽位去重 → 判定首次执行或重试 → 目标绑定 → 重试上限 → 上次回执与冷却。
窗口仍包含计划时刻后第 10 分钟；周日/周一早晨不会追溯补周五，非交易日晚间不运行。

- **已交付**：必须通过 `latest`、交付回执和报告摘要/日期验证，后续投递零行情退出。
- **从未执行**：五个槽位统一检查首次执行资格，先落盘 `RUNNING` 回执，再调用原 daily 链。
  同目标的 `pending`、`scheduler/current.json`、`last_run.json` 或目标目录下的
  scheduler/runs JSON（包括无 slot 的残缺回执）均不能当作无历史目标；20:30 也不能
  绕过手动-only 失败、冷却、`Retry-After` 或不可重试失败。
  后续槽位仍拒绝异目标 `pending`；20:30 保留新交易日开轮语义，可开启新目标替代旧 pending。
- **已有自动执行**：五个槽位的自动回执均可作为首轮证据，后续走原 pending 绑定、
  允许重试类、冷却、`Retry-After`、槽位去重与最多四次重试。首次 Catch-up 标记
  `attempt_kind=INITIAL`，后续为 `RETRY`，手动为 `MANUAL`；旧回执无需迁移。
  后续槽位的首次执行不计作重试，但不会获得额外槽位。首次失败写入真实的 daily
  运行记录、scheduler 回执和 pending；不是仅在内存中改一个返回值。
- **不满足生产条件**：维持阻断。`NO_INITIAL_ATTEMPT` 保留用于手动-only 或无法确认
  自动首轮的残缺上下文，不能借 Catch-up 绕过手动/自动隔离。已有失败不能伪装成首次执行。

`scheduler/pending.json` 记录当前待补目标的 `target`、已尝试槽位、最早允许重试
`next_retry_at` 和下一候选检查 `next_check_at`。没有剩余有效槽位时，回执与
只读进度明确显示 `manual_required` / “待人工处理”。运行回执的 `slot` 保留
`2030`/`2105`/`2135`/`2230`/`0840`，`scheduled_at` 是本次预定时刻。
`next_retry_at` 的 30 分钟（`DELIVERY_VERIFY` 为 2 分钟）从本槽位的预定时刻起算，
不是从迟到的实际 poll 秒数起算，因此 21:05/21:35 的槽位不会因几秒偏差被跳过；
更长的 `Retry-After` 仍可延后下一次检查。首次自动投递若在次晨发生，新的
`enabled.from` 绑定原目标日，避免把本次交付误记为启用前未知状态；已有 enabled 记录不改写。

**手动补跑（显式授权）**：用户在本会话明确说「重跑 ETF 观察池」后，使用同版本
托管 runtime 的 scheduler 命令附加 `--manual --date <目标交易日>` 只执行一次。
它不要求命中固定槽位，也不受首轮历史、`pending`、冷却或重试上限限制；但目标日必须
显式给出且为日历内、未到未来的交易日，仍持有同一把 scheduler 运行锁，继续检查
托管身份、回滚暂停、未决人工复核、最新交付校验，并走同一 daily
`--publish --scheduled --manual` 发布与验收链（`--manual` 只解除“目标已被新日替代”
的槽位检查，不解除回滚/复核/发布许可/摘要校验等发布保护）。手动失败也如实报告，再次
复跑仍需新的用户指令；不会自动进入轮询循环。

**激活顺序（另行授权）**：

1. 在隔离环境验证 V2.2.1 候选，并只读复核现有五条 DSH 任务仍 active、时间/会话及动态读取 SHA 的指令一致。
2. 获授权并完成下文空闲切换检查后，激活 V2.2.1 托管 runtime，核对 `current.json`、VERSION 与部署清单。
3. 保持五条 DSH 任务不变；下一次有效投递会从 `current.json` 自动读取新 SHA，无需新建、修改任务或扩展时点。
4. 核对实际投递回执的运行身份、`attempt_kind`、`pending`、后续槽位回执与 Web 进度；没有实际回执时不得宣称 live delivery 已验收。

切换前仍是 2.2.0 runtime 的首轮/条件重试行为，即使已有五条 active 投递任务，错过 20:30 后仍无法首次补跑。

只读进度由 `etf_watchlist_progress.project` 从已有 `last_run.json`、`progress.json`、
`scheduler/<目标>/*.json`、`scheduler/current.json`、`pending.json` 与 `latest/release.json` 投影，不采集、不写盘、
不切换版本；Web 目录卡片显示一行摘要，`GET /api/products/etf-volume-watch/progress`
返回 `phase`、`probe`、`earliest_retry_at`、`next_check_at`、`manual_required` 与
`data_trade_date`。例如“正式数据 12/28 · 目标 12/29 · 新浪抽查 0/6 · 等待 ·
腾讯及公告尚未检查 · 下次检查 12-29 21:05”。
从未执行但仍有候选窗口时为 `WAITING_FIRST`，包括当前尚未过期的 10 分钟窗口；
错过所有晚间槽位仍显示次晨 08:40，08:50:00 仍有效，08:50:01 才转人工处理。
Scheduler 子进程启动失败等没有 daily 回执的情形，也从 scheduler 回执恢复失败和冷却信息。
`next_check_at` 表示代码定义的候选槽位；五条 DSH 任务已只读核实 active，但该字段不保证实际投递成功；
窗口内展示的预定时间可以早于当前时刻。页面/API 始终只读，不主动触发 Catch-up。

## 正式运行与只读检查

2026-12-21 首次切换至 `78d9fb9`；2026-12-26 调度触发改为 DSH 自动化任务；2026-12-29 曾激活 `02f64b1`（V2.1.1，静态首页退役）。2026-12-31 09:45 只读核验时，`current.json` 已指向 `adefbeef7fb63012f45e26effe94f3270786b65a`（2.2.0），五条 DSH 任务均 active，V2.2.1 尚未激活。以下路径为该主机布局；后续状态以实际部署清单、运行回执和 DSH 任务详情为准。

| 对象 | 位置或入口 | 职责 |
|---|---|---|
| 运行根 | `~/.local/share/aksignal/watchlist` | `current.json` 记录激活版本，`releases/<sha>/deployment.json` 固定源码、解释器环境及交付根 |
| 交付根 | `~/Documents/github/AKsignal` | 保留资产和历史证据。工作树 `.venv` 用于本地命令及首版应急回退 |
| 观察池 | 上述五条 active 的 DSH 自动化任务 | Asia/Shanghai 周一至周五 20:30、21:05、21:35、22:30，周二至周六 08:40；动态读取 current.json，有效窗口内每次真实投递只 poll 一次，scheduler 决定是否调用同版本 daily。当前 runtime 为 2.2.0；V2.2.1 激活无需调整任务 |
| 其余八个产品 | [产品登记](../config/research_products.yaml) | 按需、人工输入或固定快照。按各自入口更新，不接管观察池指针 |
| 原统一日报 | `aksignal-daily` | 已禁用，保留历史记录，不恢复 |

原 `com.aksignal.etf-watchlist-daily` 与 svc 的 `aksignal-etf` 已停用并移除（`launchctl print` 查不到，`svc status` 没有此条）；历史回执留在 `scheduler/`。

在部署主机执行以下只读检查，不启动任务。

```bash
runtime="$HOME/.local/share/aksignal/watchlist"
state="$HOME/Documents/github/AKsignal/data/sources/etf_adjusted/v1.1/watchlist_daily_750k"
cat "$runtime/current.json"
readlink "$state/latest"
cat "$state/scheduler/current.json"
launchctl print "gui/$(id -u)/com.aksignal.etf-watchlist-daily"   # 预期：Could not find service
svc status                                                        # 预期：没有 aksignal-etf
```

在 DSH 自动化任务页面或用 `schedule_list` 做只读检查：按上表五个 ID 分别核对 active、Asia/Shanghai 时区、周一至周五四个晚间时点及周二至周六 08:40，下一次计划时间须符合各任务自身规则。确认五条均投递到上述同一会话，提示词仅做本槽位 occurrence/目标日的时钟与窗口前置校验，并从 `current.json` 动态读取 SHA、运行该版本 scheduler 一次。交易日、首轮、pending、冷却、重试上限、人工复核与已交付判断交给 scheduler；不要把只读检查变成新建、修改或手动触发任务。任务 active 与下一次计划时间不构成实际投递成功的证据。

1. 核对 `current.json` 的 SHA、`manifest_sha256` 与 `releases/<sha>/deployment.json`。同时核对 `releases/<sha>/VERSION`；2026-12-31 09:45 的基线为 `adefbeef7fb63012f45e26effe94f3270786b65a` / 2.2.0。五条 DSH 任务每次触发都从 `current.json` 取激活版本；激活 V2.2.1 不需要调整 DSH，也不需要或允许重新生成、加载已退役的 launchd plist。
2. 对照 `scheduler/current.json`、`runs/<日期>/<attempt.id>.json` 的交易日、`scheduled` 标志、运行 SHA、Python 和环境摘要。区分最近一次任务和当前激活记录。
3. 按回执版本核对 `delivery/<版本>.json`、`versions/<版本>/release.json`、文件摘要与当前指针。验收时比对固定观察池的 317 个唯一代码、日期、质量和价格锚点，以及 `report_sha256`、`delivery_verified` 与 Web 服务九产品目录。首次交付于 21:44:46 完成，次日 08:47 复验通过。

## 发布权限与回退

工作树中的 `make watchlist-daily` 和 Registry 中 75 万手 ETF 观察池的本地发布命令仅用于隔离验证。禁止从交付树直接发布、切换或回滚观察池版本。其余八个产品遵循各自登记的生成方式和写入授权。

### 写入边界与授权维护

本版保护运行账户下的固定交付目录及上述运行根 `current.json` 登记的交付目录。固定目录在激活记录缺失时仍受保护。开发测试使用物理隔离目录，禁止把状态目录或子目录链接到正式资产。只读入口为 `--status` 和 `--dry-run`。

- 定时和人工写入共用身份检查。非托管进程不得在受保护目录运行写入型 daily 或轮询任务，包括影子构建、`--publish`、`--publish-version` 和 `--rollback`。`--scheduled` 和环境变量不能代替身份检查。
- 人工维护须单独获授权，按下文检查空闲窗口，核实托管版本。使用 `scheduler_spec(runtime)` 返回的工作目录、环境及同一物理版本，通过 `src.common.watchlist_runtime.command(code, "src.research.etf_watchlist_daily", *args)` 构造隔离命令。仅传获批操作及已审核版本。结束后复核 latest、回执及回滚暂停状态。身份失效时停止并恢复有效托管部署。
- DSH 定时提示同样只复用当前托管 runtime：读取 `current.json` 的 SHA，以 `-I -B`、cwd 为交付根、`AKSIGNAL_RELEASE=<sha>` 执行同版本 `etf_watchlist_scheduler` 一次。它不绕过上面的身份检查，也不授予其它写入能力。
- 守卫仅作用于包含本次变更的入口，无法限制历史副本或操作系统文件写入。合并不会更新已部署版本、旧工作树或现有产物。

### 空闲切换前检查

当前没有常驻或轮询的调度进程。做版本切换前仍须在空闲窗口确认：

1. 操作获授权；`scheduler/current.json` 不是 `RUNNING`，没有在途 poll 或 daily，所需锁均能取得。锁忙或配置漂移立即停止。
2. 按上海时间、收盘及 20:30 开放条件核对 `active_date`。日历须在覆盖期内，最近应交付交易日须与正式回执一致。
3. 核对该日 `DELIVERED` 回执、latest 目标、已验收版本及报告摘要一致，`delivery_verified` 为真且 `report_sha256` 与 release 一致。
4. 检查未决复核、回滚暂停及交付校验状态。确认没有待补跑、待重试、待审核或待修复任务。

这些是人工前置检查，切换脚本不会代为确认全部条件。任一项不满足或无法核实，停止空闲切换，另行制定并授权故障恢复方案。

### 托管版本变更

1. 构建并校验候选，保存旧部署记录，确认回退能力并完成上述空闲检查。
2. 获授权后激活候选，核对 `current.json` 中的目标 SHA、交付根和部署清单摘要。托管代码回滚也须先验证 previous 版本并完成指针切换。
3. 不需要新建或修改既有五条 DSH 任务，也不需要重新生成或加载 plist：下一次有效 DSH 投递读取 `current.json` 自动使用新 SHA。确认当前没有在途任务后即可；在途任务持有锁，会拒绝过期进程。
4. 核对下一次定时交付的运行身份（`runtime_sha`、`environment_sha256`、`runtime_python`）与部署清单一致。若激活后失败，在授权范围内恢复经验证的旧部署并复核；不能安全恢复时升级为故障处理。

调度入口切换和代码回滚均应保持产品 latest 不变。产品回滚单独改变交付版本，须独立授权。

### 首版调度入口（已退役）

2026-12-26 已移除 watchlist 的 LaunchAgent；首版 plist 切换/回退脚本不再适用，相关操作和证据只保留历史记录。不要重新生成或加载 `com.aksignal.etf-watchlist-daily`。

### 手动复跑

只有用户在本会话明确说「重跑 ETF 观察池」才执行，且只执行一次：

1. 若 `scheduler/current.json` 是 `RUNNING`，等该次尝试结束，不要并发。
2. 用与定时任务相同的托管 runtime 命令（读取 `current.json` 的 SHA，`-I -B`，cwd 为交付根，`AKSIGNAL_RELEASE=<sha>`）运行 `src.research.etf_watchlist_scheduler --manual --date <目标交易日>` 一次，并按输出和 `delivery/<版本>.json` 复核 latest、数据日与 `delivery_verified`。
3. 必须显式传 `--manual --date`（只有 `--date` 或只有 `--manual` 都会被拒绝）。
   它仍会检查运行锁、托管写身份、回滚暂停、未决人工复核、最新交付校验；目标日显式
   传入，不会推成当前活跃日期。手动路径解除的是固定槽位/冷却限制，不解除发布保护。
4. 结果是失败就如实报告；再次复跑仍需新的用户指令，不要轮询或自动循环。

## 路径和所有权

- 管理命令从工程工作树的 `.venv-verify` 执行，先运行 `make install`。项目根目录禁止裸跑 uv sync 或 uv run。
- `RUNTIME_ROOT` 是独立、可信、仅部署用户可写的绝对物理路径，放在工程和交付目录之外。每个完整 Git SHA 对应 `releases/<sha>/`，含固定源码、配置、辅助脚本、FAF 规则、Makefile、锁文件和专属 .venv。不会复制开发树 .env 或行情。uv 按锁仅安装 runtime，底层 CPython 3.13.5 解释器须持续可用。部署目录不可移动或原地编辑。
- `DELIVERY_ROOT` 是稳定的交付工作区，保留 `data/` 及 Basket 所需的 `.run_day/runs/` 相对布局（V2.1.1 起 `dashboards/` 已删除）。数据根为此目录下的 data。部署不迁移数据，也不会创建缺失的生产状态目录。交付校验按交付根读取 `latest`、release 与报告；daily 只写 `data/` 下被 Git 忽略的状态，不再生成首页，也没有 `.catalog.lock`。
- 交付根下的 `data/sources/etf_adjusted/v1.1/watchlist_daily_750k/` 继续管理产品版本、latest、状态和运行锁。资产根和调度状态目录不能通过符号链接重定向。先备好两个现有锁文件、可验证的产品版本及历史输入。不能把空目录当作有效生产环境。

动态 sources.json 和报告统一读取交付根，定义、算子和日历取自版本目录。写入前检查状态目录及本次检查点路径，拒绝符号链接重定向。latest 只接受指向 versions 直接子目录的相对链接。交付回执只写 `data/.../watchlist_daily_750k/delivery/`，没有首页锁；交付校验为 `delivery.verify_published`。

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
3. activate 和 rollback 依次持有 deploy.lock、scheduler/run.lock、run.lock，任何一把锁忙即失败。持锁重新预检，先归档前一份部署回执到 history，再原子替换唯一指针 current.json。切换失败以 current.json 为准。rollback 重新验证上一版本及其 Manifest 摘要，不修改产品 latest、rollback.json 或数据。
4. status 查询部署记录及启动参数，不代表服务已加载。`scheduler_spec(runtime)` 仍用于取得固定版本的物理命令、cwd 和环境。受管 Python 使用 -I -B，工作目录仅用于解释历史证据相对路径，导入路径固定为版本目录。子任务直接运行同版本 daily 模块。调度器和发布者分别取得运行锁后复核当前 SHA 与 Manifest，拒绝过期进程。持锁核对 Python 版本及已安装包名和版本摘要。运行回执附带 runtime_sha、runtime_python 和 environment_sha256。托管子任务成功须退出码为零且身份一致。当前外部定时触发统一由上述五条 DSH 投递任务承担，共用同一托管 scheduler；没有 launchd 注册，也没有第二个调度器。
5. 不将生产凭证写入部署清单或提交。管理工具不自动清除旧版本，回退窗口内保留前版及独立环境。若生产根仍位于原仓库下，禁止清理、移动或覆盖其正式资产。

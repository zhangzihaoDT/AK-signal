# ETF 观察池运行隔离（P5.2B）

当前阶段交付部署工具和临时环境演练。线上仍由原 LaunchAgent 使用开发树，未切换服务。
以下命令只针对测试人员已准备的隔离目录和合成资产。完整影子重放与正式切换分别属于 P5.2C、P5.2D。

## 路径和所有权

- 管理命令从工程工作树的 `.venv-verify` 执行，先运行 `make install`。项目根目录禁止裸跑 uv sync 或 uv run。
- `RUNTIME_ROOT` 是独立、可信、仅部署用户可写的绝对物理路径，放在工程和交付目录之外。每个完整 Git SHA 对应 `releases/<sha>/`，含固定源码、配置、辅助脚本、FAF 规则、Makefile、锁文件和专属 .venv。不会复制开发树 .env、行情或首页。uv 按锁仅安装 runtime，底层 CPython 3.13.5 解释器须持续可用。部署目录不可移动或原地编辑。
- `DELIVERY_ROOT` 是稳定的交付工作区，保留 `data/`、`dashboards/` 及 Basket 所需的 `.run_day/runs/` 相对布局。数据根为此目录下的 data。部署不迁移数据，也不会创建缺失的生产状态目录。首页生成按版本读取 Registry、算子、配置和已跟踪的专题来源定义，按交付根读取报告和回执。所有新版首页写入者在 `dashboards/.catalog.lock` 上互斥。切换前必须确认旧版写入者已退出。
- 交付根下的 `data/sources/etf_adjusted/v1.1/watchlist_daily_750k/` 继续管理产品版本、latest、状态和运行锁。资产根和调度状态目录不能通过符号链接重定向。先备好两个现有锁文件、可验证的产品版本及历史输入。不能把空目录当作有效生产环境。

动态 sources.json 和报告统一读取交付根，定义、算子和日历取自版本目录。写入前检查状态目录及本次检查点路径，拒绝符号链接重定向。latest 只接受指向 versions 直接子目录的相对链接。Dashboard 校验、必要的刷新和交付回执共用 .catalog.lock。

## 临时环境操作

```sh
# RUNTIME_ROOT 和 DELIVERY_ROOT 指向临时目录，RUNTIME_SHA 为评审过的完整提交。
export RUNTIME_ROOT DELIVERY_ROOT RUNTIME_SHA
make runtime-build
make runtime-check
make runtime-activate
make runtime-status
# 另一个 SHA 经过 build / check / activate 后才有上一版
make runtime-rollback
make runtime-status
```

1. build 用 git archive 读取明确提交，拒绝覆盖已有版本。构建时记录 deployment.json，含源码及配置文件摘要、uv.lock 摘要、解释器版本、依赖版本、交易日历摘要、构建时间和物理路径。构建失败清理本次新建目录，不改变当前部署。仅部署受信任的 Git 提交。
2. check 用候选自身解释器校验摘要、依赖、必要归档路径、最新产品文件清单、行情 Manifest 和观察池覆盖。缺失、版本不兼容或预检期间产品切换时停止。按上海日期核对 XSHG 覆盖，到期前 30 天内告警。核验基准 Manifest、证据审计、观察池与事件摘要、逐标的索引以及必要 CSV 和 Parquet 字段，不认证全部历史证据、Swift/PDFKit 执行能力、外部来源或完整重放一致性。
3. activate 和 rollback 依次持有 deploy.lock、scheduler/run.lock、run.lock，任何一把锁忙即失败。持锁重新预检，先归档前一份部署回执到 history，再原子替换唯一指针 current.json。切换失败以 current.json 为准。rollback 重新验证上一版本及其 Manifest 摘要，不修改产品 latest、rollback.json 或数据。首次激活没有上一版，原 LaunchAgent 的切回另行处理。
4. status 查询部署记录及启动参数，不代表服务已加载。后续独立启动器应使用 `scheduler_spec(runtime)` 一次性取得物理命令、cwd 和环境。受管 Python 使用 -I -B，工作目录仅用于解释历史证据相对路径，导入路径固定为版本目录。子任务直接运行同版本 daily 模块。调度器和发布者分别取得运行锁后复核当前 SHA 与 Manifest，拒绝过期进程。持锁核对 Python 版本及已安装包名和版本摘要。运行回执附带 runtime_sha、runtime_python 和 environment_sha256。托管子任务成功须退出码为零且身份一致。没有注册第二个调度器。
5. 不将生产凭证写入部署清单或提交。管理工具不自动清除旧版本，回退窗口内保留前版及独立环境。若生产根仍位于原仓库下，禁止清理、移动或覆盖其正式资产。

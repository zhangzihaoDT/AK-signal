# 数据资产发现

从仓库根目录运行以下只读命令。独立工作树先按 README 准备隔离验证环境。

```sh
make assets-list PYTHON=.venv-verify/bin/python
make assets-check PYTHON=.venv-verify/bin/python
```

列表给出逻辑资产、管理入口、来源约束、存储位置、读写方式、发布与保留规则。产品列只反映 [Research Product Registry](../config/research_products.yaml) 直接登记的依赖。没有列出消费者的资产可能仍服务于公共模块、历史回放或其他项目，不能据此清理。

## 如何核对

默认检查在干净工作树中运行。它验证字段、唯一 ID 和存储路径、管理入口、来源契约、随代码分发的配置及产品资产引用。登记的运行时来源和外部输入只检查声明，不请求行情或打开外部持仓文件。

需要确认本机文件时，显式传入已授权的交付根。检查只读路径，不重建缺失文件。

```sh
make assets-check PYTHON=.venv-verify/bin/python ASSET_DELIVERY_ROOT="$HOME/Documents/github/AKsignal"
```

- `config/` 和 `.agents/` 使用当前代码根。交付根提供 `data/` 以及专题动态来源清单。路径必须相对，通配符只允许独立的单层 `*`，链接解析后不得越过所选根。
- 交付检查要求每项在用或保留资产至少匹配一个路径。目录存在不代表逐日覆盖、内容摘要或行情质量通过。继续使用资产自己的 Manifest、质量门及 [观察池运行手册](WATCHLIST_RUNTIME.md) 核验正式批次。
- `assets-check` 不判断产品新鲜度。需要检查产品或交易日历时分别使用 `make products-check`、`make calendar-check`。校验通过不授予任何写入或发布权限。

## 登记约定

[资产目录](../config/data_assets.yaml) 仅登记稳定定义。运行日期、实时质量和当前版本从实际证据读取。来源策略、算法和正式指针仍由原有模块管理。

| 字段 | 含义 |
|---|---|
| id、name | 全局逻辑身份与展示名称。数据域和其中独立消费的加工分区可以分别登记 |
| status | active 为在用，retained 为仍须保留且允许引用的证据，retired 禁止活跃产品直接依赖 |
| owner、source_contract | 管理模块或人工维护说明，以及来源契约或实际读取规则的仓库路径 |
| storage | 相对存储位置或固定层级模式 |
| reader、producer | 推荐读取入口和生产职责，属于说明文本，不由本工具执行 |
| publication、retention | 可见性、版本切换及保留限制 |

新增研究依赖时，先查已有 ID。所有 `kind: asset` 必须匹配目录中的 ID 和路径。交易日历仍采用产品侧的 config 类型，并与资产目录核对。其他业务配置由产品登记维护。产品特有的 role、运行时适配器和外部人工输入只在产品登记中描述。目录不反向导入研究代码。

例如，观察池、ETF 风险计算器和新能源汽车观察共同引用 `etf-watchlist-adjusted-750k`。候选历史批次另行登记，不自动改变正式 latest。资产保留规则见[存储说明](../data/README.md)。

"""
AKSignal 顶层命令路由

职责：
  识别用户要执行的子系统，转发到对应的 CLI 入口。
  不包含个股、行业或 ETF 的业务逻辑。

Market Facts 统一日报及其 run-day 命令已退役；本入口只保留仍在使用的
数据维护与研究入口：

  python src/main.py etf <command>           → ETF 行情采集与事实计算
  python src/main.py research basket compare → 独立篮子研究
  python src/main.py data benchmark refresh  → 基准数据维护
"""

from __future__ import annotations

import sys
from pathlib import Path

# 确保 src/ 和项目根目录均在 sys.path 上，使模块入口和脚本入口一致
_this_dir = str(Path(__file__).resolve().parent)
_project_root = str(Path(__file__).resolve().parent.parent)
for p in [_project_root, _this_dir]:
    if p not in sys.path:
        sys.path.insert(0, p)

def main() -> None:
    argv = sys.argv[1:]

    if not argv or argv[0] not in ("etf", "research", "data"):
        print(
            "AKsignal: 该命令已退役或未知。可用入口：etf / research / data；"
            "Market Facts 日报已退役（见 docs/MARKET_FACTS_DAILY_RETIREMENT.md）。",
            file=sys.stderr,
        )
        raise SystemExit(2)

    cmd = argv[0]
    if cmd == "etf":
        from src.etf_signal.cli import main as etf_main
        sys.argv = [sys.argv[0], *argv[1:]]
        etf_main()
        return

    if cmd == "research":
        from src.research.cli import main as research_main
        sys.argv = [sys.argv[0], *argv[1:]]
        research_main()
        return

    if cmd == "data":
        from src.data_refresh.cli import main as data_main
        sys.argv = [sys.argv[0], *argv[1:]]
        data_main()
        return



if __name__ == "__main__":
    main()

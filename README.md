# 交易大师 · 多策略模拟交易竞技场

交易大师在本机同时运行 12 个模拟交易个体。它们共享沪深市场行情，各自独立选股、管理仓位、记录成交和复盘。打开浏览器即可比较不同策略的资金曲线和交易记录。程序不连接券商，也不会发出真实订单。

## 快速开始

推荐在 Windows 上使用 Python 3.10 或更高版本。主程序和网页看板使用 Python 标准库。桌面浮窗需要包含 Tcl/Tk 的 Python 安装。首次运行需要联网获取行情与交易日历。

```powershell
git clone https://github.com/WGJDZT/trading-master-arena.git
cd trading-master-arena
python -X utf8 app.py
```

程序会在本机生成默认配置和独立账本，并打开 [交易看板](http://127.0.0.1:8788/)。首次建立股票池和日线缓存需要一些时间。看板关闭后引擎仍会运行。在另一个终端进入同一项目目录，执行 `python -X utf8 app.py --stop` 即可正常退出。

| 常用操作 | 命令 |
| --- | --- |
| 启动引擎并跳过自动打开浏览器 | `python -X utf8 app.py --background` |
| 查看服务状态 | `Invoke-RestMethod http://127.0.0.1:8788/health` |
| 核对已有账本 | `python -X utf8 app.py --check` |
| 单独打开桌面盯盘横条 | `python -X utf8 watch_window.pyw` |
| 查看启动参数 | `python -X utf8 app.py --help` |

## 看板与桌面盯盘

- **竞赛排名**支持比较当日和累计表现，查看日内资金线、月度资金 K 线以及最近七个工作日的回放。
- **个体详情**提供持仓市值、候选股日 K、成交流水分时图和买卖点。运行档案区分当前异常与已经恢复的历史记录。
- **复盘笔记**汇总成交盈亏、胜率、各策略自己的成功率指标和持股周期。
- **桌面盯盘**可在看板中绑定个体，也可右键切换。拖到任务栏的空白处松手即可贴边。支持全透明背景、锁定股票和涨跌幅提醒。

交易时段内，浮窗单独查询当前股票或 ETF，正常情况下约每 1～2 秒请求一次。行情源可能连续返回相同报价。个体仍按共享行情独立决策，浮窗的报价只用于显示和提醒。预估买卖点及复核时间会随行情和持仓变化。

## 策略与数据

默认个体包括尾盘隔夜、低位挖掘、龙头打板、趋势做 T、突破追涨、跌停反核、竞价高开、多因子、配对回归、低波轮动、日历效应和高频做 T。默认每个个体独立使用 30 万元模拟资金。

| 位置 | 用途 |
| --- | --- |
| [arena/config.py](arena/config.py) | 默认个体、初始资金、交易时段和费用参数 |
| [arena/strategies](arena/strategies) 和 [arena/quant](arena/quant) | 交易策略和量化信号 |
| [arena/agent.py](arena/agent.py) 和 [arena/store.py](arena/store.py) | 个体运行、模拟成交和 SQLite 持久化 |
| [web](web) | 浏览器看板 |
| [tools](tools) | 历史持仓周期分析工具，部分脚本需要自行准备对应日期的本地数据 |
| [tests](tests) | Python 测试与网页交互测试 |

首次运行会生成 `data/agents.json` 及 `data/agents/<个体编号>/paper.sqlite3`。本地运行数据、备份和回放导出均已加入 `.gitignore`。迁移到新电脑时，若需保留已有记录，请先正常停止引擎，再单独备份整个 `data/` 目录。

## 可选功能

**资金曲线归档**可单独保留分钟表格，也可以安装视频依赖生成 MP4。

```powershell
python -X utf8 archive_curves.py --tables-only
python -m pip install -r requirements-video.txt
python -X utf8 archive_curves.py
```

**Windows 登录自启**适合需要长期运行的环境。先退出手动启动的引擎，再运行以下命令。请勿在同一台电脑上为多个副本重复注册同名任务。

```powershell
.\install-task.ps1
Start-ScheduledTask -TaskName TradingMaster-8788
```

若需在工作日定时归档，再运行 `.\install-archive-task.ps1`。这两个任务使用当前 Windows 用户身份运行。

## 本地测试

```powershell
python -B -X utf8 -m unittest discover -s tests -p "test_*.py"
```

安装 Node.js 后，还可用 `node tests/candidate_ui.js`、`node tests/reviews_ui.js` 和 `node tests/trade_points_ui.js` 等脚本验证交互。浏览器冒烟测试另需 Playwright。

行情和交易日历来自外部服务，可能延迟或暂时不可用。模拟成交受行情采样、手续费和撮合规则影响，复盘统计仅描述本地模拟结果。

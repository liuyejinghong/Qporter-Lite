# QPorter Lite 最终开发文档

## 1. 项目定位

**QPorter Lite** 是一个面向 **Binance U 本位合约** 的轻量级策略框架，服务于一条固定使用路径：

1. **本地回测**
2. **连接 Binance Testnet 全自动运行**
3. **切换 Binance Live 全自动运行**

它不是完整量化研究平台，也不是高频交易系统。  
它的目标是做一个：

- 可复制
- 可开源分发
- 可被 AI coding agent 快速接手
- 可快速新增策略
- 可做基础调参
- 可从回测平滑走到 testnet / live

的个人与小团队交易脚手架。

---

## 2. 目标用户

QPorter Lite 面向的是这类用户：

- 会使用命令行
- 会使用 Codex / Claude Code / OpenCode / ChatGPT 这类 AI coding agent
- 愿意改 YAML、少量 Python，或者通过会话让 AI 改代码
- 希望把项目 `git clone` 下来后尽快跑通

它不是给完全不会技术的人准备的 GUI 产品。

---

## 3. 核心边界

### 3.1 明确保留

QPorter Lite 保留这些能力：

- 模块化策略
- 本地回测
- Binance Testnet 全自动执行
- Binance Live 全自动执行
- 基础风控
- 结构化日志 / 审计 / 告警
- 基础调参
- 快速开始命令
- 自检命令
- GitHub 分发友好
- 面向 AI agent 的项目说明
- 策略注册与管理能力

### 3.2 明确弱化或不做

QPorter Lite 不做或明显弱化这些：

- 因子挖掘平台
- 多策略实验管理平台
- Walk-forward / rolling optimization
- 复杂研究型数据仓库
- 高级组合资金分配
- 高频盘口级撮合
- 多交易所统一调度
- 项目内部自建自然语言解析引擎
- 重型多策略批量优化编排系统

---

## 4. 正确运行路径

QPorter Lite 不是“抽象三模式并列”，而是固定路径：

### Step 1：本地回测

用途：

- 验证策略逻辑
- 验证配置
- 生成基础报告
- 做基础调参

### Step 2：Binance Testnet

用途：

- 全自动执行
- 验证真实下单链路
- 验证订单、持仓、日志、告警、对账

### Step 3：Binance Live

用途：

- 全自动执行
- 仅在 testnet 验证通过后启用
- 必须带安全开关

---

## 5. 自动化与安全边界

### 5.1 自动化程度

- backtest：自动运行
- testnet：全自动
- live：全自动

### 5.2 必须具备的安全开关

- live 二次确认
- emergency stop
- 只读模式
- 下单失败告警
- 关键配置检查
- testnet 先行原则

---

## 6. 自然语言策略的定义

这一点非常关键。

QPorter Lite **不在项目内部实现自然语言 parser**，也**不引入额外的自然语言规则库**来做“文本转策略 DSL”。

自然语言理解来自：

- Codex
- Claude Code
- OpenCode
- ChatGPT
- 其他大模型会话

QPorter Lite 本身负责提供的是：

- 稳定的策略模板
- 稳定的配置模板
- 固定的策略接口
- 固定的目录结构
- 给 AI agent 的说明文件
- 指定的输入目录

所以“自然语言构建策略”的真实流程是：

1. 用户在会话里描述策略，或给策略链接，或把策略文档放到指定目录
2. AI agent 阅读并理解
3. AI agent 按 QPorter Lite 的模板生成：
   - `config/strategies/<strategy>.yaml`
   - `src/qporter_lite/strategy/<strategy>.py`
4. 用户检查后先回测，再进 testnet，再进 live

也就是说：

**自然语言不是直接驱动交易，而是驱动 AI agent 生成可维护的策略文件。**

---

## 7. 策略系统

### 7.1 设计目标

策略必须：

- 模块化
- 可独立管理
- 可在 backtest / testnet / live 复用
- 不直接访问交易所 API
- 能被 AI agent 按模板稳定生成

### 7.2 策略主路径

QPorter Lite 的主路径是：

**用户主要通过 AI agent 会话生成策略，再由 agent 改 YAML / Python 模板。**

也允许手动改 Python，但这不是主入口。

### 7.3 策略文件位置

- Python 策略：`src/qporter_lite/strategy/`
- 策略配置：`config/strategies/`

### 7.4 Strategy 抽象基类

```python
class StrategyBase(ABC):
    strategy_id: str
    version: str

    @abstractmethod
    def on_bar(
        self,
        data: pd.DataFrame,
        position: PositionSnapshot | None,
        account: AccountSnapshot | None,
    ) -> list[SignalEvent]:
        ...

    @abstractmethod
    def build_order_intents(
        self,
        signals: list[SignalEvent],
        config: StrategyRuntimeConfig,
    ) -> list[OrderIntent]:
        ...
```

### 7.5 策略边界

策略只负责：

- 读取行情
- 产生信号
- 生成订单意图

策略不负责：

- 直接请求 Binance API
- 直接维护订单状态
- 直接写账户状态
- 直接处理交易所特有字段

---

## 8. 策略注册与管理

Lite 版必须有一个**像 skills 一样可管理**的策略系统。

### 8.1 管理目标

用户需要能看到：

- 当前系统有哪些策略
- 策略名称
- 策略描述
- 创建日期
- 最近更新时间
- 来源类型
- 当前状态

### 8.2 registry 形式

采用：

**文件为主，启动时扫描生成 registry 视图**

不以数据库作为主存储。

这样更适合：

- GitHub 分发
- 手动修改
- AI agent 直接编辑
- 版本控制

### 8.3 每个策略建议包含 manifest 信息

建议用 `manifest.yaml` 或从策略配置里抽取这些字段：

- `strategy_id`
- `strategy_name`
- `display_name`
- `description`
- `tags`
- `created_at`
- `updated_at`
- `source_type`
  - `built_in`
  - `ai_generated`
  - `manual`
  - `imported`
- `entry_file`
- `config_file`
- `status`
  - `active`
  - `draft`
  - `archived`

### 8.4 命名规则

- 用户提供名字，就用用户的
- 用户不提供名字，就根据策略特征自动生成一个名字

例如：

- `sma_cross_15m_20_60`
- `donchian_breakout_1h_20`
- `rsi_reversion_15m_30_70`

### 8.5 必须支持的 CLI

```bash
qporter strategy list
qporter strategy show <strategy_id>
qporter strategy scaffold <strategy_id>
qporter strategy archive <strategy_id>
```

---

## 9. 内置策略

QPorter Lite 默认内置两套主流、简单、稳妥的策略模板：

### 9.1 `sma_cross`

双均线交叉趋势策略。

用途：

- 最适合演示模块化策略
- 最适合演示参数调优
- 最容易让朋友理解

### 9.2 `donchian_breakout`

Donchian 通道突破策略。

用途：

- 经典突破策略
- 和均线交叉形成两种不同的范式
- 适合作为第二个标准模板

注意：  
“内置”表示它们是演示和起步模板，不表示保证盈利。

---

## 10. 调参模块

### 10.1 Lite 版为什么保留调参

Lite 版虽然不是研究平台，但如果完全没有调参，就不够实用。

它至少要支持这种问题：

- 均线窗口怎么选
- breakout 窗口怎么选
- 止损止盈怎么选
- 阈值怎么选

### 10.2 调参边界

Lite 版调参是：

- 单策略
- 少量参数
- 本地回测驱动
- 简单目标函数
- 轻量可理解

#### 这里“单策略”的定义

指的是：

**一次 optimize run 只针对一个策略进行参数搜索。**

这不代表系统里只能有一个策略。  
系统里可以有很多策略，你可以分别对它们调参，但 Lite 版默认不做“一个命令批量编排 10 个策略一起优化”的重型实验平台。

### 10.3 默认调参方式

QPorter Lite 默认主路径：

- `grid`
- `random`

可选进阶：

- `optuna`

也就是：

- 对朋友暴露的默认入口是 grid/random
- Optuna 作为进阶选项保留

### 10.4 调参输出

每次调参任务至少输出：

- 参数组合
- 总收益
- 最大回撤
- 胜率
- 交易次数
- 排名
- 最优参数
- 完整试验记录
- 排行榜

### 10.5 CLI

```bash
qporter optimize run sma_cross --method grid
qporter optimize run sma_cross --method random
qporter optimize run sma_cross --method optuna
```

---

## 11. 回测系统

### 11.1 回测定位

QPorter Lite 的回测是**最小可用且可信度足够**的回测，不是高精度研究仿真平台。

### 11.2 必须支持

- Binance U 本位合约
- BTCUSDT 起步
- 多空
- market / limit / stop
- 手续费
- 基础滑点
- 收益曲线
- 交易记录
- 订单日志
- 简单报告

### 11.3 不强求

- funding 精细建模
- 强平精细仿真
- 高频撮合
- 复杂订单链
- walk-forward

### 11.4 回测输出档位

Lite 版采用“中配”输出：

- 总收益
- 最大回撤
- 胜率
- 交易次数
- 每笔交易明细
- 订单日志
- 简单报告文件

---

## 12. 执行系统

### 12.1 执行层职责

执行层负责：

- 接收 `OrderIntent`
- 下单 / 撤单
- 查询订单
- 查询持仓
- 查询账户
- 对账
- 紧急停机

### 12.2 模式划分

#### backtest

- 使用本地 broker simulator

#### testnet

- 连接 Binance Futures Testnet
- 自动执行
- 全量记录日志

#### live

- 连接 Binance Futures Production
- 必须先通过 testnet
- 必须显式确认
- 必须启用安全开关

### 12.3 执行适配器边界

所有 Binance 交易所字段必须收敛在 adapter 层，不允许散落在策略和通用核心模块中。

---

## 13. 风控

Lite 版保留的最小风控集：

- 最大仓位
- 最大杠杆
- 固定止损
- 固定止盈
- emergency stop
- live 二次确认
- 下单失败告警
- 单日亏损熔断
- 只读模式

这些已经足够覆盖 Lite 版的安全底线。

---

## 14. 日志 / 审计 / 告警

### 14.1 必须保留的日志分类

- app log
- strategy log
- execution log
- audit log

### 14.2 每条关键日志最少字段

- `timestamp`
- `level`
- `event_type`
- `run_id`
- `mode`
- `strategy_id`
- `symbol`
- `message`
- `payload`

### 14.3 审计目的

必须能支持以后回答这些问题：

- 这笔单为什么下了？
- 当时策略信号是什么？
- 用的是哪版配置？
- 用的是哪版策略文件？

### 14.4 告警渠道

Lite 版只做：

- **Telegram**

不做邮件，不做企业 IM。

---

## 15. Onboarding 与自检

### 15.1 Onboarding

Onboarding 改为 **AI agent 优先**。

不是写长篇环境配置教材，而是做一个快捷引导，告诉用户还缺什么关键输入。

#### `qporter onboard`

重点检查和提示：

- 是否存在 `.env`
- 是否配置了 Binance Testnet API Key / Secret
- 是否配置了 Binance Live API Key / Secret
- 是否配置了 Telegram Bot Token
- 是否配置了 Telegram Chat ID
- 当前有哪些内置策略可以直接跑
- 下一步先运行什么命令

人真正需要关心的关键输入，主要是：

- Binance API Key / Secret
- Binance Testnet API Key / Secret
- Telegram Bot Token
- Telegram Chat ID

其他很多安装细节，可以由 AI agent 自己理解和处理。

### 15.2 Self-check

必须正式提供：

```bash
qporter doctor
```

检查项建议：

- `.env` 是否存在
- 关键环境变量是否存在
- 配置文件是否能加载
- 示例策略是否能加载
- 数据目录是否存在
- 本地回测链路是否可用
- Binance Testnet API 是否可连通
- Telegram 是否可发送测试消息（可选）

目标是：

**让别人 clone 下来后，快速知道卡在哪。**

---

## 16. GitHub 分发视角

QPorter Lite 预期放在 GitHub 给朋友 clone 使用，所以必须有：

- `README.md`：给人看
- `AGENTS.md`：给 Codex / Claude Code / OpenCode 看
- `docs/quickstart.md`
- `docs/strategy_authoring.md`
- `docs/live_safety.md`
- `.env.example`

如果有策略文档输入习惯，可选保留：

- `inputs/strategy_specs/`

这个目录是可选目录，不是强制主路径。

---

## 17. 推荐项目结构

```text
qporter-lite/
├─ README.md
├─ AGENTS.md
├─ .env.example
├─ pyproject.toml
├─ Makefile
│
├─ config/
│  ├─ base.yaml
│  ├─ env/
│  │  ├─ backtest.yaml
│  │  ├─ testnet.yaml
│  │  └─ live.yaml
│  ├─ exchange/
│  │  └─ binance_usdm.yaml
│  ├─ risk/
│  │  └─ default.yaml
│  └─ strategies/
│     ├─ sma_cross.yaml
│     ├─ donchian_breakout.yaml
│     └─ template.yaml
│
├─ docs/
│  ├─ quickstart.md
│  ├─ strategy_authoring.md
│  ├─ live_safety.md
│  ├─ logging_spec.md
│  └─ architecture.md
│
├─ inputs/
│  └─ strategy_specs/
│
├─ data/
│  ├─ raw/
│  ├─ curated/
│  └─ cache/
│
├─ artifacts/
│  ├─ backtests/
│  ├─ optimizations/
│  ├─ runs/
│  └─ reports/
│
├─ logs/
│  ├─ app/
│  ├─ strategy/
│  ├─ execution/
│  └─ audit/
│
├─ state/
│  └─ app.duckdb
│
├─ src/
│  └─ qporter_lite/
│     ├─ cli.py
│     ├─ core/
│     ├─ config/
│     ├─ data/
│     ├─ strategy/
│     ├─ strategy_registry/
│     ├─ backtest/
│     ├─ optimize/
│     ├─ execution/
│     ├─ logging/
│     ├─ services/
│     └─ storage/
│
└─ tests/
   ├─ unit/
   └─ integration/
```

---

## 18. 推荐 CLI

### 快速开始与自检

```bash
qporter onboard
qporter doctor
```

### 数据

```bash
qporter data sync --symbol BTCUSDT --timeframe 15m --start 2023-01-01
qporter data validate --symbol BTCUSDT
```

### 策略管理

```bash
qporter strategy list
qporter strategy show sma_cross
qporter strategy scaffold my_strategy
qporter strategy archive my_strategy
```

### 回测

```bash
qporter backtest run sma_cross --config config/strategies/sma_cross.yaml
qporter backtest report <run_id>
```

### 调参

```bash
qporter optimize run sma_cross --method grid
qporter optimize run sma_cross --method random
qporter optimize run sma_cross --method optuna
```

### 执行

```bash
qporter exec testnet sma_cross
qporter exec live sma_cross
qporter exec stop --reason "manual stop"
qporter exec reconcile
```

### 状态与日志

```bash
qporter logs tail execution
qporter status
qporter healthcheck
```

---

## 19. 第一批必须实现的内容

### 核心骨架

- `src/qporter_lite/cli.py`
- `src/qporter_lite/core/enums.py`
- `src/qporter_lite/core/models.py`

### 配置

- `src/qporter_lite/config/models.py`
- `src/qporter_lite/config/loader.py`
- `src/qporter_lite/config/resolver.py`

### 数据

- `src/qporter_lite/data/ingestion.py`
- `src/qporter_lite/data/catalog.py`
- `src/qporter_lite/data/resample.py`

### 策略

- `src/qporter_lite/strategy/base.py`
- `src/qporter_lite/strategy/template.py`
- `src/qporter_lite/strategy/sma_cross.py`
- `src/qporter_lite/strategy/donchian_breakout.py`

### 策略 registry

- `src/qporter_lite/strategy_registry/models.py`
- `src/qporter_lite/strategy_registry/scanner.py`
- `src/qporter_lite/strategy_registry/commands.py`

### 回测

- `src/qporter_lite/backtest/engine.py`
- `src/qporter_lite/backtest/broker.py`
- `src/qporter_lite/backtest/metrics.py`
- `src/qporter_lite/backtest/report.py`

### 调参

- `src/qporter_lite/optimize/grid_search.py`
- `src/qporter_lite/optimize/random_search.py`
- `src/qporter_lite/optimize/runner.py`
- `src/qporter_lite/optimize/report.py`
- 可选：`src/qporter_lite/optimize/optuna_runner.py`

### 执行

- `src/qporter_lite/execution/base.py`
- `src/qporter_lite/execution/modes.py`
- `src/qporter_lite/execution/ccxt_binance_usdm.py`
- `src/qporter_lite/execution/reconciler.py`
- `src/qporter_lite/execution/emergency.py`

### 日志与服务

- `src/qporter_lite/logging/setup.py`
- `src/qporter_lite/logging/audit.py`
- `src/qporter_lite/services/notifier.py`
- `src/qporter_lite/services/doctor.py`
- `src/qporter_lite/services/onboard.py`

---

## 20. Codex / AI agent 开发顺序

建议按这个顺序落地：

### Task 1

创建项目骨架、依赖、CLI 空命令。

### Task 2

定义核心模型与枚举。

### Task 3

实现 YAML 分层配置与 frozen config 输出。

### Task 4

实现数据下载、catalog、resample。

### Task 5

实现 `StrategyBase` 与内置策略：

- `sma_cross`
- `donchian_breakout`

### Task 6

实现策略 registry 与相关 CLI。

### Task 7

实现最小回测引擎与报告输出。

### Task 8

实现轻量调参：

- grid
- random
- 报告与排行榜

### Task 9

实现结构化日志与审计。

### Task 10

实现 `qporter onboard` 与 `qporter doctor`。

### Task 11

实现 Binance Testnet 执行链路。

### Task 12

实现 Live 安全开关与 emergency stop。

### Task 13

补 `AGENTS.md`、`quickstart.md`、`strategy_authoring.md`。

---

## 21. 编码约束

1. 先追求清晰，不追求花哨  
2. 每个策略一个独立文件  
3. 所有 Binance 字段统一收敛到 adapter 层  
4. 所有 run 必须生成 `run_id`  
5. 所有关键操作必须有结构化日志  
6. 所有 CLI 命令必须给出明确输出  
7. 配置应尽量可
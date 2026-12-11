# Coding Agent — 本地编码工作台

面向学习和工程验证的 Coding Agent。输入本机项目、目录或文件路径及任务描述，由模型调用工具读取、搜索和修改代码，交付差异、检查结果、完成说明与运行记录。

## 当前版本 V0.7

用户在同一段 Chat 中讨论项目、提交修改需求、查看补丁和检查结果，并能针对上一轮交付继续返工。账号模式支持项目成员与角色权限。PostgreSQL 保存任务与执行审批，Redis 保存登录会话，独立 Worker 领取任务时复核授权。工作台的直接编辑作用于本机文件，基准评测单独使用容器。

- **工作台验收**。两名管理员并发放行同一申请时只创建一条调度记录。11 月 25 日的集成复验通过 119 项 Python 测试、67 项前端测试和 8 个 Edge 页面观测点，使用脚本模型验证工作流。[集成验收](docs/v0.7/integration-acceptance-20261125.md)
- **Agent 评测**。SWE-bench Lite 留出题登记 6 题，启动 5 题，4 题通过官方评分。Terminal-Bench 2.1 新增题池冻结 26 题，启动 25 题，13 题通过；此前 40 题试跑单独统计。[SWE-bench 留出记录](docs/v0.6/harnesstax-sol-holdout-batch-02-result-20261121.md) · [Terminal-Bench 结果与口径](docs/v0.7/terminal-bench-results-20261202.md)

[工程状态](docs/status.md) · [项目计划](docs/plan.md) · [评测入口](evaluation/README.md)

## Agent Gateway V1.0 接入

Worker 支持显式启用 Agent Gateway 接入，通过可信任务配置连接 PostgreSQL 分布式预算账本，并在执行轨迹中记录请求 UUID、Attempt 和用量来源。配套标签为 `agent-gateway/v1.0.0`，Coding-Agent 保持 V0.7。 [接入与复现](docs/v0.7/gateway-integration.md)

## 已有能力

- **任务入口**：简化表单使用“本机路径 + 任务描述”，支持 Git 项目、子目录、普通目录和单文件；可选只读分析。高级表单保留阅读、修复和小功能三类契约。
- **执行方式**：简化入口默认直接修改目标、50 步、不执行测试；Git 目标也可选固定 commit 的独立 worktree。完整契约未指定模式时沿用 worktree。普通目录和单文件的非 Git 目标使用直接模式。
- **持久调度**：API 入队，独立 Worker 进程执行；默认 3 个线程槽位。重复提交同一轮不创建重复调度，相同根目录的直接任务串行执行。Worker 中断后保留材料并标记待核实，不自动续跑或重试。
- **修改与交付**：快照编辑核对文件哈希；直接模式保存执行前基线和执行后哈希，支持冲突检查后的显式撤回。结果分别展示模型停止原因、需求完成状态、实际检查和范围审查。
- **代码定位**：文件列表支持分页；字面搜索支持目录或单文件范围、续查及扫描完整性反馈。遇到数量限制、大文件或读取失败时展示覆盖缺口，行为见 [文件定位与搜索反馈](docs/code-discovery.md)。
- **任务管理**：删除到回收站、恢复及二次确认后的彻底删除。删除记录不撤回源码修改；永久删除会清除该轮材料和经核对的专属 worktree。
- **缓存与开发**：可选 Redis 读取缓存、PostgreSQL 连接池；API/Worker 支持开发自动重载，Worker 等待在途任务交付后重启。
- **固定实验**：保留 G/R/P 修复流程与独立验收。历史 browser-use #5998、pydantic-ai #10525 两项已知答案实验有本机独立通过记录，不代表一般成功率或上游贡献。

详细操作见 [任务创建与回收站](docs/simple-tasks.md)、[Worker 与撤回](docs/worker-pool.md)、[数据库](docs/database-tasks.md)和 [Redis 缓存](docs/redis-cache.md)。

## 启动工作台

要求 Python 3.11+、Git、可用的 PostgreSQL 数据库；Redis 可选。目标项目的测试依赖需要单独准备。以下命令在项目根目录执行。

本机默认 `coding-agent` Conda 环境已升级为 Python 3.12.14；后续 Evaluation 的 Harbor 0.25.0 要求 Python 3.12+。评估按固定小子集与预算运行，不预设全量基准资源。

```powershell
conda activate coding-agent
python -m pip install -r requirements.txt
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
```

在本机 `.env` 配置：

- `DATABASE_URL`：已创建数据库的连接地址，API 和 Worker 必需。连接用户需具备建表与读写权限。
- `LLM_PROVIDER=openai_compatible`、`LLM_PROFILE=gpt` 或 `qwen`，以及对应分组的 `MODEL`、`BASE_URL`、`API_KEY`。实际模型以配置为准，profile 只是分组标签；选中分组缺项不会借用另一分组。
- `REDIS_URL`：单用户模式下为可选读取缓存。账号模式需要 Redis 保存会话和登录限流计数。任务调度事实保存在 PostgreSQL。

分别在两个终端启动：

```powershell
# 终端一：API，本文统一使用 4176，匹配任务 CLI 的默认端口
conda activate coding-agent
python -m repo_agent.backend.app --port 4176
```

```powershell
# 终端二：独立 Worker，默认 3 个执行槽位
conda activate coding-agent
python -m repo_agent.backend.worker --workers 3
```

Chat 的 Worker 默认按声明的 128000 token 模型窗口估算输入预算，预留 2048 token 输出和 4096 token 额外空间；这不是自动发现的模型真实窗口。用 `--chat-context-tokens` 按所选模型调整，`--chat-tokenizer` 可指定 `tiktoken:<encoding>` 或 `hf:<本地 tokenizer.json>`。`auto` 仅适用于可识别的 GPT 系模型；其他模型须显式指定 tokenizer。兼容接口的聊天模板可能使本地计数与服务端用量有偏差，运行记录会标为估算。字节限制仅用于传输安全，不代表模型窗口。Chat 授权修改轮额外预留编码任务提示和工具增长空间；历史按预算选取后交给编码 Agent，实际编码循环每次决策继续检查预算。

讨论轮不再固定 8 次模型决策；Worker 默认以 `--chat-max-turn-tokens 250000` 和 `--chat-max-turn-seconds 600` 限制单轮累计资源。token 用量为输入估算加每次预留的输出上限，实际 Provider 用量仍单独记录。接近预算时模型只可根据已读取内容回答，不再提供工具。

打开 [本地工作台](http://127.0.0.1:4176)，填写路径和描述，保存后显式提交执行。仅保存需求不调用模型；Worker 启动后会领取数据库中已有的排队任务，可能随即调用模型。直接模式会修改你选择的本机目标，隔离模式需先准备 worktree。

API 不传 `--port` 时默认 **4173**，任务 CLI 默认 **4176**；使用其他端口时需在 CLI 子命令前传相同的 `--port`。API 与 Worker 的自定义数据、项目、运行和副本目录必须一致。

```powershell
python -m repo_agent.cli.task_cli --port 4176 list
```

简化路径入口会自动登记本机目标，不要求预先手写项目配置。已有项目配置继续兼容。原 `repo_agent.task_http`、`repo_agent.task_cli` 和 `repo_agent.import_task_history` 命令保留为薄入口；直接执行 CLI `python -m repo_agent` 继续兼容，不经过网页队列。

开发时可给 API 和 Worker 加 `--reload`。它不会立即中断在途任务，适用于本机开发；详细行为见 [Worker 文档](docs/worker-pool.md)。

### 本地账号模式

安装更新后的依赖，并配置 `DATABASE_URL` 与 `REDIS_URL`。从可信本地终端创建首个管理员及普通账号，密码通过交互提示输入。

```powershell
python -m repo_agent.cli.account_admin create operator --admin
python -m repo_agent.cli.account_admin create member
python -m repo_agent.backend.app --port 4176 --auth
```

账号工作台的独立 Worker 用 `python -m repo_agent.backend.worker --auth` 启动，并与 API 使用相同的工作台目录参数。Worker 领取时复核审批、账号和冻结范围。任务和执行申请详情可查看审计。[领取与审计实施记录](docs/v0.7/worker-authorization-audit-implementation-20261124.md)

账号模式通过 `--auth` 显式开启。同一工作台数据的 API 实例都应使用该选项。服务仅监听本机回环地址，账号模式适用于可信本机环境。实例管理员在「项目 → 成员与执行审批」启用已登记仓库，指定首位维护者。观察者读取项目记录，开发者提交讨论和编码申请，维护者还可管理成员和审查交付。编码申请由实例管理员放行后入队。

浏览器和 CLI 使用各自的会话。CLI 将会话凭据保存在操作系统凭据库，Windows 使用系统凭据管理器。会话最长八小时。连续五次失败后，该登录名在当前五分钟计数窗口内被限流。

```powershell
python -m repo_agent.cli.task_cli --port 4176 login operator
python -m repo_agent.cli.task_cli --port 4176 whoami
python -m repo_agent.cli.task_cli --port 4176 list
python -m repo_agent.cli.task_cli --port 4176 logout
python -m repo_agent.cli.account_admin disable member
python -m repo_agent.cli.account_admin enable member
```

退出撤销当前会话。成功退出后，即使 Redis 恢复较旧的会话数据，PostgreSQL 的撤销记录也会阻止旧会话恢复。禁用撤销该账号所有旧会话，启用后需要重新登录。会话 Redis 暂时不可用时，受影响的请求返回 `503`，客户端可保留当前凭据并重试。

任务 CLI 的 `enable-project <项目> <首位维护者>`、`members <项目>` 和 `set-member <项目> <登录名> <角色>` 与网页共用授权。在账号模式下，`start <任务编号>` 提交执行申请，可用 `requests <项目>`、`request-status <项目> <申请编号>` 查看。实例管理员使用 `approve` 或 `reject` 决定。见[项目权限与审批验收](docs/v0.7/project-access-acceptance-20261124.md)。

## 检查与结果如何理解

简化任务默认不运行测试。需要检查时，在高级设置中明确开启并提供检查目标；当前检查工具执行 pytest，不自动推断任意语言的构建或测试命令。

模型 `finish`、`completion.status`、检查通过及独立验收是不同结论。修改类任务无成功编辑时直接宣称完成会被反馈要求继续；“已有代码满足”“受阻”“未完成”须附说明。该规则改善交付记录，不保证需求一定实现。

离线示例与测试使用合成仓库或注入模型：

```powershell
conda activate coding-agent
python -m pip install pytest
python -m examples.offline_smoke
python -m pytest tests -q
node --test frontend/tests/task-ui.test.cjs
```

Node.js 仅用于前端检查，工作台静态页面无需 npm 构建。真实 PostgreSQL/Redis 集成测试需显式配置专用测试环境变量，见 [数据库测试](docs/database-tasks.md)和 [Worker 测试](docs/worker-pool.md)；跳过这些测试不等于真实集成通过。本轮检查范围见 [V0.4 状态报告](docs/v0.4/status.md)。

## 代码与材料

| 位置 | 职责 |
| --- | --- |
| `repo_agent/backend/` | HTTP、服务、任务仓储、契约与 Worker 入口 |
| `repo_agent/core/` | Agent 循环、Provider、工具、工作副本 |
| `repo_agent/experimentation/` | 固定版本准备、补丁导出与独立验收 |
| `repo_agent/infrastructure/` | 文件操作、锁、缓存、重载、路径解析和源码证据 |
| `repo_agent/cli/` | 任务客户端与显式历史导入 |
| `frontend/` | 本机工作台页面及前端检查 |
| `examples/fixtures/` | 受版本管理的冻结回归补丁 |
| `tests/` | 离线检查及可选外部服务集成测试 |

任务按“项目 → 需求 → 多轮运行”组织。新运行材料通常位于 `runs/<taskKey>/run_<ID>/`，Git 副本位于 `experiments/<project>/workspaces/`；旧目录兼容读取。数据库保存任务、调度和回收站状态，日志、Diff、直接修改基线等仍有文件材料。历史导入是显式操作，不会随正常启动迁移全部旧材料。

**`.env`、`runs/`、`experiments/` 和虚拟环境被 Git 忽略。** 上传源码与文档不等于备份数据库、工作副本、模型轨迹或完整实验材料；新克隆不自带本机历史。直接修改目标本身不因删除任务记录而回滚。

## 文档导航与下一阶段

- [V0.4 状态与收尾](docs/v0.4/status.md)、[后端结构](docs/backend-structure.md)
- [MVP 0.2 历史实验](docs/engineering-status-2026-10-29.md)、[V0.3 历史记录](docs/v0.3/README.md)
- [browser-use 实验手册](docs/experiment-01-runbook.md)、[pydantic-ai 实验手册](docs/experiment-02-runbook.md)

后续优先补充受控执行环境、任务停止/恢复策略、真实需求交付评测和调用成本测量。当前不宣称已支持安全沙箱、模型断点续跑、通用修复成功率、跨机器完整复现或多租户部署。

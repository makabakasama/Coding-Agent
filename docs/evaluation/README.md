# 组件评测 V1.0

统一入口检查 **254 个主项**，包含 19 个强制场景的 35 个变体，另按父项核对 **66 个子测试**。准入器自身有 24 个独立控制样本，单独计分。评测运行真实 Agent、仓库工具和合成检查进程，模型输入采用脚本或固定传输。结论限于离线组件行为，真实模型效果和独立业务验收见[基准评测入口](../../evaluation/README.md)。

## 安装与一次验收

在 Windows 的 Git 工作树根目录使用 Python 3.12、Git for Windows 和 PowerShell。推荐短路径及直接运行的 Python 解释器，例如独立 Conda 环境。安装阶段需要可用的软件包源，离线机器可从预先备好的本地 wheel 目录安装。pytest 版本固定以保持子测试事件和 JUnit 口径。Windows 的 Asia/Shanghai 时区由 tzdata 提供。

```powershell
python -m pip install --disable-pip-version-check pytest==9.1.1 tzdata
python -I -B -X utf8 scripts/check-components.py
```

[本地与 CI 共用命令](../../scripts/check-components.py) 先验证 24 个自测的完整身份及结果，通过后再执行一次全量。失败、漏项、额外或重复节点、跳过、子测试缺失、异常退出或证据不完整均阻断。主项已含强制变体，不能重复相加。全量通过时 JUnit 套件计数为 320，实际主项 testcase 为 254。

[GitHub Actions](../../.github/workflows/component-evaluation.yml) 在推送 main、pull_request 和手动触发时执行。工作流使用 windows-2022、直接解释器、只读仓库权限，不保留 checkout 凭据。在临时 runner 检出前关闭自动换行转换，启用 Git 长路径并关闭提交签名。安装后按上面的命令单次验收。步骤摘要显示计数，失败时尽可能给出不含参数的测试函数名。工作流不上传 runs/、原始日志、请求、轨迹或工作区。远端结果以对应提交的 Actions 运行记录为准。

## 单跑与本地两轮比较

```powershell
python -I -B -X utf8 scripts/run-component-evaluation.py --scope RR
python -I -B -X utf8 scripts/run-component-evaluation.py --scope mandatory
```

| 范围 | 主项 | 判据 |
|---|---:|---|
| TE | 40 | [工具执行、权限与进程](component-evaluation-main-20261214.md) |
| AL | 15 | [脚本循环与脚本自测](phase2-scripted-agent-loop.md) |
| PP | 44 | [Provider 协议](phase3-provider-protocol.md) |
| CM | 25 | [上下文管理](phase4-context-management.md) |
| PC | 40 | [进展与完成](phase5-progress-completion.md) |
| TI | 16 | [轨迹完整性](phase6-trace-integrity.md) |
| FA | 39 | [失败归属](phase7-failure-attribution.md) |
| RR | 26 | [中断、恢复与可靠性](phase9-runtime-reliability.md) |
| mandatory | 35 | [TE 强制项](phase1-main-coverage-plan.md) |
| all | 254 | 八个组件并集 221，另含 33 个兼容及专项主项 |

组件可交叉复用，单跑只能说明选中范围。[Phase 8](phase8-unified-regression.md) 历史基线为 230 项。[Phase 9 接入](phase9-unified-regression.md) 保留全部旧身份和强制标志，RR 复用 TE22、TE23，净增 24 项。首次与旧版比较应只出现这 24 项新增。

本地发布复验可在同一版本先执行一次共用命令，再把最后打印的全量目录传给第二轮。以下写法自动取该目录，单次 CI 无需历史目录。

```powershell
$first = python -I -B -X utf8 scripts/check-components.py
$first
if ($LASTEXITCODE -ne 0) { throw 'First run blocked' }
$full = $first | Where-Object { $_ -match '^runs[\\/]gate-[a-f0-9]{10}$' }
if (@($full).Count -ne 1) { throw 'No unique full run directory' }
python -I -B -X utf8 scripts/run-component-evaluation.py --scope all --compare $full
if ($LASTEXITCODE -ne 0) { throw 'Second run blocked' }
```

两轮使用不同进程和临时根。比较仅报告同范围的 added、removed、changed、subtests_changed。验收时核对两轮均通过、清单及源码一致且无预期之外的变化。一次 CI 通过只证明该次运行。

## 查证失败与维护基线

- 自测目录为 `runs/gate-self-*/`，全量或组件目录为 `runs/gate-*/`。全量先看 summary.md 和 result.json 的 ok、status、issues，再查 selection.json、events.jsonl、results.xml、console.log 和 manifest.json。自测失败直接查自测目录的 result.json 及控制台。所有原始材料仅在本地保留。
- FAIL 表示用例断言未通过，INFRA 表示执行或证据异常，UNCOVERED 表示未覆盖。结合日志复查归属。合成仓库内的预期失败、超时或拒绝可使外层用例通过。外层失败也可能来自环境。
- TE22 要求真实父子关系。部分 Windows venv 的 Scripts/python.exe 通过重定向启动器运行，子进程的父 PID 可能属于中间进程。若父 PID 不匹配，检查 process-evidence/observations.json，改用直接解释器重新执行。保留失败原件，不跳过 TE22。
- 有意变更范围时，先审查新增、移除、参数化身份和复用关系，更新[冻结清单](../../tests/component-evaluation.json)与[迁移断言](../../tests/test_component_evaluation.py)。按 UTF-8 文件字节将 CRLF 统一为 LF 后计算 SHA256，人工复核并更新[入口 PIN](../../scripts/run-component-evaluation.py)。如自测或数量改变，同步调整共用命令的独立预期。保留旧对照，先跑自测和相关范围，再做两轮全量比较。禁止按当前收集结果自动降低分母。
- 评测只传递必要的环境变量，禁用外部 pytest 插件自动加载，pytest 进程阻断网络和 dotenv 读取。子进程不自动继承 Python 审计钩子。仅运行已审查的样本，工作树和审计钩子都不能提供系统级隔离。无需真实 API、数据库、Docker 或外部服务。

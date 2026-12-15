# Coding-Agent 组件评测 · main 基线与工具执行验收

## TE22 修复后复验（2026-12-15）

**Windows 两轮均通过全部 24 个工具场景，包括 19 个强制项。** 修复基于下方的 main 基线加本地改动。原来两轮都在返回 2 秒后仍有子进程存活。修复后两轮都在工具返回后首次检查时观察到父子进程退出。夹具先记录 `survivors=[]`，再写入停止标记。Windows 时间戳可能相同，先后次序由[用例的执行顺序](../../tests/tool_execution/test_runtime.py#L157)确定。

| 离线检查 | 第一轮 | 第二轮 | 独立核对 |
|---|---|---|---|
| Windows TE22 | 3.062 s | 3.062 s | 两进程均曾就绪，父子关系匹配，清理前后均无残留。回执为超时，测试未通过，部分输出保留 |
| Windows TE01–24 | 40/40 变体 | 40/40 变体 | 每轮 24 PASS、0 FAIL、0 INFRA、0 未覆盖，38 份工作区调度记录 |
| Windows AL01–12 和脚本自测 | 12/12 + 3/3 | 12/12 + 3/3 | 核对轨迹、请求数、文件终态。AL01 两轮都先失败再通过 |
| Windows 进程专项与五文件回归 | 4/4，另有 65 个主项和 79 个子测试通过 | 未重复 | 沿用基线筛选，排除 `native_multi_file_delivery` 一项 |
| Ubuntu（WSL）定向验证 | 5/5 | 未重复 | TE22 用 pidfd 观察进程，3.011 s 返回，清理前无残留。另跑 4 个进程专项变体 |

[RepoTools.run_tests](../../repo_agent/core/tools.py#L809) 的语法检查和正式测试共用时间预算，预算耗尽后跳过启动。[run_check_command](../../repo_agent/core/check_process.py#L12) 在 POSIX 新建会话，超时或中断时终止同组进程并等待直接进程退出。[Windows 路径](../../repo_agent/core/check_process.py#L35) 通过 CPython 的 `_winapi` 挂起启动进程，绑定 Job Object 后再恢复，绑定失败就终止挂起进程。标准输入接空设备，两个临时文件分别收集输出。直接进程结束后仍检查作业活动数，超时或中断时终止作业并核对活动数归零。

[专项回归](../../tests/test_check_process.py) 覆盖启动进程和中间进程先退出、孙进程继承双流、命令不存在以及预算剩余和耗尽。以 `python -B -m pytest -q tests/test_check_process.py tests/tool_execution/test_runtime.py -k "TE22 or test_check_process"` 复跑。TE22 从合成脚本到用例末尾与失败基线逐字节相同。日志和中断注入测试改为观察实际启动入口。

本机 `runs/te22-fix-5b5589bd/manifest.json` 汇总 22 份源码哈希、Windows 日志和 XML 校验、调度记录哈希、两轮进程观察及 AL 证据。WSL 另存 `linux-final.xml` 和 `linux-observations.json`。仅验证本地命令执行，未验证主动脱离进程组的后代、真实用户取消或容器运行时。未调用模型或运行 Terminal-Bench。

## 修复前的基线环境

2026-12-14。基线为 Coding-Agent 的 `main` 提交 `0ca4f0cdc71bebc6f5ce2aa48a28fc3d41cf7ec3`。Windows 11、Python 3.12.14、pytest 9.1.1、Git 2.40.0.windows.1。先在干净检出上复测 Phase 2，再增加 Phase 1 三个测试文件。以下结果对应未修改的生产代码，原始材料按轮次独立保留。

## 基线结论

**Phase 2 干净基线通过。Phase 1 已实现全部场景，基线未通过验收。** 两轮都只有 TE22 失败。19 个强制场景中 18 个通过，子进程残留阻断验收。范围限本机离线合成仓库，未调用真实模型、终端基准或远程服务。

| 范围 | 第一轮 | 第二轮 | 统计说明 |
|---|---|---|---|
| Phase 2 Agent Loop | 12/12 | 12/12 | 另有脚本自测各 3/3，耗时分别 6.05 s、5.98 s（含自测） |
| Phase 1 Tool Execution | 23 PASS、1 FAIL | 23 PASS、1 FAIL | 每轮 0 INFRA、0 未覆盖，强制项均为 18/19 |
| Phase 1 pytest 变体 | 39 通过、1 失败 | 39 通过、1 失败 | 每轮共 40 项，退出码均为 1。耗时 22.18 s、21.13 s |

五文件回归在干净基线上另跑一次，65 个主项通过、79 个子测试通过、按历史筛选条件排除 1 项（整任务交付与撤销），耗时 18.43 s。子测试不累加到场景数。两轮使用同一台机器的独立 Python 进程与不同临时根，不代表跨平台结果。

## TE22 的失败证据

在 [test_TE22_timeout_reaps_descendants](../../tests/tool_execution/test_runtime.py#L157) 中，真实 RepoTools.run_tests 通过自定义 argv 启动合成 Python 父进程和一个子进程。两者分别记录 PID、父 PID 和就绪时间。子进程的标准流重定向到空设备。Windows 观察者在两者存活时持有进程句柄。测试不依赖 PID 是否仍被分配，也不把超时回执当作退出证据。

| 相对工具调用起点 | 第一轮 | 第二轮 |
|---|---:|---:|
| 父进程 / 子进程就绪 | 0.094 / 0.157 s | 0.094 / 0.140 s |
| 工具返回，首次观察到直接进程退出 | 3.063 s | 3.062 s |
| 子进程仍存活，开始夹具清理 | 5.063 s | 5.062 s |
| 清理后观察到子进程退出 | 5.079 s | 5.094 s |

两轮均有真实部分 stdout、timed_out=true、passed=false 和 timeout 原因。返回后继续观察 2 秒，子进程仍存活。记录这一状态后，夹具才写入停止标记，最终均无残留。脚本另有 12 秒自限，排除了等待自然退出造成的假通过。时间为观察时刻，不能精确代表内核退出时刻。

[基线 run_tests](https://github.com/makabakasama/Coding-Agent/blob/0ca4f0cdc71bebc6f5ce2aa48a28fc3d41cf7ec3/repo_agent/core/tools.py#L813) 对直接命令使用 subprocess.run 的 timeout，捕获 TimeoutExpired 后组装回执。该路径未显式管理后代进程。判定归属为本地 Runtime。TE23 只证明注入中断会记账并重抛，不能证明真实用户取消后的进程回收。

## 修复前的场景与独立断言

输入、权限与变体定义见[原设计](phase1-tool-execution.md)及[实施前覆盖清单](phase1-main-coverage-plan.md)。[共享夹具](../../tests/tool_execution/conftest.py)为每个工作区变体新建临时 Git 仓库，核对哨兵、保护文件、索引、目录和字节。TE21 是纯回执解析，不启动工作区。下表按两轮一致的场景结果列出，仅全部变体符合预期才记该场景通过。

| 场景 | 变体数 | 代码和验收重点 | 两轮结果 |
|---|---:|---|---|
| TE01–03 | 8 | [原生调用](../../tests/tool_execution/test_contract.py#L56) 成功调用一次，非法输入零调度，整文件哈希从预置字节计算 | PASS |
| TE04–06 | 3 | [未知动作、分页、搜索](../../tests/tool_execution/test_contract.py#L94) 检查拒绝、游标重放和实际匹配位置 | PASS |
| TE07–11 | 13 | [范围与授权](../../tests/tool_execution/test_contract.py#L127) 检查越根、外部 junction、只读、冻结路径与审计失败。普通路径在相同写范围下单独对照冻结与未冻结 | PASS |
| TE12–17 | 6 | [文件状态](../../tests/tool_execution/test_contract.py#L211) 检查独占重放、未读范围、外改、BOM/CRLF、过期快照、语法提示和临时检查目录 | PASS |
| TE18–20 | 5 | [真实命名测试](../../tests/tool_execution/test_runtime.py#L52) 区分禁止启动、两次独立通过、断言失败和跳过，独立检查 XML、命令、工作目录、双流哈希 | PASS |
| TE21 | 2 | [结果判定](../../tests/tool_execution/test_runtime.py#L114) 复用已有 interpret 和 report 夹具，验证无证据和冲突报告均保留退出 0、禁止报告通过 | PASS |
| TE22 | 1 | [进程回收](../../tests/tool_execution/test_runtime.py#L157) 超时后直接进程与子进程均须退出 | FAIL |
| TE23–24 | 2 | [故障注入](../../tests/tool_execution/test_runtime.py#L221) 仅在目标启动处注入中断，在首次日志保存处注入写失败。允许查询 Git 元数据 | PASS |

独立负对照只改动证据目录里的 TE01 副本，将期望哈希替换为 64 个零。断言按预期失败，正式测试的哈希判据保持不变。试跑、负对照均不计入正式轮次。

## Phase 2 复核范围

[历史报告](phase2-scripted-agent-loop.md) 基于含未提交改动的工作区。当前固定 main 的 Agent 构造器只接受 1–50 步，没有 enforce_completion 参数。现有场景使用 16 或 2 步，完成检查由 Agent.run 内部执行。核对实际导入路径、源文件哈希、24 份不同的 JSONL 与对应 trial.json、动作数、原始测试日志和磁盘终态。AL01 两轮均由失败退出 1 转为通过退出 0。AL11 的成功检查在后续编辑后失效。结论只覆盖固定决策下的执行行为。

## 本机证据和复跑

- `runs/phase2-main-c731db5c07/` 保存干净基线的 manifest、回归和两轮日志、XML 及逐案材料。
- `runs/te-9ab49f49/` 保存正式轮次的 inputs.json、execution.json、manifest.json、日志、XML、工作区和进程证据。每轮 38 份 dispatch.json 记录使用工作区的变体，只有经过 RecordingTools 的调用才进入其 calls。TE22 另查 process-evidence/observations.json 和 logs 下的 metadata.json。
- `runs/` 由 Git 忽略，完整材料仅在本机。复跑需要本次三个新增测试文件。以下命令执行正式场景并生成原始材料，汇总清单由本次另外核对后生成。Phase 2 复跑命令见历史报告。

```powershell
$env:GIT_CONFIG_COUNT='0'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONUTF8='1'
$out = "runs/te-" + [guid]::NewGuid().ToString("N")
New-Item -ItemType Directory $out
foreach ($r in 'round1','round2') {
    python -B -m pytest -q -p no:cacheprovider --tb=short --basetemp="$out/$r" --junitxml="$out/$r.xml" tests/tool_execution 2>&1 | Tee-Object -FilePath "$out/$r.log"
    Set-Content -LiteralPath "$out/$r.exit" -Value $LASTEXITCODE
}
```

修复前的基线仅验证了 Windows 进程句柄。修复后的 WSL 定向结果见文首。缺少进程身份观测能力时应记未覆盖，夹具无法就绪时须按证据归为 INFRA，均不得计为通过。

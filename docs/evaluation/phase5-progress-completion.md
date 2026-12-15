# Phase 5 · 任务进度与完成判定离线评测

**2026-12-15，Windows 两轮各 19/19 场景通过。** 基线为 Coding-Agent `main` 的 `5ac592a` 加已验收的 [Phase 3](phase3-provider-protocol.md)、[Phase 4](phase4-context-management.md) 工作树改动。本轮新增测试和文档，生产逻辑保持原样。Python 3.12.14，pytest 9.1.1。

| 范围 | PASS / FAIL / INFRA / 未覆盖 | pytest 主项 | 退出码 |
|---|---|---|---|
| 第一轮 | 19 / 0 / 0 / 0 | 40 通过，1 筛除，9.75 秒 | 0 |
| 第二轮 | 19 / 0 / 0 / 0 | 40 通过，1 筛除，10.06 秒 | 0 |
| 合并回归 | 单独统计 | 145 通过，另有 66 个子测试，31.45 秒 | 0 |

每轮复用 11 个主项，新增 8 个场景的 29 个主项。场景所有变体符合预期才算通过，预期拒绝也须核对状态。违反契约计 FAIL，夹具或裁判失败计 INFRA，未运行单列。筛除的是另需 HTTP 服务的整任务交付测试。回归覆盖 TE、AL、PP、CM 及相关判定逻辑，含已有模拟工具测试，与正式轮重叠。JUnit 的 tests 属性含子测试，主项按 testcase 节点统计。

## 组件契约和判分

[Decision](../../repo_agent/core/decisions.py#L51) 校验参数结构。[RunProgress.observe](../../repo_agent/core/progress.py#L26) 接受实际观察并记录版本，[update](../../repo_agent/core/progress.py#L85) 校验计划后提交修订。[Agent.run](../../repo_agent/core/agent.py#L193) 基于任务类型、检查策略和 [completion_issues](../../repo_agent/core/progress.py#L168) 决定继续或结束。update_plan 在循环内处理，计入工具动作，只有成功修订才发出 progress_updated。被拒的 finish 消耗决策步数，反馈进入下一轮。

[delivery_verdict](../../repo_agent/core/check_quality.py#L278) 分列执行状态、模型报告的结果和验收状态。verified_local_change 只取决于是否曾成功编辑业务代码以及最近检查是否通过，无法据此证明全部目标通过。模型能引用真实观察也不代表观察足以证明目标成立。

## 场景和证据

下表按测试文件标注行号。A 为[脚本循环](../../tests/test_scripted_agent_loop.py)，T 为[任务进度](../../tests/test_task_progress_acceptance.py)，Q 为[检查质量](../../tests/test_check_quality.py)，B 为[行为覆盖](../../tests/test_behavioral_coverage.py)，N 为[新增测试](../../tests/test_progress_completion.py)。PC01–09、17–19 运行真实 Agent 循环。其余直接测试参数或状态组件，使用固定输入。各行两轮均通过。

| 场景 | 位置 | 主项 | 固定输入与独立判据 |
|---|---|---:|---|
| PC01 | A193 | 1 | 修复任务无编辑、编辑后未检查两次请求完成，分别拒绝，最终报告 incomplete |
| PC02 | A220 | 1 | 从真实读取结果取得观察 ID，核对步骤、进度事件和下一轮输入 |
| PC03 | A239 | 1 | 检查通过后创建失败不影响版本，第二次成功编辑使通过记录失效 |
| PC04 | T192 | 1 | 创建已存在文件后标记 blocked，保留失败观察及原始文件 |
| PC05 | T206 | 1 | 引用已通过的检查后改动业务文件，拒绝旧证据，重新检查并修订后允许结束 |
| PC06 | T235 | 1 | 计划未结束时拒绝正向完成，随后报告 incomplete 并保留剩余步骤 |
| PC07 | T248 | 1 | 两步用尽后返回 step_limit，剩余预算为零，未完成计划仍在 |
| PC08 | T256 | 1 | 引用其他运行的 ID，反馈失败，计划保持首版 pending |
| PC09 | T268 | 1 | 第二步注入模型异常，保留上次计划和一步预算，未执行后续 finish |
| PC10 | Q97 | 1 | 仓库检查可跨临时检查变化保留，环境或业务源码变化后不能复用 |
| PC11 | B116 | 1 | 声明两个缺口，只有匹配当前补丁的证据能关闭对应缺口，完成仍需审查 |
| PC12 | N28 | 7 | 非法 ID、状态、引用数、额外字段、零步、九步和非法 outcome 在构造决策时拒绝 |
| PC13 | N51 | 11 | 删除、改目标、重复 ID、多个活动步骤、空目标或修订理由、跨运行或重复引用、完成无证据、阻塞原因错误，拒绝后完整快照不变 |
| PC14 | N74 | 1 | 读取失败后阻塞、重开、成功后追加步骤，核对版本、引用及深拷贝 |
| PC15 | N99 | 3 | 临时检查、补丁或环境变化后重新检查，引用旧通过记录仍阻止正向完成，更新引用后恢复 |
| PC16 | N128 | 2 | 同版本 A 失败或状态未知，B 通过，保留 A 的影响，重跑 A 通过后解除阻止 |
| PC17 | N219 | 1 | 临时 Git 仓库两次真实 pytest，区分未重测和重测后未更新计划引用 |
| PC18 | N259 | 3 | 无编辑时三种非默认结果先因缺少说明被拒，already_satisfied 还需检查，blocked 和 incomplete 可说明后结束 |
| PC19 | N275 | 1 | 只读任务直接结束，返回 not_assessed，无本地验证改动 |

## 两个关键对照

**PC17 的真实执行路径。** [run_task](../../tests/test_progress_completion.py#L163) 建立临时 Git 仓库，固定 test_calc.py::test_add，启用强制检查。第一次检查通过并写入计划后，脚本从请求取快照，把 a + b 改为 b + a。两种实现都满足固定样例，因而可以独立观察版本变化。第 5 步收到 CHECK_REQUIRED。新检查通过后，第 7 步仍收到 PLAN_INCONSISTENT。第 8 步改用新观察 ID，第 9 步才接受 completed，验收保持 needs_review。两轮均核对了实际文件、Git 索引、不同日志 ID、具名 JUnit 结果、回执和双流哈希。这个实验验证证据时效，不证明修复了真实缺陷。

**PC16 的多目标判定。** 使用构造记录调用 [verification_summary 和 verification_feedback](../../repo_agent/core/check_quality.py#L265)，再经 RunProgress 检查。同一版本下，B 通过使 last_test_passed 为真，但 A 失败或未知分别保留 developer_check_failed 或 verification_incomplete。在要求检查时，两者均阻止 completed 和 already_satisfied，允许如实报告 blocked 或 incomplete。A 复测通过后仍为 needs_review，officialGrade 为 not_run。此处未真实执行 A、B 两个测试目标。

## 复核和限制

本机 `runs/pc-69b6efe2/{round1,round2,regression}/` 保存 manifest.json、console.log、results.xml 及独立 tmp。正式轮另有 acceptance 目录。逐组比对 174 份源码哈希、日志和 XML。每轮检查 22 份新增 trial.json，另 7 个参数拒绝变体由 pytest 直接记录。每轮复核 14 份运行轨迹及对应输入、预算和终态，包括 5 份新增、6 份既有任务验收和 3 份 AL 记录。原始材料仅在本机。

本批未验证自然语言证据真实性、真实模型、服务端交付、容器、官方评分或跨平台表现。计划步骤标为完成只代表模型声明。历史记录和新用例共用同一解释器环境，每轮独立进程及工作目录。

## 离线复跑

在包含 Phase 3–5 文件、已安装项目依赖的 Windows 工作树根目录运行。命令创建新目录，保存退出码、日志、XML 和逐案材料。manifest 为本轮另存的核验清单。审计钩子约束当前 Python 进程，不提供系统沙箱。

```powershell
$guard = @'
import os, sys
def offline(event, args):
    if event in ('urllib.Request', 'socket.bind', 'socket.connect', 'socket.getaddrinfo'):
        raise AssertionError('offline only')
    if event == 'open' and isinstance(args[0], str) and os.path.basename(args[0]).lower() == '.env':
        raise AssertionError('dotenv forbidden')
sys.addaudithook(offline)
keep = {'PATH','SYSTEMROOT','COMSPEC','PATHEXT','TEMP','TMP','WINDIR','USERPROFILE','LOCALAPPDATA','CODING_AGENT_ACCEPTANCE_OUTPUT'}
for key in list(os.environ):
    if key not in keep:
        del os.environ[key]
os.environ.update(GIT_CONFIG_COUNT='0', PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1', GIT_TERMINAL_PROMPT='0')
os.environ['CODING_AGENT_ACCEPTANCE_OUTPUT'] = os.path.abspath(next(arg.split('=', 1)[1] for arg in sys.argv if arg.startswith('--basetemp=')) + '/../acceptance')
import pytest
import repo_agent.core.config as config
config.read_dotenv = lambda: {}
import repo_agent.core.provider as provider
provider.read_dotenv = lambda: {}
sys.exit(pytest.main(sys.argv[1:]))
'@
$pc = @(
    'tests/test_progress_completion.py'
    'tests/test_scripted_agent_loop.py::test_AL07_missing_evidence'
    'tests/test_scripted_agent_loop.py::test_AL10_progress'
    'tests/test_scripted_agent_loop.py::test_AL11_runtime'
    'tests/test_task_progress_acceptance.py'
    'tests/test_check_quality.py::CheckQualityTests::test_repository_evidence_survives_scratch_change_but_not_source_or_environment_change'
    'tests/test_behavioral_coverage.py::test_declared_gap_survives_edits_and_closes_only_on_matching_current_evidence'
    '-k'
    'not cross_file_delivery_through_saved_task_and_http_results'
)
$reg = @(
    'tests/tool_execution'
    'tests/test_scripted_agent_loop.py'
    'tests/test_scripted_model.py'
    'tests/test_check_process.py'
    'tests/test_provider.py'
    'tests/test_provider_retry.py'
    'tests/test_provider_stream.py'
    'tests/test_provider_protocol.py'
    'tests/test_coding_budget.py'
    'tests/test_context_management.py'
    'tests/test_chat_context.py'
    'tests/test_completion.py'
    'tests/test_behavioral_coverage.py::test_model_can_finish_with_a_passing_check_and_an_unresolved_gap'
    'tests/test_evaluation_checks.py::EvaluationCheckTests::test_check_freshness_gate_covers_both_business_and_check_edits'
    'tests/test_evaluation_checks.py::EvaluationCheckTests::test_reminders_escalate_after_repeated_actions_and_clear_after_a_passing_check'
    'tests/test_check_quality.py::CheckQualityTests::test_summary_failure_cannot_be_hidden_by_a_later_unrelated_passing_check'
)
$root = 'runs/pc-' + [guid]::NewGuid().ToString('N')
foreach ($name in 'round1','round2','regression') {
    $d = "$root/$name"
    New-Item -ItemType Directory -Path $d -ErrorAction Stop | Out-Null
    $targets = if ($name -eq 'regression') { $reg } else { $pc }
    $guard | python -X utf8 -B - -q -p no:cacheprovider --tb=short @targets --basetemp="$d/tmp" --junitxml="$d/results.xml" 2>&1 | Tee-Object -FilePath "$d/console.log"
    $LASTEXITCODE | Set-Content "$d/exit.txt"
}
```

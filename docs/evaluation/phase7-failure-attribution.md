# Phase 7 · 失败归属

在 Coding-Agent `main@f4a9fdb532d5015ac65ac94ccc5618988486f818` 本地工作树新增 [pytest 场景](../../tests/test_failure_attribution.py)。判定分为进程与测试证据、基线比较、开发检查汇总、Agent 终态四层。产品没有统一的根因服务。首次两轮保留原始失败，之后仅修复 pytest 节点识别与分类比较。修复后两轮各 39 项通过。

## 修复前的结论与证据

| 本机 runs/ 子目录 | PASS | FAIL | 评测 INFRA | 跳过 | 退出码 |
|---|---:|---:|---:|---:|---:|
| fa-be9f00e6/pilot | 17 | 2 | 0 | 0 | 1 |
| fa-2b22988d/round1 | 31 | 2 | 0 | 0 | 1 |
| fa-2b22988d/round2 | 31 | 2 | 0 | 0 | 1 |
| fa-2b22988d/regression | 188 | 0 | 0 | 0 | 0 |

试跑仅新增用例，正式轮补真实 new_node 对照，每轮新增 20 项、复用 13 项。合并回归另有 66 个子测试通过，含与正式轮重叠节点，不累加。两轮各有 3 项正确识别产品 `INFRA_ERROR`，均计为测试通过。评测 INFRA 指夹具、依赖或证据故障导致无法判分。

**两项失败指向同一缺陷。** FA01 different_detail 固定文本和 FA02 different 真实 pytest 均复现。两侧具名 JUnit 的 classname 均为 test_calc，name 均为 test_value。基线失败为 `assert 2 == 1`，候选为 `assert 0 == 1`，两侧退出码 1、失败证据完整。产品正确记录 still_failing 和 developer_check_failed，却给出 REGRESSION 并称基线未在该测试失败。证据只能证明同一节点失败详情变化，应判 UNKNOWN。完全相同失败和真正新增节点均按预期分类。

[check_execution.py](../../repo_agent/core/check_execution.py) 232–250 行把 pytest 的节点和 ` - 断言摘要` 一起放入 test 和 evidence，527–559 行用 ` | ` 前缀判断新节点，导致摘要也参与身份比较。固定 LF 和真实 Windows 输出均复现。本节生产行号对应修复前版本。

两轮真实红例均在各自 `tmp/test_FA02_local_different_2_0_0/`。从 trial.json 的 response.data.classification.logs 取 ID，在 logs/baseline/ 下找基线，在 logs/ 下找候选。

| 轮次 | baseline ID | candidate ID |
|---|---|---|
| 1 | test_ce8455e4a5d34379a143f444fbb1dc48 | test_fa8ea558c7044671a7360af1b2aaec9f |
| 2 | test_1c26c4323138477f893bc2f590607323 | test_22bae5f90b0e4cd8838b216fc80319eb |

## 修复和复测

[check_execution.py](../../repo_agent/core/check_execution.py) 232–261 行将 pytest 短摘要的节点提取为结构化 test，保留包括断言详情的 evidence、diagnostic 和原始输出文件。538–575 行先比较完整失败证据，再用与证据对应的结构化节点集合判断是否出现新失败。证据不完整时不由摘要猜测新节点。开发检查的比较状态、汇总等级和独立验收规则保持原样。

| 本机 runs/ 子目录 | PASS | FAIL | 评测 INFRA | 说明 |
|---|---:|---:|---:|---|
| fa-98f81b01/targeted | 16 | 0 | 0 | 修复后先原样执行 FA01、FA02，各 8 项 |
| fa-66647af0/round1 | 39 | 0 | 0 | 原 33 项与新增 6 项 |
| fa-66647af0/round2 | 39 | 0 | 0 | 独立进程和临时目录 |
| fa-66647af0/regression | 188 | 0 | 0 | 目标清单与原回归相同，另 66 个子测试通过 |
| fa-e0008ca7/compatibility | 7 | 0 | 0 | Django、SymPy 固定诊断与临时 Python 脚本，含重叠项 |

各批次均退出 0，无跳过。原测试和 targeted 测试 SHA256 均为 `3d9e43f659d9781ce481cba3f0d373196ae371dc43f7ca57ae9edf41ba2e9ffc`。之后仅追加 FA04、FA05，扩展测试摘要前 12 位为 `4bce537a9329`。生产文件从 `930311daa24a` 变为 `3f39278d34ce`，各批根目录保留版本和完整哈希清单。

FA01 different_detail 与 FA02 different 修复后均为 UNKNOWN。真实 FA02 仍为 still_failing、developer_check_failed，两侧 test 均为 test_calc.py::test_value，原断言 2 == 1 和 0 == 1 仍在。两轮沿用上文相对路径，候选 ID 分别为 `test_48f4d28232c649f2936052818973d9a4`、`test_66b0e008367947c38af498c2d1083dc0`。同失败、真正新增失败和基线不可用的对照均通过。

| 新增测试 | 输入与独立判据 | 每轮 |
|---|---|---|
| FA04 · 258–300 | 两侧真实 pytest 运行同一函数两个参数 `a - b \| x`、`a - b \| y`。核对两条具名 JUnit、失败节点、原始摘要与完整 evidence。候选值 (0,1)，基线分别为 (0,1)、(2,1)、(1,0)，依次得到 BASELINE_FAILURE、UNKNOWN、REGRESSION | 3 过 |
| FA05 · 304 起 | 合成文本在参数和断言中同时放入两类分隔符。仅摘要变化时保留完整证据。参数括号不闭合或输出被标记为截断时不认定完整。三者均 UNKNOWN | 3 过 |

FA04 的 tmp/test_FA04*/base 和 candidate 各存脚本、源文件、stdout、stderr、report.xml 和含执行回执的 trial.json。仅覆盖标准短摘要与单层方括号，嵌套或未闭合参数、含空格的文件路径不保证识别。未验证所有 pytest 插件、任意自定义输出或真实 Django、SymPy 项目。兼容结果限于固定样本。

## 修复前分层判据

### FA01 · 固定回执，测试 31–87 行，7 过 1 败

真实调用 check_execution.py 387–434、435–524、527–559、562 起及 [check_quality.py](../../repo_agent/core/check_quality.py) 286–340。输入是合成回执与文本，不启动子进程。除不同失败对照为 still_failing 外均为 incomplete。摘要保留分类原因与 officialGrade=not_run。

| 变体 | 输入与预期 | 两轮 |
|---|---|---|
| empty / truncated | 退出 0，空输出或截断成功文本。UNKNOWN、无计数、TEST_EVIDENCE_UNAVAILABLE | 过 |
| conflict | 退出 0、成功文本与失败 XML 冲突。UNKNOWN、无计数、TEST_REPORT_CONFLICT | 过 |
| timeout / launch | 即使有成功文本，超时归 infrastructure，未启动归 startup，均为候选 INFRA_ERROR | 过 |
| base_timeout | 基线超时、候选断言失败，归基线 INFRA_ERROR。候选仍有确定失败，汇总 developer_check_failed | 过 |
| different_detail | 同节点、不同断言，完整证据，预期 UNKNOWN | 败，实际 REGRESSION |
| different_case | test_old 换成 test_value，完整证据，预期 REGRESSION | 过 |

### FA02 · 真实本地检查，测试 93–211 行，7 过 1 败

[TaskRepoTools](../../repo_agent/backend/services/task_execution_tools.py) 155–188 → [LocalDevelopmentChecks](../../repo_agent/backend/services/local_development_checks.py) 84–114、116–204 → [RepoTools](../../repo_agent/core/tools.py) 780–894。临时 Git 仓库以冻结字节和哈希构建独立基线，显式 regression review，候选与基线共享测试内容。固定断言为 value == 1。检查日志 ID、不同 cwd、源快照、stdout/stderr 和 metadata 哈希、具名 JUnit、实际执行状态、verification.json、返回与刷新后汇总。两侧测试内容及源文件终态单独核验。

| 变体 | 基线 → 候选 | 分类预期 / 比较 | 两轮 |
|---|---|---|---|
| fixed | 0 → 1 | PASS / assertion_failed_on_base_then_passed，仅 needs_review | 过 |
| new | 1 → 0 | REGRESSION / base_already_passed | 过 |
| same | 0 → 0 | BASELINE_FAILURE / still_failing | 过 |
| different | 2 → 0 | UNKNOWN / still_failing | 败，实际 REGRESSION |
| new_node | 整文件。基线 test_value 通过、test_old 失败，候选 test_value 失败后 maxfail 停止 | REGRESSION / still_failing，不推断未执行的 test_old | 过 |
| unavailable | 冻结读取缺失 → 0 | UNKNOWN / incomplete，无基线日志 ID，候选仍明确失败 | 过 |
| syntax | 1 → 不完整赋值 | REGRESSION / base_already_passed，语法阶段失败，未启动候选 pytest，无候选 XML | 过 |
| drift | 0 → 1，候选测试通过前写为 9 | UNKNOWN / incomplete，即使 JUnit 通过仍 SOURCE_CHANGED_DURING_CHECK，刷新后旧记录失效 | 过 |

### FA03 · 终止事件，测试 214 起，4 项均通过

[Agent.run](../../repo_agent/core/agent.py) 128–147、177–198、207–265。首步读 absent.py 失败，第二步成功读 calc.py，逐项比对模型输入、观察与文件哈希。固定三步预算，第三步不同。四项均为两次工具调用、剩余步数 0、needs_review。

| 第三步 | 末尾事件与返回 |
|---|---|
| 申报 incomplete | decision、finish，agent_reported_finished，未验证本地修改 |
| 普通 ProviderError | error，状态 error，原因为具体 ProviderError，无预算错误码 |
| 带 EVALUATION_TOKEN_BUDGET 的 ProviderError | error，budget_exhausted，保留错误码 |
| 无检查仍申请完成 | decision、finish_rejected（CHECK_REQUIRED）、limit，step_limit |

此处在脚本模型边界注入异常，仅核对 Agent 映射，不验证真实调用、令牌用量或独立验收。工具错误已被后续步骤恢复，不能据此推断最终失败。

### 复用节点 · 13 项均通过

| 节点 | 对照与归属 |
|---|---|
| [AL06、AL07](../../tests/test_scripted_agent_loop.py) 181–204 | 非法参数被拒后恢复，缺编辑或检查的 finish 被阻断，最终允许显式 incomplete。agent.py 177–186、207–238 |
| [PP13](../../tests/test_provider_protocol.py) 170 起，2 项 | 离线传输固定响应，重复或不同 ID 的非法批次均无落盘，下一轮恢复。agent.py 177–186 |
| [PC16](../../tests/test_progress_completion.py) 128 起，2 项 | 固定 A 失败或未知、B 通过，A 重跑前仍阻断正向完成。check_quality.py 265–340 |
| [TI01](../../tests/test_trace_integrity.py) 41 起，6 项 | finish、limit、error 后第二次运行，同实例及不同实例均核对轨迹归属。agent.py 31–40、105–109 |
| [CheckQualityTests](../../tests/test_check_quality.py) 203–220 | SymPy 固定文本同节点异详情 UNKNOWN、新节点 REGRESSION、截断 UNKNOWN。check_execution.py 232–250、527–559 |

## 复查和复跑

批次根保留 driver.py、check_execution.py 与测试快照。各轮 manifest.json 记录独立命令、解释器、源码哈希与退出码，console.log、results.xml 记录逐案结果。已复核哈希，无源码漂移。tmp 下按编号目录读取，忽略 current 别名。FA01 见 trial.json，FA02 另有 frozen/、candidate.py、repo/、logs/，FA03 有模型输入、返回和原始 run_*.jsonl。产品临时基线目录退出后清理，冻结输入与运行回执保留。本机证据未提交。

在含新增测试的工作树根目录、coding-agent 环境用 PowerShell 执行。下列命令针对修复后版本，预期全部退出 0。若在独立副本复现历史红例，使用 f4a9fdb 的生产源码与原测试文件，正式轮预期退出 1。白名单环境、禁插件自动加载、pytest 进程审计阻断网络及 .env，子进程仅执行固定合成检查。未接入数据库、外部服务、Docker、真实模型或独立评分。审计钩子不提供系统级沙箱。

```powershell
@'
from pathlib import Path
import os, subprocess, sys, uuid
env = {key: os.environ[key] for key in ('PATH','SYSTEMROOT','COMSPEC','PATHEXT','TEMP','TMP','WINDIR','USERPROFILE','LOCALAPPDATA') if key in os.environ}
env.update(GIT_CONFIG_COUNT='0', PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', GIT_TERMINAL_PROMPT='0')
guard = """import sys,os
def guard(event,args):
    if event in ('urllib.Request','socket.bind','socket.connect','socket.getaddrinfo'):
        raise AssertionError('offline only')
    if event=='open' and isinstance(args[0],str) and os.path.basename(args[0]).lower()=='.env':
        raise AssertionError('dotenv forbidden')
sys.addaudithook(guard)
import pytest
import repo_agent.core.config as config
config.read_dotenv = lambda: {}
import repo_agent.core.provider as provider
provider.read_dotenv = lambda: {}
sys.exit(pytest.main(sys.argv[1:]))
"""
reg=['tests/tool_execution','tests/test_scripted_agent_loop.py','tests/test_scripted_model.py','tests/test_check_process.py']
cm=['tests/test_context_management.py','tests/test_chat_context.py']
compat=['tests/test_provider.py','tests/test_provider_retry.py','tests/test_provider_stream.py','tests/test_provider_protocol.py','tests/test_coding_budget.py']
extra=["tests/test_completion.py","tests/test_behavioral_coverage.py::test_model_can_finish_with_a_passing_check_and_an_unresolved_gap","tests/test_evaluation_checks.py::EvaluationCheckTests::test_check_freshness_gate_covers_both_business_and_check_edits","tests/test_evaluation_checks.py::EvaluationCheckTests::test_reminders_escalate_after_repeated_actions_and_clear_after_a_passing_check","tests/test_check_quality.py::CheckQualityTests::test_summary_failure_cannot_be_hidden_by_a_later_unrelated_passing_check"]
fa=['tests/test_failure_attribution.py','tests/test_scripted_agent_loop.py::test_AL06_native_rejection','tests/test_scripted_agent_loop.py::test_AL07_missing_evidence','tests/test_provider_protocol.py::test_PP13_rejected_batch','tests/test_progress_completion.py::test_PC16_cross_target_summary','tests/test_trace_integrity.py::test_TI01_ownership','tests/test_check_quality.py::CheckQualityTests::test_sympy_baseline_comparison_uses_named_failures_and_diagnostics']
root = Path('runs') / ('fa-' + uuid.uuid4().hex[:8])
root.mkdir(parents=True)
reg += compat + cm + extra + ['tests/test_progress_completion.py','tests/test_trace_integrity.py','tests/test_check_quality.py::CheckQualityTests::test_environment_errors_cannot_count_as_reproduced_assertion_failures','tests/test_check_quality.py::CheckQualityTests::test_sympy_baseline_comparison_uses_named_failures_and_diagnostics']
targeted = [fa[0]+'::test_FA01_receipts', fa[0]+'::test_FA02_local']
compatibility = ['tests/test_check_quality.py::CheckQualityTests::test_temporary_exception_chain_keeps_outer_error_without_inventing_assertion_values','tests/test_check_quality.py::CheckQualityTests::test_django_warning_inside_script_is_not_a_startup_failure','tests/test_check_quality.py::CheckQualityTests::test_native_reported_diff_is_preserved_without_guessing_values','tests/test_check_quality.py::CheckQualityTests::test_sympy_baseline_comparison_uses_named_failures_and_diagnostics','tests/test_execution_receipt.py::test_direct_python_uses_receipt_for_exit_and_traceback_for_failure']
for name, targets in [('targeted', targeted), ('round1', fa), ('round2', fa),
                      ('regression', reg), ('compatibility', compatibility)]:
    d = root / name
    d.mkdir()
    cmd = [sys.executable, '-B', '-c', guard, '-q', '-p', 'no:cacheprovider', '--tb=short',
           '--basetemp='+str(d/'tmp'), '--junitxml='+str(d/'results.xml'), *targets]
    with (d/'console.log').open('wb') as log:
        rc = subprocess.call(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
    print(d, rc)
'@ | python -X utf8 -B -
```

# Phase 6 · 轨迹与证据完整性

基于 `main@e7a844b` 的本地工作树，承接 [CM10](phase4-context-management.md) 和 [PC17](phase5-progress-completion.md)。新增验收要求为每次同步运行返回的 `result.trace` 可单独归属，后续串行复用不能改变已交付字节。旧版未承诺这个性质。

## 判定与修复

| 本机目录（均在 runs/） | 每轮 PASS / FAIL / INFRA | 说明 |
|---|---|---|
| ti-b132dd3f，试跑两轮 | 11 / 2 / 2 | 两个 error 变体误取 result.error，引发裁判 KeyError。保留原件，改为 JSONL.error 对 result.reason |
| ti-9edcf11d，正式基线两轮 | 12 / 3 / 0 | 仅 TI01 的三个 same 变体失败，两个进程各自复现 |
| ti-71b475c3/targeted | 6 / 0 / 0 | 只改 Agent，沿用正式基线测试原件，原样跑 TI01 |
| ti-b07fb1eb，修复后两轮 | 16 / 0 / 0 | 每轮新增测试文件 12 项，复用 4 项。比基线多 TI04，TI03 加强执行回执与 JUnit 核验 |
| ti-b07fb1eb/regression | 174 / 0 / 0，另 66 子测试通过 | 前序合并回归，单列 |

基线同一实例的 A、B 返回相同路径，A 文件在 B 结束后同时含两个任务。A 为 finish、limit、error 时，行数分别从 7、8、6 变成 14、15、13。不同实例同目录的 A 保持 7、8、6 行。修复后两组 A 均逐字节不变，B 各有独立 7 行。首轮预登记路径始终匹配。

[Agent](../../repo_agent/core/agent.py) 原第 31 行只在构造时选路径，第 34 行追加写。现第 31–40、105–109 行在第一次调用前保留预分配路径，以实例标记判断是否已经进入过 run，后续在同目录重新分配。标记先于读取模型工具定义设置，避免启动抛错且尚无文件时复用旧路径。[ExperimentRunner](../../repo_agent/experimentation/experiment_runner.py) 第 78–87 行先保存路径再 run。TI01 直接按这个顺序取值核对，未运行完整实验入口。

## 场景和判据

行号按修复后源码。[新增测试](../../tests/test_trace_integrity.py) 使用脚本模型与真实工具。下表结果为每轮主项，均无跳过。

| 场景与测试行 | 输入与独立核验 | 生产定位 | 基线 → 修复后 |
|---|---|---|---|
| TI01 · 41，6 项 | 相同工具和模型，A 读文件再结束、再读耗尽或抛异常，B 读后结束。对照同目录不同实例。冻结首路径、原始字节、任务标记，核对预算、状态、错误原因、回答、调用 ID、观察、文件摘要与实际请求重算哈希 | agent.py 105–151、195、232、251、261 | 3 过 3 败 → 6 过 |
| TI02 · 99 | 虚构串分别进入任务、文件和回答。基础 Agent 本地保留原文，RecordedAgent 私有记录递归替换且保留仓库路径。回调只含摘要与观察 ID，实际模型反馈和返回值仍含原文 | [task_execution.py](../../repo_agent/backend/services/task_execution.py) 63–131、[redaction.py](../../repo_agent/infrastructure/redaction.py) 7–45 | 1 过 → 1 过 |
| TI03 · 126，4 项 | 临时 Git 仓库实际读、改、跑 test_add、结束。比对修复前后字节、测试文件、模型反馈、日志 ID、metadata 和两路输出字节数与 SHA256、执行状态及具名 JUnit。复制 JSONL 后分别保持原样、破坏 JSON、移除编辑观察、移除末尾 finish | [tools.py](../../repo_agent/core/tools.py) 661–666、847–870，[experiment_artifacts.py](../../repo_agent/experimentation/experiment_artifacts.py) 70–128 | 4 过 → 4 过 |
| TI04 · 203 | RecordedAgent 首次读工具定义即异常，无事件无文件。第二、三次均正常完成，三路径不同，第二份字节不变，回调顺序和调用 ID 正确 | agent.py 105–120 | 未纳入 → 1 过 |
| TI05 · [AL12](../../tests/test_scripted_agent_loop.py) 266 | 缺失文件再成功读取。逐步比对分派、反馈、模型输入、工具 ID、进度和回答 | agent.py 149–261 | 1 过 → 1 过 |
| TI06 · [PC17](../../tests/test_progress_completion.py) 163–258 | 实际编辑、复测和更新旧引用，核对索引、文件、检查回执和最终 needs_review | agent.py 128–136、204–251 | 1 过 → 1 过 |
| TI07 · [SourceEvidenceTest](../../tests/test_run_evidence.py) 102 | 临时归档清单或归档源码被改，均 check_failed | [run_evidence.py](../../repo_agent/infrastructure/run_evidence.py) 112 起 | 1 过 → 1 过 |
| TI08 · [ArtifactTest](../../tests/test_experiment_artifacts.py) 114 | 固定编辑记录后再改业务文件，导出检测到终态哈希不符 | experiment_artifacts.py 103–119 | 1 过 → 1 过 |

TI03 的真实导出依次为 `candidate_exported`、`export_failed`、`integrity_violation`、`candidate_exported`。末项仅独立裁判识别缺尾，产品允许该候选进入验证。四者均未独立验收。基线另从磁盘核对了执行回执和具名 JUnit，修复后纳入 pytest。TI07、TI08 使用既有合成材料。模型报告、工具本地通过、候选导出与独立验收分别计量。

未覆盖并发复用、进程崩溃恢复、随机文件名碰撞、真实服务或模型、全字段脱敏及独立补丁验收。仅测指定虚构串，基础 Agent 原始轨迹和本机试验输入不适合直接公开。

## 证据与复跑

每批根目录保留 driver.py、agent.py、test_trace_integrity.py。各轮 manifest.json 含命令、版本、源码哈希、退出码和漂移检查，console.log 与 results.xml 给出逐案结果。tmp/test_TI01*/ 下的 frozen.jsonl、trial.json 和 agent/ 可交叉检查，哈希顺序为 A 原件、B 后重读 A、B。TI03 的 checks/、receipt.json、agent/、artifacts/report.json 对应检查、复制件和导出。取编号目录，避免重复计算 current 链接。旧 unittest 的临时材料由其自行清理。原件仅本机留存。

SHA256 前 12 位（完整值见每轮清单）为 agent.py `6ad33f35b359` → `1dec242d85cd`，测试 `170210ba4b7a` → `84a82c8bfa7c`。基线源码对应 e7a844b，单独复现原失败可在隔离副本用该版本 agent.py 配合新增测试选 TI01。

在含本次修改的仓库根目录、coding-agent 环境中用 PowerShell 执行。每次创建新目录。父进程白名单化环境，pytest 进程阻断网络和 .env，子进程只运行合成仓库的固定检查。审计钩子不提供系统级沙箱。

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
ti=['tests/test_trace_integrity.py','tests/test_scripted_agent_loop.py::test_AL12_trace','tests/test_progress_completion.py::test_PC17_rechecked_plan_needs_new_reference','tests/test_run_evidence.py::SourceEvidenceTest::test_archive_tampering_is_detected_using_initial_hash','tests/test_experiment_artifacts.py::ArtifactTest::test_source_drift_outside_recorded_edits_is_rejected']
root = Path('runs') / ('ti-' + uuid.uuid4().hex[:8])
root.mkdir(parents=True)
reg += compat + cm + extra + ['tests/test_progress_completion.py']
for name, targets in [('round1', ti), ('round2', ti), ('regression', reg)]:
    d = root / name
    d.mkdir()
    cmd = [sys.executable, '-B', '-c', guard, '-q', '-p', 'no:cacheprovider', '--tb=short',
           '--basetemp='+str(d/'tmp'), '--junitxml='+str(d/'results.xml'), *targets]
    with (d/'console.log').open('wb') as log:
        rc = subprocess.call(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
    print(d, rc)
'@ | python -X utf8 -B -
```

# Phase 8 · 统一离线评测与回归准入

基线为 Coding-Agent `main@48a730bae674dd521396f6a9dbe5a05e76ac6567` 加本阶段本地文件，Windows、Python 3.12.14、pytest 9.1.1。两轮独立运行的结论只针对本清单。模型声明、合成业务用例的内层失败和外层 pytest 判分分别记录。未执行真实模型或独立业务验收。

## 验收结果

**两轮全量均通过。** 每轮 230 个主项 PASS，0 FAIL、0 INFRA、0 UNCOVERED，含 35 个强制变体，另有 66 个子测试通过。第二轮与第一轮相比新增、移除、状态变化均为零，各父项子测试计数相同。两轮独立进程使用不同临时根，均在同一台 Windows 主机执行。

| 本机 runs/ 目录 | 范围 | 结果 | JUnit 时间 |
|---|---|---|---:|
| gate-self-e4c632158f | 入口自测，单列 | 23 过 | — |
| gate-cc0bb76067 | AL | 15 过 | 5.084 s |
| gate-5d619a44ee | PP | 44 过，另 57 子测试 | 1.496 s |
| gate-2ecb57d34d | mandatory | 35 过 | 18.486 s |
| gate-f7109c3623 | all 第一轮 | 230 过，另 66 子测试 | 68.834 s |
| gate-95da496fa9 | all 第二轮，比较第一轮 | 230 过，另 66 子测试 | 68.741 s |

另按历史 XML 重算七个组件及全量清单身份，逐一相符。核对两轮各 757 条事件（收集 1、主项阶段 690、子测试 66）、具名 XML、命令及源码与材料哈希。每轮 acceptance/ 下保留六个离线任务结果。入口自测覆盖空收集、等量替换、重复、漏项、跳过、异常退出、损坏或缺失 XML、子测试缺失或失败等。真实临时哨兵验证收集异常时第一个测试未执行。

**过程记录**　早期清单将三个脚本自测仅计入全量，后按两份历史 AL XML 补入 AL。此前冒烟原件保留。增加目录保护后，gate-703b01956f 因未允许父进程预建的 console.log 在收集前被阻断，记为入口 INFRA、15 项未覆盖。修正为仅允许 manifest.json、selection.json 和 console.log 三份初始化文件，补充复用目录拒绝测试，随后重跑上表全部范围。没有修改既有测试或产品断言。

## 冻结范围

[清单](../../tests/component-evaluation.json) 逐项保存原生 nodeid、JUnit classname 和 name、阶段、强制标记及有子测试时的预期数量。[入口](../../scripts/run-component-evaluation.py) 26–32 行校验清单 SHA256（统一 LF）。修改分母需审查清单差异和 PIN。运行时不读取本机历史材料重建分母。

| 选择 | 主项 | 对照来源 |
|---|---:|---|
| TE | 40 | [工具执行](component-evaluation-main-20261214.md)，24 个场景 |
| mandatory | 35 | TE 内 [19 个强制场景](phase1-main-coverage-plan.md) |
| AL | 15 | [脚本循环](phase2-scripted-agent-loop.md)，12 个场景及 3 个脚本模型自测 |
| PP | 44 | [Provider 协议](phase3-provider-protocol.md) 修复后正式集合 |
| CM | 25 | [上下文管理](phase4-context-management.md) 含 5 个 AL 节点 |
| PC | 40 | [进展与完成](phase5-progress-completion.md)，排除 HTTP 交付用例 |
| TI | 16 | [轨迹完整性](phase6-trace-integrity.md) 修复后正式集合 |
| FA | 39 | [失败归属](phase7-failure-attribution.md) 修复后正式集合 |
| all | 230 | 七阶段并集 197，另 33 个兼容及专项主项 |

历史来源为 fa-66647af0 的 regression 188 项、round1 净增 26 项与 fa-e0008ca7 的 compatibility 净增 6 项。补齐 pc-69b6efe2 的 6 个离线任务进度验收及各 1 个检查版本、行为缺口用例，再补 ti-b07fb1eb 的归档篡改和文件漂移。早期五文件回归另有 62 项独有样本未纳入。阶段之间可复用，禁止累加。

子测试不计入 230。按所属主项分别核对 Provider 30、Retry 27、ChatContext 6、Completion 3。JUnit 套件的 tests 在此版本包含子测试，成功时应为 296，实际必须另有 230 条具名 testcase 和 66 个子测试事件。子测试按父项和数量校验，未冻结每个子测试参数身份。

## 复跑

在含本阶段文件的 Git 工作树根目录激活 coding-agent 环境。PowerShell 示例中首轮打印的证据路径用于第二轮比较。每次自动创建新目录，不复用旧 tmp。

```powershell
python -I -B scripts/run-component-evaluation.py --scope AL
python -I -B scripts/run-component-evaluation.py --scope PP
python -I -B scripts/run-component-evaluation.py --scope mandatory
$first = python -I -B scripts/run-component-evaluation.py --scope all
$first
if ($LASTEXITCODE -ne 0) { throw 'First gate blocked' }
python -I -B scripts/run-component-evaluation.py --scope all --compare $first[0]
```

[判分自测](../../tests/test_component_evaluation.py) 单独运行。以下命令禁用外部插件、安装相同离线钩子，仅运行合成对照，不计入组件分母。

```powershell
@'
import os, subprocess, sys, uuid
from pathlib import Path
out = Path('runs') / ('gate-self-' + uuid.uuid4().hex[:10])
out.mkdir()
env = {k: os.environ[k] for k in ('PATH','SYSTEMROOT','WINDIR','COMSPEC','PATHEXT','TEMP','TMP','USERPROFILE','LOCALAPPDATA') if k in os.environ}
env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1', GIT_CONFIG_COUNT='0')
code = """import runpy, sys
sys.addaudithook(runpy.run_path('scripts/run-component-evaluation.py')['offline'])
import pytest
sys.exit(pytest.main(sys.argv[1:]))"""
sys.exit(subprocess.call([sys.executable,'-B','-c',code,'-p','no:cacheprovider','-q','tests/test_component_evaluation.py','--junitxml='+str(out/'results.xml'),'--basetemp='+str(out/'tmp')],env=env))
'@ | python -I -B -
```

## 判分边界

- 主进程仅传递必要环境变量，禁用插件自动加载和 Git 交互。pytest 工作进程安装网络连接、DNS、绑定、urllib 和 .env 读取审计钩子，禁用项目 dotenv 加载。合成子进程继承约束环境，Python 审计钩子不自动跨进程传播。此入口只适用于已审查的固定测试，未提供系统级沙箱。
- 入口 44–95 行按父函数选择，保留参数内路径、XML 和双冒号。完整收集多重集不一致立即退出。内部工作进程要求指定新目录只有三份预建文件并独占创建锁，阻止旧 basetemp 被复用。
- 入口 98–161 行逐项核对 setup、call、teardown、子测试和 JUnit。断言或子测试失败记 FAIL，缺项、跳过或子测试不足记 UNCOVERED，夹具故障、阶段异常、重复或报告损坏阻断准入。非零退出、全局证据异常或源码漂移可使整批 INFRA。先查看 result.json 中的 ok、status 和 issues，再看节点统计。单轮 PASS 只说明选中范围，正式验收需两轮全量通过。
- 入口 163–240 行保存同范围新增、消失、状态变化和子测试计数差异。比较仅作差异报告，使用者仍须核对两轮基线与清单版本。每批 manifest.json 保存 Git、源码哈希、命令及根目录材料摘要，pytest.json 保存解释器所用 pytest 和实际选择，selection.json 为清单快照。events.jsonl、results.xml、console.log、tmp/ 和 acceptance/ 分别保留事件、JUnit、控制台、临时工作区及适用的任务材料。result.json 与 summary.md 分别用于机器和人工复查。

# Phase 9 · 异常恢复与运行时可靠性

基线为 `main@48a730bae674dd521396f6a9dbe5a05e76ac6567` 加 [Phase 8](phase8-unified-regression.md) 本地文件。Windows、Python 3.12.14、pytest 9.1.1。修复后两轮 RR 均通过 26 项，含 24 项[新增变体](../../tests/test_runtime_reliability.py)及 2 项复用。Phase 8 保持原清单及 PIN，单独计分。

## 原始结果和修复

| 本机 runs/ 目录 | PASS | FAIL | INFRA | 跳过 | pytest 退出码 |
|---|---:|---:|---:|---:|---:|
| rr-123d7005/pilot | 20 | 1 | 0 | 0 | 1 |
| rr-560a4413/round1 | 20 | 1 | 0 | 0 | 1 |
| rr-560a4413/round2 | 20 | 1 | 0 | 0 | 1 |
| rr-52105bfd/targeted | 2 | 0 | 0 | 0 | 0 |
| rr-68f9a02c/round1 | 26 | 0 | 0 | 0 | 0 |
| rr-68f9a02c/round2 | 26 | 0 | 0 | 0 | 0 |

**RR03 的 KeyboardInterrupt 变体稳定复现。** 排他创建 new.py 并实际写入、刷新 5 字节 `value` 后，旧版只在 OSError 时尝试清理。中断后仍有 76616c7565（十六进制），重试返回 FileExistsError。OSError 对照无残留，重试写入完整 12 字节。对应每轮 tmp/test_RR03_partial_create_Keybo0/ 和 tmp/test_RR03_partial_create_OSErr0/ 的 trial.json、repo/new.py。无半文件是本轮新增验收要求。

[RepoTools.create_file](../../repo_agent/core/tools.py) 447–475 行仅调整写入与刷新失败路径。捕获 OSError 和 KeyboardInterrupt，取打开文件描述符的身份，关闭后用 lstat 检查当前名称。仅当文件编号有效、当前为普通文件、无重解析点且设备号与文件编号一致时才尝试删除。清理中的 OSError 或 ValueError 不覆盖原异常。路径已消失、身份无法核验或删除受阻时保守保留现状。修复后两个原始变体均无残留，重试成功。

原测试与定向复测 SHA256 均为 `18f91196bb088eb4123640122a9735baa34b317cce7889909bf8f141b26e3eb9`。随后增加 RR08、增强 RR06 重试与 RR07 事件接收器检查，测试摘要前 12 位为 `8869bee3e783`。tools.py 从 `26680a408a8e` 变为 `88e034c601cc`。未改其他生产源码。

修复前 gate-4ab1ba88b0 和修复后 gate-d4cded9a03 分别与 gate-95da496fa9 比较，均为 230 主项、35 强制变体及 66 子测试通过，节点增减和状态变化均为零。TE22、TE23 在 RR 与 Phase 8 均执行，不累加。旧清单没有捕获 RR03 的中断残留，RR 仍独立运行。

## 逐项判据

测试行号对应扩展版。除已标出的原失败外，所有在对应版本选中的变体均通过。脚本决策、固定 token 计数与传输响应作为输入，文件、进程、轨迹、实际结算分别核验。

| 测试与变体数 | 输入及独立判据 | 生产定位 |
|---|---|---|
| RR01，40–96，4 | 模型回调或真实读取抛中断，观察或结束事件仅写入部分 JSON 后抛 I/O 异常。验证异常上传、完整事件前缀无 finish、残行解析失败。同一实例再运行，路径独立，旧字节不变。观察写失败时已创建 made.py，无事务回滚 | [agent.py](../../repo_agent/core/agent.py) 37–39、105–120、150–201、232–254 |
| RR02，99–128，1 | 两个实例在同一轨迹目录同时决策，使用独立工作区。核对任务标记、反馈 ID、各自文件和终态。屏障超时无法通过 | agent.py 31–39、105–120、251 |
| RR03，132–164，2 | 同一部分写入，OSError 与 KeyboardInterrupt 对照，检查实写长度、传播、重试与终态。旧版 1 过 1 败，定向及扩展版 2 过 | tools.py 447–475 |
| RR04，167–191，1 | 两个线程都到达 xb 打开边界。仅一方成功，另一方和后续创建均报告存在，赢家字节不变 | tools.py 421–458 |
| RR05，195–223，2 | 大于 800000 字节的真实快照触发大文件路径。替换前核对临时文件摘要，os.replace 分别抛 OSError 和中断。原件逐字节不变，临时文件消失，重读再改成功 | tools.py 335–391、546–612 |
| RR06，227–291，3 | 真实启动不存在的程序，核对未启动回执及空日志。另两项真实 pytest 具名通过后分别阻断 stdout 保存、最终 metadata 替换，确认只留下 running 元数据、结果不可判通过。恢复故障条件后同一工具再跑，旧证据不变、新 ID 和具名 XML 正确 | tools.py 789–912、[check_process.py](../../repo_agent/core/check_process.py) 12–144 |
| RR07，299–351，6 | 真实 BudgetedCodingModel 和 Provider，固定计数 40 输入、20 输出、最多两次传输。首次中断、重试中断、重试成功、坏 JSON、发送前拒绝、重试耗尽依次结算 60、120、106、60、0、120。每次在途预留归零，接收器恢复，同一账本再调用增加 46 | [coding_budget.py](../../repo_agent/core/coding_budget.py) 67–108、209–216、258–374，[provider.py](../../repo_agent/core/provider.py) 110–118、145–172 |
| RR08，355 起，5 | 关闭后移走原文件并放入外部文件的硬链接、删除目标、拒绝 lstat、拒绝 unlink、实际关闭后报错。分别验证他人文件身份和字节、原异常对象、重试与目标终态。仅目标已消失时重试成功。后三项保留 5 字节并拒绝覆盖 | tools.py 462–475 |
| [TE22、TE23](../../tests/tool_execution/test_runtime.py) 157、221，2 | 真实超时检查父子进程就绪、身份、退出与日志。另在启动边界注入 KeyboardInterrupt，确认 interrupted 回执并传播。未发系统中断信号 | [check_process.py](../../repo_agent/core/check_process.py) 12–144、tools.py 826–904 |

## 证据、边界与复跑

各 RR 批次 source/ 保存核心代码和关键测试快照，各轮 manifest.json 含版本、命令、源码哈希与逐案状态，另有 console.log、results.xml 和 tmp/。按实际编号目录查看 trial.json，忽略 current 别名。RR01 另查 frozen.jsonl 及两份轨迹，RR06 查 logs/ 和 retry.json，RR07 查事件和请求，RR08 的 re0、re1 及 un0、un1 是不同变体。试跑和原始失败均保留，重跑无需旧目录。

未覆盖断电、强制杀进程、同一实例并发、真实网络或跨平台行为。轨迹无终态时不能推断完成。文件身份核对与路径 unlink 之间仍存在竞争窗口，无法保证恶意并发调换或文件编号复用时的原子性。无法核实身份时可能留有半文件，需先核实归属再处理。预算为固定传输样本上的本地估算，不代表账单。离线环境白名单与审计沿用 Phase 8，钩子不提供系统级隔离。

在仓库根目录激活 coding-agent 环境，以下 PowerShell 使用独立目录和进程。仅复跑原失败与对照时，将 targets 改为 `[test + '::test_RR03_partial_create']`。要复现旧行为可在隔离工作副本使用基线版本 tools.py 和同一测试节点。

```powershell
@'
from pathlib import Path
import sys, os, subprocess, uuid
batch = Path('runs') / ('rr-' + uuid.uuid4().hex[:8])
batch.mkdir()
env={k:os.environ[k] for k in ('PATH','SYSTEMROOT','COMSPEC','PATHEXT','TEMP','TMP','WINDIR','USERPROFILE','LOCALAPPDATA') if k in os.environ}
env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',GIT_CONFIG_COUNT='0',GIT_TERMINAL_PROMPT='0')
test = 'tests/test_runtime_reliability.py'
codes=[]
guard = """import runpy,sys,os
sys.path.insert(0,os.getcwd())
sys.addaudithook(runpy.run_path('scripts/run-component-evaluation.py')['offline'])
import pytest
import repo_agent.core.config as config
config.read_dotenv = lambda: {}
import repo_agent.core.provider as provider
provider.read_dotenv = lambda: {}
print(pytest.__version__, provider.__file__,flush=True)
sys.exit(pytest.main(sys.argv[1:]))
"""
targets=[test,'tests/tool_execution/test_runtime.py::test_TE22_timeout_reaps_descendants','tests/tool_execution/test_runtime.py::test_TE23_interrupt_is_recorded_then_propagated']
for name in ('round1','round2'):
    d=batch/name
    d.mkdir()
    cmd=[sys.executable,'-I','-B','-X','utf8','-c',guard,'-q','-p','no:cacheprovider','--tb=short','--basetemp='+str(d/'tmp'),'--junitxml='+str(d/'results.xml'),*targets]
    with (d/'console.log').open('xb') as log:
        codes.append(subprocess.call(cmd,env=env,stdout=log,stderr=subprocess.STDOUT))
    print(d, codes[-1])
sys.exit(int(any(codes)))
'@ | python -I -B -
python -I -B scripts/run-component-evaluation.py --scope all
```

如有同范围旧结果，在末行附加 `--compare runs/gate-95da496fa9`。RR 与全量分别检查退出码。

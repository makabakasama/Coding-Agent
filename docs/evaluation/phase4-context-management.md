# Phase 4 · Context Management 离线评测

2026-12-15，Windows 11，Python 3.12.14，pytest 9.1.1，Git 2.40.0.windows.1。main `5ac592a4e32ed3ff394e69f882e1d7b18c727c19` 加已验收的 [Phase 3 工作树改动](phase3-provider-protocol.md)、本轮新增测试和外层文档改动。本轮未改生产代码。Phase 3 的 provider.py、协议测试、报告在执行前后 SHA256 一致。

**两轮各 16/16 个场景通过。** 对 5 条真实 Agent.run 脚本轨迹，每轮独立重算 24 次模型输入的字符数和 SHA256，均与上下文事件相符。跨轮案例在确定性预算下完整移除两轮历史，保留当前问题、最近一轮、选中的观察和相关执行记录。

| 范围 | PASS / FAIL / INFRA / 未覆盖 | pytest 主项 | 子测试 | 退出码 |
|---|---|---|---|---|
| round1 | 16 / 0 / 0 / 0 | 25 通过，7 个非目标 AL 筛除 | 6 通过 | 0 |
| round2 | 16 / 0 / 0 / 0 | 25 通过，7 个非目标 AL 筛除 | 6 通过 | 0 |
| regression | 独立回归，不计 CM 分数 | 117 通过 | 57 通过 | 0 |

每轮复用 8 个主项，新增 17 个参数化主项。一个场景要求所有变体通过。按约定拒绝算 PASS，产品偏差算 FAIL，夹具、依赖或裁判错误算 INFRA，未执行单列。合并回归包括 TE 40、AL 12、脚本自测 3、进程专项 4、PP 新增测试 25、原 Provider 三文件 27、编码预算 6。XML 的 tests 含子测试，主项按 testcase 统计。

## 场景与判据

测试列中 A 为 [脚本循环](../../tests/test_scripted_agent_loop.py)，C 为 [聊天历史](../../tests/test_chat_context.py)，N 为 [本轮新增](../../tests/test_context_management.py)。生产列 R 为 [RunContext](../../repo_agent/core/context.py)，G 为 [Agent.run](../../repo_agent/core/agent.py)，P 为 [RunProgress](../../repo_agent/core/progress.py)，B 为 [build_chat_context](../../repo_agent/core/chat_context.py)，E 为 [ChatExecution](../../repo_agent/backend/services/chat_execution.py)。数字为文件行号。

| ID | 测试 | 生产入口 | 固定输入及核对内容 | 两轮 |
|---|---|---|---|---|
| CM01 | A135 | R29–41，P140–146 | 搜索后连续读七次。完整对话保留最早命中，最近三条事实已移出该搜索 | 均通过 |
| CM02 | A147 | G236–244，R32–41 | 202 行输入只展示前 201 行，逐行比较模型所见、实际工具返回和整文件哈希 | 均通过 |
| CM03 | A159 | R32–41，G236–244 | 连续读两个文件，按 z、a 核对相邻 assistant/tool、参数、结果、唯一观察 ID | 均通过 |
| CM04 | A239 | P26–85,140–166 | 读改测后重复创建失败再成功编辑。逐轮核对剩余步数、最近三条、编辑版本及旧检查失效 | 均通过 |
| CM05 | A266 | G100–174,191–244，R35–41 | 缺失读、成功读、完成。对照脚本捕获的真实请求、调用参数、反馈、轨迹哈希和进度 | 均通过 |
| CM06 | C25 | B18–40 | 四次无证据失败后重试，仅保留一次问题，合并四条且输入不变 | 均通过 |
| CM07 | C34 | B18–40 | 有观察、执行证据、未知或完成状态、权限变化、回复材料、问题变化时不折叠 | 均通过 |
| CM08 | C48 | B72–86,110–118 | 更换当前工作区及省略数，历史稳定前缀和哈希不变，动态尾部更新 | 均通过 |
| CM09 | N28 | R7–8,19–41 | 中文和表情，篡改嵌套定义、原始决策、观察、状态与返回消息。重组核对深拷贝、历史长度、前缀、工具和输入哈希、字符数 | 均通过 |
| CM10 | N62 | G100–110,140–147 | 同一 Agent 先读文件再开新任务。第二次首请求无旧任务文本、调用 ID 或文件标记，预算重置 | 均通过 |
| CM11 | N102 | B43–118 | 轮次输入序号 1、2，消息到达序号 1、3、2。核对历史答复与执行证据、六条来源、当前只读权限、需求及前缀哈希 | 均通过 |
| CM12 | N129 | B52–63 | 跨会话、输入轮越截止、同轮逆序、非法角色、缺当前输入，分别拒绝 | 均通过 |
| CM13 | N145 | B18–40,64–76 | 两种原因的失败请求含空白差异，核对合并的轮次、消息 ID、原因、摘要和唯一当前问题 | 均通过 |
| CM14 | N184 | E108–165 | 自制 trace.json 写入后追加空白破坏哈希，或保持哈希正确但动作不配对。分别拒绝为 CHAT_EVIDENCE_UNAVAILABLE 和 CHAT_EVIDENCE_INVALID，未装入历史 | 均通过 |
| CM15 | N207 | E108–229，B43–118 | 六份真实临时轨迹和九轮历史。核对按路径命中、最近三条、元数据降级、整轮裁剪、保留正文和省略清单 | 均通过 |
| CM16 | N256 | E191–229 | 预算比完整输入少一单位。仅当前、最近轮、完整观察、相关执行证据四组无可删时均抛 ContextLimitError，无关执行记录允许删除 | 均通过 |

## 关键观察与限制

- 单次运行由脚本提供决策，Agent 和工具真实执行。输入长度按未转义 Unicode 的 JSON 字符数计算，指纹按键排序后对 UTF-8 字节取 SHA256。CM10 只验证新任务的模型输入和进度隔离，未要求同一 Agent 为每次调用新建日志或清空工具内部快照。
- 跨轮入口直接接收合成历史。遵循 [ChatStore.context](../../repo_agent/backend/repositories/chat_store.py#L406) 的用户输入轮次排序与截止语义。排队提问可以先于上轮回答到达，不能用每条消息的 seq 单调性代替 turnInputSeq。
- CM15 由真实文件装载观察，询问“测试 FILE1.PY”选中 t1 和最近的 t4–t6，t2、t3 只留元数据。确定性计数器按每条消息和每个工具定义各一单位计数。输入从 26 条消息加 3 项工具变为 20 条消息加 3 项工具，恰好满足 23 单位上限。省略 t2、t3 的四个问答消息 ID 和两个观察 ID，保留 t7 的执行记录、最近轮 t8 与当前 t9。两轮均复核最终消息未含被删正文。
- 这些计数不是实际 token。未启动数据库、聊天任务队列、外部服务、真实模型或分词器，未评估真实窗口、长对话质量、端到端性能或跨平台表现。聊天服务仅提供临时材料根目录依赖，执行真实历史装载、组装及裁剪方法。

## 证据与离线复跑

本机忽略目录 `runs/cm-4dbb1c84/{round1,round2,regression}/` 各有 manifest.json、console.log、results.xml 和独立 tmp。已核对命令、源码及日志/XML SHA256，未见轮内源码变化。每个正式轮次有 5 份 AL trial.json 及 JSONL、10 份 context.json，CM14–16 按变体保留临时 trace.json。拒绝用例另由节点、固定构造代码及 XML 复核。统计排除 pytest 的 current 别名。以上材料仅本机保存。

使用包含本轮测试与 Phase 3 修复的检出，在仓库根目录以已装项目依赖的 Python 运行以下 PowerShell。每批使用独立解释器和新临时目录。保护钩子阻断测试解释器的 HTTP、套接字连接、DNS 和 .env 读取，Provider 配置读取返回空字典。该保护不提供系统级沙箱。

```powershell
$guard = @'
import os, sys
def offline(event, args):
    if event in ('urllib.Request', 'socket.connect', 'socket.getaddrinfo'):
        raise AssertionError('offline only')
    if event == 'open' and isinstance(args[0], str) and os.path.basename(args[0]).lower() == '.env':
        raise AssertionError('dotenv forbidden')
sys.addaudithook(offline)
keep = {'PATH','SYSTEMROOT','COMSPEC','PATHEXT','TEMP','TMP','WINDIR','USERPROFILE','LOCALAPPDATA'}
for key in list(os.environ):
    if key not in keep:
        del os.environ[key]
os.environ.update(GIT_CONFIG_COUNT='0', PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',
                  PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1', GIT_TERMINAL_PROMPT='0')
import pytest
import repo_agent.core.provider as provider
provider.read_dotenv = lambda: {}
sys.exit(pytest.main(sys.argv[1:]))
'@
$cm = @('tests/test_context_management.py','tests/test_chat_context.py','tests/test_scripted_agent_loop.py',
        '-k','not test_AL or AL02 or AL03 or AL04 or AL11 or AL12')
$reg = @('tests/tool_execution','tests/test_scripted_agent_loop.py','tests/test_scripted_model.py',
         'tests/test_check_process.py','tests/test_provider.py','tests/test_provider_retry.py',
         'tests/test_provider_stream.py','tests/test_provider_protocol.py','tests/test_coding_budget.py')
$root = 'runs/cm-' + [guid]::NewGuid().ToString('N')
foreach ($name in 'round1','round2','regression') {
    $d = "$root/$name"
    New-Item -ItemType Directory -Path $d -ErrorAction Stop | Out-Null
    $targets = if ($name -eq 'regression') { $reg } else { $cm }
    $guard | python -X utf8 -B - -q -p no:cacheprovider --tb=short @targets --basetemp="$d/tmp" --junitxml="$d/results.xml" 2>&1 | Tee-Object -FilePath "$d/console.log"
    $LASTEXITCODE | Set-Content "$d/exit.txt"
}
```

上述命令生成日志、XML、退出码和临时证据。本轮 manifest 是额外的执行记录，未由 pytest 自动生成。

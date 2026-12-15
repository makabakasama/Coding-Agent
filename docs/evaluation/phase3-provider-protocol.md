# Phase 3 · Provider Protocol 离线评测

**修复后两轮各 15/15 场景通过。** 2026-12-15，Windows，Python 3.12.14，pytest 9.1.1。本地 main 基线为 `5ac592a4e32ed3ff394e69f882e1d7b18c727c19`，修复和新增测试均为其上的工作树改动。外层计划文档另有修改。前序见 [TE 与 AL 验收](component-evaluation-main-20261214.md)。

| 样本 | 每轮场景 PASS / FAIL / INFRA / 未覆盖 | 每轮 pytest 主项 | 退出码 |
|---|---|---|---|
| 修复前两轮 | 13 / 2 / 0 / 0 | 32 通过，2 失败 | 1 |
| 只修生产代码，用原测试复测 PP14、15 | 2 / 0 / 0 / 13 | 6 通过 | 0 |
| 扩充测试后两轮 | 15 / 0 / 0 / 0 | 44 通过 | 0 |
| 修复前后各一次专项回归 | 单列 | TE 40、AL 12、脚本自测 3、进程专项 4，合计 59 通过 | 0 |
| 修复后完整兼容回归 | 单列，含旧 mock 和预算测试 | 四文件 33 通过 | 0 |

正式轮复用 19 个主项，新增测试文件由 15 个变体增至 25 个。每轮筛除 6 个包装工具方法的旧节点，另有 57 个子测试通过。完整兼容回归不筛选，另有 57 个子测试通过。XML 的 tests 属性含子测试，主项按 testcase 统计。所有变体通过才记场景 PASS，协议偏差记 FAIL，环境或裁判故障记 INFRA。修复后 TE22 在 3.062 秒返回，夹具清理前已无残留。

## 失败基线与修复

- **PP14** 原版 N182 在两轮均触发 [Provider](../../repo_agent/core/provider.py) 原第 214 行的裸 KeyError。缺 index 时仅有 started 事件。按 [聊天错误归因](../../repo_agent/backend/services/chat_execution.py#L378) 会落入通用 CHAT_EXECUTION_ERROR，这一点仅经静态检查。
- **PP15** 原版 N196 使用相同 read_file、ID same 和路径 a.py。JSON 拒绝显式 type=other，SSE 却把它拼成 function 并返回 ToolCallReply。两轮均止于返回值，未执行该工具。合法续片省略类型始终通过。
- **生产差异** 仅改 [\_request_stream 第 213–220 行](../../repo_agent/core/provider.py#L213)。每片先验对象、非负严格整数索引及显式类型，随后才合并。无效片走现有 ProviderError 路径。原版六例通过后再扩充七个 PP14、三个 PP15 负例。两轮各 12 个畸形分片变体均只有一次请求，记录 started、failed，will_retry=false，无完成响应。PP12、13 改为按角色、调用 ID、反馈语义及先后顺序定位，保留实际磁盘与轨迹核对。
- **SHA256 前缀** 本机 provider.py 从 `1ca964558e3cd64f` 变为 `b0f20b5daef7c904`，test_provider_protocol.py 从 `a04d4fb92effa9e7` 变为 `f59f874db51dee41`。这两组为磁盘字节哈希，换行转换可能改变值。

## 边界和逐案判据

以下行号对应修复后工作树。P 为 [test_provider.py](../../tests/test_provider.py)，R 为 [test_provider_retry.py](../../tests/test_provider_retry.py)，S 为 [test_provider_stream.py](../../tests/test_provider_stream.py)，N 为 [test_provider_protocol.py](../../tests/test_provider_protocol.py)。P/R/S 为复用，N 为新增。生产行号默认指 [provider.py](../../repo_agent/core/provider.py)，D 指 [decisions.py](../../repo_agent/core/decisions.py)，A 指 [agent.py](../../repo_agent/core/agent.py)。以下 15 项修复后两轮均 PASS。

| ID | 测试位置 | 生产入口与归因 | 固定输入及独立判据 |
|---|---|---|---|
| PP01 | P32,81 | decide 248–279,308，D243–269 | 含转义与中文的替换、分页参数。解析实际请求检查工具定义、禁并行、参数及 call ID、元数据往返 |
| PP02 | P58 | A100–249，308，D207 | 合成文件列表后 finish。下一请求保留 assistant 元数据、tool ID、工具给出的文件名，答案匹配实际标记 |
| PP03 | P96,185,212,220,227 | D144–182,218–269 | 越界、布尔整数、额外字段、缺 ID、坏形状、旧编辑器。直接解析拒绝，非法 ID 不形成孤立 tool 消息 |
| PP04 | P206，R145 | 145–171,297–309，D243 | 无效 JSON、缺 choices、参数 JSON 损坏、length。区分 ProviderError 和 DecisionError，单次请求且不重试 |
| PP05 | R56,78,95 | 43–76,145–171 | TLS EOF、超时、连接或响应读取中断后成功。重发同字节、保留完整消息、关闭失败响应并记录延迟 |
| PP06 | R105,119,162 | 43–84,145–171 | 连续 EOF 最多三次，退避 0.5/1 秒，下一决策重置，可禁用。证书、HTTP 含 429/500 等单次失败，异常与事件无虚构敏感串 |
| PP07 | S23,42 | respond_stream 173–246,328–357 | 中文流在结束前发出增量，usage 保留。分片参数拼接后得到 read_file 的路径 |
| PP08 | S52，N64 | 173–246 | 同时缺结束信号及分别缺 finish_reason、[DONE]。不产出完整回答，不重试 |
| PP09 | N73 | decide_with_limits 248–273,311 | 预算 17、八工具。取实际发送字节数作等值边界，少一字节须 ContextLimitError 并产生未发送事件。非法预算零新增请求 |
| PP10 | N96 | decide_with_tools 315–323 | 仅声明 finish、输出上限 9，检查实际请求和返回 ID。未知工具名在发送前拒绝 |
| PP11 | N116 | 173–246 | 首事件前连接重置可重试，同字节重发成功。完整事件后重置只能失败，禁止重放或宣告完整 |
| PP12 | N131,141 | A100–249，145–171,308，D207 | 真实 create_file 成功后下一请求超时再成功。三次 HTTP 尝试、两次决策、一次工具观察。对照下一请求原消息、write-7、回执、JSONL、唯一文件字节与 SHA256 |
| PP13 | N131,170 | D218–269，A169–178 | 两个创建调用整体拒绝。不同 ID 分别回传失败，重复 ID 仅反馈 user。再 finish，工具计数零且目录为空 |
| PP14 | N204,213,229 | 213–239,349–357 | 未声明 read_file 与破损参数分别按 ProviderError、DecisionError 拒绝。非对象、缺 index、负数、布尔、字符串、浮点、null 和数组索引均应产生受控失败 |
| PP15 | N204,239,266 | 213–227,349–357，D253–254 | 同一已声明 read_file、ID same、路径 a.py，显式 type=other 在 JSON 与 SSE 都应拒绝。后续片显式 other、null、空串亦拒绝，合法续片省略类型正常通过 |

- PP10 只验证请求子集。[coding_budget.py:288–292](../../repo_agent/core/coding_budget.py#L288) 在调用方检查最终决策必须为 finish。不能把该约束归给 decide_with_tools。respond 和 respond_stream 另有已提供工具名称检查。
- 未覆盖真实网络、模型、自主修复、计费、服务端预算执行、完整聊天或预算控制器、其他平台与 Terminal-Bench。PP12 写入只是合成文件操作，未验证代码功能。

## 本机证据

- 失败基线 `runs/pp-3c4b46a8/` 原样保留。原测试按其 manifest 核验后另存 `runs/pp-fix-78586b4e/test_provider_protocol.py`，原样复测在同级 original/。
- 新证据 `runs/pp-verify-2e686996/{round1,round2,regression,compatibility}/`。每组有 manifest.json、console.log、results.xml 和独立 tmp。manifest 保存实际命令、版本、状态、源码 SHA256、退出码和证据哈希。已核对日志、XML、源码无轮内漂移及 PP12 重试字节和最终文件。
- 每轮新增用例各有独立 wire.json，PP12/13 另存真实轨迹和工作目录。计数排除 current 别名。wire.json 内 model_response 是拼接结果，输入帧由测试源码构造。以上 runs 内容均为本机忽略材料。

## 离线复跑

在包含本轮修复及测试的干净检出根目录，用已装项目依赖和 pytest 的 Python 运行以下 PowerShell。旧基线提交不含新增测试。每轮独立进程，保留日志和 XML。命令复现正式筛选，不依赖本机 manifest。审计钩子阻断当前 Python 进程的 HTTP、连接、DNS 和 .env 文件读取，测试在 urlopen 注入响应，使用虚构配置。该保护不构成系统沙箱。

```powershell
$guard = @'
import os, sys
def offline(event, args):
    if event in ("urllib.Request", "socket.connect", "socket.getaddrinfo"):
        raise AssertionError("offline only")
    if event == "open" and isinstance(args[0], str) and os.path.basename(args[0]).lower() == ".env":
        raise AssertionError("dotenv forbidden")
sys.addaudithook(offline)
for key in ('LLM_PROFILE', 'LLM_PROVIDER'):
    os.environ.pop(key, None)
import pytest
import repo_agent.core.provider as provider
provider.read_dotenv = lambda: {}
sys.exit(pytest.main(sys.argv[1:]))
'@
$env:GIT_CONFIG_COUNT='0'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$select = 'not (invalid_arguments_are_rejected_and_can_be_corrected or multiple_calls_reject_entire_batch or repeated_protocol_errors or agent_logs_policy or agent_final_error or protocol_feedback_after)'
$files = @('tests/test_provider.py::ProviderTest','tests/test_provider_retry.py','tests/test_provider_stream.py','tests/test_provider_protocol.py')
$root = 'runs/pp-' + [guid]::NewGuid().ToString('N')
foreach ($round in 'round1','round2') {
    $d = "$root/$round"
    New-Item -ItemType Directory -Path $d -ErrorAction Stop | Out-Null
    $guard | python -B - -q -p no:cacheprovider --tb=short @files -k $select --basetemp="$d/tmp" --junitxml="$d/results.xml" 2>&1 | Tee-Object -FilePath "$d/console.log"
    $LASTEXITCODE | Set-Content "$d/exit.txt"
}
```

专项回归使用相同保护和全新目录，去掉 `-k $select`，文件列表换成 `tests/tool_execution`、`tests/test_scripted_agent_loop.py`、`tests/test_scripted_model.py`、`tests/test_check_process.py`。完整兼容回归同样去掉筛选，使用 tests 下的 test_provider.py、test_provider_retry.py、test_provider_stream.py、test_coding_budget.py。

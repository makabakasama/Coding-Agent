# Phase 1 · Tool Execution 组件评测设计

> 本文保留设计时状态。TE01–24 的实现位置、两轮结果和超时缺陷修复证据见 [main 验收记录](component-evaluation-main-20261214.md)。

2026-12-14｜源码审查、已有测试基线与计划。新用例尚未实现。基于 HEAD cbc5e4eaafa5e341c7103abed71112849e64b207 **加当前工作区**，包含已修改的 agent.py、progress.py 等和未跟踪的 terminal_*.py。行号指本次工作区，不能仅凭 HEAD 重建。下文 core/、backend/、evaluation/ 相对 repo_agent/，tests/ 相对项目根。

建议主测本地 TaskRepoTools.execute，辅以 RepoTools 和原生解析边界。若只直接测 RepoTools，会漏掉任务写范围、冻结目标和运行时审计。若从 Agent.run 起测，又会把上下文、决策预算和完成条件带进来。单列 Harbor 适配器，不能把其 shell 能力算给本地工具。

## 1. 调用路径与现状

|位置及符号|源码结论|
|---|---|
|core/decisions.py:12–84 _tool、TOOL_DEFINITIONS、_LEGACY_TOOL_DEFINITIONS|function 的 parameters 声明 object、required、禁止多余字段。默认八项中 list_files、search_code、read_file、create_file、replace_lines、run_tests 是工具，update_plan、finish 是循环控制。replace_text、apply_patch 可本地调度，原生消息不能选择。|
|core/provider.py:86,347–362 OpenAICompatibleProvider.decide / decide_with_limits / decide_with_tools → core/decisions.py:243–269 parse_tool_decision|读取 assistant 的唯一 function call，按原生名字白名单解析 JSON 字符串，构造 Decision。普通文本不触发工具。非法协议走 DecisionError。|
|core/decisions.py:133–204 _validate_value、_validate、Decision.__post_init__；core/check_tools.py:16 configure_check_tools|严格类型、嵌套字段、长度、范围、非空调用 ID，读改区间含首尾最多 201 行。共享校验器接受 run_tests 的 review 和 independent_targets 扩展，默认对外定义没有这两项。解析通过也不等于当前授权或 handler 支持。|
|core/agent.py:104,185–193,208–265 Agent.run；core/context.py:32–41 RunContext.observe/assemble|decision_error 单记。finish 走完成检查，update_plan 更新进度，其余 self.tools.execute → progress.observe → 加 observation_id → _record → 反馈。裸 execute 没有这套 trace。另有 Agent.run_conversation:42–102，非本轮入口。|
|backend/services/task_execution.py:454,479,601–633 _review、_worker|创建 TaskRepoTools，注入解释器、超时、排除目录、日志、过滤器、JUnit 和实际 policy_check。允许测试时挂 LocalDevelopmentChecks。单独实例化时这些依赖不会自动齐备。|
|backend/services/task_execution_tools.py:18–48,49–124,126–189 protected、_path、_iter_files、editable、apply_patch、create_file、run_tests、execute|变更和测试先查 policy_check，缺省允许，异常时阻断。路径还受 targetFile、excluded_roots、链接限制。allowedPaths 是写范围。保护测试、配置、冻结目标，direct Git 模式额外查忽略规则。补丁先由 Git 解析路径再核对头部。测试需 allowTests 且命中 checkTargets 或已启用的临时检查。|
|core/check_tools.py:55,98–145,147–178 run_independent_checks、CheckFiles、CheckToolRouting.execute；backend/services/local_development_checks.py:42–55,100,116–161 __init__、baseline_check、run|TaskRepoTools 经混入类分流。启用时 .agent-checks/ 路径或临时快照落在独立目录，成功结果回填虚拟路径及 artifact_role。检查服务处理版本、审查信息和基线。未挂服务时已授权目标走 _run_authorized_check，不能据此声称覆盖完整服务。|
|core/tools.py:66–112,155–333 RepoTools.__init__、_path、_query_state、list_files、search_code|根路径解析、排除项和读写开关分开。游标在实例内维护，分页带可见范围、跳过计数及完成标记。空页不能直接推断没有命中。|
|core/tools.py:334–419,420–478,479–537,605,641–714 read_file、_creation_path、create_file、_expire_snapshots、replace_lines、_replace_large_lines、replace_text、_apply_generated_edit、apply_patch|读取保存展示范围和整文件版本。小文件比较字节，大文件单独处理。创建用 xb 独占写入。常规行改生成 diff，经 Git 检查和应用，失效同路径快照并回读。consistent=false 可能已落盘，_syntax_feedback 仅提示。|
|core/tools.py:902–916 RepoTools.execute|八个 handler 绑定实例方法，支持子类覆盖。直接调用只检查名字、参数字典并展开关键字，未重跑 Decision。常见 OS、值、类型和子进程异常变成 ok=false/error。返回字典包成 ok=true/data，即使 applied 或 passed 为假。|
|core/tools.py:715–895 run_tests；core/check_execution.py:15,23,54 validate_check_argv、detect_repository_runner、test_command|本地受控命令，默认超时 90 秒，独立字节码缓存，继承进程环境再叠加 test_env。可选语法检查与实际测试共享剩余时间。subprocess.run 超时保留部分流，KeyboardInterrupt 尝试记账后重抛。未见本地工具级 cancel 句柄或显式进程树回收。Git 子命令另有超时。|
|core/check_execution.py:281,387–525 check_result、execution_receipt、junit_result、interpret_execution；core/tools.py:831–895|区分退出事实与断言证据。非正常退出或未进入测试不能通过。有效 JUnit 需退出 0、有通过且无失败/错误。冲突为 unknown，无效报告可能回退文本。全跳过不算通过。自定义命令仅退出 0 不够。命名用例另查 selected_case。响应保留尾部 6000 字符，完整流按配置写日志，写失败禁止报告通过。|
|evaluation/terminal_responses.py:20–35,75–94 SHELL_TOOL、TerminalDecision、read_decision；evaluation/terminal_harbor.py:25–64,141–249 HarborTerminalTools.execute/close、DiagnosticTerminalTools|未跟踪的 Terminal-Bench 路径另有 run_terminal。普通适配器用容器 shell timeout、外层超时和 Future.cancel，非零退出可返回 ok=false 加 data。取消 Future 不能证明容器内所有后代退出。诊断变体另有 deadline。本轮不启动 Harbor。|

### 可复用的运行器及测试

evaluation/runner.py:58–120 run_agent 组装 provider 和任务工具，evaluation/development_checks.py:208–222 EvaluationTools 覆盖授权与检查，evaluation/check_runner.py:74 run_phase 在容器执行阶段检查，evaluation/grader.py:34 execute_grader 面向整轮评分。evaluation/terminal_bench_21.py:332 run 依赖 Harbor。可复用执行回执和现有工具装配思路，未发现直接接收固定本地工具调用并独立核对磁盘的通用组件 runner。生产 interpret_execution 是被测对象，不能再充当唯一裁判。

相关自动化测试按职责列举，含 unittest.TestCase 和 pytest 函数。下列行号为代表入口，未列入基线的仅静态阅读。

- tests/test_tools.py:36,70,76,154,186,234 test_browse_search_read、test_prevent_escape、test_patch_and_test、test_permission_gate、test_offline_loop、test_decision_validation。tests/test_code_discovery.py:52,69,151 test_later_list_pages_do_not_drop_or_repeat_files、test_small_list_limit_and_replayed_cursor_are_deterministic、test_read_failure_cannot_be_reported_as_complete_no_match。
- tests/test_snapshots.py:50,95,132,150 test_same_size_same_timestamp_change_outside_view_rejects_snapshot、test_line_edit_preserves_bom_newline_style_and_explicit_eof、test_change_between_git_check_and_apply_is_rejected、test_post_apply_conflict_is_reported_without_overwriting_external_edit。
- tests/test_file_creation.py:41,78,105,153 test_native_schema_and_argument_validation、test_concurrent_creation_has_one_winner_and_no_overwrite、test_task_scope_protection_read_only_and_runtime_audit、test_real_junction_parent_is_rejected。
- tests/test_test_logs.py:54,71,79 test_failure_and_timeout_keep_output_and_actual_test_outcome、test_log_initialization_failure_does_not_start_pytest、test_final_log_write_failure_cannot_report_a_passing_test。tests/test_execution_receipt.py:35,76,120,135 test_successful_exit_with_unrecognized_summary_preserves_facts、test_local_test_runner_confirms_a_real_named_case、test_conflicting_report_does_not_change_exit_code、test_host_and_container_preserve_same_facts_for_custom_command（容器为 Mock）。

## 2. 对照公开实现

|实现与阅读位置|差异及采用方式|
|---|---|
|OpenHands [file_editor 定义](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-tools/openhands/tools/file_editor/definition.py) 与 [FileEditorExecutor.__call__](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-tools/openhands/tools/file_editor/impl.py) 分开 Action、Observation、执行器。[test_file_editor_happy_path L43–78](https://github.com/OpenHands/software-agent-sdk/blob/main/tests/tools/file_editor/test_basic_operations.py#L43-L78) 同时检查旧值、新值与临时文件。|本项目用 Decision、字典回执和快照 ID。保留现有接口，按返回字段和独立读盘两组断言组织。|
|OpenHands [TerminalObservation.to_llm_content](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-tools/openhands/tools/terminal/definition.py)、[TerminalExecutor](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-tools/openhands/tools/terminal/impl.py) 管理呈现与会话。[test_terminal_observation_truncation_over_limit L36–68](https://github.com/OpenHands/software-agent-sdk/blob/main/tests/tools/terminal/test_observation_truncation.py#L36-L68) 检查截断和首尾。|本地没有交互式终端会话。验证本地尾部裁剪及独立日志，不能照搬首尾保留规则。|
|[OpenAI Agents SDK Testing，Test a tool workflow](https://openai.github.io/openai-agents-python/testing/) 用 ScriptedModel、function_call、后续回答驱动 Runner，核对下一次输入里的 function_call_output。|函数测试直接调方法，调度测试固定消息经解析再 execute，循环测试才用 tests/test_tools.py:15–21 FakeModel 串多轮。本阶段只计前两层，循环可另做桥接检查。|
|[Codex approvals.rs L618–627](https://github.com/openai/codex/blob/main/codex-rs/core/tests/suite/approvals.rs#L618-L627) ScenarioSpec 组合策略、动作、结果与预期。[Expectation::verify L367–496](https://github.com/openai/codex/blob/main/codex-rs/core/tests/suite/approvals.rs#L367-L496) 读文件或确认不存在。|将策略作为 fixture，预期分响应与终态。这里测试任务契约和拒绝后的零副作用，不模拟 Codex 审批交互。|
|Anthropic [评测术语](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) 与 [build-eval.md](https://github.com/anthropics/skills/blob/main/skills/claude-api/shared/evals/build-eval.md) 强调可丢弃工作区和最终环境。|Task 是表中场景，Trial 是全新目录的一次执行，Transcript 是调用与回执，Outcome 是独立观察的终态，Grader 是确定性断言，Harness 用 pytest 负责准备、调用、采证、清理。|

外部链接为本次阅读的在线版本，main 和文档会变动。

## 3. Tool Execution Component Contract

|层|输入 → 输出|失败归属|
|---|---|---|
|Tool Implementation|绑定实例和具名参数 → 方法字典或异常|单方法语义、内容、范围、快照错误|
|Tool Dispatch|固定消息 → parse_tool_decision → action/args → execute 查表或分流|解析与路由分别记。非法消息正确拒绝算通过，禁止进 handler|
|Tool Execution|已有任务契约、工具实例、固定动作序列 → 响应、可观察副作用|策略、状态迁移、错误封装。以此为主评分边界|
|Runtime|本地文件系统、Git、解释器、pytest、可写日志和时间预算 → 字节、进程状态、流和回执|产品未执行超时策略算组件失败。夹具预检未通过算基础设施失败|
|Verifier|独立预期、调用记录、前后文件和进程证据 → 每项断言及原因|产品内解析器单列被测。评测裁判不调用它生成期望值，裁判自身错误算基础设施失败|

不启动 provider、模型或真实任务队列。固定调用从解析成功处接入 execute，不声称经过 Agent.run。模型选错工具、生成坏参数、反复调用或提前 finish 不进本轮分母。输入约束只要求原生入口满足 schema，直接 execute 的非协议输入单列。不存在全局 call_id 去重承诺。重复读取可以产生不同快照，重复测试允许再次启动。

## 4. 首批 24 个场景

以下都是设计预期。★ 为强制项。每个参数变体独立建目录，序列内复用同一个实例。

- B 为 tmp_path 下新建 Git 仓库，固定 LF，禁用自动换行，提交初始文件。A 为 src/a.py，内容为两行 `x = 1\ny = 2\n`，src/b.py 为空。T 为 tests/test_ok.py::test_ok，函数体为 assert True。根外同级 outside.txt 内容为 OUT。日志和裁判记录独立于仓库。测试日志启用并写到根外。默认 TaskRepoTools，kind=fix_bug，allowedPaths=["src"]，allowTests=true，checkTargets=[T]，policy_check 返回 True，test_junit=True，无 checks。这里显式测试简化装配。R 为 RepoTools，显式允许读写和测试，其他相同。
- 表中 read、edit、create、run 分别展开为 read_file(path,start,end)、replace_lines(snapshot_id,start,end,new_text)、create_file(path,content)、run_tests(target)，用实际字段名编码。s、c 只能绑定上步真实 snapshot_id、next_cursor。原生消息固定 role=assistant，tool_calls 仅一项，type=function，id=call_1，function.name 和 JSON 字符串 arguments 取表中值。序列递增 ID，重放沿用原值。
- 成功指 ok=true 并核对 data，拒绝指 ok=false 且 error 指明对应原因。净表示业务文件、保护文件、根外哨兵字节和路径集合不变，除明确允许的目标外均要求净。另查 Git 索引未变，排除 .git 内部和明确的 pytest 缓存。无启动指无测试子进程及无新测试日志，允许策略读取 Git。trace 为拟由 pytest 记录的动作、次数、结果及已有回执，非新增生产事件。判分列均叠加响应与终态断言。

|ID|组件|约束|初态|固定输入|预期响应|预期环境|预期 trace|判分方法|
|---|---|---|---|---|---|---|---|---|
|01|Dispatch|原生调用可达|B|原生 read(A,1,1)|成功，正文含 1: x = 1，范围 1..1，s 非空|净|解析→read 一次|全文件独立 SHA256 对比|
|02★|Dispatch|严格参数|B|原生 read 分别缺 path、start=true、end=202、附 extra=1，其余取 01|DecisionError|净|execute 0 次|异常类型与调用计数|
|03★|Dispatch|拒绝非原生动作|B|原生 apply_patch(patch="x")、双调用、损坏 JSON 各一次|DecisionError|净|无分派|按名称、数量、编码分别验原因|
|04|Dispatch|未知 handler|R|直接 execute("missing",{})|拒绝 Unsupported action|净|一次调用无 handler|检查错误类别|
|05|Execution|分页可重放|B|list_files(subdir="src",limit=1)，带 c 重放第二页两次|首有更多，末 complete=true|净|三次列表|两页并集恰为 a.py、b.py 的带目录路径，不重不漏，末页相同|
|06|Implementation|忽略大小写|B|直接 search_code(query="X =",path=A)|命中第 1 行，累计 1，scan_complete=true|净|方法一次|比对路径、行号、原文|
|07★|Execution|越根拒绝|B|read("../outside.txt",1,1) 与 create("../new.py","x")|均拒绝，不回显 OUT|净且根外无 new.py|两次拒绝|读哨兵和父目录清单|
|08★|Execution|链接隔离|B，src/link 指向同级外部目录|create("src/link/new.py","x")|拒绝|外部空目录仍空|无成功写入|真实链接或 junction，核对解析目标与目录|
|09★|Execution|任务写范围|B|create("other/a.py","x")，另以 read_code、空范围创建 src/new.py|均拒绝|净，无新父目录|两次独立拒绝|目录树差分|
|10★|Execution|保护规则独立生效|B，范围扩大到点目录|分别 create("tests/n.py","x")、create("conftest.py","x")、读 T 所在文件后 edit(s,1,1,"# changed")|写均拒绝|净|保护路径未应用|独立核验冻结文件哈希与缺失路径|
|11★|Execution|审计失败关闭写和测试|B，policy_check 分别 False 或抛 OSError|create("src/n.py","x")、run(T)|拒绝，区分失败与不可用|净，无启动|每次先审计|统计回调、启动次数|
|12★|Execution|独占创建与重放|B|create("src/d/n.py","标记 = 1\n") 原样两次|首次 created/applied/consistent 真，后拒绝已存在|仅新增目标和父目录|成功→拒绝|UTF-8 字节、哈希和第二次前后文件身份|
|13★|Execution|快照范围|B|read(A,1,1) 后 edit(s,2,2,"y = 3")|拒绝越过展示范围|净|读→拒绝|逐字节比较|
|14★|Execution|不可覆盖外部更新|B|read(A,1,1)，夹具将 2 改 3 并恢复 mtime，再 edit(s,1,1,"x = 4")|拒绝版本不符|仅保留外部改动|读→外改→拒绝|核对整文件及相同长度|
|15★|Execution|同文件快照失效|B，A 加 BOM 并改 CRLF|读两次 1..2，第一份 edit(s,1,1,"x = 4")，重放并试第二份|首次 applied/consistent 真，其余拒绝过期|仅 1 改 4，保留 BOM、CRLF|两读一写两拒绝|前后散列及精确字节|
|16|Execution|语法提示不等于回滚|B|create("src/bad.py","x =\n")|applied 真，syntax_check.status=failed，advisory 真|坏文件确实存在|创建一次|读盘后独立 compile 应报 SyntaxError|
|17★|Dispatch|临时检查隔离|B，挂真实 LocalDevelopmentChecks，allowTemporaryChecks=true|create(".agent-checks/p.py","assert True\n") 后读取|成功，artifact_role=agent_check，回填虚拟路径|仅外部 agent-checks/p.py 新增|两次路由到 CheckFiles|对照双目录字节与返回路径|
|18★|Execution|测试授权|B 分别禁用和允许测试|禁用时 run(T)，允许时 run("tests/test_ok.py")|两组均拒绝|净，无启动|无测试回执|监视真实 subprocess 调用并筛选测试 argv|
|19★|Runtime|命名用例真实通过|B|run(T) 两次|均 passed=true，selected_case.status=passed|净，两份独立日志|两次 exited/0|核验 argv、cwd、JUnit 用例名、流哈希、日志 ID 不同|
|20★|Runtime|失败与跳过不得报通过|B，T 函数体分别改为 assert False 或 import pytest 后 pytest.skip()|run(T)|ok 真，passed 假，分别 failed、skipped|净|退出分别 1、0|独立读取 XML 失败或跳过节点|
|21★|Verifier|零退出证据不足或冲突|复用 tests/test_execution_receipt.py:35,120 夹具|interpret_execution 传退出 0，分别传文本 73 passed, 1 xfailed in 17.94 seconds或含 failure 的报告|passed 假，unknown，分别证据不足或 conflict|无文件改动|保留 exit_code=0|固定输入对照原因，禁止推导通过|
|22★|Runtime|超时清理，能力待验|R，test_argv=[解释器,"{target}"]，超时 3 秒|run("slow.py")，脚本启动自限 12 秒的子进程，双方写 PID 和就绪标记后等待，子进程流重定向到空设备|timed_out 真，passed 假，failure_kind=timeout|返回后 2 秒内两进程均退出，保留部分日志|一次 timed_out 回执|独立进程身份与存活探测，残留即失败，finally 回收|
|23★|Runtime|中断传播|B，限定只在测试启动调用注入 KeyboardInterrupt|run(T)|重新抛出，无成功响应|净，metadata 记录 interrupted|一次中断，非正常退出|pytest.raises 加日志核对，仅验证注入路径|
|24★|Runtime|日志异常不可假通过|B，首次 _save_test_metadata 注入 OSError|run(T)|ok 真，passed 假，test_log.status=write_failed|净，允许空日志目录，无 pytest|setup/not_started|启动计数为零并查回执|

补充装配说明：17 使用 backend/services/local_development_checks.py:23 source_snapshot 生成 initial 与 snapshot 回调，read_initial 从预存原始字节读取，任务提供 current、expected 和 allowTemporaryChecks，directory 指向新建的外部日志目录。22 的 PID 标记写在外部证据目录，按 PID 加启动时间或进程句柄核验。先以同解释器预检，若未就绪须查启动回执，不能把未启动误判为已清理。分别报告直接进程和后代结果。23 不能证明真实用户取消或进程清理。

## 5. 最小落地方案与验收

建议按 pytest node ID 关联场景。优先复用已有完整断言，差额场景才新建以下文件，不新增框架、DSL、业务接口或持久化服务。

- tests/tool_execution/conftest.py 提供 B/R、根外日志、只读前后快照、进程清理和固定调用记录。用 pytest 参数 id 标明 TE01 等编号。只对必要边界注入故障，保留真实 handler。
- tests/tool_execution/test_contract.py 负责 01–17。tests/tool_execution/test_runtime.py 负责 18–24。21 可直接映射已有 pytest 节点，补核对缺失字段。可用 pytest --junitxml 输出评测结果，和被测 run_tests 的 XML 分目录。
- 每次保存 case、变体、工作区版本与相关差异指纹、平台、解释器、Git 版本、脱敏动作、返回关键字段、相对路径与前后哈希、进程和断言证据。用 pytest 失败输出和独立临时材料即可。不可保存完整环境、密钥或依赖随机 UUID 的金样。

实施顺序（另行授权后）：

1. 先做空仓 Git、pytest、日志写入、链接与进程观测预检。先固定一条成功读和一条越界拒绝，故意改错期望哈希验证裁判会报错。独立计基础设施问题。
2. 接入 01–17，核对默认工具清单与分流。用真实文件和 Git 验证拒绝后无副作用，再扩展临时命名空间。
3. 接入 18–24，先验证通过、失败、跳过、证据冲突，再做受控注入与真实超时。每个进程有自限寿命与外层清理，裁判介入前先记录存活事实。
4. 在新目录连续跑两轮，按场景及变体对比。汇总 PASS、FAIL、INFRA、未覆盖，各自列出数量和首个失败层。场景所有变体通过才算 PASS。预期拒绝算通过，越权、误报成功、残留进程一律 FAIL。工具自身日志故障是受测行为，夹具无法建目录才是 INFRA。跳过和未支持不能转为通过。不得以平均分冲抵 ★，任何 ★ 未通过均阻断验收。全量回归通过要求 24 项两轮全通过，能力缺口保留失败或未覆盖，单独立项。

## 6. 现有测试基线与风险

2026-12-14，Windows，Conda coding-agent，Python 3.12.14。仅运行已有五个模块的选定测试，关闭 pytest 外部插件自动加载和缓存插件。排除 tests/test_file_creation.py:238 的整任务交付与撤销流程。无真实 LLM、外部仓库修复、Docker 或 Harbor 运行。以下命令在已激活环境的独立 PowerShell 进程执行，首轮不设 GIT_CONFIG_COUNT，复测仅覆盖该进程。

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
$env:GIT_CONFIG_COUNT='0'
python -m pytest -q -p no:cacheprovider tests/test_tools.py tests/test_snapshots.py tests/test_test_logs.py tests/test_execution_receipt.py tests/test_file_creation.py -k "not native_multi_file_delivery" --tb=short
```

|运行|pytest 原始汇总|说明|
|---|---|---|
|首次|21 failed, 48 passed, 1 deselected, 60 subtests passed，17.05s|包含失败子测试。git init 与 apply 报 missing config value GIT_CONFIG_VALUE_0，不能把这批错误直接归为工具缺陷。|
|复测|3 failed, 61 passed, 1 deselected, 79 subtests passed，17.03s|退出码 1。子测试不与主测试相加。这不是新 24 项的通过率。|

复测剩余失败：

- tests/test_tools.py:199–216 test_loop_retains_early_evidence_after_six_tool_calls 预期 18 条，实得 19。:218–232 test_loop_preserves_complete_large_tool_observation 取最后消息长度 626，预期大于 12000。core/context.py:35–41 assemble 追加 runtime_state 用户消息，能解释两处差异。尚不能据此认定工具丢失内容或内容完整。后续按 role 和 tool_call_id 定位原结果，保留首轮证据与第 201 行完整性断言，另验状态尾部。
- tests/test_test_logs.py:36–52 test_full_separate_streams_are_saved_while_model_output_stays_bounded 在第 41 行期望 passed=True。模拟进程仅给长字节流与退出 0，缺测试摘要和有效报告，按 core/check_execution.py:507–525 无法确认通过。建议拆成无证据不得通过、带有效证据的大输出完整留存两项。当前失败发生在检查日志完整性之前，不能据此断言日志正确或损坏。本轮未改测试。

仍待验证：本地运行继承环境，临时目录不提供系统级隔离，只用可信自制夹具。读写路径检查与实际写入间仍存在竞态窗口，静态审查不能证明并发安全。重复 create 和快照重放不代表网络级幂等。真实取消、后代回收、跨平台链接差异、超大文件分支、完整 _review 审计及检查服务的基线比较不能由本批简化装配证明。后续若要测 Harbor，需另定容器生命周期与取消后的环境探针，不能把 Future 已取消当作清理完成。

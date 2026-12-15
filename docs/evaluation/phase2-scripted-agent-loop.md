# Phase 2 · Scripted Agent Loop 离线评测

> 本文保留原工作区的历史结果。固定 main 上的两轮独立复测及接口差异见 [main 验收记录](component-evaluation-main-20261214.md)。

2026-12-14，Windows，HEAD cbc5e4eaafa5e341c7103abed71112849e64b207 加本机未提交变更。测试用 Python 3.12.14、pytest 9.1.1、Git 2.40.0.windows.1。只增加或改动测试与文档。未启动真实模型、计费请求、Terminal-Bench 或容器。以下源码路径相对仓库根，行号对应本次工作区。

**结果**　AL01–AL12 两轮分别 12/12 PASS，另有脚本自测各 3/3 PASS。相同机器与依赖，独立 Python 进程、pytest 临时根、逐案新建 Git 目录、Agent、工具、脚本及日志。两轮分别为 6.06s 和 5.97s。这里验证给定决策后循环执行的行为，无法据此推断模型能否自主修复。

## 一、先核实 Phase 1

[Phase 1 设计](phase1-tool-execution.md) 的 24 项尚无 tests/tool_execution/ 实现或对应执行记录。当前可复用的是 tests/test_tools.py 的合成加法缺陷、tests/test_snapshots.py 的字节检查、tests/test_execution_receipt.py 的真实 pytest 路径和 tests/test_test_logs.py 的日志断言思路。Phase 2 在 tests/test_scripted_agent_loop.py:64–112 单独建立小型 pytest 夹具，未假设已有统一 runner。

按 Phase 1 相同五文件和筛选条件，改动前复测 61 passed、3 failed、1 deselected、79 subtests passed（17.25s）。改动后 65 passed、0 failed、1 deselected、79 subtests passed（17.23s）。新增一项正向日志证据测试。子测试不另加到主项。未选 test_native_multi_file_delivery_diff_fixed_checks_and_direct_undo，沿用原基线。未执行完整仓库套件。

|原失败与修复位置|失败归属及保留的判据|
|---|---|
|tests/test_tools.py:193 test_loop_retains_early_evidence_after_six_tool_calls|原断言 18 条，实得 19 条。RunContext 添加动态状态。改为检查 1 次搜索、7 次读、调用 ID 顺序及最早匹配文本。|
|tests/test_tools.py:212 test_loop_preserves_complete_large_tool_observation|原取末条长度 626，取到了 user 状态。按 assistant 的 read_file 调用 ID 提取唯一 tool，保留大于 12000 与第 201 行末尾断言。AL03 另做全文比较。|
|tests/test_test_logs.py:36,58 test_full_separate_streams_are_saved_while_model_output_stays_bounded、test_large_output_with_passing_summary_preserves_evidence|旧模拟流无摘要，退出 0 却要求 passed。现在明确断言 unknown 与 TEST_EVIDENCE_UNAVAILABLE，保留双流、哈希、脱敏、长度和日志隔离。另给可识别摘要，核对 passed、text 证据及实际截断尾部。这里沿用原有子进程替身，AL01、AL11 则实际启动 pytest。|

## 二、Agent Loop Component Contract

|边界|输入、行为和可观察结果|
|---|---|
|入口和依赖|repo_agent/core/agent.py:18–39,104–123 Model.decide(messages) → Decision，Agent.run(task) → dict。每次创建 RunContext 和 RunProgress。测试注入脚本与真实 TaskRepoTools，启用默认 enforce_completion，修复任务显式启用 require_check_before_completion。|
|输入协议|repo_agent/core/context.py:19–41 RunContext.observe / assemble。固定 system 和任务 user，追加 assistant.tool_calls 与 tool.tool_call_id、JSON content，最后附含 runtime_state 的 user。每轮重新组装，状态不累计进对话。repo_agent/core/decisions.py:185–210 Decision.__post_init__ / feedback_message 构造原生形状。|
|原生边界|repo_agent/core/provider.py:347–362 OpenAICompatibleProvider.decide 等将响应交给 repo_agent/core/decisions.py:243 parse_tool_decision。AL06 只送固定 assistant 消息进真实解析器，错误由 DecisionError.feedback_messages:218–241 反馈。其余场景直接返回 Decision。没有覆盖网络、流式解码或 provider 重试。|
|调度与证据|repo_agent/core/agent.py:208–265。finish 走完成检查，update_plan 由 RunProgress.update 处理，其他动作经 tools.execute，observe 添加 observation_id。tool_call_id 配对对话，observation_id 引用事实，不能混用。tool_actions 含 update_plan，不含 finish 和非法决策。|
|进度|repo_agent/core/progress.py:26–85,86–111,126–180 RunProgress.observe / update / snapshot / runtime_state / completion_issues。业务改动递增 edit_revision，清空旧通过状态。最近三条事实与完整对话分开。计划完成要引用本轮真实事实。|
|预算|repo_agent/core/agent.py:23–31,123–159,165–207,268–275。max_steps 默认 50，可设 1–50 或 None。本组默认 16，AL08 为 2。每次决策消耗一步，含非法决策、拒绝的 finish 和计划。输入 remaining_decisions 包括当轮，结果不包括已用轮。可选 token_budget.require 和 decide_with_limits 未启用。|
|终止|同文件:146–152,185–207,210–249,268–275。接受 finish → agent_reported_finished，outcome 可为 incomplete。缺少编辑或当前检查时反馈后继续。用尽步数 → step_limit。一般模型异常 → error，特殊评测异常可为 budget_exhausted 或 finalization_failed，finish_only 和 fallback 分支另有处理。repo_agent/core/check_quality.py:278 delivery_verdict 对实施任务给 needs_review。|
|独立观察|repo_agent/core/agent.py:37–39 _record 追加 JSONL。tests/test_scripted_agent_loop.py:54–62 RecordingTools 先记调用，再原样执行 super().execute 并复制返回，不替换 handler。独立比较请求、工具调用、轨迹、非缓存文件全量字节和实际 JUnit。|

本轮按 backend 任务策略构建工具，参考 repo_agent/backend/services/task_execution_tools.py:27–48,113–189。未启动后端 _worker、动态身份审计回调或 LocalDevelopmentChecks，run_tests 走真实授权目标检查和本地 pytest。未验证部署环境的完整审计或基线比较。

## 三、脚本实现及参考取舍

- [tests/scripted_model.py:8–41](../../tests/scripted_model.py) 提取并扩展原 FakeModel，tests/test_tools.py 保留 FakeModel 别名。支持 Decision、原字典、同步 responder 和预设异常。deque 按序消耗，先 deepcopy 记录实际请求，再给 responder 单独副本。动态快照和证据引用均从消息提取。无工具对象、凭据、HTTP 客户端或默认回退模型。原 tests/test_task_execution.py:20–27 的后端 ScriptedModel 有无参数默认结束语义，保留其调用方。
- 调用过多抛 UnexpectedModelCall 并保留失败标记，避免 Agent.run 捕获普通异常后漏报。run_loop 在返回后强制 assert_complete，剩余步骤即失败。脚本耗尽检查与最终状态、实际工具调用序列检查同时使用。
- [tests/test_scripted_model.py](../../tests/test_scripted_model.py) 第 7 行检查 FIFO、嵌套复制及动态响应，第 24 行检查额外调用被捕获后仍可查，第 33 行检查异常前记账、仅消耗一步、提前退出及恢复。
- 对照 [SDK 测试指南](https://openai.github.io/openai-agents-python/testing/) 和 [ModelStep API](https://openai.github.io/openai-agents-python/ref/testing/model/) 采用固定输出优先、必要时 responder、逐轮捕获输入和完成检查。对照 [model.py](https://github.com/openai/openai-agents-python/blob/main/src/agents/testing/model.py) 的调用记录与脚本复制，保留本仓库同步 decide 形式，不引入 SDK Response、异步流、usage、重试建议或沙箱脚本。按 [tests/README.md](https://github.com/openai/openai-agents-python/blob/main/tests/README.md) 的工作流测试思路共享一个脚本实现。

## 四、逐案结果与独立断言

[场景源码](../../tests/test_scripted_agent_loop.py)。只读起点 R 为临时仓库 calc.py 的 add 错写减法，以及固定 test_calc.py::test_add 断言 2+3=5。修复起点 F 同内容，写范围仅 calc.py，允许该命名测试并要求完成前检查。全部案例逐轮检查 system、任务、当前决策号、脚本消费及实际调度序列，逐案核对文件名和字节。表中“原样”含测试文件不变。完成和未完成均以 agent_reported_finished 结束，分别对应 completed、incomplete。数字为两轮一致的实测 **模型调用 / 工具 execute / JSONL 事件**。

|ID、函数行号|初态与脚本|模型应看到的输入及独立判据|落盘与终止|两轮证据|
|---|---|---|---|---|
|AL01 test_AL01_repair:115|F 测→读→按 s 改第 2 行→测→结束|从读结果取得 s，检查原文、编辑后 SHA256、两份独立 XML 的 test_add 失败再通过，退出 1→0|仅改为 a + b，完成，verified_local_change 真|5/4/16|
|AL02 test_AL02_history:135|R 搜索后读 7 次→结束|逐轮保留最早路径、行号和匹配内容，最终最近三条已无搜索|原样，完成|9/8/28|
|AL03 test_AL03_full_display:147|R 加 202 行文件，读 1–201→结束|模型正文逐行匹配 201 行及末标，哈希覆盖全 202 行，直接对照工具结果|原样，完成|2/1/7|
|AL04 test_AL04_pairing:159|R 依次读源码和测试→结束|按 z、a 顺序验证 assistant/tool 相邻、参数和返回值，两个事实 ID 唯一|原样，完成|3/2/10|
|AL05 test_AL05_recovery:174|R 读缺失路径→读源码→结束|先收到明确缺失错误，下一轮看到 calc.py 成功反馈|原样，完成|3/2/10|
|AL06 test_AL06_native_rejection:181|R 原生 start=0→读→结束|bad 对应原消息、错误与 hint，decision_error 可恢复，只有合法读被调度|原样，完成|3/1/9|
|AL07 test_AL07_missing_evidence:193|F 提前结束→读改→再提交完成→报告未完成|依次看到缺编辑和缺检查，两次拒绝原因分别 NO_IMPLEMENTATION_EVIDENCE、CHECK_REQUIRED|仅 a + b，未完成，无已验证改动|5/2/16|
|AL08 test_AL08_limit:205|R 两次读，预算 2|第二轮含首次读反馈，剩余 2→1，最终 0，末事件 limit|原样，step_limit|2/2/8|
|AL09 test_AL09_stop:213|R 立即结束|首轮无工具反馈，完整事件仅 start/context/decision/finish，零工具调用|原样，完成|1/0/4|
|AL10 test_AL10_progress:220|R 读→引用事实完成计划→结束|核对反馈和动态状态的步骤、证据 ID、revision=1、无剩余步骤，progress_updated 在第 2 步|原样，完成，tool_actions=2|3/1/11|
|AL11 test_AL11_runtime:239|F 读改测→重读→重复创建被拒→再改→报未完成|逐轮检查预算、最近三个事实、编辑版本 0→1→2，失败创建保留通过，第二次编辑使通过失效|仅 b + a，未完成，last_test_passed 为空|7/6/22|
|AL12 test_AL12_trace:266|R 缺失读→正常读→结束|独立重算逐轮输入哈希，核对事件顺序、步号、动作、参数、实际结果、反馈 ID、最终进度和答案|原样，完成|3/2/10|

## 五、执行材料、失败归属与限制

|正式评测范围|PASS|FAIL|INFRA|未覆盖|
|---|---:|---:|---:|---:|
|第一轮 AL|12|0|0|0|
|第二轮 AL|12|0|0|0|
|两轮脚本自测合计|6|0|0|0|
|Phase 1 原五文件改后回归|65|0|0|1|

范围按本次场景和 pytest 主项统计。Phase 1 设计中的 24 项未单独实现与打分。产品行为偏离契约记 FAIL，夹具、环境或裁判错误记 INFRA，未执行记未覆盖。负例正确被拒算 PASS。两轮未检出新的生产循环缺陷。

试跑 pilot 为 13 通过、2 个断言失败，均归评测设计错误。AL05 最初假设 FileNotFoundError，repo_agent/core/tools.py:334–337 read_file 明确抛 ValueError("File missing")，现逐字核验该错误与下一轮成功。AL11 的脚本显式请求 incomplete，夹具误用了 completed 默认预期，现显式传入 incomplete 并加测第二次成功编辑使旧检查失效。未改动生产代码。两轮正式执行使用同一修订版本。

本机证据目录 `runs/phase2-ec8bfdcd/` 已被 Git 忽略。regression.xml、pilot.xml、round1.xml、round2.xml 保存 pytest 结果。每轮 test_ALxx_*0/ 下 trial.json 保存实际输入、调度、结果和前后文件，run_*.jsonl 为 Agent 原始轨迹，AL01、AL11 另有 logs/。manifest.json 保存源码及证据哈希和逐案统计。运行后另读 24 份不同轨迹，核对上下文次数、磁盘文件与两轮统计。绝对路径、时间、UUID 和运行隔离标识会变化，未要求日志逐字节相同。材料仅本机留存。

复跑时在项目根使用已激活的 coding-agent 环境和独立 PowerShell 进程。此机继承的 Git 配置曾缺 GIT_CONFIG_VALUE_0，因此仅在该进程设为 0。每次生成新目录，避免 pytest 清空历史 basetemp。manifest 为本次额外核查记录，以下命令生成测试与轨迹材料。

```powershell
$env:GIT_CONFIG_COUNT='0'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
$out = "runs/phase2-" + [guid]::NewGuid().ToString("N")
New-Item -ItemType Directory $out
python -m pytest -q -p no:cacheprovider tests/test_tools.py tests/test_snapshots.py tests/test_test_logs.py tests/test_execution_receipt.py tests/test_file_creation.py -k "not native_multi_file_delivery" --tb=short --junitxml="$out/regression.xml"
foreach ($r in 'round1','round2') {
    python -m pytest -q -p no:cacheprovider tests/test_scripted_model.py tests/test_scripted_agent_loop.py --tb=short --basetemp="$out/$r" --junitxml="$out/$r.xml"
}
```

适用范围仅限合成仓库、固定脚本、当前本地工具路径。没有验证真实模型决策质量、跨系统可移植性、生产并发、完整任务交付或真实仓库补丁独立验收。

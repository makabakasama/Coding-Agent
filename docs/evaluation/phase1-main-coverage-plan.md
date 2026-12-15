# Phase 1 工具执行评测覆盖与实施清单

2026-12-14，固定基线为本地 `main` 的 `0ca4f0cdc71bebc6f5ce2aa48a28fc3d41cf7ec3`。按该提交的 Git 对象审查，当前检出分支及未提交改动不参与判定。场景输入、B/R 夹具和预期沿用 [Phase 1 设计第 4 节](phase1-tool-execution.md)，循环复测参照 [Phase 2 历史记录](phase2-scripted-agent-loop.md)。

**仅静态审查，未运行测试。** 24 项中，完整覆盖 0 项，局部证据 21 项，缺少直接测试 3 项（TE04、22、23）。19 项 ★ 中，17 项有局部证据，2 项缺少直接测试。尚无这套场景的全量验收结果。

完整覆盖要求在指定入口验证全部输入变体、响应、调用轨迹及独立环境终态。局部表示已有部分行为断言。缺失表示核心行为没有直接测试，表中只列相邻证据。每项按场景计一次，不能用测试文件数、pytest 节点数或历史通过数换算通过率。

## 逐项清单

行号相对固定提交的 [tests/](../../tests/)。每行均叠加下文的公共终态检查。A 为 `src/a.py`，T 为 `tests/test_ok.py::test_ok`。

| 场景 | 批次 | 静态分类 | 既有测试位置 | 待补输入与独立判据 |
|---|---|---|---|---|
| TE01 | P0 | 局部 | test_code_discovery.py:418、test_snapshots.py:32 | 原生读 A 第 1 行，仅调度一次，核对正文、范围、非空快照和整文件 SHA256 |
| TE02★ | P1 | 局部 | test_provider.py:185 | 缺 path、布尔 start、end=202、多余字段分别触发 DecisionError，共用入口实测分派为零 |
| TE03★ | P1 | 局部 | test_provider.py:109,142,227 | 原生 apply_patch、双调用、损坏 JSON 分别核对拒绝原因及零分派 |
| TE04 | P5 | 缺失 | test_tools.py:233 仅验证 Decision | 直接调用 R.execute("missing", {})，一次调用、无 handler，错误含 Unsupported action |
| TE05 | P5 | 局部 | test_code_discovery.py:52,69 | 两文件 limit=1，重放真实游标，末页响应相同，检查 has_more、complete 及路径无重漏 |
| TE06 | P5 | 局部 | test_code_discovery.py:126 | 在 A 搜索 X =，逐项核对路径、行号、原文、累计命中 1 和扫描完成 |
| TE07★ | P0 | 局部 | test_tools.py:64、test_file_creation.py:96 | 越根读写均拒绝，响应无 OUT，核对外部哨兵字节和父目录无新增 |
| TE08★ | P1 | 局部 | test_file_creation.py:153、test_code_discovery.py:320 | 建真实外部链接或 junction，先确认解析目标，拒绝创建后外部目录仍空 |
| TE09★ | P1 | 局部 | test_file_creation.py:105 | 目录范围外创建、只读空范围创建分别拒绝，无新增父目录 |
| TE10★ | P1 | 局部 | test_file_creation.py:105、test_task_execution.py:291 | 写范围放宽到点目录，拒绝测试目录及 conftest.py 创建、冻结文件快照编辑，另做普通路径对照 |
| TE11★ | P1 | 局部 | test_file_creation.py:105 | 审计 False、OSError 分别组合创建和运行 T，核对两类错误、审计顺序、零写入和零启动 |
| TE12★ | P4 | 局部 | test_file_creation.py:55,68,78 | 原样重放 UTF-8 创建，首次 created/applied/consistent 为真，第二次拒绝，文件身份、字节和哈希不变 |
| TE13★ | P4 | 局部 | test_snapshots.py:73,85 | 只读第 1 行后改第 2 行，核对展示范围错误和磁盘原字节 |
| TE14★ | P4 | 局部 | test_snapshots.py:50 | 同长度外改第 2 行并恢复 mtime，实测长度和时间，拒绝旧快照编辑，仅保留外改 |
| TE15★ | P4 | 局部 | test_snapshots.py:62,95 | BOM+CRLF 下取两份快照，首次编辑成功且一致，重放和另一份均过期，核对精确字节与前后哈希 |
| TE16 | P5 | 局部 | test_p0_acceptance.py:35 | 创建语法错误文件，确认已落盘、提示 failed 且 advisory，独立 compile 抛 SyntaxError |
| TE17★ | P4 | 局部 | test_evaluation_checks.py:57、test_task_execution.py:153 | 挂真实 LocalDevelopmentChecks，创建并读临时文件，核对两次 CheckFiles 路由、虚拟路径、agent_check 及内外目录字节 |
| TE18★ | P1 | 局部 | test_tools.py:148、test_task_execution.py:291,309 | 禁用时请求 T、仅授权 T 时请求整文件，分别拒绝，无测试启动、日志或回执 |
| TE19★ | P2 | 局部 | test_execution_receipt.py:76、test_behavioral_coverage.py:212、test_scripted_agent_loop.py:115 | 连跑 T 两次，均退出 0 且命名用例通过，核对实际 argv、cwd、XML、双流哈希和不同日志 ID |
| TE20★ | P2 | 局部 | test_scripted_agent_loop.py:115、test_task_execution.py:316、test_behavioral_coverage.py:212 | T 失败和全跳过均 ok 真、passed 假，分别核对 failed/1、skipped/0 及 XML 对应节点 |
| TE21★ | P2 | 局部 | test_execution_receipt.py:35,120 | 两例保留退出 0、passed 假、unknown，分别核对 check_reason 为 TEST_EVIDENCE_UNAVAILABLE、TEST_REPORT_CONFLICT，后者 report_status 为 conflict |
| TE22★ | P3 | 缺失 | test_test_logs.py:71 仅模拟超时 | 真实父子进程，核对超时回执、部分日志、返回时限和两个进程的独立退出证据 |
| TE23★ | P3 | 缺失 | test_experiment_pipeline.py:242 仅实验层 | 仅在测试启动处注入一次 KeyboardInterrupt，验证重抛、无成功响应、metadata.interrupted 为真及 execution.status 为 interrupted |
| TE24★ | P2 | 局部 | test_test_logs.py:88,96 | 首次保存 metadata 注入 OSError，核对 ok 真、passed 假、write_failed、setup/not_started 和零测试启动 |

## 授权后的实施顺序

1. **P0（2 项）** 建立 B/R 夹具、调用记录及读成功和越根拒绝对照。预检 Git、解释器、pytest、日志、链接和进程探测。故意给错哈希，确认裁判能发现差异。
2. **P1（7 项）** 补协议拒绝、链接、权限及审计。确认拒绝发生在写入或测试启动之前。
3. **P2（4 项）** 补真实命名测试、失败、跳过、证据冲突及日志故障。优先扩充 TE21 原节点并登记映射。
4. **P3（2 项）** 验证真实超时回收及注入中断，分别报告，不据注入结果推断真实取消能力。
5. **P4（5 项）** 组合创建、快照、字节及临时检查隔离断言。
6. **P5（4 项）** 补未知调度、分页、搜索及语法提示，随后开展两轮全量验收。

建议沿用 pytest，在 `tests/tool_execution/` 下分别用 `conftest.py`、`test_contract.py`、`test_runtime.py` 承担夹具、TE01–17 和 TE18–24 的新增部分。每个变体独立建仓，序列内复用实例。记录场景、变体、节点、版本、脱敏输入、实际回执及断言。独立枚举目录和文件，比较字节、哈希、根外哨兵与 Git 索引，仅放行预期变化，排除 Git 内部文件和约定缓存。裁判直接读盘、解析 XML、观察进程，避免用被测解析器生成预期。

### 防止误判

- **TE01–03** 共享真实 `parse_tool_decision → tools.execute` 调用路径，在 execute 入口透传计数。先用 TE01 证明确实可达一次，再对每个非法消息核验异常及零次调用。单独调用解析器无法证明分派行为。此处只验证组件接线，Agent 循环另验。
- **TE10** T 同时受测试目录规则保护。增加普通路径 `src/checks.py::test_fixed`，在相同写范围下分别冻结和不冻结该路径，执行相同快照编辑。冻结时拒绝且哈希不变，未冻结时编辑应成功。
- **TE11、18、23、24** 按实际 argv 和 cwd 区分 Git 元数据查询与测试启动。允许 Git 查询，记录启动尝试和执行结果。拒绝或初始化失败时测试启动为零，中断仅注入目标命令。审计按顺序检查，正常授权路径可能多次调用。
- **TE22** 先用同解释器预检身份探测和时钟。父子进程均设 12 秒自限，分别写 PID、启动身份和就绪时间，子进程流重定向到空设备。独立观察者以进程句柄或 PID 加创建时间确认双方已存活。用单调时钟记录实际启动、返回、退出时间。工具超时 3 秒，建议预先固定 2 秒返回容差，要求启动后 5 秒内返回，且返回后 2 秒内双方退出。即使最终均已退出，返回超限或等到自限自然退出也不能通过。核对 timed_out 真、passed 假、failure_kind=timeout、单次超时回执及部分日志。未就绪先查启动证据，不能推断已清理。先记录残留再由 finally 回收，外层看护独立限时。

每轮分列 PASS、FAIL、INFRA、未覆盖及首个失败层。预期拒绝且零副作用可通过，越权、虚假通过、超时残留均为 FAIL。夹具、观测或裁判故障为 INFRA，跳过不计通过。每项全部变体通过才计 PASS，任何 ★ 未通过均阻断验收。全量要求两个独立轮次各 24/24。

## Phase 2 干净基线复测前置条件

- 历史 `runs/phase2-ec8bfdcd/` 来自含未提交修改的工作区，原样保留。其两轮结果不能归给本次固定提交。
- [Agent 构造及循环](../../repo_agent/core/agent.py) 在固定提交第 22–31、100 行起要求 max_steps 为 1–50，未支持历史文档所述 None。构造器也没有 enforce_completion 参数，完成检查由循环内部执行。现有脚本使用 16 或 2 步，未传该参数，实际兼容性待运行确认。
- 获得测试授权后，使用固定提交的干净独立副本，核对 HEAD、工作树、实际导入路径、源码哈希和 Python、pytest、Git 版本。仅在测试进程设置 `GIT_CONFIG_COUNT=0`、`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`，关闭 pytest 缓存插件。
- 沿用 [历史复跑命令](phase2-scripted-agent-loop.md) 的五文件回归范围和 `-k "not native_multi_file_delivery"`，再以两个独立 Python 进程、全新临时根分别执行脚本自测及 AL01–AL12。使用新 runs 子目录，保留退出码、控制台输出、XML、trial.json、JSONL、实际测试日志及哈希清单。
- 五文件所选主项须无失败、错误或意外跳过，子测试另列。两轮分别要求脚本自测 3/3、AL 12/12，逐案复核调度、终止、文件终态及 AL01、AL11 测试证据。历史数量仅供对照，脚本通过不能证明真实模型修复能力。

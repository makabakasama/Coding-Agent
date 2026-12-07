# SWE-bench Lite 六题现状基线预登记

2026-11-25（北京时间）。当前只运行 Coding-Agent + `gpt-6-luna`，沿用 2026-11-21 两批原题和固定版本，按原顺序串行。外部 Harness 仅引用可核验的公开结果。

## 固定题单和旧成绩

数据集为 `SWE-bench/SWE-bench_Lite` 的 `test`，固定 revision `b0dde1093fe417d83b7184254edf8199c1f0dff5`，历史登记的数据文件 SHA-256 为 `438e281d80587aa7be470896ce410557002fde02d2ceee3e099331d308f62dd3`。

| 顺序 | 实例 | 固定源码提交 | 2026-11-21 正式结果 | 官方目标 / 控制通过 |
| ---: | --- | --- | --- | --- |
| 1 | `django__django-14608` | `7f33c1e22dbc34a7afae7967783725b10f1f13b1` | PASS | 4/4 · 394/394 |
| 2 | `scikit-learn__scikit-learn-14983` | `06632c0d185128a53c57ccc73b25b6408e90bb89` | PASS，请求超时前的补丁通过 | 2/2 · 105/105 |
| 3 | `sympy__sympy-23117` | `c5cef2499d6eed024b0db5c792d6ec7c53baa470` | PASS，HTTP 403 前的补丁通过 | 1/1 · 3/3 |
| 4 | `psf__requests-1963` | `110048f9837f8441ea536804115e80b69f400277` | 预检 UNSCORED，未启动 | — |
| 5 | `django__django-12497` | `a4881f5e5d7ee38b7e83301331a0b4962845ef8a` | PASS | 2/2 · 82/82 |
| 6 | `sympy__sympy-14024` | `b17abcb09cbcee80a90f6750e0f9b53f0247656c` | NO_SUBMISSION，补丁 0 字节 | — |

历史两批均使用 `gpt-5.6-sol`。登记 6 题，启动 5 题，官方通过 4/5 次启动。四份有分补丁均通过。网关实报 2,048,420 Token，两次异常的实际用量未知，本地累计计账 2,136,914 Token。历史 Sol 与本轮 Luna 的差值包含模型变化，无法据此归因于 Harness。[首批结果](../v0.6/harnesstax-sol-holdout-result-20261121.md) · [第二批结果](../v0.6/harnesstax-sol-holdout-batch-02-result-20261121.md)

## 本机核对与准入

- 六题固定源码目录均在，HEAD、Git tree 与登记和预检回执一致，工作目录干净。六份私有评分输入和历史官方报告的 SHA-256 均匹配回执。Docker 引擎可访问，六个历史有效镜像 ID 均在本机。镜像 registry 摘要查 `runs/holdout_20261121-110927_86e147f5/public-preflight.json`，启动使用两份预检回执中的 `effectiveImage`，其中包含预检验证过的本机镜像身份。
- 首批三个槽位从 `runs/hb-20261121-111552/final-preflight.json` 的 `taskReceipts` 定位。第二批三个槽位从 `runs/hb2-20261121/summary.json` 的 `tasks` 定位。回执的 `runDirectory` 对应 `run.json`，其中记录 `sourceRepo` 及私有评分输入引用。逐题原始日志由回执的 `testLog` 引用。[首批预检](../v0.6/harnesstax-sol-holdout-preflight-20261121.md) · [第二批预检](../v0.6/harnesstax-sol-holdout-batch-02-preflight-20261121.md)
- 历史上 5 题 READY。Requests 1963 的历史基线为目标 6/7、控制 110/112，两项控制测试遇到 TLS 证书校验错误。当前状态待无模型预检确认。沿用 TLS 校验和固定评分环境，若仍受阻则在第 4 位记录环境阻断并跳过求解，继续后续题目。

## 求解和评分

| 项目 | 本轮配置 |
| --- | --- |
| 求解器 | 当前 v0.7 Coding-Agent，Git 基线 `c191e9de6ed926d484290a93cc5924c66b8cc847`。已核对 `repo_agent/` Python 文件与 v0.7 恢复副本的对应文件一致。启动时记录实际导入的源码哈希和依赖指纹。[v0.7 冻结记录](freeze-closeout-20261125.md) |
| 模型与预算 | 显式请求 `gpt-6-luna`，temperature 0。按登记顺序串行，每题一次，最多 50 次实际请求、500,000 本地计账 Token、1,800 秒。六题合计最多 3,000,000 本地计账 Token。上下文上限 128,000、单次输出上限 8,192，`tiktoken:o200k_base`，单次请求超时至多 90 秒，传输重试 0。网关实际用量和账单单列。 |
| 环境与可见内容 | 每题使用固定 commit、公开题面和 `effectiveImage` 的新工作副本。容器限额 1 GiB、1 CPU、256 PID，公开检查超时 90 秒。官方目标、隐藏测试、参考补丁、历史补丁和评分日志留在评分侧。 |
| 独立评分 | `scoring-gate.1`、`swebench==5.0.2`、单 worker、900 秒。沿用 `runs/ee-1120/pf/scoring-runtime_20261120-104915_01583987/manifest.json`，SHA-256 为 `d21eb0632b10993242f173ffa83832e80f3a26f4eff6450a3bbe6b19eb4ad855`。清单及其当前控制文件哈希匹配，解释器路径存在。启动前用 `ScoringRuntime.check()` 核对运行时指纹。 |

## 复跑入口与记录

1. 从预检回执按六题顺序建立新批次目录，复核固定源码、题面哈希、镜像和磁盘条件。历史预检入口可查 `runs/hb2-20261121/preflight.py`。以目标缺陷可复现、控制全通过作为付费准入条件，逐题保存新的无模型预检回执。
2. 求解走评测 CLI 的 `prepare` 与共享入口 `run_agent`，独立评分走 `execute_grader` 并注入冻结的 `ScoringRuntime`。历史启动器 `runs/hf-20261121-122231/launch.py` 和 `runs/hf2-20261121/launch.py` 供查阅运行和回执格式。本轮使用新目录与当前版本。[评测 CLI](../../repo_agent/evaluation/__main__.py) · [共享求解入口](../../repo_agent/evaluation/runner.py) · [评分入口](../../repo_agent/evaluation/grader.py)
3. 启动前核对端点、模型 ID、参数和预算约束。现有 Provider 使用 Chat Completions，预估每次请求并按回执结算。使用实际传输回执核对请求数，逐次记录返回型号和用量。返回型号不符或无法核实时暂停并保留回执，禁止自动切换模型。[Provider](../../repo_agent/core/provider.py) · [预算实现](../../repo_agent/core/coding_budget.py) · [历史 Luna 运行](../v0.6/swe-lite-15-task-results-20261117.md)
4. 每题归档轨迹、Provider 回执和候选补丁后独立评分。无提交计为未解决。评分设施故障暂停后续付费任务，恢复后只补评原补丁。逐题记录官方目标和控制结果、环境阻断、无提交、未评分、退出原因、实际请求数、Token 与墙钟，汇总披露登记数、可运行数、启动数和有分补丁数。

## 公开结果参照

对照条目须同时有精确模型 ID `gpt-6-luna`、相同实例 ID 和可追溯的逐题评分。2026-11-25 查阅了 SWE-bench Lite 公开提交目录，并以模型 ID 和六个实例 ID 检索公开报告与产物。本次检索未找到满足条件的外部结果。[SWE-bench Lite 公开提交](https://github.com/swe-bench/experiments/tree/main/evaluation/lite) · [官方评分材料说明](https://www.swebench.com/submit.html)

| 实例 | 外部 `gpt-6-luna` 逐题评分 |
| --- | --- |
| `django__django-14608` | 未找到可核实公开结果 |
| `scikit-learn__scikit-learn-14983` | 未找到可核实公开结果 |
| `sympy__sympy-23117` | 未找到可核实公开结果 |
| `psf__requests-1963` | 未找到可核实公开结果 |
| `django__django-12497` | 未找到可核实公开结果 |
| `sympy__sympy-14024` | 未找到可核实公开结果 |

当前已核对本机历史材料。无模型预检和付费求解均尚未启动，授权状态沿用此前约定。

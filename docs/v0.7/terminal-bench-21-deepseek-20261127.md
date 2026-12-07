# Terminal-Bench 2.1 与 DeepSeek V4.1 Flash

## 公开基线

Joël Niklaus 的 v0.1.11 成绩中，两组使用同一个 `d49e28f1e4ddd13d289e85a5f312a66750951932`。上游 89 题，作者排除了两个需要 KVM 的 QEMU 任务。逐次 CSV 对齐同一组 87 题，每题各 3 条有效评分。现行上游 `dataset.toml` 与运行提交对应的清单在检索当天字节一致。[作者榜单](https://huggingface.co/spaces/joelniklaus/harness-leaderboard) · [原始成绩](https://huggingface.co/buckets/joelniklaus/harness-leaderboard/tree/results/cells.csv) · [固定任务清单](https://github.com/harbor-framework/terminal-bench-2-1/blob/d49e28f1e4ddd13d289e85a5f312a66750951932/tasks/dataset.toml)

| Harness | 版本 | 通过 / 有效 | Pass@1 | 作者置信区间 | 基础设施排除 | 作者成本/次 |
| --- | --- | ---: | ---: | --- | ---: | ---: | ---: |
| mini-SWE-agent | 2.4.6 | 189/261 | 72.41% | 62.23%–80.71% | 1 | $0.05111 |
| OpenCode | 2.2.6 | 195/261 | 74.71% | 64.67%–82.67% | 3 | $0.03290 |

逐次记录中，mini-SWE-agent 有 DeepInfra 261 条、Novita 1 条。OpenCode 有 DeepInfra 151 条、Novita 111 条、`zach-h100` 2 条。计数包含被排除的试验。作者按题平均通过率，保留基础设施排除及补跑记录。费用、耗时、Token 和置信区间按作者公布的字段原样保存。五份 `run.json` 的 Terminal-Bench `network` 字段为 `null`，部分旧记录缺 Harness 配置，无法据此还原所有运行时网络限制和超时倍率。逐次结果的 Provider 与本地直连不同，公开结果作参照。[作者运行记录](https://huggingface.co/buckets/joelniklaus/harness-leaderboard/tree/experiments/runs.csv) · [口径说明](https://huggingface.co/buckets/joelniklaus/harness-leaderboard/tree/results/README.md)

复算确认每次成本、Token、调用数及 Agent 秒数以 261 条有效行平均，总成本包括基础设施排除行。作者公布的总成本为 $13.53 和 $8.626，单次有效试验分别是 $0.05111 和 $0.03290。两组 CSV、摘要和总表等六份文件与作者 v0.1.11 发布索引的 SHA-256 一致。87 份任务配置的超时、CPU、内存、存储和单文件 SHA-256 记录在 `official_task_resources.json`。[发布索引](https://huggingface.co/buckets/joelniklaus/harness-leaderboard/resolve/results/index.json)

本机 `runs/terminal-bench-2.1/phase01-20261127/frozen-v2/` 保存外部基线、526 条原始字段转换记录、87 题清单、哈希和实验配置。六道试跑题按公开题面选定，覆盖采样、日志汇总、文档修复、跨语言程序、形式证明和数据恢复。只下载这六个执行包。官方包保持原样。

| Pilot 任务 | mini-SWE-agent 通过次数 | OpenCode 通过次数 | Nop 官方测试数 |
| --- | ---: | ---: | ---: |
| `adaptive-rejection-sampler` | 2/3 | 1/3 | 9 |
| `log-summary-date-ranges` | 3/3 | 3/3 | 2 |
| `overfull-hbox` | 2/3 | 3/3 | 4 |
| `polyglot-c-py` | 3/3 | 3/3 | 1 |
| `prove-plus-comm` | 3/3 | 3/3 | 4 |
| `sqlite-db-truncate` | 3/3 | 3/3 | 1 |

## 执行与预算

复用共享 Agent、Harbor 工具后端、官方 verifier 与用量台账。DeepSeek 直连请求模型 `deepseek-flash`，官方文档当前映射 `DeepSeek-V4.1-Flash-1017`。默认启用 thinking 和 High。下方试跑命令通过 `--effort low` 选择 Low 并保留 thinking。公开基线使用 High，仅作参照。流式工具调用只有收到完整终态后才进入 Agent。推理文本只在内存中随工具回合回传。真实模型及网关回执待获准运行。[模型规格](https://api-docs.deepseek.com/quick_start/pricing/) · [工具调用协议](https://api-docs.deepseek.com/guides/thinking_mode/)

每题一次、串行，使用官方 Agent 和 verifier 时限。Harbor 求解容器禁网，评分启动另一容器，按题移交公开题面指定的文件。评分器保留其安装依赖需要的网络。该模式与榜单可能存在差异。调用次数、单次输出和请求体字节数默认由配置置空，Low 和 High 请求省略 `max_tokens` 时，Chat Completions 服务端默认单次输出上限为 64K（65,536 Token）。[官方接口说明](https://api-docs.deepseek.com/api/create-chat-completion)DeepSeek 要求完整回传推理历史，当前保留全部历史，服务端拒绝后记录请求失败。请求体字节数与计费 Token 单独记录。

按两组公开全量均值粗估，六题约 770 万至 1,274 万总 Token。假设其中 95% 为输入、5% 为输出，输入全未缓存，按官方直连峰时费率 `$0.30/M` 输入和 `$1.20/M` 输出估算，整批约 $2.66 至 $4.40。实际缓存、峰谷时段、输入比例和用量可能不同。此为预算情景，不是支出上限。[官方价格](https://api-docs.deepseek.com/quick_start/pricing/)

在仓库根目录使用 Harbor 0.27.0 环境。`--control nop` 使用 Docker 和官方评分，模型调用为零。评分容器偶发无法解析 `uv` 安装链的域名。`--verifier-host-dns` 仅在独立评分容器中使用宿主机解析的官方依赖站点 IPv4，由试验目录保留映射。六题 Nop 对照均在独立评分容器执行了官方测试。按上表顺序分别执行 9、2、4、1、4、1 项，共 21 项。六题均获得有效的 0 分，六份试验锁定摘要均与冻结任务清单一致。汇总和逐题回执位于 `runs/terminal-bench-2.1/phase01-smoke-20261127-dns/`。离线单元测试 15 项通过，覆盖 DeepSeek 工具流和用量逻辑。正式试跑须经授权，并在宿主进程设置 `Deepseek_API_KEY`。

```powershell
$py = '.\experiments\terminal-bench\inputs\env\harbor-0.27.0\Scripts\python.exe'
$packages = '.\experiments\terminal-bench-2.1\inputs\source\pilot'
$evidence = '.\runs\terminal-bench-2.1\phase01-20261127\frozen-v2'
$smoke = '.\runs\terminal-bench-2.1\phase01-smoke-20261127-dns'
# 获得真实运行授权之后
& $py -B -m repo_agent.evaluation.terminal_bench_21 run --effort low --smoke $smoke --verifier-host-dns --packages $packages --evidence $evidence --output ".\runs\terminal-bench-2.1\pilot-low-$(Get-Date -Format yyyyMMdd-HHmmss)"
```

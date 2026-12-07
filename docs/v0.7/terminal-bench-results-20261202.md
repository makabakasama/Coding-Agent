# Terminal-Bench 2.1 评测结果

2026-12-02。以下数据取自本机两份批次汇总。试跑按每题最近一次交付及对应官方评分计数，其中两份交付仅补评。新增题池冻结后，每题安排一次，使用 DeepSeek V4.1 Flash Low 与官方时限。

| 批次 | 题数 | 通过结果 | 统计范围 |
| --- | ---: | --- | --- |
| 12 月 1 日试跑汇总 | 40 | 37/40 | 每题最近一次交付，含补评 |
| 12 月 2 日新增题池 | 26 | 13/25 次启动 | 1 题未启动，24 题有有效评分回执，22 题有 Token 回执 |

新增题池按 mini-SWE-agent 和 OpenCode 在每道题合计六次公开尝试的通过次数分档。公开基线每个 Agent 每题各尝试三次，本机每题一次。

| 公开基线通过次数 | 冻结 | 启动 | 本机通过 |
| --- | ---: | ---: | ---: |
| 0–2 | 10 | 9 | 2 |
| 3–4 | 8 | 8 | 4 |
| 5–6 | 8 | 8 | 7 |

新增题池中，`count-dataset-tokens` 与 `extract-elf` 通过；`large-scale-text-editing` 有评分回执、奖励为零；`query-optimize` 超时；`model-extraction-relu-logits` 未启动。22 题有用量回执，平均每题 1,682,780 Token。缺失的三条用量回执均对应超时任务。

本机批次摘要位于 `runs/terminal-bench-2.1/full-40-low-comparison-20261201-161830.md` 和 `runs/terminal-bench-2.1/phase02-20261202/main-result-26.md`。完整运行目录按仓库约定本地留存。

# Phase 9 · 运行时可靠性接入统一回归

基线为 Coding-Agent `main@ea427649ec138eb9ecdba20deb177341ac8c0645` 加本次清单、入口和判分自测改动。Windows、Python 3.12.14、pytest 9.1.1。[Phase 8](phase8-unified-regression.md) 的 230 项和 [RR 单独验收](phase9-runtime-reliability.md) 保留历史口径。

## 清单迁移

[统一入口](../../scripts/run-component-evaluation.py) 18–19 行新增 RR 选择并更新 [清单](../../tests/component-evaluation.json) 的 SHA256。原 230 条的顺序、pytest nodeid、JUnit 身份、原有归属、强制标记、子测试数量均保留。仅 TE22 和 TE23 增加 RR 归属，两项仍属 TE 强制范围。追加 [RR01–RR08](../../tests/test_runtime_reliability.py) 共 24 条，RR 可单跑 26 条。TE 40、AL 15、PP 44、CM 25、PC 40、TI 16、FA 39、RR 26 的并集为 221，加 33 条仅全量运行的兼容及专项用例，共 254。19 个强制场景的 35 个变体与 66 个子测试保持不变。

- 原清单 PIN 为 `5e456c94c35e8e34c45875a921714daf6924d6ac1a19a4c5a6f9ef003b024025`。
- 新清单 PIN 为 `2d7163088357cda1075a77c9ee24fc6fa0277b321fdaca21b9edc06483b9c278`。
- [判分自测](../../tests/test_component_evaluation.py) 16–106 行验证范围、交集、漏项和等量替换。移除 24 条新项和两处新增归属后重新计算旧 PIN，校验旧字段完整性。RR 的 26 条 JUnit 身份摘要取自 rr-68f9a02c/round1 与 round2。历史 JUnit 用于迁移核对，实际 nodeid 由新冒烟和全量的收集事件验证。

## 本机验收

| runs/ 子目录 | 范围 | 结果 |
|---|---|---|
| gate-self-4384eb0d96 | 判分自测 | 24 通过，单列 |
| gate-b785289a56 | RR | 26 通过，含 2 个强制项 |
| gate-9bbb622feb | mandatory | 35 通过 |
| gate-44eaf03a97 | all 第一轮，对照 gate-d4cded9a03 | 254 主项及 66 子测试通过，75.208 s |
| gate-799587d1f4 | all 第二轮，对照 gate-44eaf03a97 | 254 主项及 66 子测试通过，76.600 s |

每次由独立进程在新目录执行。两轮均为 0 FAIL、0 INFRA、0 未覆盖，含 35 个强制变体。首轮对照的新增集合恰好等于 tests/test_runtime_reliability.py 的全部 24 项，移除、状态变化均为零，子测试计数不变。次轮所有差异为空。比较本身输出差异，本次另按前述预期检查实际集合。

逐份复核确认每轮全量有 254 个具名 testcase、66 个子测试，JUnit tests 为 320。事件总数为 829，包括一次收集、762 条主项阶段事件及 66 条子测试事件。核验 manifest.json、pytest.json、selection.json、events.jsonl、results.xml、console.log、result.json 和 summary.md。自测仅单独保存命令、源码哈希、XML、日志及临时样本。所有运行材料仅本机留存。

## 复跑

在包含本次改动的仓库根目录、coding-agent 环境中按 [Phase 8 判分自测命令](phase8-unified-regression.md#复跑) 执行自测，再运行以下 PowerShell。无历史结果也能独立复跑。

```powershell
python -I -B -X utf8 scripts/run-component-evaluation.py --scope RR
if ($LASTEXITCODE -ne 0) { throw 'RR blocked' }
python -I -B -X utf8 scripts/run-component-evaluation.py --scope mandatory
if ($LASTEXITCODE -ne 0) { throw 'Mandatory checks blocked' }
$first = python -I -B -X utf8 scripts/run-component-evaluation.py --scope all
$first
if ($LASTEXITCODE -ne 0) { throw 'First run blocked' }
python -I -B -X utf8 scripts/run-component-evaluation.py --scope all --compare $first[0]
if ($LASTEXITCODE -ne 0) { throw 'Second run blocked' }
```

本次首轮命令在 `--scope all` 后另加 `--compare runs/gate-d4cded9a03`。仅在具备原版同范围结果时使用。记录的完整命令见各轮 manifest.json 的 invocation 和 command。

保留 Phase 8 的环境白名单、插件禁用和 pytest 进程审计。审计钩子不自动覆盖所有子进程。仅适用于经过审查的离线样本。未调用真实模型、外部服务或独立业务验收。新旧全量结果分母不同，首轮新增不代表修复了 24 次失败。RR 关于部分写入、文件身份核验与删除之间竞争窗口的边界仍见原报告。

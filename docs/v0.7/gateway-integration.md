# Phase 4 接入 LLMGateWay

Gateway 模式默认关闭。用 Worker 或本机配置设定以下变量，接入配置与专用凭据由运维集中管理。

| 配置 | 示例与作用 |
| --- | --- |
| `CODING_AGENT_GATEWAY_MODE` | `on` 启用，`off` 关闭 |
| `CODING_AGENT_GATEWAY_URL` | `https://gateway.example/v1`。本地 Mock 实验支持回环地址 HTTP |
| `CODING_AGENT_GATEWAY_API_KEY` | Gateway 运维登记的专用凭据，支持可选的 `sk-` 展示前缀 |
| `CODING_AGENT_GATEWAY_TASKS` | JSON 对象，把 PostgreSQL 队列中的 Coding-Agent 任务 ID 映射为 Gateway 已登记任务 ID，目标值使用无空格的可打印 ASCII |
| 模型配置 | 沿用所选 Profile 的 MODEL，或 `LLM_MODEL`。Gateway 仍按服务端任务与令牌权限选择模型 |

先创建 Coding-Agent 任务并取得其 ID，在 Gateway 登记有正数预算的任务，然后在 Worker 配置中建立映射并启动执行。首版没有映射编辑界面。映射来自服务端配置，任务正文、模型工具参数和浏览器输入无法覆盖它。开启模式后，缺少可信任务绑定的模型调用会失败。

每次模型决策序列化出一个固定载荷和 UUID。显式重放原调用时复用二者，默认流程不自动重放。Gateway 模式的 transport 只使用配置的地址，关闭环境代理、重定向、客户端传输重试和流式调用。预算耗尽时 Worker 返回 `agent_budget_exhausted` 并结束模型调用。

Agent 保持本地上下文限制和累计 Token 预算。预算记账从受信任的 Gateway 用量来源和原始 Provider 合计读取真实用量。来源为估算、未知或发生传输失败时，Agent 使用原有保守估算。逐步轨迹记录任务 ID、UUID、Attempt ID、账本状态和错误码。

```mermaid
sequenceDiagram
    participant Q as PostgreSQL Worker 队列
    participant W as Coding-Agent Worker
    participant G as LLMGateWay
    participant P as Mock 或 OpenAI 兼容 Provider
    Q->>W: 已领取的本地任务 ID
    W->>W: 绑定预登记任务与计算本地预算
    W->>G: 专用凭据、任务 ID、请求 UUID
    G->>G: 鉴权、路由和原子授权
    G->>P: 非流式请求
    P-->>G: 结果与原始 Usage
    G-->>W: 响应、Attempt ID、用量来源与账本状态
    W->>W: 更新本地预算与执行轨迹
```

验收从 Gateway 的 Phase 4 脚本执行。它启动本仓库的 `python -m tests.integration_gateway_worker`，使用现有持久化队列、Worker 池、Agent 决策循环和原生工具。 [Gateway 接口与复现说明](https://github.com/makabakasama/LLMGateWay/tree/agent-gateway/baseline/phase4)

干净待提交源码在全新 PostgreSQL 环境中通过七个 Worker 任务的 Mock 联调。合成修复经历五次模型决策，原有测试先失败，再于修改后和最终检查阶段通过。用量缺省时本地估算独立记录，预算不足时 Worker 返回 `agent_budget_exhausted`，上游调用为零。Provider、任务执行、本地预算和实际 PostgreSQL 上的 Worker 授权回归已通过。没有已核实的专用真实 Gateway 额度，本阶段未运行真实模型任务。 [Worker 轨迹摘录](gateway-evidence/worker.json) · [用例补丁](gateway-evidence/repair.patch) · [验收版本](gateway-evidence/environment.json)

Gateway V1.0 的配套 Worker 源码通过本仓库标签 `agent-gateway/v1.0.0` 定位。干净源码封版回归的 33 项 Worker 与预算测试和 27 项 Provider 测试均通过。 [封版说明与双仓复现](https://github.com/makabakasama/LLMGateWay/blob/agent-gateway/v1.0.0/baseline/release/RELEASE.md) · [封版运行证据](gateway-release/)

# 在项目测试中按样本验证外部行为

Domain: coding, ops

项目启用[执行授权](execution-policy.md)后，将可信 AIWB 源码的 `tools/environment` 加入项目测试的 Python 模块路径。在原有开发、联调或验证命令里接入下面的函数。按[独立任务额度](task-budget.md)仅为新任务执行一次 `start`。从计划恢复原有的项目、Agent 和任务标识，关联工作树共享历史。项目的原生审批、服务端硬配额和独立检查仍然生效。

## 选择必要样本

先运行本地测试。纯逻辑、设计、只读评审不调用外部服务。对于 Mock 无法证明的协议、模型效果或真实依赖，每个独立缺口只选一个能判定结果的样本。项目测试负责观察实际环境、构造请求和验证消费方。在一次交付中共用一个 `Delivery`，对每项调用一次 `validate`，某项被拒或待核时继续独立检查。

```python
from validation_report import Delivery

delivery = Delivery(repo=checkout, project=project, agent=agent, task=task,
                    client=client, startup=startup, notify=notify)
result = delivery.validate(
    intent='integration', mode='real', sample=sample, observe=observe,
    send=send, lookup=lookup, prior=prior, hypothesis=hypothesis, emit=events.append,
)
# 完成其余样本和清理后，交给本次任务的交付入口。
report = delivery.summary()
```

- `intent` 仅在 `development`、`integration`、`validation` 时允许补测。无外部缺口传 `sample=None`。合成回放传 `mode='synthetic'` 并隔离 HOME、项目和服务。两种证据分开复用。
- `sample` 含授权查询的 `scope`、计量的 `upper`，以及四个非秘密标签。用 `candidate` 标识候选和补丁，`protocol` 标识协议版本，`request` 标识关键请求参数，`consumer` 标识消费方及其验收条件。参数变化须改变对应标签。原始请求、凭据和回执留在项目受控位置。
- `observe()` 在检查证据前和占用后分别从实际执行路径取得同结构的值，包括已加载的候选、账号引用、环境、模型、参数和费用上界。无法核实就停止该项。发送前工具重新查询授权修订及各维度余量。确认未交给发送方才自动释放。
- 可选 `prior` 只传项目核实的成功证据，含原 `mode`、`sample`、`status='passed'`、`consumer=True`、`effects='clear'` 和 `evidence` 引用。同一任务已有尝试从本地账本自动恢复。成功按上述身份复用，价格变化不要求重发。确定失败且已核实副作用后，只有传入未试过的 `hypothesis` 标签才可重试。每次重试重新占用。
- `send(attempt, sample, sent)` 使用项目已有的发送方法，按核实的参数立即发出一次，关闭隐含重试。确认发出即调用 `sent('dispatch-ref')`。返回如 `dict(evidence='receipt-ref', actual={}, consumer=True, effects='clear')`。按计量口径填写实付量，只有计次时可用空对象。消费方实际读取失败传 `False`，未验证传 `None`。仅 HTTP 成功不能判定消费方可用。
- 超时或无回执时保留可能消耗。工具调用 `lookup(attempt)` 回查已有回执和副作用，返回同结构结果，未知返回 `None`。回查本身只读已有证据。需要另一次受限请求时单独核验该操作。若实际未发出，按计量指南凭证据登记 `unsent`。
- `effects` 取 `clear`、`unknown` 或 `residual`。本次创建的临时资源待清理时传 `residual` 和 `resource` 标识。必要清理另用一个样本，沿用获准的临时写入范围，在样本中附[清理请求](execution-policy.md#哪些操作能复用)。以创建尝试 ID 为 `run`，从创建记录核实 `created_by_run`、命名空间和资源。独立核算清理上界并在 `observe` 复核所有权。清理失败或残留须报告。

## 即时反馈与交付

`client` 取非秘密的客户端标签。`startup` 只传启动观察 `available`、`unknown` 或 `insufficient`，不会改变原有启动检查或授予操作权。交付时核对 `authorization` 的来源摘要、修订、有效状态、单次上限和外部配额观察。报告限本任务使用，公开前另行脱敏。请求、资源、服务、任务标识只用非秘密别名。

将 `notify(notice)` 接到用户可见的即时反馈入口。按 `service`、`request`、`reason`、`gaps` 和 `limits` 说明受影响动作与原因，列出 `continued` 已完成的独立检查，按 `next_action` 说明需核实的最小事项。预计超限在发送前停止，确认用尽时立即告知。回执缺失先核实费用与副作用，保留未清理的资源。通知失败在 `undelivered` 补报，不重发请求。`emit` 留给测试观察，常规调用只在交付时汇总一次。

- `requests` 和 `retries` 按任务累计已确认发送的请求，`new_requests` 仅计本次交付新占用并确认发出的请求。恢复同一任务时重建 `Delivery` 并保留原身份。账本无法核实时计数为 `null`，不能据此判定零请求。
- `successes` 按去重后的通过与复用项计。`items` 按客户端和服务核对 `mode`、`status`、消费方结果及复用依据。合成验证与真实联调分列，缺失的客户端、服务、计费或未验证项在交付时明确保留。旧记录缺少来源类型时标为 `unknown`。本轮本地检查、拒绝和外部复用证据只随本轮报告保存。
- `attempts` 按尝试核对发送、重试、实付及资源。`cleanup` 列出残留与未知副作用，空列表表示没有待查项，`null` 表示无法核实。与服务端记录、消费方断言和资源清单独立核对。
- `usage` 按维度和单位列出任务合计（`service=null`）与服务小计，两者不能相加。没有金额记录时费用未知。`limits` 列出现行任务和服务上限。`confirmed` 是已确认量，`reserved` 和 `pending` 分别是在途和待核上界。`available` 是保留占用后可申请的量，仍须满足所有限制。存在未结算占用时 `remaining` 为 `null`，不能报精确余额。不同任务独立累计，合计可能超过单任务上限。

## 判读结果

`status` 区分 `local`、`reused`、`passed`、`failed`、`pending` 和 `unverified`。按 `mode` 分开记录真实与合成验证。关联尝试 ID、`retry`、回执状态、实付、消费方结果和残留。拒绝时核对 `reason`、`gaps` 和适用的 `limits`。通过 `emit` 即时接收占用、发送、计次用尽、回查和拒绝事件。仅在途占满时不能报告已用尽。

在 AIWB 根目录执行 `python3 -B tools/environment/tests/test_scoped_validation.py` 可复现[隔离项目入口](tests/test_scoped_validation.py)和合成服务记录。执行 `python3 -B tools/environment/tests/test_validation_report.py -v` 核对报告和通知顺序，含[独立预期](tests/behavior_replay/execution_expectations.json)与请求数、待核费用和清理误报的负控。真实服务、客户端接入和实际计费仍需各项目另行验证。

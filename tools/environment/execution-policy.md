# 项目真实调用授权

Domain: coding, ops

在项目接入或独立验证时，从可信的 AIWB 源码目录运行 `execution_policy.py`（Python 3.9+、POSIX、Git）。只需目标项目的 Git checkout。普通本地测试和 Mock 沿用原权限。授权工具仅处理用户确认的范围和限制。按[独立任务额度](task-budget.md)核算用量。两个工具均不安装 Hook、不发请求。

## 先查现行范围

在目标工作树执行。将 `AIWB` 指向可信源码根，`project` 换成与所有者确认的稳定项目标识。下例为合成测试范围，账户只填引用。

```sh
tool="$AIWB/tools/environment/execution_policy.py"
project=sample
scope='{"environment":"sandbox","tier":"test","account_ref":"account-a","service":"service-a","model":"model-x","target":"example-api","operation":"generate","effects":["paid"],"cleanup":null}'
python3 -B "$tool" show --repo . --project "$project"
printf '{"scope":%s}\n' "$scope" | python3 -B "$tool" query --repo . --project "$project"
```

`show` 列出现行决定（含过期和撤销项）、来源修订和用户建议。`query` 精确匹配一次计划操作。两者不写入。向 SECURITY 提供的指引只需写“按当前工作树和实际执行计划运行可信 AIWB 的 `execution_policy.py query --repo . --project <项目标识>`，从标准输入提供 scope”。不写入授权副本、额度、凭据或用量。

- 只复用 `matched=true` 的决定。按 `source`、`revision`、`policy_revision`、`expires_at` 和完整限制检查变化。每次发送前重新查，核对原生权限、实际身份、费用上界、任务可用量和外部配额。成功匹配本身不能证明余额足够。
- `missing` 表示未找到来源，`uncovered` 表示目标有差异，`unreadable` 表示无法读取，`conflict` 表示身份、版本或限制不一致。`expired`、`revoked` 立即失效。按 `gaps` 修复来源或仅补确认变化项。保留独立操作，禁止按时间挑选更宽的配置。
- `query` 匹配、`show` 读取完成或写入成功退出 0。未覆盖、需确认、冲突或失效退出 1。输入或读取错误也可退出 2。仅消费成功的 JSON 结果，任何非零退出都不放行。

## 在已有执行计划中确认

先核实已有批准与服务端硬配额。将缺口、对象、影响、清理和限制归入现有批量确认。用户明确选择后才传 `--approved`。该参数记录调用方已取得决定，客户端继续负责审批和工具权限。所有输入标签只使用非秘密标识，首字符为英文字母或数字，其余可含 `_.-`，总长最多 80。禁止粘贴原始凭据、密钥、请求体或身份配置。

```sh
# 可选的用户级建议，单独设置不会授权任何项目
printf '%s\n' '[{"dimension":"requests","unit":"request","scope":"task","amount":"3"}]' |
  python3 -B "$tool" prefer --approved

# 项目明确选择金额上限，实际使用时按确认结果填写期限和限制
grant=$(printf '{"id":"sample-call","scope":%s,"expires_at":"2099-01-01T00:00:00Z","limits":[{"dimension":"money","unit":"CNY","scope":"attempt","amount":"2"},{"dimension":"money","unit":"CNY","scope":"task","amount":"20"}]}' "$scope")
printf '%s\n' "$grant" | python3 -B "$tool" confirm --project "$project" --approved
```

相同范围和决定复用原记录。修改时从 `show` 取目标的 `grant`，保留 `id`，仅调整确认过的字段。将完整 JSON 传给 `change`，修订号取目标的最新 `decision.revision`。撤销只传 ID。旧修订不能覆盖新决定。到期或撤销后重新授权也需要显式 `change`。

```sh
printf '%s\n' "$updated_grant" | python3 -B "$tool" change --project "$project" --revision "$revision" --approved
printf '%s\n' '{"id":"sample-call"}' | python3 -B "$tool" revoke --project "$project" --revision "$current_revision" --approved
```

### 哪些操作能复用

按真实目标填写环境名、`tier`（`test` 或 `production`）、账户或凭据引用、服务、可选模型、资源目标、操作、副作用集合和清理命名空间。模型缺省仅匹配未指定模型的操作。环境等级和副作用须由执行方根据实际操作核实，工具不会从操作名推测。

- 只读无额外影响用 `effects: []`，`cleanup: null`。付费加 `paid`。生产只读必须明确覆盖生产范围。
- 隔离测试临时写入加 `temporary_write`，填写已核实的 `isolation_ref` 和获准清理的 `cleanup` 命名空间。清理时在原 `scope` 同级另传 `"cleanup_request":{"run":"r1","created_by_run":"r1","namespace":"scratch","resource":"object-a"}`。从当前运行与该资源的真实创建记录取值。仅当创建者与本次运行相同且命名空间获准时才可清理。缺少证据时保留资源并报告。
- 生产写入、其他写入（`write`）、不可逆影响（`irreversible`）返回 `separate_confirmation`，走当次独立确认，不存为可复用许可。

### 交给计量方的限制

`limits` 逐项列出 `dimension`（`money`、`requests`、`tokens`、`outputs`、`data`、`resources`）、`unit` 和非负十进制字符串 `amount`。付费至少指定一个任务上限，可单独按请求数授权。适用上限同时生效，同维度单位或同范围额度矛盾时暂停，不自行换算。

| scope | 适用范围 | constraint_id 示例 |
| --- | --- | --- |
| attempt | 单次尝试 | `attempt:money` |
| task | 同一 Agent 的同一独立任务，跨服务、模型、账号和授权修订 | `task:money` |
| service | 任务内指定服务，额外填写 `"service":"service-b"` | `service:money:service-b` |

所有有效授权中的同一任务限制只返回一次，服务上限适用于该服务的其他模型和账号。计量方按本机项目绑定、稳定的 Agent 和任务身份、`constraint_id` 归集。保留已用和在途占用，修订号不进入余额键。每笔尝试计入任务一次，服务小计不再加回。不同任务独立计算。

### 私有来源与外部配额

本机来源位于 `~/.local/state/setup-aiwb/execution-policy/<binding>/`，目录 0700，文件 0600。绑定核对 Git 登记的工作树和共同目录的规范路径、设备、inode 与当前用户。关联工作树共享，独立 clone 或迁移后须重新核验。项目记录逐版追加，核对所有者、项目、绑定、连续修订和内容摘要。保留撤销记录，禁止以旧副本恢复整个目录。私有目录由本机所有者控制，不防同权限进程篡改或回滚整个存储。

`external_quota` 单列所有者提供的服务端硬配额观察。可信提供方可按查询返回的 `binding` 和 `external_quota.key`，在上述目录的 `quotas/<key>.json` 放置私有观察。使用 `version: 1`、查询返回的 `owner`、`binding`、`project`，`target` 只含 scope 的 `tier`、`environment`、`account_ref`、`service` 及存在时的 `model`。另填来源标签 `source`、版本标签 `revision`、UTC `expires_at` 和 `remaining` 数组。各项沿用限制格式，范围为 `external`，必须带对应 `service`。确认时发现的来源保存为 `quota_ref`，也可显式指定。已绑定来源缺失、过期或冲突时暂停。

`unknown` 不代表免费、无限或有权调用。观察依赖提供方维护，实际强制限制由服务端执行。用 [task_budget.py](task-budget.md) 另查任务用量。[启动观察](project-context-installation.md) 独立处理，`available` 不授予调用权，`insufficient` 仍阻止对应受管启动准备。

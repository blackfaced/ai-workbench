# 独立任务额度

Domain: coding, ops

在[项目真实调用授权](execution-policy.md)匹配后，用可信 AIWB 源码中的 `task_budget.py` 检查和占用额度。计量只覆盖在同一台机器、同一项目绑定下通过这个入口登记的尝试。调用方负责核实身份、上界和凭据引用，发送前复查实际目标、最新授权、原生权限和服务端配额。工具不发送请求、不扣费。

项目测试可接入[按样本验证](scoped-validation.md)，自动查询授权、占用并复查额度、登记回执。下面的手动示例用于单独核验计量行为。

## 从检查到结算

以下样例只在隔离 HOME 和合成项目里运行。先按[授权样例](execution-policy.md#在已有执行计划中确认)确认合成范围的单次 2 元、任务 20 元，沿用同一工作树中的 `AIWB`、`project`、`scope`。每条命令成功后再继续。

```sh
budget() {
  python3 -B "$AIWB/tools/environment/task_budget.py" "$1" --repo . --project "$project" --agent agent-a --task job-a
}
budget start
request=$(printf '{"scope":%s,"attempt":"try-1","upper":{"money":{"unit":"CNY","amount":"2"}}}' "$scope")
printf '%s\n' "$request" | budget check
printf '%s\n' "$request" | budget reserve
printf '%s\n' '{"attempt":"try-1","state":"sent","evidence":"dispatch-1"}' | budget receipt
printf '%s\n' '{"attempt":"try-1","state":"pending","evidence":"timeout-1"}' | budget receipt
budget summary
printf '%s\n' '{"attempt":"try-1","state":"settled","actual":{"money":{"unit":"CNY","amount":"1"}},"evidence":"bill-1"}' | budget receipt
budget summary
```

从执行计划取得稳定的 Agent 和独立任务标识，仅对新任务执行一次 `start`。恢复、压缩、分批、重试、切换已授权的服务、模型或账户都用原标识执行 `summary`。不同任务分别计算，合计可能超过单任务上限。无法确认身份、记录缺失或损坏时停止相关尝试，核实原记录。禁止改名或重新建档恢复满额。

## 判断能否占用

`check` 返回当前余量，不占用。`reserve` 在锁内重查授权和用量，成功写入后返回 `allowed=true`、`status=reserved` 和占用后的累计余量。每次尝试使用唯一的 `attempt`。重复占用不再给许可。丢失返回时先按该标识查 `summary`。退出 0 表示相应操作成功，1 表示拒绝或无法确认，2 表示输入或读写异常。任何非零退出都不发送。

- `scope` 和可选的 `cleanup_request` 沿用授权查询。`upper` 按计量维度填写可信上界，单位与现行限制一致，数量为非负十进制字符串。仅限请求次数时传 `{}`。一次尝试代表一次请求，自动计 1 次。若还限产物数，在 `upper` 中加入如 `"outputs":{"unit":"item","amount":"4"}`。未知单价时可以只按次数执行已获准的操作。存在金额限制时，缺少费用上界或币种不符都须停止。
- `limits` 按 `constraint_id` 返回单次、任务、适用服务及可观察的外部约束。所有约束都须满足。单次行只比较本次上界。累计行以 `amount` 扣除已确认 `confirmed`、在途上界 `reserved` 和待核上界 `pending` 得出 `remaining`。服务小计已包含在任务总量内。例中任务余量依次为 20、18、待核时 18、结算后 19 元。
- `gaps` 和对应行的 `reason` 定位缺口。授权修订后重新核对历史。无法核算的历史尝试列在 `unknown`，余量为 `null`。若下调额度导致 `over_limit=true`，保留历史，停止新增。`exhausted=true` 表示已确认用量达到上限。仅在途占满时余量也可为零。
- `summary` 和 `receipt` 返回现行任务及服务上限、各尝试的服务标识、修订、上界、实际量和状态，省略账户、目标细节和证据。仅使用非秘密标识，不输入原始回执、密钥或请求内容。

## 按证据记账

`receipt` 的 `evidence` 是调用方核实过的证据引用，工具只校验标识格式。重放相同结算不再扣减。对同一尝试提供相互矛盾的终态或实付量时保留原记录，核实差异。

| state | 证据和处理 |
| --- | --- |
| unsent | 已证实未发出，释放该次占用。已确认发送后不能改报未发。 |
| sent | 已发出，请求数转为已确认，其他维度保留上界。重试另计一次。 |
| pending | 超时或回执丢失，保留可能消耗，先回查。已确认的请求数不退回。 |
| settled | 已发出且结算已核实，用 `actual` 替换上界。按 `upper` 的单位逐维度填写，次数自动计入。仅限次数传 `{}`。已发送但确实未收费时金额填 `"0"`。 |

## 本地记录和服务端配额

记录存于授权来源目录下的 `tasks/<身份摘要>/usage.json`，随关联工作树共享。使用与授权变更相同的本机锁、私有文件和原子替换，核对身份与内容摘要。无法防范同权限进程改写或回滚整个存储，不跨机器对账。

外部行以当前提供方的剩余量为基数，扣除同一配额目标下本任务的未结算尝试及在当前快照下结算的消耗。结算时无法确认快照则继续保守扣除。提供方必须保持快照版本稳定、更新时使用从未用过的新版本，且新快照必须已经覆盖此前确认的消费。无法保证时先向提供方核实。观察为 `unknown` 不代表免费或无限。其他任务或客户端的并发消费由服务端硬配额约束。

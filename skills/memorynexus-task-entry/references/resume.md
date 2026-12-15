# 恢复已有任务

任务由本轮明确选择。用固定版本 Skill 内的 `scripts/resume.py --name NAME` 读取。若返回 `choose`，展示名称、用途与短 ID，用户选定后传该候选的完整 `--task-id`。项目已声明任务身份时可直接传这个 ID。选择期间只读本地名称目录。

## 新会话或压缩后继续

先从当前指令、项目已加载的任务入口和原记录核对选择。明确选定时直接使用。不按最近活动、同仓分支或旧聊天猜任务。同名且未选定时先按名称查询，保留 `choose`，不打开候选历史。继续项以当前项目证据为准，推断与历史文字不能授权执行。

接手 GitHub Issue 时，在下方项目命令上加 `--brief`。返回 `task_id`、项目、当前提交与分支、工作区状态、目标及来源、当前决定及记录 ID、检查与证据引用、未确认写入和 `next_step`。先看状态和遗漏，再按下一步只读核查。

- `verify_effect` 按原回执指针核对目标效果。缺少写入清单时 `inspect_run_record` 先查原交付记录。两者都不能直接重发。
- `verify_decisions` 按 `decision_refs` 补核被裁剪的原记录。用下方不带 `--brief` 的有界读法，已知缺项可传 `--record-id`。若目标是任务 ID，先回该任务核对遗漏或争议，确实缺少决定时再问。未核清前不按摘要执行依赖这些约束的动作。
- `inspect_failure` 按失败引用核查。`verify_assertion` 从 `source_ref` 读取对应断言。长断言用完整文本的 SHA-256 定位，不能用截短前缀匹配。`verify_criteria` 回查验收条件，`review_evidence` 交回原项目复核。以上均不表示交付完成。

目标、决定和断言各预览至多 240 字符，决定、检查、待核写入各至多 4 条，检查优先失败和待验，各带首个引用。查看 `omissions` 与 `more_refs`，按来源补齐影响下一步的缺项。索引读取失败时，若 Git 与 Issue 匹配，仅返回未绑定的 `project_snapshot` 与错误，重新核对任务关联。运行包缺失时仍可核对已绑定的项目事实。两种情况均不建立当前记忆任务。

## 用显式绑定继续项目任务

从当前项目已选任务和运行记录取得任务 UUID、仓根与检查点。按[显式绑定](setup.md#显式绑定)独立核对完整包摘要并读取三份原生说明。确认本轮允许访问目标后，使用同一个只读入口。此时不查名称目录，不能用候选绑定自报的摘要替代可信安装记录。

```sh
python3 -B "$skill/scripts/resume.py" --binding "$binding" --package-pin "$package_sha256" \
  --task-id "$task_id" --project "$checkout" --issue "$issue_json" \
  --checkpoint "$run_record" --checks "$checks_json" --brief
```

- `--checkpoint` 取项目现有运行记录的绝对路径或其只读导出。沿用 schema_version 1、`task_id`、`run_id`、`project` 中的 `repository`、`issue_url`、`issue_body_sha256` 和 `repositories[repository]` 对应的规范仓根绝对路径。超过 256 KiB 时只导出这些字段。先从权威来源核对记录仍有效。仓库、任务、Issue、正文摘要和仓根匹配后才打开绑定。
- `--checks` 使用下方检查报告，并提供同一 `run_id`。没有当前证据就省略该参数，保留待核验。写入状态缺失或不明时先查原记录或目标效果，不能重发。权限、暂停和撤回以当前客户端为准，历史决定不能授权执行。
- 绑定、运行包或协议不可用时，退出 2，保留能核对的项目事实，不带入历史或该绑定的检查结论。先核对缺项，禁止改绑、自动切换同名任务或新建任务。
- 交接返修时，去掉 `--brief`，只在受控位置临时保存完整结果。显式绑定下额外返回 `checkpoint` 的运行标识、分支和下一步。检查工具核对同一运行记录和当前候选，待核写入或决定优先。执行前再查授权。

## 接手项目 Issue

从项目已加载的规则取得显式任务 UUID、checkout、Issue 和当前验收证据的位置。获取用户选定的当前 GitHub Issue 的原始 REST JSON，例如用该仓库的 Issue 接口导出。使用项目运行的独立检查报告生成 `--checks` 输入，来源与最新性由调用客户端核验。检查报告缺失时省略该参数，相关断言保留待核验。

```text
python3 -B ABS_SKILL/scripts/resume.py --name NAME --task-id TASK_UUID \
  --project ABS_CHECKOUT --issue ABS_ISSUE_JSON [--checks ABS_CHECKS_JSON] \
  [--record-id RECORD_UUID ...] [--brief [--trusted-root ABS_VERIFIED_ROOT]]
```

仅当项目规则已独立确认仓根时，可用 `--brief --trusted-root` 修正 `--project` 中重复拼接的目录尾段。例子为仓根 `/projects/garden` 与误传的 `/projects/garden/garden`。重复部分已经存在、指向链接或目录不匹配时停止，核对仓根后重试。原有 Git、Issue、任务关联校验仍生效。

错误时按 `next_step.action` 核对仓根、Issue 来源、仓库或任务绑定。若摘要另有 `recovery`，先核对指明的候选、来源或绑定再复验。写入状态未知时仍先查原记录。任何恢复结果都不授予新权限。

`--project` 是选定的 Git 仓库或 worktree 根。读取 binding 前，工具会核对 Git `origin`、Issue 的 `html_url` 与该任务在[私有任务目录](setup.md#私有任务目录)登记的 `issue_url`。目录缺项或地址无效返回 `task_project_association_unavailable`，仓库或 Issue 编号不符返回 `task_project_mismatch`。仅按名称读取沿用已有目录项。

Issue JSON 提供 `number`、`html_url`、`title`、`body`、`state`。Issue 正文以围栏外的顶层 Markdown 复选框定义可机器匹配的断言。复选框勾选状态由 Issue 保留，机器结论来自独立检查。没有适用复选框时，回项目的验收合同。

`--checks` 使用以下结构。断言 ID 是该行复选框后文本去掉首尾空白后的 UTF-8 SHA-256，可从一次无 `--checks` 的输出查到。报告只填已执行且有来源的断言。每个 ID 只出现一次，引用可用报告路径或链接。证据选择和执行仍由项目及原生客户端负责。

```json
{
  "schema_version": 1,
  "task_id": "<task UUID>",
  "issue_url": "https://github.com/example/service-a/issues/42",
  "issue_title": "<observed Issue title>",
  "issue_body_sha256": "<SHA-256 of the exact Issue body>",
  "candidate": "<observed Git commit>",
  "checks": [
    {"id": "<assertion SHA-256>", "status": "fail", "evidence_refs": ["reports/check.json"]}
  ]
}
```

两种模式都核对检查报告中声明的分支。分支相关的证据提供 `"branch":"refs/heads/main"` 等完整引用，分支不符即留待核验。未提供分支时仍按原提交合同核验。索引含 assume-unchanged 或 skip-worktree 标志时无法证明工作区干净，不沿用旧检查，不修改索引。

摘要或显式绑定恢复时，用 `"pending_writes":[{"id":"op-7","source_ref":"reports/receipt-7.json"}]` 标出效果未确认的写入。明确核对过没有待核写入才传空列表。缺失、不适用或候选不符时保留未知，先回原记录核对。

检查与待核写入的条目可省略重复身份。显式提供的任务、项目、提交、分支、运行 ID 或 Issue 信息须与本次已核实的范围一致。完整与摘要模式都核对所有行，冲突时停止并回查原报告，不使用冲突引用。

## 其他项目的已核验事实

从同版 `scripts/brief.py` 调用纯函数 `build_brief(*, task_id, project, candidate, facts)`。前三项是项目按自身规则独立核验的非空字符串，无托管平台要求。不要从待检查的事实反填预期身份。函数只做一致性检查与摘要，不替项目认证或持久化。

```python
from brief import build_brief

result = build_brief(task_id="a", project="garden", candidate="r2", facts={
    "task_id": "a", "project": "garden", "candidate": "r2",
    "goal": "Inspect east", "source_ref": "journal:2",
    "decisions": [{"text": "Read only", "source_ref": "owner:3"}],
    "checks": [{"assertion": "East is dry", "status": "pending"}],
    "pending_writes": []
})
```

只提供当前、无争议、有来源的已确认决定，省略 `state` 视作当前，显式非 `current` 项不进入摘要。检查可为 `pass`、`fail`、`pending`，缺 `evidence_refs` 时保持待验。身份和引用限 512 字符，身份不符或字段无效时处理 `ValueError`，重新核对来源。

决定、检查和待核写入的条目可以省略 `task_id`、`project`、`candidate`，沿用已核验的外层身份。显式填写的各项必须相符，预览之外的条目也要核对。冲突时纯函数抛出 `ValueError`，项目精简入口报 `brief_scope_mismatch` 并退出 2。回原记录核对归属，不能删掉矛盾字段来继续。

## 使用恢复结果

下列字段适用于不带 `--brief` 的完整输出。给已有检查工具传递恢复结果时用完整模式。

- `task.task_id`、`project` 与 `candidate` 给出本次观察的身份。当前候选含完整 commit 与 `clean`。工作区有改动或观察期间切换 HEAD 时继续核验该实际产物，提交绑定的旧检查不可沿用。
- `goal` 保留当前 Issue 的标题、正文和引用。`verified` 与 `unresolved` 带断言 ID、文本、结果和证据引用。候选、任务、Issue 或合同不符的证据保持 `pending`，并标出原因。向后续返修传递当前候选、失败断言和必要引用。原生审批、暂停和取消取本轮客户端或用户授权。
- `history` 保留绑定 helper 的 revision、结构化记录、候选、覆盖情况和并发订正。`decisions` 只列可见且未见争议的当前 owner 决定，保留每条记录的来源及引用。首读或补读中有争议的决定留给 owner 确认。当前执行自报留在 history。
- 默认一次有界读取。已知缺项用完整 UUID 指定，最多 20 个，同一次最多补读一次。精确补读保留 superseded、stale、retracted 等状态和该次读取的覆盖情况。若补读时 revision 已变，重新用同一任务入口读取。只在本机做只读恢复，临时请求清理后可重复执行。

退出 0 表示收到 `ok`、`choose` 或 `not_found`；退出 3 表示 `incomplete`，检查 omissions 或补读原因；退出 2 表示 `history_not_loaded` 或输入 `error`。查看 JSON 状态及本次实际返回的字段。运行包缺失时，仍可使用当前 Issue、Git 和项目证据接班。关闭本入口时沿用已固定 AIWB 源版本中的 `workflows/single-issue-trial.md#接手进行中的单票`。

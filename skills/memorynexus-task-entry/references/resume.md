# 恢复已有任务

任务由本轮明确选择。用固定版本 Skill 内的 `scripts/resume.py --name NAME` 读取。若返回 `choose`，展示名称、用途与短 ID，用户选定后传该候选的完整 `--task-id`。项目已声明任务身份时可直接传这个 ID。选择期间只读本地名称目录。

## 接手项目 Issue

从项目已加载的规则取得显式任务 UUID、checkout、Issue 和当前验收证据的位置。获取用户选定的当前 GitHub Issue 的原始 REST JSON，例如用该仓库的 Issue 接口导出。使用项目运行的独立检查报告生成 `--checks` 输入，来源与最新性由调用客户端核验。检查报告缺失时省略该参数，相关断言保留待核验。

```text
python3 -B ABS_SKILL/scripts/resume.py --name NAME --task-id TASK_UUID \
  --project ABS_CHECKOUT --issue ABS_ISSUE_JSON [--checks ABS_CHECKS_JSON] \
  [--record-id RECORD_UUID ...]
```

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

## 使用恢复结果

- `task.task_id`、`project` 与 `candidate` 给出本次观察的身份。当前候选含完整 commit 与 `clean`。工作区有改动或观察期间切换 HEAD 时继续核验该实际产物，提交绑定的旧检查不可沿用。
- `goal` 保留当前 Issue 的标题、正文和引用。`verified` 与 `unresolved` 带断言 ID、文本、结果和证据引用。候选、任务、Issue 或合同不符的证据保持 `pending`，并标出原因。向后续返修传递当前候选、失败断言和必要引用。原生审批、暂停和取消取本轮客户端或用户授权。
- `history` 保留绑定 helper 的 revision、结构化记录、候选、覆盖情况和并发订正。`decisions` 只列可见且未见争议的当前 owner 决定，保留每条记录的来源及引用。首读或补读中有争议的决定留给 owner 确认。当前执行自报留在 history。
- 默认一次有界读取。已知缺项用完整 UUID 指定，最多 20 个，同一次最多补读一次。精确补读保留 superseded、stale、retracted 等状态和该次读取的覆盖情况。若补读时 revision 已变，重新用同一任务入口读取。只在本机做只读恢复，临时请求清理后可重复执行。

退出 0 表示收到 `ok`、`choose` 或 `not_found`；退出 3 表示 `incomplete`，检查 omissions 或补读原因；退出 2 表示 `history_not_loaded` 或输入 `error`。查看 JSON 状态及本次实际返回的字段。运行包缺失时，仍可使用当前 Issue、Git 和项目证据接班。关闭本入口时沿用原[单 Issue 路径](../../../workflows/single-issue-trial.md#接手进行中的单票)。

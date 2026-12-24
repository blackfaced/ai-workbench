# 按需读取项目知识

从 AIWB 根目录用 Python 3.9+ 标准库运行 `tools/environment/project_knowledge.py`。每次选择 `--repo` 指向当前项目根目录。可用 `--project` 传入调用方已核对的稳定项目 ID，省略时使用 checkout 的绝对路径。连续调用应使用同一身份。这里不查注册表、不继承环境变量里的声明，也不推导任何授权。

## 跑通一次查询

在一个空的临时目录准备下面两个文件和一份非空的合成依据 `routes.py`，例如只含一行 `# fixture`。将目录路径赋给 shell 变量 `repo`。实际项目可在[已有声明](project-context-installation.md#project-owned-rules)中加入同样的索引，把标记放在原有权威章节两端。

**`.aiwb/project-context.json`**

```json
{
  "version": 1,
  "lazyPolicy": "complete",
  "knowledgeSources": [{
    "ref": "routes.md",
    "load": "on-demand",
    "entries": [{
      "id": "auth",
      "topic": "identity",
      "dimension": "SECURITY",
      "when": "Adding a route",
      "entrypoints": ["public", "partner"]
    }]
  }]
}
```

**`routes.md`**

```markdown
<!-- knowledge auth confirmed -->
### Conclusion
The gateway checks identity. Check resource ownership separately.
### Scope
Public and partner routes through the gateway.
### Preconditions
{"environment":"test","gateway":"enabled"}
### Evidence
routes.py
### Invalidation
Recheck after routing changes.
### Exceptions
Direct connections bypass the gateway.
Async consumers must check identity themselves.
<!-- /knowledge auth -->
```

**发现、补读和判定**

```sh
tool=tools/environment/project_knowledge.py
index=$(python3 -B "$tool" discover --repo "$repo" --project garden --dimension SECURITY)
printf '%s\n' "$index"
rev=$(printf '%s' "$index" | python3 -c 'import json,sys; print(json.load(sys.stdin)["items"][0]["revision"])')
python3 -B "$tool" read --repo "$repo" --project garden --source routes.md --id auth --revision "$rev"
```

样例只有一项。多项时按 `source` 和 `id` 选取。先核对 `read` 的 `status=ok`、`complete=true` 和 `content` 全文。这里公共入口仍需检查资源归属。仅在当前入口已核实网关前提时传入下面的观测值。

```sh
python3 -B "$tool" check --repo "$repo" --project garden --source routes.md --id auth \
  --revision "$rev" --entrypoint public --environment test --evidence '{"gateway":"enabled"}'
```

成功输出的关键字段为 `{"status":"ok","state":"confirmed","applicability":"match","reusable":true}`。省略 `--evidence` 得到 `unverified`，把入口改为 `async` 得到 `not_applicable`。两次的 `state` 都是 `confirmed`，`reusable` 都是 `false`。

用下列命令模拟预算不足，预期退出 1，返回 `{"status":"incomplete","complete":false,"missing":["byte_budget"],"review":"routes.md#auth"}` 等字段。去掉预算限制后重新读取。修改末尾例外后传旧的 `$rev` 给 `read` 或 `check` 会得到 `revision_changed`、当前 `revision` 和重读位置。

```sh
python3 -B "$tool" read --repo "$repo" --project garden --source routes.md --id auth --max-bytes 100
```

## KnowledgeProvider 约定

- **discover** 可按 `--dimension`（PRODUCT、DESIGN、SECURITY）和 `--entrypoint` 取交集。仅打开匹配的声明来源以计算修订，返回短索引 `items`、未找到可定位条目的维度 `unknown` 和逐项 `errors`。同一项目内每个 `topic` 只有一个权威条目。不同来源可用相同 ID。旧声明只有 `ref` 和可选的 `load` 时，无过滤查询给出 `id=document` 的文档指针，读取会提示缺少条目声明。原渲染入口继续按需引用，保留 `lazyPolicy=complete` 的完整加载要求。
- **read** 按项目、来源和 ID 精确读取。`revision` 绑定项目、来源、索引项和该条完整 Markdown 块，换行统一为 LF。修改同文件其他条目不影响本条。可选 `--revision` 用于核对预期值。`--max-bytes` 限制可交付的 UTF-8 条目大小，包含边界标记。超限不返回半段正文。一次读取本身不授予复用资格。
- **check** 要求已读修订，重读后分别给出知识状态 `state` 和本次适用性 `applicability`。入口或环境不覆盖时为 `not_applicable`，依赖值变化为 `preconditions_changed`，缺证或观测值为 `unknown` 时为 `unverified`，未决反例为 `conflict`。按 `reason`、`review` 和缺项核实。只可在 `reusable=true` 且实际任务符合正文边界和例外时沿用结论。CLI 只比较提交的观测值，不分析业务代码或授予执行权限。
- **capture** 预留获准草稿箱、发现、初步结论或疑问、依据，后续返回新建或补证的稳定引用和写入结果。**feedback** 预留原条目引用、修订、纠正或反例和依据，后续返回待核事项或旧修订冲突。当前两者只接受选择参数，返回 `unsupported` 和 `written=false`，不保存、不采纳。

### 条目和依据格式

每个条目独占一对如上所示的标记，ID 由字母、数字、点、下划线和连字符组成。状态可为 `confirmed`、`draft`、`expired`、`superseded` 或 `conflict`，后四种只供调查或追溯。块内六个三级标题各出现一次，内容非空。无例外时明确写明。将影响适用性的入口列入 `entrypoints`，环境和须逐项验证的依赖写成 `Preconditions` 中的字符串键值对。每行 `Evidence` 是一条 checkout 根目录相对路径。来源和依据限当前用户拥有的可读普通文件，拒绝绝对路径、上行路径和符号链接。检查依据可读且非空，事实是否仍成立由调用方核实。

### 可见反馈

调用方先按本次权限筛选待核反例，再给 `check` 追加 `--visible-feedback` 并通过标准输入传 JSON 数组。未指定时不读取标准输入或搜寻反馈文件。以下样例中的 `<revision>` 替换为上面读取的完整修订。

```json
[{"project":"garden","source":"routes.md","id":"auth","revision":"<revision>","entrypoint":"public","status":"pending","reason":"Observed a bypass","ref":"draft-7"}]
```

五个定位字段完全一致且状态为 `pending` 时，本次返回 `conflict`、复核原因和反馈引用，正式来源保持原样。`resolved`、其他入口或其他修订不继承冲突。无可见反馈仍要核实依赖。

### 退出码

| 码 | 结果 |
| --- | --- |
| 0 | `ok`、`not_configured`（未接入）或 `no_match`（无匹配）。判断复用时另看 `reusable` |
| 1 | `partial`、`inaccessible`、`not_found`、`incomplete`、`revision_changed`、`invalid_input` 或 `unsupported`。按原引用补读或核对声明，不换来源 |
| 2 | 命令行用法错误，帮助信息写到标准错误 |

运行 `python3 -B tools/environment/tests/test_project_knowledge.py -v` 重放[隔离样例与反例](tests/test_project_knowledge.py)。该套件同时纳入[环境回归](README.md#回归测试)。

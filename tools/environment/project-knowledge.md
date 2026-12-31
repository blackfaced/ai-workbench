# 按需读取项目知识

## 用 aiwb-tools 管理绑定

准备 Git、uv 和 Python 3.9+，即可用 [PyPI 上的 aiwb-tools 1.1.0](https://pypi.org/project/aiwb-tools/1.1.0/) 管理项目知识。无需克隆 AIWB 或安装 `setup-aiwb-context`。以下示例使用 Bash，两种入口任选一种，在同一终端继续操作。

**临时运行**时，用 `uvx` 获取指定版本。清除 uv 缓存后再次运行需要重新获取该版本。

```bash
k=(uvx aiwb-tools@1.1.0 knowledge)
"${k[@]}" --help
```

**持久安装**后，清除 uv 缓存仍可直接运行。按[运行方式](aiwb-tools.md#选择运行方式)设置 `PATH`。已安装 1.1.0 可跳过第一行。若已用 uv 安装旧版，改用 `uv tool install --force aiwb-tools==1.1.0`。

```bash
uv tool install aiwb-tools==1.1.0
k=(aiwb-tools knowledge)
"${k[@]}" --help
```

已有 0.4.0、0.5.0 或 1.0.0 至 1.0.2 的个人或团队绑定时，将 `repo` 设为原工作树的绝对路径。运行 `"${k[@]}" resolve --cwd "$repo"`，确认 `status=ok`，核对项目、来源和绑定修订，再从下文的 `discover` 继续。无需重新登记，已有私人草稿保留。

CLI 卸载、固定入口版本切换和项目配置恢复都不会停用知识。使用本地文件时，改按[本地 wheel 演练](#本地-wheel-演练)设置入口。

### 绑定、读取和核验

将 `repo` 指向有提交的目标 Git 工作树。按[查询样例](#跑通一次查询)准备索引、Markdown 和非空的 `routes.py`，只选一种来源。

- 团队仓将索引和 Markdown 放入当前用户所有的仓外私人目录 `$shared`（绝对路径、权限 0700），依据 `routes.py` 留在目标项目。保持团队文件和 Git 忽略规则原样。
- 个人仓将下例的 `--team "$shared"` 换成 `--personal AGENTS.md`。指引须提到 `.aiwb/project-context.json`，指引、索引及引用的 Markdown 都由 Git 跟踪，随当前分支读取。

```bash
opts=(--cwd "$repo" --project garden --owner alice --team "$shared")
"${k[@]}" plan "${opts[@]}"
# 核对项目、所有者、common_dir、来源和权限。首次登记且计划返回 revision=0 时
"${k[@]}" apply "${opts[@]}" --revision 0
"${k[@]}" resolve --cwd "$repo"
"${k[@]}" discover --cwd "$repo" --dimension SECURITY
```

从 `items` 中选 `source=routes.md`、`id=auth` 的 **条目修订**，将其 `revision` 赋给 `rev`。`plan` 的整数 **登记修订** 只用于变更绑定。省略 `--cwd` 时按当前目录定位。关联工作树共享绑定，独立 clone 和另一台设备须分别登记。

```bash
item=(--cwd "$repo" --source routes.md --id auth --revision "$rev")
"${k[@]}" read "${item[@]}"
# 确认 complete=true，读完正文，并实际核实当前入口的网关条件后
"${k[@]}" check "${item[@]}" --entrypoint public --environment test --evidence '{"gateway":"enabled"}'
```

只在内容完整、已确认、`applicability=match` 且 `reusable=true` 时按适用范围复用。退出码 0 也可能表示未绑定（`not_configured`）、无匹配（`no_match`）或证据不足（`unverified`）。遇到 `revision_changed` 要重新发现并补读。来源失效时按 `review` 核对路径、权限和声明，不自动换源。

### 可选的私人草稿

默认只读。仅在获准写入草稿后，将 `drafts` 设为当前用户拥有的独立仓外目录的绝对路径，权限设为 0700。沿用上面的 `opts` 重新预览。

```bash
opts+=(--drafts "$drafts")
"${k[@]}" plan "${opts[@]}"
```

核对目录和权限，将本次计划的登记修订赋给 `binding_rev`。以下合成示例用 `capture` 保存发现，用 `feedback` 对刚读完的条目提交反例。真实项目中只通过标准输入传入[脱敏摘要](#发现时保存结束时补证)。

```bash
"${k[@]}" apply "${opts[@]}" --revision "$binding_rev"
note='{"finding":"公共路由有例外","conclusion":"需复核入口条件","evidence":"routes.py:1"}'
printf '%s\n' "$note" | "${k[@]}" capture --cwd "$repo" --entrypoint public --event probe-1
printf '%s\n' "$note" | "${k[@]}" feedback "${item[@]}" --entrypoint public --event probe-2
"${k[@]}" check "${item[@]}" --entrypoint public --environment test --evidence '{"gateway":"enabled"}'
```

同一事件按原内容重发返回 `unchanged`。待核反例使该修订返回 `applicability=conflict`、`reusable=false`。拒写时不改投工作树。草稿不会覆盖权威正文，采纳与发布仍需单独授权，`maintain` 仅在完整源码中提供。

### 停用与恢复

```bash
"${k[@]}" disable --cwd "$repo"
"${k[@]}" resolve --cwd "$repo"   # not_configured
# 如需撤销此次停用，将 disable 返回的最新登记 revision 赋给 disabled_rev
"${k[@]}" restore --cwd "$repo" --revision "$disabled_rev"
"${k[@]}" resolve --cwd "$repo"
```

停用会保留来源和草稿。恢复只撤销最近一次本机变更。遇到 `conflict` 时保留现场，核对登记和来源，再重新预览。登记与下方源码命令互通，不会开启客户端自动加载或更改信任。

### 本地 wheel 演练

维护者可按[本地演练](aiwb-tools.md#维护者本地演练)构建 1.2.0 候选 wheel。将 `wheel` 设为已核验的 `aiwb_tools-1.2.0-py3-none-any.whl` 的绝对路径，先按[隔离终端说明](aiwb-tools.md#用本地-wheel-验证离线启动)设置 HOME 和 uv 目录。在该终端中任选一种入口，然后用临时 Git 项目重放[绑定、读取和核验](#绑定读取和核验)。临时运行须保留 wheel 副本。复验从 1.1.0 升级时，先在同一临时 HOME 和工作树用已下载的 1.1.0 wheel 完成绑定。换用 1.2.0 后运行 `"${k[@]}" resolve` 并核对绑定修订，沿用原登记进行读取和核验。

```bash
# 临时运行
k=(uvx --from "$wheel" aiwb-tools knowledge)

# 或持久安装到隔离目录
uv tool install "$wheel"
k=(aiwb-tools knowledge)
```

## 使用源码直接查询

单独核对指定目录时，从 AIWB 根目录用 Python 3.9+ 标准库运行 `tools/environment/project_knowledge.py`。每次选择 `--repo` 指向当前项目根目录。可用 `--project` 传入调用方已核对的稳定项目 ID，省略时使用 checkout 的绝对路径。连续调用应使用同一身份。这里不查注册表、不继承环境变量里的声明，也不推导任何授权。

## 自愿接入项目

在完整 `setup-aiwb` 中选择项目知识，或单独启用。先核对项目、维护者、拟改文件和权限，再用同一固定版本的 [project-knowledge](../../skills/project-knowledge/SKILL.md) 调查并交付初稿。确认依据和维护权后，按[下方格式](#跑通一次查询)准备索引和 Markdown。登记命令只管理本机绑定。

- **个人仓**。将简短指引（如 `AGENTS.md` 中“改路由前按 .aiwb/project-context.json 补读身份条件”）、该索引和它引用的权威章节一起纳入当前分支的 Git 跟踪。登记和查询都从当前 checkout 取文件。`differences` 列出与登记分支当前提交相比有变化的相关路径，分离 HEAD 登记时比较登记提交，基准不可用时为 `null`。另核未提交修改，按分支判断，保留旧分支原文。
- **团队仓**。在仓外私人目录 `$shared` 放 `.aiwb/project-context.json`，各 `ref` 相对该目录。所有关联树下次读取都使用这份正文。`Evidence` 仍相对各自 checkout。保留团队指令、忽略项和现有接入原样。
- **私人目录**。团队来源和两种模式的可选草稿箱 `$drafts` 都须是当前用户拥有的仓外绝对目录，建议权限 0700，拒绝符号链接、关联工作树和 Git 元数据内的位置。草稿箱须独立于权威文件。只读时省略 `--drafts`。登记本身不采集，获准后 `resolve` 返回 `capture_guidance`，由客户端连同当前绑定命令入口提供给 Agent。

### 登记与只读检查

在已审阅的 AIWB 根目录设置 `k=tools/environment/knowledge_binding.py`。下例用维护者确认的稳定项目 ID `garden`，`$repo` 是实际启动目录。个人仓示例使用 Bash 数组，团队仓将数组中的 `--personal AGENTS.md` 换为 `--team "$shared"`。

```bash
k=tools/environment/knowledge_binding.py
options=(--cwd "$repo" --project garden --owner alice --personal AGENTS.md --drafts "$drafts")
python3 -B "$k" plan "${options[@]}"
# 核对 owner、common_dir、source_root、sources、access、drafts 和 record，首次登记 revision 为 0
python3 -B "$k" apply "${options[@]}" --revision 0
python3 -B "$k" resolve --cwd "$repo"
python3 -B "$k" discover --cwd "$repo" --dimension SECURITY
```

从索引取 `revision`，沿用下方 `read` 和 `check` 例子的参数，将工具换为 `"$k"`、将 `--repo "$repo" --project garden` 换为 `--cwd "$repo"`。省略 `--cwd` 时使用进程当前目录。子目录和手工或 IDE 创建的关联树无需再接入。每次按实际 cwd 验证工作树成员关系和本机 Git common-dir 身份。独立 clone、同名仓和其他设备须各自确认并登记，可沿用稳定项目 ID。未登记时仍可按下方显式入口读本仓公开知识。

`resolve` 只读核对来源和引用。`ok` 表示可定位，`not_configured` 表示未启用，`inaccessible` 时根据 `review` 检查路径、权限或声明，回查受影响的依据。只有完整读取和适用性判定支持复用。发现失败不新增启动拒绝。[原生私人配置](project-context-installation.md#inspect-registered-startup) 仍依 ADR 0013 逐工作树准备、核实信任和完整加载。登记不证明客户端实际加载，不改变[执行授权](execution-policy.md)。

### 变更与恢复

换目录或调整访问范围时重新 `plan`，将本次返回的登记 `revision` 传给 `apply --revision`。它与条目的内容修订独立。重复相同设置不另存副本。绑定及历次设置保存在 `~/.local/state/setup-aiwb/knowledge/` 下的 `record`，不复制正文。下例假设首次登记后直接关闭，关闭返回修订 2。

```bash
python3 -B "$k" disable --cwd "$repo"
python3 -B "$k" restore --cwd "$repo" --revision 2
python3 -B "$k" resolve --cwd "$repo"
```

`restore` 只撤销指定的最近一次本机变更。修订过期、记录被手工修改或待恢复位置不可访问时保留现状，核实原因后重试。关闭和恢复均保留知识、私人草稿和其他配置。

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
- **check** 要求已读修订，重读后分别给出知识状态 `state` 和本次适用性 `applicability`。入口或环境不覆盖时为 `not_applicable`，依赖值变化为 `preconditions_changed`，缺证或观测值为 `unknown` 时为 `unverified`，未决反例为 `conflict`。按 `reason`、`review` 和缺项核实。只可在 `reusable=true` 且实际任务符合正文边界和例外时沿用结论。截断时将同一 `--max-bytes` 传给 `check`，补读完整条目再判定。发现合同与实际行为矛盾时加 `--conflict "ADR.md:7 与当前路径不符"`，保留双方依据并针对性核实。SECURITY 只声明环境时返回 `unverified`，须补充保障依赖。安全、权限和数据正确性每次核实当前入口、身份与保障覆盖，运行时事实另核目标环境现状。CLI 只比较提交的观测值，不分析业务代码或授予执行权限。
- **capture** 在已登记的私人草稿箱记录新发现。**feedback** 关联已读条目和修订，记录待核的纠正或反例。两者可通过 [`aiwb-tools knowledge`](#可选的私人草稿) 或源码入口 `knowledge_binding.py` 调用。显式目录读取器 `project_knowledge.py` 没有草稿授权，写操作仍返回 `unsupported`。

### 发现时保存，结束时补证

客户端根据 `capture_guidance` 判断是否有复用价值，跳过一次性改字。已批准的目录内无需逐条确认。只在标准输入传三个非空单行字符串，每项最多 512 字符。用脱敏摘要和依据位置，排除凭据、会话原文和日志。工具只拦截部分常见敏感格式，提交前仍须自行核对。

下例沿用上面已登记的合成项目、`routes.md` 和 `read` 确认过的条目修订 `$rev`。在真实项目中，只有观察到相应事实时才执行。

```sh
printf '%s\n' '{"finding":"公共路由共用错误映射","conclusion":"只传递业务原因","evidence":"用户确认"}' |
  python3 -B "$k" capture --cwd "$repo" --entrypoint public
printf '%s\n' '{"finding":"公共路由共用错误映射","conclusion":"只传递业务原因","evidence":"routes.py:12"}' |
  python3 -B "$k" capture --cwd "$repo" --entrypoint public
printf '%s\n' '{"finding":"公共路由可绕过网关","conclusion":"核实挂载顺序","evidence":"routes.py:7"}' |
  python3 -B "$k" feedback --cwd "$repo" --entrypoint public --source routes.md --id auth --revision "$rev"
python3 -B "$k" check --cwd "$repo" --entrypoint public --source routes.md --id auth --revision "$rev" \
  --environment test --evidence '{"gateway":"enabled"}'
```

前两次分别返回 `created` 和 `supplemented`，`ref` 指向同一份私人 Markdown。文件保留项目、入口、状态、带时间的观察和可选事件 ID。已知引用时传 `--ref`，改写发现措辞也能补到原条目。否则按项目、入口、操作和折叠空白后的发现精确匹配，反馈还须匹配来源、条目和修订。独立任务中同样的纠正再次发生时，用 `--event` 区分每次观察。重复投递沿用同一个 ID 和相同内容，补充新依据用新的 ID 或省略。相同 ID 内容冲突时先核实。

结束前查漏补证。按 `notify` 简报新增、实质补证或失败。原样重放返回 `unchanged`、`written=false`、`notify=false`。无写权时只展示候选，失败明确说明未保存，保留原位置。反馈的入口须属于已读条目，修订变化时先重读。上例最后一次检查会要求复核，正式条目保持原样。采纳、订正正式来源及发布另需对应授权。

### 整理草稿

手动整理与已有定时任务都从同一固定的完整 AIWB checkout 运行下列命令。精简启动安装只负责发现与读写草稿。整理沿用实际 checkout 的绑定，不注册调度器。每批明确选择一个已登记的项目和来源。用 `resolve` 对照 `project`、`owner`、`source_root`、`drafts` 和 `binding_revision`。只整理已声明且能完整读取的条目，新事项由维护者先确认索引和正式草案位置。

1. 用采集回执的 `ref` 找到私人草稿，核对所有观察和 `draft_revision`（文件字节的 SHA-256）。用 `read` 核对权威条目的 `revision` 和完整内容。反例的来源、入口、ID 和修订须与原反馈一致。
2. 独立复核本次依据。按 `basis` 传 `verified`（`evidence` 为 checkout 内非空文件的相对路径，可附行号）、`decision`（明确决定的脱敏说明）或 `inference`（待确认）。调用者负责核实内容和行号。存在合同偏差时传 `conflict` 写明待核位置，保留现状。
3. 采集权仅允许保存草稿。获得本批维护权才加 `--adopt`，修改个人仓跟踪来源还须有发布权并加 `--publish`。这两个参数记录调用者对本次授权的确认，不能从候选内容推导。命令只更新本地文件，不提交或推送。团队模式仍只写获准的仓外位置。

沿用上方已登记的团队样例和反馈。核实反例不成立时，设置 `binding` 为登记修订、`ref` 和 `draft_rev` 为该次反馈回执的 `ref` 和 `draft_revision`，`rev` 为条目修订。下例按合成依据第一行复核。

```sh
python3 -B "$k" maintain --cwd "$repo" --project garden --binding-revision "$binding" \
  --source routes.md --adopt <<JSON
[{"ref":"$ref","draft_revision":"$draft_rev","id":"auth","revision":"$rev",
  "entrypoint":"public","action":"retain","basis":"verified","evidence":"routes.py:1"}]
JSON
```

- `retain` 仅解除本条反馈，其他反例继续生效。停用时改为 `expire`。采纳或订正时用 `adopt` 并在同一项加 `content`，结构与 `read.content` 相同，填写经审阅的全部六节。私人观察不会自动写进正式来源。
- 同批竞争修改同一修订会报冲突。订正或停用会影响该条目的所有入口。如有其他未决反例，先逐一核对。确需一起处理时，在一项中加 `"reviewed":{"<其他反馈 ref>":"<其 draft_revision>"}` 列全同修订其余未决反馈。修订变化后，旧反馈只供追溯。仍适用于新修订的证据须重新核验并关联。
- 逐项核对 `items` 的 `status`、`previous_revision`、`revision`、`reason` 与 `review`。结果为 `adopted`、`retained`、`expired`、`pending`（未确认）或静默的 `unchanged`。原草稿的 `review` 保留旧块、依据与修订关系。正式写入前先在私人草稿保存复核记录。中断时检查两处内容，原样重放可继续未完成的写入。修订不符先重读，不能替换预期值强行重试。文件锁和覆盖前摘要核对仍无法排除外部编辑器在最后检查与替换间的竞态。
- 只按 `notify` 简报变更或失败。批内各项独立，`partial` 时先看已写结果。用新修订重新 `read` 和 `check`，确认当前入口、例外和剩余保障。知识更新不改变执行授权。

### 条目和依据格式

每个条目独占一对如上所示的标记，ID 由字母、数字、点、下划线和连字符组成。状态可为 `confirmed`、`draft`、`expired`、`superseded` 或 `conflict`，后四种只供调查或追溯。块内六个三级标题各出现一次，内容非空。无例外时明确写明。将影响适用性的入口列入 `entrypoints`，环境和须逐项验证的依赖写成 `Preconditions` 中的字符串键值对。每行 `Evidence` 是一条 checkout 根目录相对路径。来源和依据限当前用户拥有的可读普通文件，拒绝绝对路径、上行路径和符号链接。检查依据可读且非空，事实是否仍成立由调用方核实。

### 可见反馈

`knowledge_binding.py check` 自动从本次获准的草稿箱读取同范围、同修订的未决反馈。匹配文件不可核实时返回 `unverified`，须检查目录或文件。未登记草稿箱时不搜索文件。显式目录读取器不访问私人草稿箱。

两个入口都可另加 `--visible-feedback`，由调用方先按本次权限筛选，再通过标准输入传 JSON 数组。未指定时不读取标准输入。以下样例中的 `<revision>` 替换为上面读取的完整修订。

```json
[{"project":"garden","source":"routes.md","id":"auth","revision":"<revision>","entrypoint":"public","status":"pending","reason":"Observed a bypass","ref":"draft-7"}]
```

五个定位字段完全一致且状态为 `pending` 时，本次返回 `conflict`、复核原因和反馈引用，正式来源保持原样。`resolved`、其他入口或其他修订不继承冲突。无可见反馈仍要核实依赖。

### 退出码

| 码 | 结果 |
| --- | --- |
| 0 | `ok`、`not_configured`（未接入）或 `no_match`（无匹配）。草稿操作返回 `created`、`supplemented` 或 `unchanged`。判断复用时另看 `reusable` |
| 1 | `partial`、`inaccessible`、`not_found`、`incomplete`、`revision_changed`、`invalid_input`、`denied`、`conflict` 或 `unsupported`。按原引用补读或核对声明，不换来源 |
| 2 | 命令行用法错误，帮助信息写到标准错误 |

运行 `python3 -B tools/environment/tests/test_project_knowledge.py -v` 重放[隔离样例与反例](tests/test_project_knowledge.py)。用 `python3 -B tools/environment/tests/test_knowledge_capture.py -v` 检查隔离规则客户端的中断恢复、授权和反例复核。真实客户端的触发行为须另验。用 `python3 -B tools/environment/tests/test_knowledge_maintenance.py -v` 复验整理、并发修订与跨会话复用。以上测试均纳入[环境回归](README.md#回归测试)。

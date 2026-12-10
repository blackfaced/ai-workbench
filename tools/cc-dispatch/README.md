# cc-dispatch

派发 Claude Code 会话到其他目录，并在会话之间传递任务和结果。

## 它解决什么

`claude --bg` 的 worker 由常驻 daemon 拉起。daemon 在首次启动时继承启动它的那个
进程的环境变量，之后所有 worker 复用同一份。如果 daemon 是从一个把
`ANTHROPIC_BASE_URL` 指向本地转发代理的 shell 里启动的：

1. 该代理端口随原进程退出而失效；
2. daemon 仍把已死地址传给每一个新 worker；
3. worker 表现为 `Connection refused (ECONNREFUSED)` 无限重试，零输出。

任何「本地中转代理 + daemon 复用」的组合都会中招，与具体客户端无关。因此派发时
必须显式给出长期可达的 provider 配置，而不是继承。

第二个风险是续跑跑错仓。把 A 仓的会话在 B 仓目录 `--resume`，CLI 不报错，会话会
静默在 B 仓里运行——它仍以为自己属于 A 仓。本工具在续跑前核验 session 归属目录。

## 固定版本本机安装

安装 owner 为 AIWB，复用环境 installer 的本地所有权记录、原子写入和锁。
本入口只安装工具与用户明确选择的 Claude user-global Skill；不会改其他 harness、
项目上下文、信任或权限设置。这是本机跨仓工具的显式全局选择，不改变其他 Skill 的
项目级激活默认值。

先让待安装源码成为一个本地固定 commit，再把完整 40 位 SHA 填入命令；未提交修改
不会进入安装包。不需要 push。默认 plan，只读；显式 apply 才安装。

```bash
SOURCE=/absolute/path/to/ai-workbench
COMMIT='<full-40-character-commit-sha>'
python3 -I "$SOURCE/tools/environment/install_cc_dispatch.py" --source "$SOURCE" --commit "$COMMIT"
python3 -I "$SOURCE/tools/environment/install_cc_dispatch.py" apply --source "$SOURCE" --commit "$COMMIT"
python3 -I "$SOURCE/tools/environment/install_cc_dispatch.py" check --source "$SOURCE" --commit "$COMMIT"
```

source 必须是已有本地 Git 仓；只读固定对象，禁用 lazy fetch，不 clone/fetch、不跟随
`main`。导出固定白名单：工具入口、实现、README、配置示例、Skill 与 Apache-2.0 LICENSE。
每个文件保留 Git 模式并记录 SHA-256；不复制工作树内容或 gitignored 配置。

release 在 `~/.local/share/cc-dispatch/releases/<commit>/`；全局 wrapper
`~/.local/bin/cc-dispatch` 指向该 release，Skill 通过 `~/.claude/skills/cc-dispatch`
发现。将 `~/.local/bin` 放在 PATH 后可在任意 cwd 使用。wrapper 每次运行先校验
release 的文件集、SHA、模式、manifest 和符号链接边界；漂移直接拒绝。
installer 的 `check` 只校验安装身份，不读取 provider 配置或启动会话。
已有非本 owner 的入口/Skill 或用户编辑会阻止接管；先由用户处理冲突，不强制覆盖。
激活绑定观察时的 wrapper 摘要、Skill 链接目标与安装记录；写入 / unlink 前复验。
失败时仅补偿仍匹配本次写入的值，保留外来修改；这不是跨文件原子事务。POSIX 下
非协作编辑仍可能落在最后一次比较与 rename / unlink 之间，无法保证消除该窗口。
升级保留旧 release 和 `previous-installation.json`；可用旧 SHA 显式 apply 恢复，
前提是当前受管内容未漂移。源码仓仍须保有被选版本的本地对象。

## 配置

代码里不写死任何地址。查找顺序：

1. `$CC_DISPATCH_CONFIG`
2. `<repo>/tools/cc-dispatch/config.json`（本机，已 gitignore）
3. `~/.claude/dispatch/config.json`

全局安装仅从 `$CC_DISPATCH_CONFIG` 或 `~/.claude/dispatch/config.json` 读取凭据；
release 不含本机配置。仓内开发仍保留上述查找顺序。

```bash
mkdir -p ~/.claude/dispatch
# 在 ~/.claude/dispatch/config.json 配置自己的 provider；参考 config.example.json
```

`auth_token` 可以直接写，也可以用 `auth_token_env` 指向一个环境变量名，避免明文落盘。
`base_url` 默认拒绝指向本机端口（避免临时转发代理随宿主进程退出而失效）；如果指向的是
**常驻本机桥接守护进程**（例如固定端口的 launchd/systemd 本地 bridge），可在该 provider
下显式声明 `"allow_loopback": true`。

如果 `~/.claude/settings.json` 里配置了 `env.ANTHROPIC_*` 或 `modelPicker`，它们会覆盖
进程环境变量。此时可在 provider 下设置 `"override_settings": true`（及可选 `env`、
`settings` 块，或指向现成文件的 `settings_file`）：`cc-dispatch` 会按选中模型生成权限
`0600` 的持久化覆盖文件并通过 `--settings <path>` 传入，既稳定覆盖默认网关/模型与模型
选择器、避免多会话互相踩配置，又不把凭据暴露在命令行参数或 daemon roster 中。

如果某个网关上的高优先级模型容易排队超时，可在 provider 下配置 `"model_priority":
["model-1", "model-2", ...]` 与 `"model_probe_timeout_seconds": 8`：`start` / `resume`
启动前按优先级发极小探活请求，自动选用第一个快速返回的模型，跳过排队或限流模型；需要
强制指定模型时传 `--model <id>` 即可跳过探活，`cc-dispatch check --probe` 可直接验证
当前各候选模型的响应情况。

## 用法

```bash
# 检查配置，不启动任何会话（加 --probe 可实测 model_priority 队列）
cc-dispatch check
cc-dispatch check --probe

# 核对既有会话的权限档和接收端目录
cc-dispatch preflight /path/to/worktree --from <sender-id> --to <receiver-id>

# 新建后台会话并立刻开始
cc-dispatch start <目录> <名字> <任务>

# 续跑已有会话（默认 -p 单轮同步；加 --bg 继续作为后台会话）
cc-dispatch resume <session-id> <目录> <任务>
cc-dispatch resume --bg <session-id> <目录> <任务>

# 列出后台会话：id / 状态 / 名字 / 目录
cc-dispatch list

# 使用配置里另一个 provider
cc-dispatch --provider alt start <目录> <名字> <任务>

# 调整后台会话的权限模式与目录写白名单（写在子命令前后均可）
cc-dispatch start --workspace-write <目录> <名字> <任务>
cc-dispatch start --read-only <目录> <名字> <任务>
cc-dispatch start --permission-mode bypassPermissions <目录> <名字> <任务>
cc-dispatch resume --bg --workspace-write <session-id> <目录> <任务>
```

`start` 返回短 id，会话随即出现在 `claude agents` 里。复用已有会话时，先用客户端原生
列表核验地址，再用 `preflight` 核对权限档和目标 worktree，随后走原生消息工具。
`resume` 会自动提示最近记录的目录和权限档差异，并继续执行原有的目录归属检查。

### 检查会话与消息

`preflight` 只读取本机 Claude Code 的会话记录。会话 ID 支持完整 UUID 或唯一的
6–8 位前缀。命令显示双方最近落盘的权限模式和工作目录，并核对接收端 cwd 是否等于
指定的 worktree 目录。会话登记目录不同时也会列出。权限档无法从记录确定时显示未知。
差异和缺失信息只作诊断提示，派发沿用原生目标与现有授权。
在 Claude Code 的 Bash 工具里，发送端默认取当前会话 ID。终端可用 `--from` 指定发送端。
用 `--to` 指定接收端的实际会话 ID，也可用 `--to-name` 按唯一的本机登记名称查找。

查询消息时，追加 `--message-id <msg_id>`，使用发送端 `SendMessage` 返回的
完整消息 ID。已入箱表示收到入箱回执，已读仍待确认。后续回执可更新为待审批、
已过期、已批准投递或已拒绝。待审批、已过期、已拒绝时结束本次回复等待，保留回执并把重发
交给用户决定。请从指定接收端对应的发送回执取 ID，命令按发送端与消息 ID 查询。

## 权限模式与硬护栏

后台会话没有终端，遇到权限确认弹窗时**没有人能按键**，会话会停在 `waiting` 直到
被杀掉。权限优先级为：**命令行 `--permission-mode` > 配置文件 `permission_mode` >
内置兜底 `dontAsk`**。

| 模式 | 行为 | 适用 |
| --- | --- | --- |
| `dontAsk`（内置兜底） | 仅放行 allow-list 与 Hook 认可的动作；其余**直接拒绝**而不是卡住 | 只读调研 / review |
| `dontAsk` + `workspace_write: true`（推荐） | 保持在 `prompting` 档（与 `acceptEdits` router 同档，**跨会话消息自动送达无弹窗**）；仅放行目标目录内 `Write`/`Edit` + allow-list/Hook 认可的开发测试命令，并自动挂载 `--disallowedTools` 硬护栏 | 隔离 worktree 里的日常开发与多轮协作 |
| `bypassPermissions`（配硬护栏） | 常规读写、编辑、本地测试全放行，强制挂载 `--disallowedTools` 锁死高危不可逆命令；因处于 `bypass` 档，与 `acceptEdits` router 通信会被 Claude Code 暂挂待人确认 | 需要完全不卡陌生命令的独立无人值守任务 |
| `acceptEdits` | 文件编辑自动接受，未白名单的 Bash 仍会弹窗卡在 `waiting` | 仅适合随时准备 `claude attach` 的场景 |
| `plan` | 只读规划 | 先出方案再决定 |

**目录写白名单与硬护栏机制**：

- 推荐在 `~/.claude/dispatch/config.json` 中使用 `"permission_mode": "dontAsk"` 搭配
  `"workspace_write": true`：
  - `cc-dispatch` 自动为目标工作目录注入路径限定的 `--allowedTools`
    （`Write(//<target-dir>/**)`、`Edit(//<target-dir>/**)`），目标目录之外的文件写入
    仍会被 `dontAsk` 拒绝；
  - 同时自动挂载内置的 `--disallowedTools` 硬护栏（覆盖 `git push` / `git -C|-c ... push`、
    `git reset --hard`、`git clean`、`git branch -D`、`rm -rf` / `rm -fr`、`gh pr merge`、
    `kubectl delete`、`terraform apply|destroy`），即使本机 Hook 放行普通 `git push`，
    后台会话也会被 CLI 级护栏硬拒绝；
  - 需要纯只读调研/评审时，用 `cc-dispatch start --read-only <目录> <名字> <任务>` 强制
    关闭目录写入（仍保持 `dontAsk` 与硬护栏）；方案敲定后再用
    `cc-dispatch resume --bg --workspace-write <id> <目录> <任务>` 切入实现阶段。
- 如选用 `"permission_mode": "bypassPermissions"`，工具同样强制挂载上述内置护栏并拒绝
  空护栏配置。
- 可选配置项：
  - `"workspace_write": true` — 在 `dontAsk` 下默认放行目标工作目录内 `Write`/`Edit` 并开启硬护栏；
  - `"allowed_tools"` / `"extra_allowed_tools": [...]` — 在非 bypass 模式下追加 `--allowedTools` 规则；
  - `"extra_disallowed_tools": [...]` — 在内置护栏之外追加本机/项目特定的禁用规则；
  - `"disallowed_tools": [...]` — 显式替换默认护栏（`bypassPermissions` 下不允许为空）；
  - `"guardrails": true` — 在未开启 `workspace_write` / `bypassPermissions` 时也显式启用默认硬护栏；
  - `"allow_dangerously_skip_permissions": true` — 非 bypass 模式下允许 `claude attach` 后通过 `Shift+Tab` 切入 bypass。
- 命令行可用 `--workspace-write` / `--no-workspace-write` / `--read-only` /
  `--allowed-tool <rule>` / `--disallowed-tool <rule>` 做单次覆盖；`cc-dispatch check`
  会打印当前生效的 `permission`、`workspace` 与 `guardrails` 条数。
- **跨会话消息注意**：Claude Code 按权限大类（`prompting` vs `bypass`）校验跨会话入站
  消息。`dontAsk`（含 `workspace_write`）与 `acceptEdits` 同属 `prompting` 档，双向消息
  自动送达；若一方使用 `bypassPermissions` 而另一方在 `prompting` 档，Claude Code 会
  暂挂跨会话消息待人确认（默认 5 分钟超时过期）。

只有用户在本地配置里主动启用，或当轮直接批准其他权限模式时才改变授权；派发消息不扩写授权。

## 边界

- **工具寻址与目标能力分开核验**。已测 `cli` 交互 / 后台样本可收发；已测 `sdk-ts`
  嵌入样本未收到消息且 transcript 不在本工具读取的 CLI 路径下，不能由本工具恢复。
  这不代表所有 `sdk-ts` 目标；`entrypoint` 仅作线索。本工具依赖 CLI transcript 与后台
  短 id，已测交互列表条目缺少该 id 是工具限制，不是原生路由禁令。逐目标核验原生
  地址、实际 cwd、版本和入站能力，分别取得送达、处理与匹配回报；发送 ACK 不算完成。
  交互权限弹窗由人处理。
- **创建/恢复与消息是两种操作**。未显式选择其他流程时，跨仓创建/恢复默认用本工具；
  已核验 live peer 地址与 cwd 后，后续消息可走原生工具。用户选择其他 harness 或指定
  Claude 原生通信 / 原生 resume 时沿用所选流程，缺少本工具不阻挡显式选择；
  同仓 subagent 和简单只读工作不需派发。授权边界见 [Skill](../../skills/cc-dispatch/SKILL.md#授权边界)。
- **运行中的 worker 不能 resume**。用 `claude attach <id>` 进入现有终端，或等它退出后续跑。
- **未信任目录不能起 worker**。`claude --bg` 会直接拒绝；`resume` 走 `-p` 模式，
  跳过信任弹窗可以跑。
- **会话名不能含 `/` 或空白**。名字是跨会话消息的寻址键，带分隔符会难以定位。
- **`resume` 也校验目录存在**。目录不存在时报"目录不存在"，不会把 cwd 错误误报成
  找不到可执行文件。
- **worker 无响应时**先看 `claude logs <id>`。出现 `Connection refused` 时，用本工具
  派发可避免继承失效的转发配置。若状态是 `waiting`，先确认等待的是工具审批还是消息送达。
  工具审批交给目标会话中的用户处理，消息送达按[回执](#检查会话与消息)处理。

## 测试

```bash
python3 tools/cc-dispatch/test_cc_dispatch.py
python3 tools/cc-dispatch/test_install_cc_dispatch.py
python3 tools/environment/tests/regression.py
```

只依赖标准库，兼容 Python 3.9；在临时目录里跑，不碰真机配置，不联网。

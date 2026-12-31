# tools/environment — 个人开发环境的安装 / 更新 / 检查入口

安装不熟悉的脚本或 MCP 服务前，可用[简短检查清单](pre-install-review.md)核对来源、权限、安装归属和回滚。

一份实现（`env.py`，只用标准库、Python 3.9 兼容）+ 一个薄壳（`bootstrap.sh`，只负责在新机器上找到
`python3` 并转发参数）。设计依据见 [`decisions/0009-reproducible-development-environments.md`](../../decisions/0009-reproducible-development-environments.md)。

## Skill installation scope

无需克隆 AIWB。用 `uvx aiwb-tools@1.1.0 skills list` 查看可用的 Skill，或用 `uv tool install aiwb-tools==1.1.0` 从 [PyPI](https://pypi.org/project/aiwb-tools/1.1.0/) 持久安装 CLI。首次使用请看[安装和撤销](aiwb-tools.md#安装和撤销)。

已有 0.x 或 1.0.x 安装时，先按[版本对照表](aiwb-tools.md#1x-cli-兼容约定)选择迁移和回滚步骤。切换 CLI 不会自动迁移资源。升级或回滚 Skill 的预览若返回 `plan_id`，请[核对差异并用 `--accept-plan` 确认](aiwb-tools.md#有文件映射或依赖变化时)。

用户级引导入口由 [setup-aiwb 0.2.2](https://pypi.org/project/setup-aiwb/0.2.2/) 单独提供。按[全局安装说明](../../skills/README.md#global-setup-for-new-projects)预览和检查，已有 0.2.1 时按[升级和回滚说明](../../skills/README.md#upgrade-from-021-or-roll-back)操作。

要按项目声明配置 Codex 和 Trae，请单独[安装项目上下文固定入口](aiwb-tools.md#项目上下文)。安装后，即使清除 uv 缓存，也能通过 `~/.local/bin/setup-aiwb-context` 离线预览、应用、检查和恢复项目配置。

用 `uvx aiwb-tools@1.1.0 env --help` 查看[外部 Profile 维护与恢复](aiwb-tools.md#用外部-profile-维护既有机器)命令。无需 Git 仓库或固定入口。用 `--profile-file` 指定本机 JSON 的绝对路径，用 `--only` 选择配置块或要检查的工具。此入口支持下方源码 Profile 的声明式子集。自定义过 `PYTHONPATH` 时，先核对[模块搜索路径](aiwb-tools.md#选择运行方式)。

Before asking for credentials or identifiers, use the opt-in
[managed configuration preflight](managed-preflight.md) in the actual task environment.
It reports only selected field presence and question/recovery decisions; it does
not authenticate, install anything or prove native session loading.

真实调用可单独启用[项目执行授权](execution-policy.md)，按当前工作树查询范围、有效期和限制。普通本地测试与 Mock 沿用原权限。

For client loading and worktree verification, use the [Kimi and MiniMax validation procedure](harness-validation.md). Active follow-up status lives in [issue #153](https://github.com/blackfaced/ai-workbench/issues/153).

新 Skill 默认按[项目激活策略](../../skills/README.md#installation-policy)接入：AIWB 维护可复用正文、资源和固定来源版本；项目所有者可以直接准备项目包，也可以使用已有工作区管理器，后者不是前置依赖。`setup-aiwb` 的[独立准备与只读校验](../../skills/setup-aiwb/references/matt-project-baseline.md)不依赖管理器登记。本工具不新增项目激活管理器。

**项目包预览与核验**使用显式的 `env.py plan/check --project <Git 根目录> --revision <完整 SHA> --profile NAME --only ID`。[命令与准备步骤](../../skills/README.md#preview-and-check-a-fixed-project-package)适用于 Profile 中有 shared 映射的第一方 Skill。两条命令只读，按固定提交核对项目包和已知 Codex 目录的同名副本。仅[两个 setup 入口](../../skills/README.md#global-setup-for-new-projects)允许在项目对应入口缺失时复用已验证的用户共享包，按 `scope` 区分。客户端可见性由新会话单独核验。

**全局维护**继续使用现有 Profile。未过滤的 `bootstrap.sh --apply` 会安装 Profile 的 Skill。只维护指定工具或配置时，用 `env.py plan/apply/check --only ID` 选择组件。已有安装记录和受保护备份继续由 `restore` 处理。

维护者可按正式 wheel 的摘要复验 [aiwb-tools 1.1.0](aiwb-tools.md#复验-pypi-110) 和 [setup-aiwb 0.2.2](setup-aiwb-release.md#只复验正式版本)。

在临时 HOME 中可单独演练本地构建的 [aiwb-tools 1.2.0 候选 wheel](aiwb-tools.md#维护者本地演练) 和 [setup-aiwb 0.2.2](setup-aiwb-release.md#本地演练不上传)。使用本地 wheel 分别验证[从 1.1.0 迁移 Skill、增选和撤销 `reflect-bug` 或 `review-lessons`](aiwb-tools.md#用候选包迁移和回滚-skill)和[从 0.2.1 升级全局入口](../../skills/README.md#test-an-upgrade-and-rollback-with-the-local-022-wheel)。

## 按需读取项目知识

用 `uvx aiwb-tools@1.1.0 knowledge --help` 查看命令，或在持久安装后运行 `aiwb-tools knowledge --help`。按[项目知识指南](project-knowledge.md#用-aiwb-tools-管理绑定)绑定、读取、核验、停用和恢复知识，无需安装固定入口。绑定默认只读，写入私人草稿需单独授权。已有 AIWB 源码时，也可用 [project_knowledge.py](project-knowledge.md#使用源码直接查询) 直接查询指定目录。

## cc-dispatch 固定版本入口

需要本机跨仓 Claude 创建/恢复工具时，使用独立 `install_cc_dispatch.py` 的默认 plan、
显式 apply 和只读 check；固定本地 Git SHA、全局 wrapper/Skill 与凭据外置边界见
[工具安装说明](../cc-dispatch/README.md#固定版本本机安装)。它不加入 Profile 全量安装，
也不改变其他 harness 或 Skill 的安装 owner。

## 三条命令

```sh
sh tools/environment/bootstrap.sh --profile work-mac            # 预览（默认只读）
sh tools/environment/bootstrap.sh --profile work-mac --apply    # 应用
sh tools/environment/bootstrap.sh --profile work-mac --check    # 检查
```

等价的直接形态（多一个 `restore`）：

```sh
python3 tools/environment/env.py plan    [--profile P] [--only ID ...] [--force]
python3 tools/environment/env.py apply   [--profile P] [--only ID ...] [--force]
python3 tools/environment/env.py check   [--profile P] [--only ID ...]
python3 tools/environment/env.py restore --backup <UTC 时间戳> [--dry-run] [--force]
```

- `--profile` 缺省时先匹配同 OS 的 Profile 主机名；只有一个 Mac Profile 时可自动选它。
  现在同时有 `work-mac` 和 `home-mac`，未登记的 Mac 必须显式选择。Linux 继续按
  `work-linux.json` 的 `hosts` 匹配。判不出来直接报错退出，不猜。
- `--only ID` 把观测与写入都限制在该组件上，用于单项更新。
- `opt_in: true` 组件仅在 `--only` 或其他显式选中组件的 `install_with` 闭包中执行；普通全量操作不会启用。
- `--force` 是**唯一的接管入口**：明知目标「不是本入口装的 / 安装后被改过 / 历史副本内容对不上」，
  仍然覆盖或删除。它不跳过备份，每个被动的文件照样进 manifest，`restore` 能原样撤回；
  `check` 故意**没有** `--force`——它的职责是如实报漂移，不是把漂移说成没事。
- 退出码：有效 `plan` 的观测结果为 0；参数或 Profile 引用无效时在写入前非零失败。`check` 有漂移为 1；`apply` 有「需要人处理」的项为 1 —— 这类项本身不产生
  写入，所以其余可执行的改动照常执行（若相反，`~/.local/bin` 不可见的机器会锁死：修它的受管块
  永远写不进去）。写入仍逐组件受各自的冲突检测约束。
- 三个动词共用同一份 Profile 解析与**同一次 observe**：`plan` 就是关闭写入的 `apply`，`check` 是
  `plan` 加只读断言。所以「预览说会改什么」和「应用真的改了什么」结构上不可能漂移，`apply`
  跑第二次必然无变更。

## 写入前的归属证明（config_block 与 skill 共用一条规则）

任何覆盖动作发生前，先回答一个问题：**现在磁盘上这份，是不是我上次留下的那份？**

- 安装记录里没有它 → 「不是本入口装的」，停手；
- 记录里有但 sha256 对不上 → 「安装之后有人改过」，停手。

两种情况都进 `需要人处理`，`apply` 以 1 收尾且不写。想接管就显式加 `--force`（仍备份）。
这条规则让「更新 Skill 把用户的手工修改冲掉」在结构上不可能发生。

**目标本身是符号链接时另有一条规则**：默认不接管。顺着链接写，改的是链接之外那个文件，而备份只存得下
「链接指向哪」—— `restore` 会一脸无辜地报成功，被改写的那份原内容却已经没了。`--force` 时改为**替换链接
自己**（备份 `kind=symlink`，`restore` 把链接原样接回去），绝不去动它指向的文件。

**祖先目录是符号链接时一律阻断（`--force` 也不接管）**：写入、删除和 `restore` 之前都会检查目标路径及状态/备份目录在 `$HOME` 之内的祖先目录链（即使 `TMPDIR` 指向 `$HOME` 内部也不会提前截断），在判断「已一致」之前即识别越界，并从可信根目录逐级以 `O_NOFOLLOW` 打开父目录描述符完成落盘、建链、删除与临时文件清理，防止穿透到外部目录。

## 受管边界

Profile（`profiles/*.json`）声明以下组件：

| 类型 | 管什么 | 边界 |
| --- | --- | --- |
| `config_block` | 文本配置里 `# ai-workbench:<id> BEGIN/END` 之间的块 | 块外内容不读不改；块内被手工改过就停下报告；`insert_before_re` 命中不到时报错，绝不盲插 |
| `tool` | 一个受管可执行文件的**归属与身份** | 缺失且 Profile 登记了已验证的 `install_cmd` → 装；版本低于 `min_version` 且登记了 `update_cmd` → 更新，装完/更新完**重新探测版本**再判定；`install_via` 表示它由本次计划里的某个 installer 兜底；三者都没有就报「无已验证渠道」，交给人。不做渠道迁移、不承诺降级 |
| `skill` | 第一方 Skill 的完整 `SKILL.md` 真源（YAML 头 + 正文，可带 `files` 附带文件） | `body` 指向完整文件时原样分发、不配置 `frontmatter`；历史分离格式仍支持 `frontmatter` + 正文，双头配置明确报错；`files` 携带客户端专属界面/策略（如将 `clients/openai.yaml` 分发为 `agents/openai.yaml`）；依赖不满足就跳过并说明原因；`stale_copies` 见下 |
| `installer` | 包住一个已存在的安装器 | v1 只有 macOS 的 `brew bundle`，`--no-upgrade`：只保证「装了」，不隐式升级 |
| `claude_confirm` | 一个受管确认脚本和 Claude 设置中的单条 `PreToolUse` hook | 显式选择才安装（支持 `state: "absent"` 清理退役组件）；保留其他 JSON 字段与 hook，拒绝无归属、重复或修改过的同名注册 |

### Claude 命令确认 hook

Claude hook 需要显式安装。先审阅 [hook 说明](../claude-confirm/README.md)，再用通用 `claude-hooks` Profile 安装或检查 Bash hook。

```sh
python3 tools/environment/env.py plan --profile claude-hooks --only claude-confirm
python3 tools/environment/env.py apply --profile claude-hooks --only claude-confirm
python3 tools/environment/env.py check --profile claude-hooks --only claude-confirm
```

Bash hook 对识别出的 Python 测试、文件检查、配置的只读查询和直接脚本文件调用返回 `allow`。它也支持 Git 检查、常规 fetch 和 push、分支和工作树创建，以及 Helm 检查、本地模板渲染和查询。其他调用由 Claude Code 的权限模式、规则和其他 hook 决定。通用 Profile 中的 `claude-mcp-confirm` 已退役（`state: "absent"`）：新安装不再注册 MCP `PreToolUse` hook，已有安装可通过 `--profile claude-hooks --only claude-mcp-confirm`（或默认 `--profile claude-hooks`）在证明归属后安全移除并支持 `restore` 回滚，消息和提及仍由 Claude Code 或其他 hook 处理。

安装会在用户数据目录写入脚本，并向 Claude 用户设置追加受管 hook 组。JSON 会重新排版，其他字段和 hook 保持原值。设置文件无效、存在重复键、目标为符号链接或注册冲突时，安装会报错。备份目录权限为 `0700`，Claude 设置备份为 `0600`。记录 `apply` 输出的备份名，用于预览和执行回滚。

```sh
python3 tools/environment/env.py restore --backup BACKUP_NAME --dry-run
python3 tools/environment/env.py restore --backup BACKUP_NAME
```

回滚会撤销本次对受管 hook 组和脚本的变更，并保留之后新增的其他设置。受管组被修改或重复时，回滚会以非零状态退出，即使用 `--force` 也会保留该组和脚本。用户修改过的脚本默认保留。真实客户端加载与交互效果需在新会话单独验证。

排查 Bash hook 耗时时，用 `AIWB_CLAUDE_CONFIRM_TIMING=1 claude` 启动会话。计时默认关闭。开启后，hook 将进程号、阶段和时间追加到状态目录下的 `ai-workbench/claude-confirm-timing.jsonl`，日志内容限于计时元数据。状态目录由 `XDG_STATE_HOME` 指定，默认是 `~/.local/state`。日志不可写时，hook 继续按正常规则处理调用。

### 既有 Profile 的 Skill 单副本布局（非新项目推荐）

2026-09-07 用 `codex app-server` / `traecli app-server` 的 `skills/list` 实测：两个客户端都把
`~/.agents/skills` 与自家目录**合成同一个可发现集合**。所以「每个客户端各放一份」必然在两边都变成
重名。现在第一方 Skill 只写 `~/.agents/skills` 一份，Claude Code 用符号链接接进去。

`install_with` 显式列出需要一起选择的组件 ID；plan/apply/check 的 `--only` 会递归包含它们，未知引用或循环在执行任何写入前报错。例如 `deliver-spec` 同时安装 `test-design` 和 `self-test-report`，不改变 `depends_on` 仅检查可用性的含义，也不按名称猜依赖。默认全 Profile 同样验证这些引用。

`stale_copies` 负责清掉历史上散落的副本，判定规则是「删掉不丢东西」：

- 是符号链接 → 按链接删，**绝不顺着它 listdir/unlink 到真身**；
- 目录里每个文件都能在受管副本（含本次将要写入的形态）里找到逐字节相同的对应物 → 删（仍逐个备份）；
- 或者安装记录能证明这份就是本入口自己写下、之后没人动过的 → 删（旧 Profile 留下的每客户端副本走这条）；
- 否则整条 block，交给人；确认无所谓再 `--force`。

`check` 另有三项只读检查（不改任何东西）：

1. **hook 重复**：读 Profile `clients` 段声明的配置文件，按 (event, 归一化 command) 报重复。归一化会
   先剔除机器路径元数据（如 `~/.trae/l1/<hash>/`），避免把正常差异误报成漂移。
2. **Skill 发现**：目录级卫生（断链、缺 `SKILL.md`、frontmatter 能否解析、`name` 与目录名是否一致）+
   **按客户端可发现全集判重名**。可发现全集优先走客户端原生接口（`discovery_cmd`，即
   `skills_discovery.py <codex|traecli>` 调 `skills/list`），拿不到才退回 `discovery_dirs` 聚合扫描；
   **原生接口失败会判错，不会静悄悄当通过**。「失败」包含三种：起不来 / 超时 / JSON-RPC error，以及
   **响应成功但 `data[].errors` 非空**——那说明有 Skill 解析失败，这份清单是残缺的，照常输出剩下的等于
   把「少了几项」伪装成「就这几项」，所以整体判失败（退出码 6）并把错误原文报出来。超时用可中断读取
   实现（`select` + 截止时间，默认 45s，`AIWB_DISCOVERY_TIMEOUT` 可调），子进程 terminate → kill → wait
   收干净，服务端一直不出声也不会挂死。
   **去重口径（2026-09-07 用户拍板）**：指向同一真实目标的符号链接别名可以接受，不算重复；同名的独立
   副本**即使内容逐字节相同也继续报冲突**。
   三个概念分开报：安装目录数 / 客户端可发现数 / 本轮实际调用（后者需在客户端里看，本工具不驱动会话）。
3. **用户自定义 PATH 行**：只列出行号与原文。Mac 的 `~/.zshrc` 重复导出 `$HOME/.local/bin` 属用户
   自定义内容，**只报告，不去重、不改写**。

不受管、也不复制正文的东西：

- **codebase-memory 的 SessionStart 提示**：Codex（`~/.codex/config.toml` 内联 echo）与
  Claude（`~/.claude/hooks/cbm-session-reminder` 脚本）有两份不同正文，owner 都是
  **codebase-memory-mcp**。规则来源在它那里，本仓不复制、不改写这两份正文——改了会被它下次安装覆盖，
  也会造出第二真源。本入口只做过语义等价的整理：把 Claude 侧 4 个注册同一条命令的 SessionStart 组
  合并成 1 组（matcher `startup|resume|clear|compact`，与 Codex 侧一致）。
- **项目工作规则**由 `setup-aiwb` 按目标项目建立和验证，团队 `AGENTS.md` 与私有追加配置分别保留归属；
  环境安装器只分发 Skill，不向全局会话注入公司流程。旧全局 AGENTS/L1 hook 的退役与恢复由原分发方
  downstream 负责；项目配置工具消费项目输入而不接管这些全局规则。见 [ADR 0013](../../decisions/0013-project-owned-agent-context.md) 和 [固定版本项目配置入口](project-context-installation.md)。
- **VibeBuddy / Trae CLI / Kimi Code / ChatGPT 桌面应用**自己安装的东西：只记录归属、检测冲突。

## 备份与恢复

备份 manifest 是 **v2**：不再只记「文件的旧内容」，而是逐条记录一次 apply 做了什么。

- 四种条目：`file`（含新建与删除）、`config_block`（记 `begin/end`、`previous_body`、
  `applied_body`、是否为它插过空行）、`symlink`（记 `link_target`）、`json_hook`（只回滚受管 hook 组）。
- 每条都记「安装前长什么样」与「安装后长什么样」，因此 `restore` 能分辨：
  - 安装前不存在 → 删掉它，连同本入口新建的目录一起收干净（首次安装可完整撤销）；
  - 安装前存在 → 还原旧内容，并打印 sha256 对照。
- **块级回滚**：`config_block` 只比对受管块的正文。安装之后你在同一个文件别处新加的行，
  `restore` 一个字都不会动 —— 这也是它不套用整文件 sha 判定的原因。
- **安装后被改过的目标默认跳过**并逐条报告；确认要覆盖再 `restore --force`。
- **安装记录跟着一起回滚**：每条 manifest 记录写入前那一版的 state 条目。首装撤销 → 销号；更新回滚 →
  **恢复上一版记录**。一律销号的话，「装 v1 → 更新 v2 → 回滚 → 再更新」的最后一步会把自己装的东西
  误判成「不是本入口装的」。
- v1 备份不再被本版 `restore` 接受（明确报错，让人手工比对），避免用旧语义猜新形态。
- 安装记录 `~/.ai-workbench/environment/state.json`：受管项 id → `{path, sha256_after_apply,
  version, owner, backup_dir, applied_at}`。**不存会话、令牌、客户端数据库、凭据。**
  被 `restore` 撤掉的组件会从记录里销号，下一次 `plan` 回到「待安装」而不是「被改过」。
- **能保证的是配置回滚**。外部软件能不能降级取决于它自己的安装器，本入口不承诺降级，只在 `check`
  里把版本差异报出来。

## 回归测试

从仓库根目录运行 CI 使用的环境检查：

```sh
python3.11 tools/environment/tests/run_environment_checks.py
```

Python 3.11 执行环境回归、项目上下文渲染与安装边界，以及 Botmux、直连 CLI 和原生 worktree 启动套件。Python 3.9 在同一入口执行环境回归并验证缺少 TOML 解析器的分支。只跑环境回归可用 `python3 tools/environment/tests/regression.py`。CI 还单列步骤运行 `skills/memorynexus-task-entry/tests/test_lookup.py` 与 `test_sync.py`，各平台实际命令见 [Environment Checks](../../.github/workflows/aiwb-harness.yml)。

环境回归包含[离线行为回放](tests/behavior_replay/README.md)。可单独运行正反例和故障注入，或用独立预期检查合成候选记录。

排查失败时记录候选提交、Python 版本、失败用例和退出码。复测单个套件时单列结果，在对应 Issue 中注明完整回归的状态。真实客户端加载与新 worktree 的验证步骤见[客户端验证指南](harness-validation.md)。

全程在临时 HOME（含 `XDG_CONFIG_HOME` / `XDG_DATA_HOME` / `XDG_STATE_HOME`）与临时仓库副本里跑，**不碰真机配置**，只用标准库。用例覆盖：
① 写入前的归属/摘要校验；② restore 的块级回滚、首装完整撤销、安装后改动保护；
③ 按客户端可发现全集判重名（含原生接口失败必须判错）；④ 工具缺失要装、版本低要更新；
⑤ 历史副本清理不许丢东西、`--force` 接管后仍能原样撤回；⑥ 符号链接目标的接管与还原、祖先目录软链越界阻断（含 `apply`/`--force`/`stale_copies`/`config_block`/`restore`）、更新回滚后
安装记录仍认得出自己、原生发现的解析错误要传播、超时要真的超时且不留孤儿进程。
另覆盖多 Mac Profile 的选择、未知主机失败和 Python 3.14 的 UTC 时间兼容性。
任何一条不过即非 0 退出。CI 在 Ubuntu（Python 3.11 / 3.9）与 macOS（Python 3.11）使用同一入口，依赖所选 Python 的标准库。

## 当前能力范围（别把它当成新机搭建入口）

工作 Mac 已验证对应 Profile 的漂移检查、受管 Skill 安装/更新/回滚与客户端发现；家用 Mac mini 已验证 `home-mac` 的漂移检查、Skill 安装、原生发现、真机 `restore --dry-run` 与隔离回归中的实际回滚，不含真机回滚、软件升级、新机首装或模型驱动任务，详见[家用 Mac 验证记录](home-mac-validation.md)。

当前公开 [work-linux.json](profiles/work-linux.json) 仅声明 3 个默认第一方 Skill（`test-design`、`writing-docs`、`self-test-report`）和 1 个显式启用的 `claude-confirm`（`--only claude-confirm`），**不声明 `config_block`、`tool`、包清单、`hook_files` 或客户端原生 `discovery_cmd`**。因此今天在 Linux 机器上运行 `--profile work-linux --apply` 只会处理这 3 个 Skill（不改 `~/.bashrc`，也不安装或更新任何 CLI 工具）；`--check` 只对比这些组件并检查已声明 Skill 目录的结构卫生。

**尚未覆盖完整新机首装与历史 Linux 实机验证边界**：历史上在既有 Linux 开发机上曾验证过 `~/.bashrc` 的 `path-user-local-bin` 受管块、`/usr/bin/gh` 与 `/usr/local/bin/gh` 的双身份断言、`steelman-grill` 依赖跳过、`uv` 分流更新，以及隔离容器内的 `codex`/`uv`/`rg` 首装命令（见 [Linux 首装验证记录](linux-first-install-validation.md)）。受限网络需要先在执行安装命令的 shell 中配置 HTTP(S) 代理，Docker daemon 的代理不会自动传给容器。这些历史验证均未写入当前公开 `work-linux.json`，不等于当前 Profile 已启用，更不等于完整新机 `apply` + `check` 验收。

## 每台机器的差异

| | work-mac | work-linux（当前公开 Profile） |
| --- | --- | --- |
| shell | `/bin/zsh` | `/bin/bash` |
| 配置块 | 无（`~/.local/bin` 已在 PATH） | 当前未登记（不改 `~/.bashrc`） |
| 包清单 | `packages/macos.Brewfile`（node/uv/gh/pipx/python@3.11/fzf/wget） | 无：保留现有系统包与用户态安装 |
| 工具检查与更新 | 11 个工具（含 `codex`、`node`、`uv`、`gh`、`rg`、`claude`、`python3` 等；`uv`/`gh` 走 `brew upgrade`） | 当前未登记工具组件（不做版本/身份断言或自动更新） |
| 默认 Skill | `steelman-grill`（`~/.agents/skills` + `~/.claude/skills` 符号链接）、`test-design`、`writing-docs`、`self-test-report` | `test-design`、`writing-docs`、`self-test-report`（仅写 `~/.agents/skills`；`writing-docs` 缺 `writing-for-agents` 时跳过） |
| 显式 opt-in | `claude-confirm`（`--only claude-confirm`） | `claude-confirm`（`--only claude-confirm`） |
| `check` 范围 | 工具 + Brewfile + Skill + 4 份 hook 去重 + Codex/Trae 原生发现 + `~/.zshrc` PATH 报告 | Skill + 已声明 Skill 目录结构卫生（无 hook 扫描，无原生 `discovery_cmd`） |

Brewfile 只登记实测确认归 Homebrew 所有的 formula。**`ripgrep` 不在里面**（`rg` 归 Trae CLI 安装器），
`jq`（系统 `/usr/bin/jq`）和 `pnpm`（brew node 里的 corepack shim）同理——写进去就是新造一个多渠道冲突。

当 Profile 声明 `tool` 组件时，observe 会在**登录 shell**（`-lc`）与**非交互 shell**（`-c`）两种上下文分别解析并分别报告。
本地的非交互上下文继承调用者环境，**不等于真实 SSH 会话**：排查 Linux 远端 PATH 时的权威证据仍是
`ssh <host> 'command -v codex uv rg'` 与 `ssh <host> 'bash -lc "command -v codex uv rg"'` 同时命中。

## 家用 Mac

显式使用 `--profile home-mac`；不要套用工作 Mac 的 Brewfile 或软件归属。
该 Profile 保留 Homebrew cask Codex、桌面内置 Codex、nvm Node 和 Kimi 自带工具，未登记首装/升级渠道。
`apply` 只管理 Profile 选定的第一方 Skills；`uv` 为可选缺失项。Codex CLI 与桌面原生发现均纳入 `check`。
Kimi ACP Skill 命令发现已纳入自动 `check`；这不代表模型驱动的 Skill 行为验收。

### Kimi native discovery (#94)

The home-mac check invokes `python3 kimi_skills_discovery.py kimi`. It uses [Kimi ACP](https://moonshotai.github.io/kimi-code/en/reference/kimi-acp) initialize/session/new and [available_commands_update](https://agentclientprotocol.com/protocol/v1/slash-commands), preserving the real HOME in an empty temporary cwd. No authenticate, model prompt or tool request is sent. Kimi can write its own session/log metadata; this is a local diagnostic, not a filesystem-only read or Skill execution.

The existing optional binary argument is unchanged. For a command with arguments,
use `python3 kimi_skills_discovery.py -- command arg...`; arguments are passed as
an argv list, without a shell, with `acp` appended. An empty command is rejected.
Isolated fixtures use this form with the running Python interpreter and a
non-executable script, avoiding fresh executable-script cold-start overhead.
Normal fixture checks allow 5 seconds; deliberate timeout cases retain 0.8 seconds
and must show fresh initialization/session requests plus process cleanup.
This does not change the production default deadline or add retries.

Required names come from the selected Skill components, including recursively selected `install_with` companions. Without `--only`, all profile Skills remain required. Native discovery still reads the client's complete catalog, so duplicate detection and protocol failures remain visible even during selective maintenance. Missing required names, configuration/protocol errors, incomplete output and timeout fail without scan fallback or automatic retry. Diagnostics identify the failure stage without raw client errors. The protocol deadline defaults to 45 seconds; AIWB_DISCOVERY_TIMEOUT accepts (0,120] seconds, plus up to about 2 seconds for cleanup. Output is bounded to 4 MiB and the owned process group is reaped.

ACP advertises commands, not source file paths or on-disk uniqueness. Policy: retain and explicitly report third-party skill:README as an allowed extra command, outside first-party Skill acceptance. Directory hygiene still treats the root README as a non-Skill file. These are different observations; do not delete or rewrite upstream content to make the counts equal.

The regression command includes isolated ACP and profile checks. Run `python3 tools/environment/tests/kimi_discovery.py` separately for focused diagnosis; failures retain the first fixture requests/results rather than retrying to green. See [validation evidence](kimi-discovery-validation.md).

# aiwb-tools 项目级 Skill、上下文、知识与环境维护

在 macOS 或 Linux 上准备 uv 和 Python 3.9 及以上版本，即可从 [PyPI](https://pypi.org/project/aiwb-tools/0.5.0/) 使用 `aiwb-tools 0.5.0`。无需克隆 AIWB 或安装 `setup-aiwb`。项目操作还需要 Git。

要用[外部 Profile 维护既有机器](#用外部-profile-维护既有机器)，通过 `env` 选择配置块或检查工具路径。无需 Git 工作树或固定入口。安装 CLI 不会自动应用 Profile。

要绑定、读取或核验[项目知识](project-knowledge.md#用-aiwb-tools-管理绑定)，直接使用 `knowledge` 命令。绑定默认只读，采集发现和反馈反例需要显式授权仓外私人草稿目录。要按项目声明配置 Codex 和 Trae，请单独[安装项目上下文固定入口](#项目上下文)。

安装 CLI 不会自动绑定知识、安装固定入口或迁移已有 Skill。用 0.2.0、0.3.0 或 0.4.0 安装的 Skill 仍由原版本管理，例如 `uvx aiwb-tools@0.4.0 skills check --only test-design`。撤销时使用相同版本的 `skills remove`。

## 选择运行方式

默认情况下，临时和持久入口都不会导入当前目录里的同名脚本。如果 **`PYTHONPATH` 包含当前目录或其他不可信目录**，其中的 `aiwb_tools.py` 可能先于已安装的包加载。`env` 子进程会忽略 `PYTHONPATH`，这项隔离无法保护更早的 CLI 导入步骤。

想只为本次调用清除该变量，可运行 `env -u PYTHONPATH uvx aiwb-tools@0.5.0 env --help`。已持久安装时用 `env -u PYTHONPATH aiwb-tools env --help`。后续命令也可加同一前缀。

用 `uvx` **临时运行**，在任意目录查看版本、可用的 Skill 和命令帮助。

```sh
uvx aiwb-tools@0.5.0 --version
uvx aiwb-tools@0.5.0 skills list
uvx aiwb-tools@0.5.0 knowledge --help
uvx aiwb-tools@0.5.0 env --help
```

如需**持久安装**，确保 uv 的工具目录在 `PATH` 中，再安装固定版本。

```sh
uv tool install aiwb-tools==0.5.0
aiwb-tools --version
aiwb-tools knowledge --help
aiwb-tools env --help
```

确认 `--version` 输出 `aiwb-tools 0.5.0`。安装、替换或卸载 CLI 都不改动项目。下文使用持久入口。临时运行时，将命令开头的 `aiwb-tools` 换成 `uvx aiwb-tools@0.5.0`。在目标 Git 工作树根目录运行以下命令可预览 Skill 安装计划。

```sh
uvx aiwb-tools@0.5.0 skills plan --only test-design
```

从其他目录运行 `skills` 时，可在命令末尾加 `--project <项目根目录>`。每个工作树独立登记，不接受子目录或用户主目录。`knowledge` 使用 `--cwd` 定位工作树，允许从子目录调用。

## 安装和撤销

只使用测试设计时，无需准备其他包。先检查 `plan` 的固定提交、文件摘要、入口、登记路径和冲突。首次安装显示 `missing`。

```sh
aiwb-tools skills plan --only test-design
aiwb-tools skills apply --only test-design
aiwb-tools skills check --only test-design
```

需要组合安装时，重复 `--only` 取并集。显式选择标为 `selected`，随包安装标为 `install-with`。选择 `deliver-spec` 会带入 `test-design` 和 `self-test-report`，后者再带入 `writing-docs`。同一包只写一次。单独选 `self-test-report` 或 `writing-docs` 也需要下述只读依赖。

### 准备只读依赖

先运行 `aiwb-tools skills plan --only deliver-spec --only test-design`。如果 `writing-for-agents` 缺失或树摘要不符，预览会给出固定来源并返回非零，整批安装暂停。已有项目副本请交由原管理方核对。CLI 只读取项目入口并校验固定版本的内容和执行位，不下载、激活、接管或删除该依赖。

项目维护者确认可以引入 [上游 MIT 许可的包](https://github.com/mattpocock/skills/tree/5863806dd4e15c63174bee4e7515a4256792ecfa/skills/productivity/writing-for-agents) 后，可在项目根目录按以下示例准备空槽位。保留上游许可，许可副本放在校验目录之外。若已有同名入口或父目录是链接，先查明归属。

```sh
(
  set -eu
  dest=.agents/skills/writing-for-agents
  for entry in .agents .agents/skills "$dest"; do
    test ! -L "$entry" || exit 1
  done
  test ! -e "$dest"
  rev=5863806dd4e15c63174bee4e7515a4256792ecfa
  path_in_repo=skills/productivity/writing-for-agents
  src="$(mktemp -d)"
  git init -q "$src"
  git -C "$src" fetch --no-tags --depth=1 https://github.com/mattpocock/skills "$rev"
  test "$(git -C "$src" rev-parse "$rev:$path_in_repo")" = ad2925850efb8973a72d2e666f7a975f9a2d4a9b
  git -C "$src" checkout -q --detach "$rev"
  printf '上游源码和许可保留在 %s\n' "$src"
  mkdir -p .agents/skills
  mkdir "$dest"
  cp -R "$src/$path_in_repo/." "$dest/"
)
```

### 组合安装和选择性撤销

```sh
aiwb-tools skills plan --only deliver-spec --only test-design
aiwb-tools skills apply --only deliver-spec --only test-design
aiwb-tools skills check --only deliver-spec --only test-design
aiwb-tools skills remove --only deliver-spec --dry-run
aiwb-tools skills remove --only deliver-spec
aiwb-tools skills check --only test-design
```

这里显式选择了两项，撤销 `deliver-spec` 后保留 `test-design`，同时清理不再需要的受管依赖。若最初只选择了 `deliver-spec`，撤销它会移除全部四项。仍被其他选择依赖的包不能单独移除。只读依赖始终保留。

撤销最后一项前先运行 `aiwb-tools skills remove --only test-design --dry-run`，确认后去掉 `--dry-run`。需要卸载持久 CLI 时再运行 `uv tool uninstall aiwb-tools`。

## 从正式 0.1.0 升级和回滚

在已有 0.1.0 安装的原工作树操作。空项目演练可先用 `uvx aiwb-tools@0.1.0 skills apply --only test-design` 建立基线。普通 `apply` 不迁移旧版。

```sh
uvx aiwb-tools@0.1.0 skills check --only test-design
aiwb-tools skills update --only test-design --dry-run
aiwb-tools skills update --only test-design
aiwb-tools skills check --only test-design
aiwb-tools skills rollback --only test-design --dry-run
aiwb-tools skills rollback --only test-design
uvx aiwb-tools@0.1.0 skills check --only test-design
```

升级前会校验旧版来源、文件身份、摘要和入口，备份原文件与登记信息。备份的 `restore` 字段按参数列出恢复命令。回滚时原样指定升级时全部 `--only` 参数。若升级后又安装了依赖它的组合，先预览并撤销新增选择。保留升级组直至完成回滚，`remove` 会放弃该组的回滚入口。回滚恢复旧版资源和归属，CLI 仍为原来使用的版本。可再次升级，也可用 `uvx aiwb-tools@0.1.0 skills remove --only test-design` 撤销。

## 检查和恢复

- `check` 的 `PASS` 和 `scope=project` 表示项目资源校验通过。正文、模板和客户端元数据位于 `.agents/skills/<名称>/`，Claude Code 通过 `.claude/skills/<名称>` 的相对链接使用同一份包。清理 uv 缓存不会影响项目入口。
- 分别新开 Codex 和 Claude Code 会话检查发现列表，再用 `$test-design`、`/test-design` 或对应的 `deliver-spec` 入口明确要求只读预览。撤销或回滚后新开会话复查。CLI 不启动客户端，也不修改信任设置。
- 本机 `~/.local/share/aiwb-tools/projects/<项目绝对路径摘要>/` 下保存各包登记、`selection.json` 和 `backups/<SHA-256>.json`。保留这些记录，不将受管目标加入 Git。移动工作树前先在原位置撤销。文件相同也不能替代原有归属记录。
- 遇到 `BLOCKED` 先保留现场。检查同名全局或项目入口、Git 跟踪状态、用户改动、链接和登记文件。若备份损坏，按报错路径从可信副本恢复相同摘要的备份后重试。无法证明归属时请原管理方处理，避免手改登记或强制覆盖。
- `plan` 和 `--dry-run` 不写项目、登记或备份。变更中断后，按错误提示用原版本、原动作和原选择重试，例如 `uvx aiwb-tools@0.5.0 skills update --only test-design`。中断期间检查不会通过。若中断发生在 0.1.0 的操作中，先用原版完成该操作。

## 项目上下文

### 安装固定入口

准备独立于 uv 缓存和 CLI 工具目录的 Python。推荐 Python 3.11+，Python 3.9 和 3.10 需要在该解释器中预装 `tomli`。选择长期保留且绝对路径不含空格的解释器。安装器会解析符号链接并实测 TOML 解析能力。

两种方式任选一种。用 **uvx 临时运行 CLI** 时，固定入口会在命令结束后保留。

```sh
uvx aiwb-tools@0.5.0 context install --python "$(command -v python3.11)"
uvx aiwb-tools@0.5.0 context check --version 0.5.0
```

如需**持久安装 CLI**，确保 uv 的工具命令目录在 `PATH` 中。如果已按上文安装 0.5.0，跳过第一行。

```sh
uv tool install aiwb-tools==0.5.0
aiwb-tools context install --python "$(command -v python3.11)"
aiwb-tools context check --version 0.5.0
```

两种方式都将 `setup-aiwb-context` 安装到 `~/.local/bin/`。`context check` 应报告 `version` 为 `0.5.0`、`verified` 为 `true`、`source_dirty` 为 `false`。同时核对实际解释器、来源提交、清单摘要和 `previous`。入口或载荷漂移时保留现场，核对[安装登记和修复边界](project-context-installation.md)。同版本不能覆盖不同内容。

### 离线使用固定入口

保留独立 Python、固定入口和 `~/.local/share/setup-aiwb-tools/releases/`。清理 uv 缓存或卸载分发 CLI 后仍可直接运行固定入口。要在隔离环境中验证清缓存后的行为，见[维护者本地演练](#维护者本地演练)。

在目标 Git 工作树根目录执行。以下示例假设项目已提供 `.aiwb/project-context.json`。

```json
{"version":1,"instructions":"PROJECT_CONTEXT_PROBE_ONLY","additiveEntry":{"clients":["codex","trae"]}}
```

```sh
entry="$HOME/.local/bin/setup-aiwb-context"
"$entry" --help
"$entry" --repo "$PWD"
"$entry" --repo "$PWD" --check
# 首次检查有待写入项时返回 1。确认预览范围和冲突后再应用。
"$entry" --repo "$PWD" --apply
"$entry" --repo "$PWD" --check
```

声明按 `--declaration`、`AIWB_PROJECT_DECLARATION`、项目默认文件的顺序选择。没有声明时使用 `none`。只在明确授权后追加 `--manage-trust`。要包含附加工作树，在预览、应用和检查时都加 `--worktree <绝对路径>`。检查通过表示受管配置符合声明，原生客户端实际加载需单独验证。

### 分别恢复工具和项目

**回滚固定入口**前，运行 `aiwb-tools context check`，将返回的 `previous` 值赋给同名 shell 变量。例如从 0.4.0 升级到 0.5.0 后，若结果为 `0.4.0`，设置 `previous=0.4.0`。若结果为 `0.3.0`，则设置 `previous=0.3.0`。首次安装返回 `null`，没有可回滚版本。0.2.0 未分发固定入口。以下命令使用持久 CLI，也可把命令开头的 `aiwb-tools` 换成 `uvx aiwb-tools@0.5.0`。

```sh
aiwb-tools context rollback --version "$previous"
aiwb-tools context check --version "$previous"
```

回滚只切换固定入口的工具版本，保留 CLI、知识绑定、Skill 和项目配置。要重新激活 0.5.0，重复上面的 `context install` 和 `context check --version 0.5.0`。

**恢复项目**使用固定入口。把 `backup` 设为本次应用打印的备份目录名，省略路径。先检查预览，再确认执行。

```sh
"$entry" --repo "$PWD" --restore "$backup" --dry-run
"$entry" --repo "$PWD" --restore "$backup"
"$entry" --repo "$PWD" --check
```

恢复只处理受管配置和登记。工具版本和声明源保持原样。声明仍指向新规则时，检查会报告漂移。由项目方恢复原声明后再检查。发生中断或冲突时，保留快照、已写文件和用户编辑，核对报出的组件与 `.ai-workbench/project-context/backups/` 下的清单，解决冲突后重新预览。

## 维护者本地演练

从 AIWB 根目录运行，使用 Python 3.11、uv 0.8.4 及已获取的 `origin/main`。`HEAD` 必须已在主线中。本地候选使用工作树的 CLI，按 `HEAD` 固定 Skill 和许可。无标签演练允许清单内的上下文和环境模块使用本地版本，两组资源分别报告 `source_dirty`。正式构建从发布提交读取这些文件。

要复现正式 0.5.0 的摘要，请在 [`aiwb-tools-v0.5.0`](https://github.com/blackfaced/ai-workbench/tree/aiwb-tools-v0.5.0) 对应的干净工作树中运行。即使后续提交只改了文档，wheel 记录的来源提交也会改变，`gate` 会报告同版本摘要冲突。

记录工作树状态、资源提交和 wheel 的 SHA-256。构建完成后，可在临时 Git 项目中用 `uvx --from "$wheel" aiwb-tools skills plan --only test-design` 预览，或在隔离环境中用 `uv tool install "$wheel"` 持久安装。演练中断时请用同一个 wheel 重试。

```sh
out="$(mktemp -d)"
python3.11 -B tools/environment/release_aiwb_tools.py candidate --revision "$(git rev-parse HEAD)" --out-dir "$out"
python3 tools/environment/tests/regression.py
wheel="$out/aiwb_tools-0.5.0-py3-none-any.whl"
uvx --from "$wheel" aiwb-tools --version
uvx --from "$wheel" aiwb-tools skills list
uvx --from "$wheel" aiwb-tools knowledge --help
uvx --from "$wheel" aiwb-tools env --help
digest="$(shasum -a 256 "$wheel" | cut -d ' ' -f 1)"
```

`candidate` 先从 PyPI 获取并核对 0.1.0、0.2.0 和 0.4.0 的固定摘要，从上游准备固定版本的只读依赖。随后在独立临时 HOME、空缓存中用本地 wheel 离线验证两种安装方式。

- 建 Git 项目前，用合成 Profile 验证选择性维护、工具缺失、部分成功、清缓存和两种配置恢复。持久 CLI 在 0.4.0 与候选间切换时核对环境备份、项目文件和知识登记。
- 单独预览、绑定、清缓存、读取和核验知识，检查只读拒写、私人草稿去重、反例、停用与恢复。
- 验证 Skill 多选、共享依赖、两轮升级回滚和旧版检查撤销。移除临时 wheel、CLI 和 uv 缓存后直接运行固定入口。
- 用正式 0.4.0 安装固定入口，升级到候选，回滚到 0.4.0 后再激活候选。独立验证项目快照恢复，对比知识绑定及 0.2.0 Skill 登记。

另用 `python3 -B tools/environment/tests/test_aiwb_tools.py -v` 运行冲突、写入中断、重试和发布隔离测试。需要比对 PyPI 时，用本次构建的摘要只读查询正式索引。

```sh
python3.11 -B tools/environment/release_aiwb_tools.py gate --version 0.5.0 --sha256 "$digest"
```

与已发布的同版摘要一致时返回 `upload=false`，冲突则失败。`upload=true` 仅表示所查版本不存在。这些命令不创建标签或上传文件。

### 用本地 wheel 验证离线启动

在新开的 Bash 测试终端中将 `wheel` 设为本地候选的绝对路径。先隔离 HOME 和 uv 目录，以免把未提交的同版本候选登记到日常环境。安装器拒绝经过符号链接的受管路径，下面用 `pwd -P` 取得临时目录的物理路径。测试完成后关闭该终端。

```sh
trial="$(mktemp -d)" || exit 1
trial="$(cd "$trial" && pwd -P)" || exit 1
mkdir "$trial/home" "$trial/dist" || exit 1
cp "$wheel" "$trial/dist/" || exit 1
wheel="$trial/dist/${wheel##*/}"
unset PYTHONPATH
export HOME="$trial/home" UV_CACHE_DIR="$trial/cache" UV_NO_CONFIG=1
export UV_TOOL_DIR="$trial/tools" UV_TOOL_BIN_DIR="$trial/bin"
export PATH="$trial/bin:$PATH" UV_OFFLINE=1 UV_NO_INDEX=1 UV_PYTHON_DOWNLOADS=never
```

演练环境维护时，保留 wheel 副本。在同一终端中任选一种入口，然后直接运行[配置块示例](#选择组件检查和恢复配置)和[工具检查示例](#检查工具和部分成功)，跳过 PyPI 安装步骤。

```bash
e=(uvx --from "$wheel" aiwb-tools env)
# 或持久安装到隔离目录
# uv tool install "$wheel" || exit 1
# e=(aiwb-tools env)
```

验证固定入口时，两种方式任选一种。

```sh
# 临时运行
uvx --from "$wheel" aiwb-tools context install --python "$(command -v python3.11)"
uvx --from "$wheel" aiwb-tools context check --version 0.5.0

# 或持久安装 CLI
uv tool install "$wheel"
aiwb-tools context install --python "$(command -v python3.11)"
aiwb-tools context check --version 0.5.0
```

在上面的测试终端中，移走本次专用的 uv 缓存、wheel 副本和 CLI。保留独立 Python、固定入口和 `~/.local/share/setup-aiwb-tools/releases/`。需要验证工具回滚时，请在另一个保留 CLI 的隔离环境中进行。

```sh
for part in cache dist tools bin; do
  if [ -d "${trial:?}/$part" ]; then mv "$trial/$part" "$trial/$part.saved"; fi
done
```

断网后进入临时 Git 工作树，按[离线使用固定入口](#离线使用固定入口)准备示例声明并验证预览、应用和检查。重复应用后应无变化。请勿移动日常环境中的 uv 目录。

## 用外部 Profile 维护既有机器

已有可信的本机 Profile 时，可以直接预览。假设 `$HOME/demo.json` 中有 `demo-block`，运行 `uvx aiwb-tools@0.5.0 env plan --profile-file "$HOME/demo.json" --only demo-block`。持久安装后将 `uvx aiwb-tools@0.5.0` 换成 `aiwb-tools`。`plan`、`check` 和 `apply` 都需要绝对路径及至少一个 `--only`。先核对选中项和 `install_with` 带入的组件，再决定是否应用。

### 从 PyPI 运行示例

以下两组示例会写入合成配置。新开一个可访问 PyPI 的 Bash 终端，先隔离 HOME、缓存和工具目录。无需克隆 AIWB、准备本地 wheel 或安装固定入口。若要断网演练，请改用[本地 wheel](#用本地-wheel-验证离线启动)。

```bash
trial="$(mktemp -d)" || exit 1
trial="$(cd "$trial" && pwd -P)" || exit 1
mkdir "$trial/home" || exit 1
unset PYTHONPATH
export HOME="$trial/home" UV_CACHE_DIR="$trial/cache" UV_NO_CONFIG=1
export UV_TOOL_DIR="$trial/tools" UV_TOOL_BIN_DIR="$trial/bin"
export PATH="$trial/bin:$PATH"

e=(uvx aiwb-tools@0.5.0 env)
# 或持久安装到隔离目录
# uv tool install aiwb-tools==0.5.0 || exit 1
# e=(aiwb-tools env)
```

### 选择组件、检查和恢复配置

使用上面的 PyPI 入口或[本地 wheel 入口](#用本地-wheel-验证离线启动)，在同一隔离终端中依次运行以下示例。注释标出的退出码 1 是预期结果，演练时不要启用 `set -e`。完成后关闭测试终端。

```bash
test -n "${trial:-}" && test "$HOME" = "$trial/home" && cd "$trial" || exit 1
mkdir -p "$HOME/.config/aiwb-demo"
settings="$HOME/.config/aiwb-demo/settings.conf"
printf 'theme=dark\n' > "$settings"
cat > "$HOME/demo.json" <<'JSON'
{
  "profile": "demo",
  "components": [
    {"id": "demo-block", "type": "config_block", "path": "~/.config/aiwb-demo/settings.conf", "body": ["color=auto"]},
    {"id": "demo-tool", "type": "tool", "bin": "aiwb-demo-missing", "owner": "user", "required": true}
  ]
}
JSON

block=(--profile-file "$HOME/demo.json" --only demo-block)
"${e[@]}" plan "${block[@]}"
"${e[@]}" check "${block[@]}"  # 预期退出 1，尚未添加受管块
applied="$("${e[@]}" apply "${block[@]}")" || exit 1
printf '%s\n' "$applied"
backup="$(printf '%s\n' "$applied" | sed -n 's/^backup=//p')"
"${e[@]}" check "${block[@]}"
"${e[@]}" apply "${block[@]}"  # 无变化，不产生新备份
printf 'font=mono\n' >> "$settings"
"${e[@]}" restore --backup "$backup" --dry-run
"${e[@]}" restore --backup "$backup"
cat "$settings"
"${e[@]}" plan "${block[@]}"
```

`plan`、`check` 和 `restore --dry-run` 不写目标、登记或备份。首次恢复只撤销受管块和对应登记，保留 `theme=dark` 和 `font=mono`。下一次计划会再次提出添加。要验证更新回滚，重新应用，再把 JSON 中的 `color=auto` 改为 `color=always` 并应用。用**更新那次**输出的备份 ID 恢复，块和登记随之回到 `color=auto`。

### 检查工具和部分成功

```bash
tool=(--profile-file "$HOME/demo.json" --only demo-tool)
"${e[@]}" plan "${tool[@]}"
"${e[@]}" check "${tool[@]}"  # 预期退出 1
"${e[@]}" apply "${tool[@]}"  # 预期退出 1，不安装工具
mixed="$("${e[@]}" apply "${block[@]}" --only demo-tool)"  # 预期退出 1，配置块可单独生效
printf '%s\n' "$mixed"
backup="$(printf '%s\n' "$mixed" | sed -n 's/^backup=//p')"
```

有效计划退出 0，并列出受阻项。`check` 遇到待变更或受阻项退出 1。`apply` 执行可完成的变更，即使整体退出 1 也要查看 `backup=` 和各项结果。混合应用后，`backup` 保存本次配置块的备份 ID，可用于[恢复机器配置](#回退-cli-与恢复机器配置)。

工具在 PATH 可见时报告路径和声明的所有者，仅在 `user_bin_dirs` 中找到时应修正 PATH。必需工具缺失时报告没有已验证的安装渠道。本示例只模拟新机缺少工具，不执行软件安装，也不能证明其他机器可用。

### Profile 字段和冲突处理

只传入可信的本地 UTF-8 JSON 绝对路径。配置正文可能影响读取该文件的程序，请勿混入凭据。重复键、重复 ID、未知字段、命令字段（如 `shell`、`version_cmd` 和 `install_cmd`）、未知引用和循环共装均会被拒绝。

| 位置 | 必填 | 可选及约束 |
| --- | --- | --- |
| 顶层 | `profile`、非空数组 `components` | `user_bin_dirs` 为目录数组，仅用于补查可执行文件，接受绝对路径和 `~/`。 |
| 每个组件 | `id`、`type` | `install_with` 列出连带组件 ID，递归展开。兼容布尔值 `opt_in`，仍须显式指定至少一个 `--only ID`，可重复。 |
| `config_block` | `path`、非空单行字符串数组 `body` | `owner` 默认为 `ai-workbench`。仅限 HOME 内的绝对路径或 `~/` 路径，拒绝链接、越界和覆盖 Profile 或环境记录。使用 `# ai-workbench:ID BEGIN/END` 标记。 |
| `tool` | `bin`、`owner` | `required` 默认为 `false`。只查找可执行文件，不执行它，不验证版本或安装来源。 |

`profile`、`id`、`owner` 和 `bin` 以英文字母或数字开头，其余字符限英文字母、数字和 `_-.`。命名 Profile 及安装器仍由源码入口 `bootstrap.sh` 管理。

登记在 `~/.ai-workbench/environment/state.json`，本机备份在同目录的 `backups/<ID>/`。恢复只接受整批均为支持的 `config_block` 的 v2 备份，不需要原 Profile。按新到旧的顺序恢复。预览与实际恢复都会检查块内编辑，冲突时保留用户内容并报告跳过。请先单独保存编辑，核对目标路径、所有者和备份，再将块还原至上次写入内容并重试。写入中断时用原命令重试。没有强制接管选项。

### 回退 CLI 与恢复机器配置

安装、切换或卸载 CLI 都不会自动应用或撤销配置。要回退持久安装的 CLI，运行 `uv tool install --force aiwb-tools==0.4.0`，再用 `aiwb-tools --version` 核对版本。离线时可用 `uv tool install --force "$wheel040"`，其中 `wheel040` 是已核对摘要的[正式 0.4.0 wheel](https://pypi.org/project/aiwb-tools/0.4.0/#files) 的绝对路径。

0.4.0 没有 `env`。需要撤销配置时，优先在回退前用 0.5.0 恢复。已回退时，可临时调用 0.5.0，保留现有 CLI。将 `backup` 设为要撤销的那次 `apply` 输出的备份 ID，确认预览后再执行第二行。

```sh
uvx aiwb-tools@0.5.0 env restore --backup "$backup" --dry-run
uvx aiwb-tools@0.5.0 env restore --backup "$backup"
```

离线时可将命令开头换成 `uvx --from "$wheel" aiwb-tools env restore`，其中 `wheel` 指向已核验的 0.5.0 wheel。配置恢复只处理受管块和登记，不降级外部软件或撤销安装器的副作用。

## 正式发布和复验

沿用独立的 PyPI Trusted Publisher。项目名为 `aiwb-tools`，GitHub 仓库为 `blackfaced/ai-workbench`，工作流为 [publish-aiwb-tools.yml](../../.github/workflows/publish-aiwb-tools.yml)，环境为 `pypi-aiwb-tools`。GitHub 侧将该环境限制到 `aiwb-tools-v*` 标签，限制创建人并禁止改写和删除。保留 `setup-aiwb` 原有绑定与规则。

仅在上述配置完成、主线检查通过且获准发布后，创建指向该主线提交的专用版本标签。标签版本、包版本和 wheel 元数据必须一致。仅上传任务使用 OIDC。上传结果不确定时先查 PyPI。若已发布但验收失败，保留发行物，用工作流手动复验或以下只读命令，传入对应正式版本和原始摘要。以下使用 [PyPI 0.5.0 正式 wheel](https://pypi.org/project/aiwb-tools/0.5.0/#files) 的 SHA-256。

```sh
digest=2956bf37de6ed689d078226fa2948cb16e700938a47fbb41bc395c7c106161f6
python3.11 -B tools/environment/release_aiwb_tools.py verify --version 0.5.0 --sha256 "$digest"
```

复验旧版时使用对应版本的摘要。以下命令可核对回退所用的 [PyPI 0.4.0 正式 wheel](https://pypi.org/project/aiwb-tools/0.4.0/#files)。

```sh
digest040=7ff2fe0b4de874320bf1747e0fd41a782a78647a2d33e9196119ced59959e924
python3.11 -B tools/environment/release_aiwb_tools.py verify --version 0.4.0 --sha256 "$digest040"
```

正式复验校验 PyPI 文件和来源清单，在隔离环境验证两条安装路径、知识绑定与私人草稿、清缓存后运行、工具回滚、项目快照恢复和旧版 Skill 兼容性。若索引暂时查不到已发布的版本，核对文件摘要后仅重试 `verify`。记录实际运行链接、提交、摘要和结果。

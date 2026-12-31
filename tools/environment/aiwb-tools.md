# aiwb-tools 项目级 Skill、上下文、知识与环境维护

在 macOS 或 Linux 上准备 uv 和 Python 3.9 及以上版本，即可从 [PyPI](https://pypi.org/project/aiwb-tools/1.1.0/) 使用 `aiwb-tools 1.1.0`。无需克隆 AIWB 或安装 `setup-aiwb`。项目操作还需要 Git。

**已有 Skill 时先确认登记版本。** 例如用 1.0.2 安装了 `test-design`，就用 `uvx aiwb-tools@1.0.2 skills check --only test-design` 检查。若旧 CLI 报 `unsupported Skill release`，请切回管理该组 Skill 的版本。

要用[外部 Profile 维护既有机器](#用外部-profile-维护既有机器)，通过 `env` 选择配置块或检查工具路径。无需 Git 工作树或固定入口。安装 CLI 不会自动应用 Profile。

要绑定、读取或核验[项目知识](project-knowledge.md#用-aiwb-tools-管理绑定)，直接使用 `knowledge` 命令。绑定默认只读，采集发现和反馈反例需要显式授权仓外私人草稿目录。要按项目声明配置 Codex 和 Trae，请单独[安装项目上下文固定入口](#项目上下文)。

安装 CLI 不会自动绑定知识、安装固定入口或迁移已有 Skill。从 0.x 或 1.0.x 升级时，先按[版本对照表](#1x-cli-兼容约定)选择操作。迁移前仍可用原版检查或撤销 Skill。要试跑升级，可直接用 [PyPI 正式包迁移和回滚](#迁移和回滚已有-skill)，也可用[本地候选 wheel 离线演练](#用候选包迁移和回滚-skill)。

## 选择运行方式

默认情况下，临时和持久入口都不会导入当前目录里的同名脚本。如果 **`PYTHONPATH` 包含当前目录或其他不可信目录**，其中的 `aiwb_tools.py` 可能先于已安装的包加载。`env` 子进程会忽略 `PYTHONPATH`，这项隔离无法保护更早的 CLI 导入步骤。

想只为本次调用清除该变量，可运行 `env -u PYTHONPATH uvx aiwb-tools@1.1.0 env --help`。已持久安装时用 `env -u PYTHONPATH aiwb-tools env --help`。后续命令也可加同一前缀。

用 `uvx` **临时运行**，在任意目录查看版本、可用的 Skill 和命令帮助。

```sh
uvx aiwb-tools@1.1.0 --version
uvx aiwb-tools@1.1.0 skills list
uvx aiwb-tools@1.1.0 knowledge --help
uvx aiwb-tools@1.1.0 env --help
```

如需**持久安装**，首次安装用下面的命令。`export` 只对当前终端生效。若已用 uv 安装旧版，将第一行换成 `uv tool install --force aiwb-tools==1.1.0`。

```sh
uv tool install aiwb-tools==1.1.0
export PATH="$(uv tool dir --bin):$PATH"
aiwb-tools --version
aiwb-tools knowledge --help
aiwb-tools env --help
```

确认 `--version` 输出 `aiwb-tools 1.1.0`。安装、替换或卸载 CLI 都不改动项目。下文使用持久入口。临时运行时，将命令开头的 `aiwb-tools` 换成 `uvx aiwb-tools@1.1.0`。在目标 Git 工作树根目录运行以下命令可预览 Skill 安装计划。

```sh
uvx aiwb-tools@1.1.0 skills plan --only test-design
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

下文的 `aiwb-tools` 使用持久安装的 1.1.0。也可换成 `uvx aiwb-tools@1.1.0`。在已有 0.1.0 安装的原工作树操作。空项目演练可先用 `uvx aiwb-tools@0.1.0 skills apply --only test-design` 建立基线。普通 `apply` 不迁移旧版。0.1.0 的单项迁移使用原文件备份，无需 `--accept-plan`。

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

## 迁移和回滚已有 Skill

0.1.0 的单项安装按[上一节](#从正式-010-升级和回滚)操作。0.2.0 至 0.5.0、1.0.0 至 1.0.2 均可直接迁入 1.1.0。安装新版 CLI 后，旧登记仍由原版管理。`skills apply` 不会接管旧登记。

以下用 Bash 和 PyPI 正式包演示 `1.0.2 → 1.1.0 → 1.0.2`。在同一个终端中完成后续步骤。若项目已经历多次升级，请保留每一步的备份，按[连续升级和逐级回滚](#连续升级和逐级回滚)核对顺序。使用本地 wheel 时，改按[本地演练](#用候选包迁移和回滚-skill)操作。

- **迁移已有安装**时，进入原工作树根目录，沿用原 HOME，跳过临时项目的初始化，直接核对选择。
- **试跑临时项目**时，新开 Bash 终端，先执行下面的命令。完成回滚和撤销后关闭该终端。

```bash
trial="$(mktemp -d)" || exit 1
trial="$(cd "$trial" && pwd -P)" || exit 1
mkdir "$trial/home" "$trial/project" || exit 1
unset PYTHONPATH
export HOME="$trial/home" UV_CACHE_DIR="$trial/cache" UV_NO_CONFIG=1
export UV_TOOL_DIR="$trial/tools" UV_TOOL_BIN_DIR="$trial/bin"
cd "$trial/project" || exit 1
git init -q || exit 1
uvx aiwb-tools@1.0.2 skills apply --only test-design
```

**核对选择。** 将 `old` 设为当前登记的版本，`pick` 填原先显式选择的全部 Skill。核对 `plan` 给出的版本和 `roots`。例如只安装了 `test-design` 的 1.0.2 项目应显示 `transition=plan 1.0.2 -> 1.1.0 roots=['test-design']`。

```bash
old=(uvx aiwb-tools@1.0.2)
new=(uvx aiwb-tools@1.1.0)
pick=(--only test-design)
"${new[@]}" skills plan "${pick[@]}"
```

迁移时用 `--only` 列全 `roots` 中的显式选择。漏选或多选会在写入前列出 `missing` 和 `extra`，退出 1。`install_with` 自动展开，`depends_on` 只校验[已固定的依赖](#准备只读依赖)。

- 原来显式选择了 `deliver-spec` 和 `test-design`，用 `pick=(--only deliver-spec --only test-design)`。
- 原来只选了 `deliver-spec`，用 `pick=(--only deliver-spec)`。即使自动安装了 `test-design`，也无需额外指定。

**预览再迁移。** 原版检查通过后，核对预览中的来源、目标、范围和 `backup=` 路径。

```bash
"${old[@]}" skills check "${pick[@]}"
"${new[@]}" skills update "${pick[@]}" --dry-run
```

**预览列出 `plan_id` 时**，请跳到[有文件、映射或依赖变化时](#有文件映射或依赖变化时)，按当前方向确认计划。

**预览通过且没有 `plan_id` 时**，执行下列命令。正式版 `1.0.2 → 1.1.0` 的 Skill 文件、映射和依赖相同。1.1.0 逐层校验工作树、版本顺序、选择、来源和备份，只备份并切换登记，保留项目文件和客户端链接。重复更新返回 `unchanged`，不新增备份。

```bash
"${new[@]}" skills update "${pick[@]}"
"${new[@]}" skills check "${pick[@]}"
```

**需要回滚时**，用执行更新的 CLI 和原选择预览。确认目标和备份路径，预览通过且没有 `plan_id` 时再执行后两行。原版检查通过后，可继续用原版管理。遇到冲突或中断时，按[检查和恢复](#检查和恢复)处理。

```bash
"${new[@]}" skills rollback "${pick[@]}" --dry-run
"${new[@]}" skills rollback "${pick[@]}"
"${old[@]}" skills check "${pick[@]}"
```

临时项目回滚后，先用 `"${old[@]}" skills remove "${pick[@]}" --dry-run` 核对范围，再去掉 `--dry-run` 撤销测试安装。

### 有文件、映射或依赖变化时

从 0.2.0 及以上版本迁移，若所选文件、来源映射、`install_with` 或 `depends_on` 变化，1.1.0 会在预览中给出 `plan_id`。例如[模板变更样例](#复验-pypi-110)会列出 `modify .agents/skills/test-design/assets/design-template.md` 和新旧 SHA-256。直接使用上面的两个 PyPI 正式包不会出现这项差异。

沿用[迁移示例](#迁移和回滚已有-skill)中的 Bash 数组 `old`、`new` 和 `pick`。演练[本地 wheel](#用候选包迁移和回滚-skill)时，`old` 指向原版，`new` 指向候选。先用原版 `skills check` 和新版 `skills plan` 核对完整选择、随包依赖、客户端入口和备份位置。显式选中或仍被依赖的 Skill 会保留。只读依赖由原管理方准备，若缺失或版本不符，请按提示准备该方向的目标版本，再重新预览。

**升级**时先单独运行第一行。确认预览成功，逐项核对路径、映射和新旧摘要。再运行余下命令，在提示处粘贴本次 `plan_id=` 后的 64 位十六进制值。

```bash
"${new[@]}" skills update "${pick[@]}" --dry-run
read -r -p '确认升级，输入 plan_id ' update_id </dev/tty
"${new[@]}" skills update "${pick[@]}" --accept-plan "$update_id"
"${new[@]}" skills check "${pick[@]}"
```

**回滚**时仍用执行升级的 CLI，先单独预览，核对恢复目标和备份。输入回滚预览给出的新摘要，恢复后用原版检查。

```bash
"${new[@]}" skills rollback "${pick[@]}" --dry-run
read -r -p '确认回滚，输入 plan_id ' rollback_id </dev/tty
"${new[@]}" skills rollback "${pick[@]}" --accept-plan "$rollback_id"
"${old[@]}" skills check "${pick[@]}"
```

确认值绑定工作树、方向、版本、选择和受管文件状态。不能用升级摘要确认回滚。计划失效或出现 `BLOCKED` 时，保留用户编辑，解决冲突后重新预览。若写入已开始但中断，按[检查和恢复](#检查和恢复)续跑。

### 连续升级和逐级回滚

**按实际升级路径退回。** 每一步都用当时执行升级的 CLI 和完整选择回滚，再用恢复后的版本检查。若最初安装的是 1.0.2，只升级过一次，按[单次迁移示例](#迁移和回滚已有-skill)退回 1.0.2 即可。切换持久 CLI 不会撤销 Skill 升级。

**演练 `0.5.0 → 1.0.0 → 1.0.1 → 1.0.2 → 1.1.0`。** 在新的临时项目中，将[迁移示例](#迁移和回滚已有-skill)初始化的最后一行换为 `uvx aiwb-tools@0.5.0 skills apply --only test-design`，设置 `pick=(--only test-design)`。已有这条升级记录的项目直接从回滚步骤开始。

按表格逐行设置 `old` 和 `new`，每行都按[迁移示例](#迁移和回滚已有-skill)执行 `plan`、原版 `check`、更新预览、更新和新版 `check`。检查通过再进入下一行，保留全部备份。

| 升级 | `old` | `new` |
| --- | --- | --- |
| 0.5.0 → 1.0.0 | `old=(uvx aiwb-tools@0.5.0)` | `new=(uvx aiwb-tools@1.0.0)` |
| 1.0.0 → 1.0.1 | `old=(uvx aiwb-tools@1.0.0)` | `new=(uvx aiwb-tools@1.0.1)` |
| 1.0.1 → 1.0.2 | `old=(uvx aiwb-tools@1.0.1)` | `new=(uvx aiwb-tools@1.0.2)` |
| 1.0.2 → 1.1.0 | `old=(uvx aiwb-tools@1.0.2)` | `new=(uvx aiwb-tools@1.1.0)` |

**逐级回滚。** 在原工作树中把 `pick` 设为当时的完整选择。每组先单独运行第一行，确认预览中的目标版本、选择和备份路径，再执行回滚和检查。下面使用 Skill 内容相同的 PyPI 正式包。若出现 `plan_id`，按[当前方向确认](#有文件映射或依赖变化时)。已退回 1.0.2 时从第二组开始。遇到 `BLOCKED` 或检查失败就停止，按[检查和恢复](#检查和恢复)处理。

```bash
uvx aiwb-tools@1.1.0 skills rollback "${pick[@]}" --dry-run
uvx aiwb-tools@1.1.0 skills rollback "${pick[@]}"
uvx aiwb-tools@1.0.2 skills check "${pick[@]}"
```

```bash
uvx aiwb-tools@1.0.2 skills rollback "${pick[@]}" --dry-run
uvx aiwb-tools@1.0.2 skills rollback "${pick[@]}"
uvx aiwb-tools@1.0.1 skills check "${pick[@]}"
```

```bash
uvx aiwb-tools@1.0.1 skills rollback "${pick[@]}" --dry-run
uvx aiwb-tools@1.0.1 skills rollback "${pick[@]}"
uvx aiwb-tools@1.0.0 skills check "${pick[@]}"
```

```bash
uvx aiwb-tools@1.0.0 skills rollback "${pick[@]}" --dry-run
uvx aiwb-tools@1.0.0 skills rollback "${pick[@]}"
uvx aiwb-tools@0.5.0 skills check "${pick[@]}"
```

**曾跳过中间版本时**，例如单个 `test-design` 走的是 `0.1.0 → 0.5.0 → 1.0.2 → 1.1.0`，先用第一组退回 1.0.2。接着用 1.0.2 回滚，直接用 0.5.0 检查。若走的是 `0.1.0 → 0.5.0 → 1.1.0`，下方前两行改用 1.1.0。每次检查通过后再继续。

```bash
uvx aiwb-tools@1.0.2 skills rollback --only test-design --dry-run
uvx aiwb-tools@1.0.2 skills rollback --only test-design
uvx aiwb-tools@0.5.0 skills check --only test-design
```

最后用 0.5.0 预览并恢复最早的文件备份。

```bash
uvx aiwb-tools@0.5.0 skills rollback --only test-design --dry-run
uvx aiwb-tools@0.5.0 skills rollback --only test-design
uvx aiwb-tools@0.1.0 skills check --only test-design
```

只想切换持久 CLI 时，见[回退步骤](#回退-cli-与恢复机器配置)。

## 1.x CLI 兼容约定

`aiwb-tools` 支持 macOS、Linux 和 Python 3.9+。项目操作需要 Git。1.x 保留下列命令、参数、默认行为、写入范围、退出码和输出字段的名称、类型及含义。小版本可增加兼容的命令、可选参数和字段，补丁版本只修复问题。弃用时提供替代命令和迁移示例，在下一主版本前保留旧调用。帮助排版、诊断原文和内部 Python API 可以变化。

每次只操作指定范围。包版本、受管资源和备份分别校验。后续 1.x 须识别此前 1.x 的登记，格式变化时提供显式、可预览、可恢复的迁移。未知格式停止写入。旧 CLI 只管理它能识别的状态。

| 已发布的起点 | 1.1.0 支持的操作 | 退回原状态 |
| --- | --- | --- |
| 0.1.0 | 单个 `test-design`，可在升级时加入组合 | [按升级时的整组选择回滚](#从正式-010-升级和回滚)，再用 0.1.0 检查 |
| 0.2.0、0.3.0、0.4.0、0.5.0 | 原工作树内直接迁移全部显式 Skill 选择 | [原组回滚](#迁移和回滚已有-skill)，保留更早的 0.1.0 备份 |
| 1.0.0 至 1.0.2 | 在原工作树迁移整组 Skill，保留此前每一步的备份 | 用 1.1.0 回滚，再用原版检查。更早的升级可[逐级退回](#连续升级和逐级回滚) |
| 0.3.0 至 0.5.0、1.0.0 至 1.0.2 | `context install` 切换固定入口，沿用项目快照 | [工具回滚和快照恢复分别执行](#分别恢复工具和项目)，声明、信任保持原样 |
| 0.4.0、0.5.0、1.0.0 至 1.0.2 | 直接读取个人或团队绑定，沿用私人草稿 | 用停用时返回的整数修订[恢复最近一次登记](project-knowledge.md#停用与恢复) |
| 0.5.0、1.0.0 至 1.0.2 | 用外部 Profile 检查、更新受管配置块 | 按 `backup=` 返回的 ID 从新到旧[恢复 v2 备份](#回退-cli-与恢复机器配置)，保留块外编辑 |

### 调用与返回值

1.1.0 为 `skills update` 和 `skills rollback` 增加可选参数 `--accept-plan <plan_id>`。仅在[预览返回确认摘要](#有文件映射或依赖变化时)时传入。需要确认却未提供、摘要不匹配或计划失效时退出 1。摘要格式错误或同时指定 `--dry-run` 时退出 2。

全局 `--help` 和各组、各动作的 `--help` 输出帮助。`--version` 输出包名和版本号，如 `aiwb-tools 1.1.0`。帮助和成功操作退出 0，检查未通过或操作受阻通常退出 1，参数解析错误退出 2。正常结果写标准输出，参数错误和诊断写标准错误。只读命令和 `--dry-run` 不改受管内容、登记或备份。脚本应同时检查退出码和对应结果，保留未知的附加字段，避免解析诊断原文。

| 命令组 | 公开调用和默认值 | 判断结果与写入范围 |
| --- | --- | --- |
| `skills` | `list` 无参数。`plan / apply / check / remove / update / rollback` 需要至少一个 `--only 名称`，可重复。`--project` 默认为当前目录，须为工作树根目录。后三项可加 `--dry-run`，默认执行 | `list` 列出 `source=`、`revision=`、`version=`、`install_with=` 和 `depends_on=`。预览成功有 `PREVIEW`，执行或检查通过有 `PASS` 和 `scope=project`。漂移退出 1，错误以 `BLOCKED:` 提示。只管理项目入口和本机登记、备份 |
| `context` | `install [--python 路径]` 默认用当前解释器，临时解释器会被拒绝。`check [--version 版本]` 默认检查当前入口。`rollback --version 版本` 要求指定上一个版本 | 安装和回滚仅切换固定入口及本机工具登记。成功输出 JSON。`check` 包含布尔值 `verified`，字符串 `version`、`entry`、`root`、`python`、`release_sha256`，`source_commit` 和 `previous` 为字符串或 `null`，`source_dirty` 为布尔值或 `null`，`startup_modes` 为数组。入口缺失或漂移退出 1 |
| `knowledge` | 所有动作可加 `--cwd 目录`，默认从当前目录定位 Git 工作树。参数见下表 | 标准输出为单个 JSON 对象。`status` 为字符串，`ok / no_match / not_configured / created / supplemented / unchanged` 退出 0。冲突、拒写、修订变化等退出 1。只修改本机绑定和已授权的私人草稿 |
| `env` | `plan / check / apply` 需要 `--profile-file 绝对路径` 和可重复的 `--only ID`。`restore --backup ID` 默认执行，加 `--dry-run` 仅预览 | `selected=`、`install_with=` 列出范围。`plan` 有 `blocked` 仍可退出 0，`check` 发现待改或受阻项退出 1。`apply` 部分成功可同时返回 `applied`、`blocked` 和 `backup=` 并退出 1。只写受管配置块和本机登记、备份，工具只查路径 |

### 知识命令的修订与权限

| `knowledge` 动作 | 参数与默认值 | JSON 结果 |
| --- | --- | --- |
| `plan / apply` | `--project ID --owner 所有者`，`--personal 已跟踪指引` 或 `--team 私人目录` 二选一。默认只读，`--drafts 私人目录` 授权草稿。`apply` 初次可省 `--revision`，修改已有绑定时传入计划返回的整数 | `revision` 为整数登记修订，`changed` 为布尔值，`record` 为登记路径字符串 |
| `resolve / disable / restore` | 前两项无其他参数。`restore --revision 整数` 恢复最近一次变更 | 未绑定时 `resolve` 退出 0 且 `status=not_configured`。停用保留原文和草稿。`binding_revision` 为当前登记修订 |
| `discover` | 可用 `--dimension` 和 `--entrypoint` 筛选，默认不筛选 | `items` 为条目数组。每项的 `source`、`id`、`revision` 是字符串，条目修订与登记修订分开使用 |
| `read / check` | 传 `--source 路径 --id 条目`。`read` 可省 `--revision` 读取当前条目，`check` 必须传条目修订、`--entrypoint` 和 `--environment`。两者均可用 `--max-bytes` 限制读取，默认不限。`check` 另有 `--evidence`（默认 `{}`）、`--conflict` 和 `--visible-feedback`（显式从标准输入读 JSON 数组） | `complete`、`reusable` 为布尔值。`revision_changed` 要重新发现和读取。仅在 `applicability=match` 且 `reusable=true` 时复用，证据不足可退出 0 但不可复用 |
| `capture / feedback` | 从标准输入读脱敏 JSON，必传 `--entrypoint`，可用 `--event` 标识重试、`--ref` 指向已有草稿。`feedback` 还须传 `--source --id --revision` 的条目值 | `written` 是布尔值。没有写权限则拒绝，同事件同内容重复提交返回 `unchanged`。详见[私人草稿示例](project-knowledge.md#可选的私人草稿) |

## 检查和恢复

- `check` 的 `PASS` 和 `scope=project` 表示项目资源校验通过。正文、模板和客户端元数据位于 `.agents/skills/<名称>/`，Claude Code 通过 `.claude/skills/<名称>` 的相对链接使用同一份包。清理 uv 缓存不会影响项目入口。
- 分别新开 Codex 和 Claude Code 会话检查发现列表，再用 `$test-design`、`/test-design` 或对应的 `deliver-spec` 入口明确要求只读预览。撤销或回滚后新开会话复查。CLI 不启动客户端，也不修改信任设置。
- 本机 `~/.local/share/aiwb-tools/projects/<项目绝对路径摘要>/` 下保存各包登记、`selection.json` 和 `backups/<SHA-256>.json`。保留这些记录，不将受管目标加入 Git。移动工作树前先在原位置撤销。文件相同也不能替代原有归属记录。
- 遇到 `BLOCKED` 先保留现场。检查同名全局或项目入口、Git 跟踪状态、用户改动、链接和登记文件。若备份损坏，按报错路径从可信副本恢复相同摘要的备份后重试。无法证明归属时请原管理方处理，避免手改登记或强制覆盖。
- `plan` 和 `--dry-run` 不写项目、登记或备份。中断期间检查不会通过。按提示用原版本、原动作和完整选择重试。若操作需要 `--accept-plan`，保留同一 wheel、原确认值及工作树中的 `.aiwb-change-*` 暂存目录，按原命令续跑。若中断发生在 0.1.0 的操作中，先用原版完成该操作。

## 项目上下文

### 安装固定入口

准备独立于 uv 缓存和 CLI 工具目录的 Python。推荐 Python 3.11+，Python 3.9 和 3.10 需要在该解释器中预装 `tomli`。选择长期保留且绝对路径不含空格的解释器。安装器会解析符号链接并实测 TOML 解析能力。

两种方式任选一种。用 **uvx 临时运行 CLI** 时，固定入口会在命令结束后保留。

```sh
uvx aiwb-tools@1.1.0 context install --python "$(command -v python3.11)"
uvx aiwb-tools@1.1.0 context check --version 1.1.0
```

如需**持久安装 CLI**，请按[运行方式](#选择运行方式)设置 `PATH`。已安装 1.1.0 可跳过第一行。若已用 uv 安装旧版，改用 `uv tool install --force aiwb-tools==1.1.0`。

```sh
uv tool install aiwb-tools==1.1.0
aiwb-tools context install --python "$(command -v python3.11)"
aiwb-tools context check --version 1.1.0
```

两种方式都将 `setup-aiwb-context` 安装到 `~/.local/bin/`。`context check` 应报告 `version` 为 `1.1.0`、`verified` 为 `true`、`source_dirty` 为 `false`。同时核对实际解释器、来源提交、清单摘要和 `previous`。入口或载荷漂移时保留现场，核对[安装登记和修复边界](project-context-installation.md)。同版本不能覆盖不同内容。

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

**回滚固定入口**前，运行 `aiwb-tools context check`，将返回的 `previous` 值赋给同名 shell 变量。例如从 1.0.2 切换到 1.1.0 后，若结果为 `1.0.2`，设置 `previous=1.0.2`。从 0.3.0、0.4.0、0.5.0、1.0.0 或 1.0.1 直接升级时，使用实际返回的旧版号。首次安装返回 `null`，没有可回滚版本。0.2.0 未分发固定入口。以下命令使用持久 CLI，也可把命令开头的 `aiwb-tools` 换成 `uvx aiwb-tools@1.1.0`。

```sh
aiwb-tools context rollback --version "$previous"
aiwb-tools context check --version "$previous"
```

回滚只切换固定入口的工具版本，保留 CLI、知识绑定、Skill 和项目配置。要重新激活 1.1.0，重复上面的 `context install` 和 `context check --version 1.1.0`。

**恢复项目**使用固定入口。把 `backup` 设为本次应用打印的备份目录名，省略路径。先检查预览，再确认执行。

```sh
"$entry" --repo "$PWD" --restore "$backup" --dry-run
"$entry" --repo "$PWD" --restore "$backup"
"$entry" --repo "$PWD" --check
```

恢复只处理受管配置和登记。工具版本和声明源保持原样。声明仍指向新规则时，检查会报告漂移。由项目方恢复原声明后再检查。发生中断或冲突时，保留快照、已写文件和用户编辑，核对报出的组件与 `.ai-workbench/project-context/backups/` 下的清单，解决冲突后重新预览。

## 维护者本地演练

如需在本地构建并演练 1.2.0 候选 wheel，从 AIWB 根目录运行以下命令。准备好 Python 3.11、uv 0.8.4 和已获取的 `origin/main`。`HEAD` 必须已在主线中。本地候选使用工作树的 CLI，按 `HEAD` 固定 Skill 和许可。未提交的 Skill 正文不会进入这个 wheel。验证正文改动时，先在隔离测试仓库中按快照打包，合入主线后再从新提交演练。无标签演练允许清单内的上下文和环境模块使用本地版本，两组资源分别报告 `source_dirty`。正式构建从发布提交读取这些文件。

要复现[正式 1.1.0 的摘要](#复验-pypi-110)，请在 [`aiwb-tools-v1.1.0`](https://github.com/blackfaced/ai-workbench/tree/aiwb-tools-v1.1.0) 的干净工作树中构建。复现回滚包时，同样使用对应的 [1.0.2](#复验-pypi-102)、[1.0.1](#复验-pypi-101) 或 [1.0.0](#复验-pypi-100) 标签。即使后续提交只改了文档，wheel 记录的来源提交也会改变，`gate` 会报告同版本摘要冲突。

记录工作树状态、资源提交和 wheel 的 SHA-256。构建完成后，确认下方 `--version` 输出 `aiwb-tools 1.2.0`。可在临时 Git 项目中用 `uvx --from "$wheel" aiwb-tools skills plan --only test-design` 预览，或在隔离环境中用 `uv tool install "$wheel"` 持久安装。保留同一个 wheel 供重试和回滚。

```sh
out="$(mktemp -d)"
python3.11 -B tools/environment/release_aiwb_tools.py candidate --revision "$(git rev-parse HEAD)" --out-dir "$out"
python3 tools/environment/tests/regression.py
wheel="$out/aiwb_tools-1.2.0-py3-none-any.whl"
uvx --from "$wheel" aiwb-tools --version
uvx --from "$wheel" aiwb-tools skills list
uvx --from "$wheel" aiwb-tools knowledge --help
uvx --from "$wheel" aiwb-tools env --help
digest="$(shasum -a 256 "$wheel" | cut -d ' ' -f 1)"
```

构建阶段会联网。`candidate` 校验来源、许可、`RECORD` 和文件清单，下载 0.1.0 至 0.5.0、1.0.0 至 1.0.2 和 1.1.0 共九个正式 wheel，核对每版的来源提交、清单和 wheel 摘要，并准备固定的只读依赖。随后在独立临时 HOME 和空缓存中，分别通过 `uvx` 和 `uv tool install` 离线验收。

- 用九个旧版分别安装单个 Skill，另从 0.2.0 起验证八组组合、漏选和重复更新。对比新旧清单允许变化的文件及入口，检查其他路径和外部依赖保持原样。逐级回滚后用每个恢复版本检查，用最初版本撤销。
- 分别单装两项新增 Skill，核验重复应用和撤销。已有项目升级时保留原选择，增选后先撤销新项再回滚。
- 重放 `0.1.0 → 0.5.0 → 1.2.0`、`0.1.0 → 0.5.0 → 1.0.2 → 1.2.0` 和 `0.5.0 → 1.0.0 → 1.0.1 → 1.0.2 → 1.1.0 → 1.2.0`，沿原路逐级回滚。
- 从 0.3.0 起验证固定入口和项目快照恢复，从 0.4.0 起复验个人及团队知识绑定，从 0.5.0 起对照 CLI 帮助、缺参、未配置、冲突和部分成功。用合成 Profile 验证按组件维护、工具缺失和两次倒序恢复，切换持久 CLI 后检查受管数据。
- 移走临时 CLI、wheel 和缓存后检查固定入口。若主线 Skill 与旧版一致，单独保留内容变化样例的测试结果，不能据登记切换成功推断已覆盖文件恢复。

另用 `python3.11 -B tools/environment/tests/test_aiwb_tools.py -v` 运行冲突、写入中断、重试和发布隔离测试。需要比对 PyPI 时，用本次构建的摘要只读查询正式索引。

```sh
python3.11 -B tools/environment/release_aiwb_tools.py gate --version 1.2.0 --sha256 "$digest"
```

与已发布的同版摘要一致时返回 `upload=false`，冲突则失败。`upload=true` 仅表示所查版本不存在。这些命令不创建标签或上传文件。

### 为下一版登记迁移起点

1. 以正式 PyPI 文件和已验证的发布记录为准。核对版本、发布标签指向的完整提交、wheel SHA-256，以及包内 `aiwb_tools/source.json` 的 `revision`。对解析后的清单使用 `(json.dumps(source, sort_keys=True) + "\n").encode()` 计算 SHA-256。
2. 按版本升序把上一正式版加入 [`RELEASES`](aiwb_catalog.py)，更新 [包版本](aiwb_tools/pyproject.toml)、[包说明](aiwb_tools/README.md)和[专项测试](tests/test_aiwb_tools.py)中的目标版本及预期起点。不要把尚未发布的候选摘要写入清单。运行时和演练共用这份清单，复验旧版时只选更早版本。
3. 对照正式 wheel 登记各版的 Skill 文件摘要、映射、`install_with` 和只读依赖。0.2.0 至 0.5.0、1.0.0 至 1.0.2 和 1.1.0 共用[四项 Skill 的清单](aiwb_skill_history.json)。清单变化时另存该版快照并固定摘要，保留旧版快照。运行时从包内读取历史来源。
4. 按上面的命令演练。缺少前版、版本重复、来源或摘要不符时先查明差异。正式安装示例在发布复验通过后再切换。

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
uvx --from "$wheel" aiwb-tools context check --version 1.2.0

# 或持久安装 CLI
uv tool install "$wheel"
aiwb-tools context install --python "$(command -v python3.11)"
aiwb-tools context check --version 1.2.0
```

在上面的测试终端中，移走本次专用的 uv 缓存、wheel 副本和 CLI。保留独立 Python、固定入口和 `~/.local/share/setup-aiwb-tools/releases/`。需要验证工具回滚时，请在另一个保留 CLI 的隔离环境中进行。

```sh
for part in cache dist tools bin; do
  if [ -d "${trial:?}/$part" ]; then mv "$trial/$part" "$trial/$part.saved"; fi
done
```

断网后进入临时 Git 工作树，按[离线使用固定入口](#离线使用固定入口)准备示例声明并验证预览、应用和检查。重复应用后应无变化。请勿移动日常环境中的 uv 目录。

### 用候选包迁移和回滚 Skill

在[隔离的 Bash 终端](#用本地-wheel-验证离线启动)中保留 `wheel`。将 `wheel110` 设为已下载的[正式 1.1.0 wheel](https://pypi.org/project/aiwb-tools/1.1.0/#files) 绝对路径。1.2.0 候选的 `skills list` 应显示原有四项和以下两项。两项都需手动调用，可分别安装，无需准备只读依赖。

- `reflect-bug` 用于分析缺陷为何漏测，随包附带 `references/lesson.md`。
- `review-lessons` 用于归并项目经验。优先沿用项目格式。没有既有格式或模板时，按触发条件、失败机制、证据和预防措施整理。经验记录留在项目内。

下例在空项目中验证 `test-design` 的升级。目录扩充时只更新登记，预览中不应出现 `plan_id`。若所选内容有变化，停下并按[升级和回滚分别确认](#有文件映射或依赖变化时)执行。不要把新增项混入 `update`。升级后可用 `apply` 单独增选。1.1.0 不认识新增项，保留它时回滚会停止并提示先撤销。可将下例中的 `reflect-bug` 全部换成 `review-lessons` 重跑。

```bash
(
  set -eu
  test "$(shasum -a 256 "$wheel110" | cut -d ' ' -f 1)" = ac64ad87ab55a6b43ade49e1ed987c5367c1e6d4173b3272ab2f88a98d2650ef
  cd "$(mktemp -d "$trial/project.XXXXXXXX")"
  git init -q
  old=(uvx --from "$wheel110" aiwb-tools)
  new=(uvx --from "$wheel" aiwb-tools)
  pick=(--only test-design)
  "${old[@]}" skills apply "${pick[@]}"
  "${old[@]}" skills check "${pick[@]}"
  "${new[@]}" skills list
  "${new[@]}" skills update "${pick[@]}" --dry-run
  "${new[@]}" skills update "${pick[@]}"
  "${new[@]}" skills check "${pick[@]}"

  "${new[@]}" skills plan --only reflect-bug
  "${new[@]}" skills apply --only reflect-bug
  "${new[@]}" skills check --only reflect-bug "${pick[@]}"
  "${new[@]}" skills remove --only reflect-bug --dry-run
  "${new[@]}" skills remove --only reflect-bug
  "${new[@]}" skills rollback "${pick[@]}" --dry-run
  "${new[@]}" skills rollback "${pick[@]}"
  "${old[@]}" skills check "${pick[@]}"
  "${old[@]}" skills remove "${pick[@]}"
)
```

演练其他版本时，在独立 HOME 和临时工作树中用对应的正式 wheel 建立旧版安装。升级、回滚和旧版检查须沿用这组目录。组合迁移按[原有显式选择](#迁移和回滚已有-skill)设置 `pick`，先在临时项目中准备好[只读依赖](#准备只读依赖)。本地候选和同版本的 PyPI wheel 可能有不同的来源提交和清单摘要，请保留原候选直至回滚完成。

#### 本地 wheel 迁移表

| 原工作树中的安装 | 用本地 1.2.0 wheel 执行 | 回退一步 |
| --- | --- | --- |
| 0.1.0 单个 `test-design` | 备份文件和登记，再更新资源 | 以升级时的整组选择回滚，用 0.1.0 检查文件 |
| 0.2.0 至 0.5.0、1.0.0 至 1.0.2、1.1.0 | 明确指定全部 `roots`，核验文件和依赖，按预览确认变更，备份后更新 | 用候选回滚，再用原版检查和管理 |
| 曾逐级迁移到 1.1.0 | 逐层核对工作树、版本顺序、选择、登记和备份。任一层无法核实时先修复来源或找回原备份 | 先退回 1.1.0，再逐级使用当时执行升级的 CLI |

例如从 0.5.0 依次升级到 1.0.0、1.0.1、1.0.2、1.1.0 和 1.2.0 后，保留所有备份和原来的选择。在同一隔离终端中将 `wheel050`、`wheel100`、`wheel101`、`wheel102`、`wheel110` 分别设为已核验的正式 wheel 绝对路径，`wheel` 指向候选。以下示例在这条升级链的工作树中执行，每一步先检查预览的版本和备份路径，再执行后两行。从全新 1.1.0 安装升到候选的项目只执行第一组。若出现 `plan_id`，按[回滚预览确认](#有文件映射或依赖变化时)。

```bash
pick=(--only test-design)
uvx --from "$wheel" aiwb-tools skills rollback "${pick[@]}" --dry-run
uvx --from "$wheel" aiwb-tools skills rollback "${pick[@]}"
uvx --from "$wheel110" aiwb-tools skills check "${pick[@]}"

uvx --from "$wheel110" aiwb-tools skills rollback "${pick[@]}" --dry-run
uvx --from "$wheel110" aiwb-tools skills rollback "${pick[@]}"
uvx --from "$wheel102" aiwb-tools skills check "${pick[@]}"

uvx --from "$wheel102" aiwb-tools skills rollback "${pick[@]}" --dry-run
uvx --from "$wheel102" aiwb-tools skills rollback "${pick[@]}"
uvx --from "$wheel101" aiwb-tools skills check "${pick[@]}"

uvx --from "$wheel101" aiwb-tools skills rollback "${pick[@]}" --dry-run
uvx --from "$wheel101" aiwb-tools skills rollback "${pick[@]}"
uvx --from "$wheel100" aiwb-tools skills check "${pick[@]}"

uvx --from "$wheel100" aiwb-tools skills rollback "${pick[@]}" --dry-run
uvx --from "$wheel100" aiwb-tools skills rollback "${pick[@]}"
uvx --from "$wheel050" aiwb-tools skills check "${pick[@]}"
```

一旦检查失败就停止。中断后用当步相同的 wheel、操作和完整选择重试。切换持久 CLI、回退固定入口和恢复机器配置分别按对应章节执行。

## 用外部 Profile 维护既有机器

已有可信的本机 Profile 时，可以直接预览。假设 `$HOME/demo.json` 中有 `demo-block`，运行 `uvx aiwb-tools@1.1.0 env plan --profile-file "$HOME/demo.json" --only demo-block`。持久安装后将 `uvx aiwb-tools@1.1.0` 换成 `aiwb-tools`。`plan`、`check` 和 `apply` 都需要绝对路径及至少一个 `--only`。先核对选中项和 `install_with` 带入的组件，再决定是否应用。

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

e=(uvx aiwb-tools@1.1.0 env)
# 或持久安装到隔离目录
# uv tool install aiwb-tools==1.1.0 || exit 1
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

更换 CLI 不会自动撤销受管资源。**仅换过 CLI** 时可直接回退。若还改过资源，先按[版本对照表](#1x-cli-兼容约定)分别恢复需要撤销的 Skill、固定入口、项目配置、知识绑定或机器配置。

**恢复机器配置。** 把 `backup` 设为要撤销的那次 `apply` 输出的备份 ID。若首次应用使用了 0.5.0 或 1.0.0 至 1.0.2，后来用 1.1.0 更新过，先用更新时的备份恢复旧块。若要撤销全部变更，继续按时间从新到旧恢复，最后用首次应用时的 v2 备份撤销登记和配置块。每次都先预览，确认后再执行第二行。

```sh
uvx aiwb-tools@1.1.0 env restore --backup "$backup" --dry-run
uvx aiwb-tools@1.1.0 env restore --backup "$backup"
```

离线时把 `uvx aiwb-tools@1.1.0` 换成 `uvx --from "$wheel" aiwb-tools`，其中 `wheel` 指向已核验的 1.1.0 wheel。恢复只处理受管块和登记，不降级外部软件或撤销安装器的副作用。

**退回持久 CLI。** 从 1.1.0 退回 1.0.2 时，先确认需要恢复的资源已分别处理。运行以下命令，确认输出 `aiwb-tools 1.0.2`。离线时把第一行替换为 `uv tool install --force "$wheel102"`，其中 `wheel102` 指向已核验的[正式 1.0.2 wheel](https://pypi.org/project/aiwb-tools/1.0.2/#files)。

```sh
uv tool install --force aiwb-tools==1.0.2
aiwb-tools --version
```

要退回 1.0.1，执行 `uv tool install --force aiwb-tools==1.0.1`，离线时使用 `uv tool install --force "$wheel101"`，其中 `wheel101` 指向已核验的[正式 1.0.1 wheel](https://pypi.org/project/aiwb-tools/1.0.1/#files)。用 `aiwb-tools --version` 检查。

要退回 1.0.0，执行 `uv tool install --force aiwb-tools==1.0.0`，离线时使用 `uv tool install --force "$wheel100"`，其中 `wheel100` 指向已核验的[正式 1.0.0 wheel](https://pypi.org/project/aiwb-tools/1.0.0/#files)。用 `aiwb-tools --version` 检查。

要退回 0.5.0，运行 `uv tool install --force aiwb-tools==0.5.0`，再用 `aiwb-tools --version` 核对。离线时改用 `uv tool install --force "$wheel050"`，其中 `wheel050` 指向已核验的[正式 0.5.0 wheel](https://pypi.org/project/aiwb-tools/0.5.0/#files)。

若要继续退回 0.4.0，运行 `uv tool install --force aiwb-tools==0.4.0`，或用 `uv tool install --force "$wheel040"` 安装已核验的[正式 0.4.0 wheel](https://pypi.org/project/aiwb-tools/0.4.0/#files)。0.4.0 没有 `env`。已回退时，仍可用上面的 `uvx` 命令恢复配置。需要用 0.5.0 恢复该版的备份时，将命令开头换成 `uvx aiwb-tools@0.5.0` 或 `uvx --from "$wheel050" aiwb-tools`。

## 正式发布和复验

沿用独立的 PyPI Trusted Publisher。项目名为 `aiwb-tools`，GitHub 仓库为 `blackfaced/ai-workbench`，工作流为 [publish-aiwb-tools.yml](../../.github/workflows/publish-aiwb-tools.yml)，环境为 `pypi-aiwb-tools`。GitHub 侧将该环境限制到 `aiwb-tools-v*` 标签，限制创建人并禁止改写和删除。保留 `setup-aiwb` 原有绑定与规则。

仅在上述配置完成、主线检查通过且获准发布后，创建指向该主线提交的专用版本标签。标签版本、包版本和 wheel 元数据必须一致。仅上传任务使用 OIDC。上传结果不确定时先查 PyPI。同版本同摘要跳过上传，摘要冲突则停止。

### 等待索引与处理失败

`verify` 立即查询指定版本，校验 wheel 文件名、撤回状态、SHA-256 和来源清单，再核对 [PyPI Simple 索引](https://pypi.org/simple/aiwb-tools/) 的 JSON 和 HTML 文件链接及摘要。两个入口各用独立的临时 HOME 和空缓存，从正式索引运行 `uvx aiwb-tools@<版本>` 和 `uv tool install aiwb-tools==<版本>`，核对实际版本。手动运行工作流时输入原始 `version` 和 `sha256`，只运行复验，不构建或上传。

- **索引未同步。** 首次可用时直接继续。版本或文件暂时不可见、下载遇到可重试的网络错误，或 uv 明确报告指定版本不存在时，当前作业依次等待 10、20、40 秒，之后每次最多 60 秒。版本查询、下载、索引检查与各场景安装共用 15 分钟，从首次查询起计时，包含请求耗时。作业总超时仍为 20 分钟。
- **安装时找不到版本。** 只有 uv 明确报告目标版本不存在，且尚未执行 CLI 操作时，脚本才用 `--refresh-package aiwb-tools` 刷新隔离缓存，重试只读版本探测或目标版本安装（含切换时的重装）。文件或摘要冲突、撤回、权限拒绝、解释器或依赖不兼容及其他未知错误均直接报错。已执行的项目操作不会重放。
- **等待超时。** 日志和 Actions 摘要记录版本、失败阶段（`stage`）、尝试次数（`attempts`）、累计等待（`waited`）、总耗时（`elapsed`）和末次原因（`last`）。核对 PyPI 文件及原始摘要后，仅重跑失败的 `verify`，或按下方示例在本地复验。不要重新打标签、重跑整条发布工作流或再次上传。

### 复验 PyPI 1.1.0

[发布工作流](https://github.com/blackfaced/ai-workbench/actions/runs/52901867592) 从 [`aiwb-tools-v1.1.0`](https://github.com/blackfaced/ai-workbench/tree/aiwb-tools-v1.1.0) 对应的提交 [`edcf4a2`](https://github.com/blackfaced/ai-workbench/commit/edcf4a2ca53350a54dd954c7cee7d872b70accbe) 构建，通过 423 项回归后发布了 [`aiwb_tools-1.1.0-py3-none-any.whl`](https://pypi.org/project/aiwb-tools/1.1.0/#files)。PyPI 文件、Actions 产物和按标签独立重建的 wheel 的 SHA-256 一致。[发布后复验](https://github.com/blackfaced/ai-workbench/actions/runs/52901867592/job/163781293891)自动重试 4 次，累计等待 130 秒后通过，未重复上传。

[独立迁移验收](https://github.com/blackfaced/ai-workbench/issues/341#issuecomment-8244861979)分别用 `uvx` 和 `uv tool install` 测试正式包和模板变更样例。每个入口下，两者各通过 8 组单项迁移、7 组组合迁移和 3 条连续升级链。每一步回滚后用恢复版本检查，最后用最初版本撤销。

- **PyPI 正式包**与 1.0.2 的 Skill 文件、映射和依赖一致。这两个版本之间的升级和回滚只切换登记，未触发 `--accept-plan`。
- **未上传的隔离样例**只改动 `test-design/assets/design-template.md` 并更新清单和 `RECORD`，CLI 保持不变。每种入口分别核验 17 个升级计划和 17 个回滚计划，验证了缺少确认时拒写、按方向确认后替换和恢复文件。0.1.0 单项迁移另走原文件备份路径。

在 AIWB 根目录使用 Python 3.11 和 uv 0.8.4 复验正式包。以下命令只下载并验证，核对输出的来源提交和 SHA-256，确认退出码为 0。内容变化样例需在[本地单独演练](#用候选包迁移和回滚-skill)。

```sh
digest=ac64ad87ab55a6b43ade49e1ed987c5367c1e6d4173b3272ab2f88a98d2650ef
python3.11 -B tools/environment/release_aiwb_tools.py verify --version 1.1.0 --sha256 "$digest"
```

### 复验 PyPI 1.0.2

[发布工作流](https://github.com/blackfaced/ai-workbench/actions/runs/52754128130) 从 [`aiwb-tools-v1.0.2`](https://github.com/blackfaced/ai-workbench/tree/aiwb-tools-v1.0.2) 对应的提交 [`3948ba7`](https://github.com/blackfaced/ai-workbench/commit/3948ba778c2d8061990278e055fab29fcb478cf8) 构建并发布了 [`aiwb_tools-1.0.2-py3-none-any.whl`](https://pypi.org/project/aiwb-tools/1.0.2/#files)。PyPI 文件与通过候选验收的 wheel 逐字节一致，共 195901 字节。

[Actions 正式复验](https://github.com/blackfaced/ai-workbench/actions/runs/52754128130/job/163280964409)和 macOS 本地复验各通过 69 项检查，覆盖 `uvx`、`uv tool install`、Skill 迁移、固定入口回滚、知识绑定及项目和机器配置恢复。[独立迁移验收](https://github.com/blackfaced/ai-workbench/issues/338#issuecomment-8221813442)另测了 7 个旧版的 13 组直接升级和 4 组连续升级，逐级回滚、原版检查和撤销均通过。

在 AIWB 根目录使用 Python 3.11 和 uv 0.8.4 执行下列命令。`verify` 只下载和验证，不构建或上传。确认输出的来源提交和 SHA-256 与发布记录一致，命令退出码为 0。

```sh
digest=037258b4c902d38a49732a496074a8045be6c26621d00e8163a6b572cacff922
python3.11 -B tools/environment/release_aiwb_tools.py verify --version 1.0.2 --sha256 "$digest"
```

### 复验 PyPI 1.0.1

[发布工作流](https://github.com/blackfaced/ai-workbench/actions/runs/52568709706) 从 [`aiwb-tools-v1.0.1`](https://github.com/blackfaced/ai-workbench/tree/aiwb-tools-v1.0.1) 对应的提交 [`d734262`](https://github.com/blackfaced/ai-workbench/commit/d734262cdc6f29cbfd3d2f8bd830160d9483079c) 构建并上传了 [`aiwb_tools-1.0.1-py3-none-any.whl`](https://pypi.org/project/aiwb-tools/1.0.1/#files)。[发布后复验](https://github.com/blackfaced/ai-workbench/actions/runs/52568709706/job/162659886287) 通过，覆盖两种 CLI 入口、从 0.x 和 1.0.0 迁移与回滚、项目配置和机器配置恢复。

要验证回滚所用的 1.0.1 wheel，在[相同环境](#复验-pypi-102)中使用 1.0.1 的正式摘要。

```sh
digest=01e1c18c26bf9cd9ac49a5a7af2ca7c57c97b4dc72748289a691728f1627908c
python3.11 -B tools/environment/release_aiwb_tools.py verify --version 1.0.1 --sha256 "$digest"
```

### 复验 PyPI 1.0.0

[发布工作流](https://github.com/blackfaced/ai-workbench/actions/runs/52438080198)从 [`aiwb-tools-v1.0.0`](https://github.com/blackfaced/ai-workbench/tree/aiwb-tools-v1.0.0)（提交 [`afcd3df`](https://github.com/blackfaced/ai-workbench/commit/afcd3dfb3ffa802a15f3b267f8e4024dabffabbd)）构建并上传了 [`aiwb_tools-1.0.0-py3-none-any.whl`](https://pypi.org/project/aiwb-tools/1.0.0/#files)（192747 字节）。PyPI 下载文件与通过候选验收的 wheel 逐字节一致。

[GitHub Actions](https://github.com/blackfaced/ai-workbench/actions/runs/52438080198/job/162221562368)、macOS 和禁网 Linux 容器各有 37 条通过记录，结果逐项一致。复验覆盖 `uvx` 与 `uv tool install` 两种入口、CLI 兼容性、五个 0.x 版本的迁移与回滚，以及项目快照、知识绑定和机器配置恢复。

需要核验 1.0.0 回滚包时，在同一环境中使用该版本的正式摘要。保留实际运行链接、提交、摘要和结果。

```sh
digest=85ca69a6720a87e66f577305c9b5097801f7571b2d1a0a5a3f98716b567123df
python3.11 -B tools/environment/release_aiwb_tools.py verify --version 1.0.0 --sha256 "$digest"
```

### 复验回滚所用的旧版

分别使用 [PyPI 0.5.0](https://pypi.org/project/aiwb-tools/0.5.0/#files) 和 [PyPI 0.4.0](https://pypi.org/project/aiwb-tools/0.4.0/#files) 的正式摘要。

```sh
digest050=2956bf37de6ed689d078226fa2948cb16e700938a47fbb41bc395c7c106161f6
python3.11 -B tools/environment/release_aiwb_tools.py verify --version 0.5.0 --sha256 "$digest050"
digest040=7ff2fe0b4de874320bf1747e0fd41a782a78647a2d33e9196119ced59959e924
python3.11 -B tools/environment/release_aiwb_tools.py verify --version 0.4.0 --sha256 "$digest040"
```

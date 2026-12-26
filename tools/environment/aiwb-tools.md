# aiwb-tools 0.2.0 项目级 Skill

在 macOS 或 Linux 上准备 Git、uv 和 Python 3.9 及以上版本，即可从 [PyPI](https://pypi.org/project/aiwb-tools/0.2.0/) 使用 `aiwb-tools`。无需克隆 AIWB、加载个人 Profile 或安装 `setup-aiwb`。

## 选择运行方式

用 `uvx` **临时运行**，在任意目录查看版本和可用的 Skill。

```sh
uvx aiwb-tools@0.2.0 --version
uvx aiwb-tools@0.2.0 skills list
```

如需**持久安装**，确保 uv 的工具目录在 `PATH` 中，再安装固定版本。

```sh
uv tool install aiwb-tools==0.2.0
aiwb-tools --version
```

安装、替换或卸载 CLI 都不改动项目。下文使用持久入口。临时运行时，将命令开头的 `aiwb-tools` 换成 `uvx aiwb-tools@0.2.0`。在目标 Git 工作树根目录运行以下命令可预览安装计划。

```sh
uvx aiwb-tools@0.2.0 skills plan --only test-design
```

从其他目录运行时，可在命令末尾加 `--project <项目根目录>`。每个工作树独立登记，不接受子目录或用户主目录。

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
- `plan` 和 `--dry-run` 不写项目、登记或备份。变更中断后，按错误提示用原版本、原动作和原选择重试，例如 `uvx aiwb-tools@0.2.0 skills update --only test-design`。中断期间检查不会通过。若中断发生在 0.1.0 的操作中，先用原版完成该操作。

## 维护者本地演练

从 AIWB 根目录运行，使用 Python 3.11、uv 0.8.4 及已获取的 `origin/main`。本地候选使用当前工作树的 CLI 和构建代码，从指定主线提交读取 Skill 和许可。要复现正式 0.2.0，请在 `aiwb-tools-v0.2.0` 对应的干净工作树中运行。其他提交会写入不同的来源信息，导致同版本摘要冲突。

记录工作树状态、资源提交和 wheel 的 SHA-256。构建完成后，可在临时 Git 项目中用 `uvx --from "$wheel" aiwb-tools skills plan --only test-design` 预览，或在隔离环境中用 `uv tool install "$wheel"` 持久安装。演练中断时请用同一个 wheel 重试。

```sh
out="$(mktemp -d)"
python3.11 -B tools/environment/release_aiwb_tools.py candidate --revision "$(git rev-parse HEAD)" --out-dir "$out"
python3 tools/environment/tests/regression.py
wheel="$out/aiwb_tools-0.2.0-py3-none-any.whl"
uvx --from "$wheel" aiwb-tools --version
uvx --from "$wheel" aiwb-tools skills list
digest="$(shasum -a 256 "$wheel" | cut -d ' ' -f 1)"
python3.11 -B tools/environment/release_aiwb_tools.py gate --version 0.2.0 --sha256 "$digest"
```

`candidate` 先从正式 PyPI 获取并核对 0.1.0 的固定摘要，从上游准备固定版本的只读依赖，再在独立临时 HOME、空缓存和临时 Git 项目中离线验证两种安装方式。检查缺失、重复安装、清除临时缓存、预览撤销和恢复原项目，并验证多选、共享依赖、两轮升级与回滚以及旧版检查和撤销。另用 `python3 -B tools/environment/tests/test_aiwb_tools.py -v` 运行冲突、写入中断、重试和发布隔离测试。`gate` 只读查询正式索引，`upload=true` 仅表示该版本不存在。已有同摘要发行物返回 `upload=false`，冲突则失败。这些命令不创建标签或上传文件。

## 正式发布和复验

沿用独立的 PyPI Trusted Publisher。项目名为 `aiwb-tools`，GitHub 仓库为 `blackfaced/ai-workbench`，工作流为 [publish-aiwb-tools.yml](../../.github/workflows/publish-aiwb-tools.yml)，环境为 `pypi-aiwb-tools`。GitHub 侧将该环境限制到 `aiwb-tools-v*` 标签，限制创建人并禁止改写和删除。保留 `setup-aiwb` 原有绑定与规则。

仅在上述配置完成、主线检查通过且获准发布后，创建指向该主线提交的专用版本标签。标签版本、包版本和 wheel 元数据必须一致。仅上传任务使用 OIDC。上传结果不确定时先查 PyPI。若已发布但验收失败，保留发行物，用工作流手动复验或以下只读命令，传入正式候选的原始摘要。

```sh
python3.11 -B tools/environment/release_aiwb_tools.py verify --version 0.2.0 --sha256 "$digest"
```

正式复验校验 PyPI 文件和来源清单，在隔离环境使用正式索引验证安装、检查、撤销及从旧版升级与回滚。记录实际运行链接、提交、摘要和结果。

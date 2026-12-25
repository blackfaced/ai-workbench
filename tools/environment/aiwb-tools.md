# aiwb-tools 0.1.0 项目级 Skill

在 macOS 或 Linux 上准备 Git、uv 和 Python 3.9 及以上版本。0.1.0 只提供 `test-design`。使用者不需要 AIWB 源码、个人 Profile 或 `setup-aiwb`。在本地候选包验收阶段，请使用维护者提供并核对过 SHA-256 的 wheel。

## 使用本地 wheel

在目标 Git 工作树根目录运行。先将 `wheel` 设为本地文件的绝对路径。选择临时运行或持久安装，两者使用同一份安装记录。

```sh
wheel=/absolute/path/aiwb_tools-0.1.0-py3-none-any.whl
uvx --from "$wheel" aiwb-tools --version
uvx --from "$wheel" aiwb-tools skills list
uvx --from "$wheel" aiwb-tools skills plan --only test-design
```

持久安装使用 `uv tool install "$wheel"`。确保 uv 的工具目录在 PATH 中，之后直接使用 `aiwb-tools`。下文示例采用持久入口，临时运行时把开头的 `aiwb-tools` 换成 `uvx --from "$wheel" aiwb-tools`。

正式发行后才可使用 `uvx aiwb-tools@0.1.0 --version` 或 `uv tool install aiwb-tools==0.1.0`。安装 CLI 本身不会激活任何 Skill。

## 安装、检查和撤销

```sh
aiwb-tools skills plan --only test-design
aiwb-tools skills apply --only test-design
aiwb-tools skills check --only test-design
```

- 默认检查当前目录，可用 `--project <项目根目录>` 指定另一工作树。子目录和用户主目录均不接受。每个工作树需要独立确认。
- `plan` 只读，显示来源、固定提交、文件摘要、入口和登记位置。首次安装预期为 `PREVIEW` 和 `missing`。检查缺失的安装返回非零。核对预览后再执行 `apply`。
- 受管目录为 `.agents/skills/test-design/`，包含 `SKILL.md`、`assets/design-template.md`、`agents/openai.yaml`。Claude Code 的 `.claude/skills/test-design` 通过相对链接指向同一个包。内容不依赖 uv 缓存。
- 本机记录存放在 `~/.local/share/aiwb-tools/projects/<项目绝对路径摘要>/test-design.json`。保留该记录，不要将这些受管目标加入 Git。复制或移动项目、丢失记录或改由其他工具维护后，不能靠字节相同重新认领。先在原位置撤销，再在新位置安装。
- `PASS` 和 `scope=project` 表示安装校验通过。分别在全新 Codex 和 Claude Code 会话中确认入口，再用 `$test-design` 或 `/test-design` 发起只读测试设计。包校验、入口发现与实际调用分别记录。CLI 不启动客户端，不写入信任设置。
- 如出现 `BLOCKED`，保留本地修改，按报错检查同名全局或项目副本、符号链接、受管文件及安装记录。先与原管理方处理冲突。安装或撤销中断时，先运行 `plan`，再按 `installing` 或 `removing` 重试原命令。

撤销前先预览。只有本次工具创建且仍可证明归属的文件和入口可以删除。撤销完成后再按需运行 `uv tool uninstall aiwb-tools` 删除持久 CLI。0.1.0 不支持跨版本升级或回滚。

```sh
aiwb-tools skills remove --only test-design --dry-run
aiwb-tools skills remove --only test-design
```

## 维护者本地演练

从 AIWB 根目录运行，使用 Python 3.11、uv 0.8.4 及已获取的 `origin/main`。本地候选使用当前工作树的 CLI 和构建代码，从指定主线提交读取 Skill 和许可。记录工作树状态、资源提交及本次输出的 SHA-256。合并后重新构建会写入新的来源提交。

```sh
out="$(mktemp -d)"
python3.11 -B tools/environment/release_aiwb_tools.py candidate --revision "$(git rev-parse HEAD)" --out-dir "$out"
python3 tools/environment/tests/regression.py
wheel="$out/aiwb_tools-0.1.0-py3-none-any.whl"
digest="$(shasum -a 256 "$wheel" | cut -d ' ' -f 1)"
python3.11 -B tools/environment/release_aiwb_tools.py gate --version 0.1.0 --sha256 "$digest"
```

`candidate` 在独立临时 HOME、空缓存和临时 Git 项目中离线验证两种安装方式。检查缺失、重复安装、清除临时缓存、预览撤销和恢复原项目。另用 `python3 -B tools/environment/tests/test_aiwb_tools.py -v` 运行冲突、写入中断、重试和发布隔离测试。`gate` 只读查询正式索引，`upload=true` 仅表示该版本不存在。已有同摘要发行物返回 `upload=false`，冲突则失败。这些命令不创建标签或上传文件。

## 正式发布前的独立配置

首次发行由维护者在 PyPI 为新项目配置待生效的 Trusted Publisher。项目名为 `aiwb-tools`，GitHub 仓库为 `blackfaced/ai-workbench`，工作流为 [publish-aiwb-tools.yml](../../.github/workflows/publish-aiwb-tools.yml)，环境为 `pypi-aiwb-tools`。GitHub 侧将该环境限制到 `aiwb-tools-v*` 标签，限制创建人并禁止改写和删除。保留 `setup-aiwb` 原有绑定与规则。

仅在上述配置完成、主线检查通过且获准发布后，创建指向该主线提交的专用版本标签。标签版本、包版本和 wheel 元数据必须一致。仅上传任务使用 OIDC。上传结果不确定时先查 PyPI。若已发布但验收失败，保留发行物，用工作流手动复验或以下只读命令，传入正式候选的原始摘要。

```sh
python3.11 -B tools/environment/release_aiwb_tools.py verify --version 0.1.0 --sha256 "$digest"
```

正式复验校验 PyPI 文件和来源清单，在隔离环境使用正式索引安装、检查、撤销。记录实际运行链接、提交、摘要和结果。

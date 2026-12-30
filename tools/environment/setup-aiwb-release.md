# setup-aiwb 发布与复验

[发布工作流](../../.github/workflows/publish-setup-aiwb.yml) 只在创建专用版本标签时允许上传。普通 push 和 PR 沿用现有检查。手动运行 **Publish setup-aiwb** 只复验已发布版本。日常使用 [PyPI 上的 setup-aiwb 0.2.2](https://pypi.org/project/setup-aiwb/0.2.2/)，按[全局安装说明](../../skills/README.md#global-setup-for-new-projects)安装，或[从 0.2.1 升级和回滚](../../skills/README.md#upgrade-from-021-or-roll-back)。

## 本地演练，不上传

在仓库根目录使用 Python 3.11、Git 和 uv 0.8.4。需要访问 PyPI 和 GitHub 上的固定依赖。先更新本地 `origin/main`，选取已合入主线的提交。构建使用该提交的 Skill 资源和工作树中的安装器、版本及 README。准备补丁时可演练未提交的安装器改动，请记录工作树差异。正式发布前须在合入后的干净提交上重新构建并验收。

用本地 0.2.2 wheel 验证全新安装，以及从 0.2.1 升级、备份和回滚。手动步骤见[本地 wheel 演练](../../skills/README.md#test-an-upgrade-and-rollback-with-the-local-022-wheel)。

```sh
script=tools/environment/release_setup_aiwb.py
revision="$(git rev-parse HEAD)"
version="$(python3.11 -c 'import tomllib; print(tomllib.load(open("tools/environment/setup_aiwb/pyproject.toml", "rb"))["project"]["version"])')"
out_dir="$(mktemp -d)"
python3.11 -B "$script" candidate --tag "setup-aiwb-v$version" --revision "$revision" --out-dir "$out_dir"
python3 tools/environment/tests/regression.py
```

`--tag` 只传入待核对的名称，不创建 Git 标签。确认两条命令均成功后，比较候选包与正式索引。下面的 `gate` 只报告结果。

```sh
digest="$(shasum -a 256 "$out_dir/setup_aiwb-${version}-py3-none-any.whl" | cut -d ' ' -f 1)"
python3.11 -B "$script" gate --version "$version" --sha256 "$digest"
```

- `upload=true` 表示该版本尚未发布。脚本到此停止。
- `upload=false` 表示已下载到摘要相同的发行物，可直接复验。
- 同版本不同摘要、已撤回的文件或索引访问异常会阻止发布。新提交会改变 wheel 里的资源版本，重建旧版本可能触发冲突。请保留原发行物，单独按其验收摘要复验。

## 只复验正式版本

在 Actions 中从主线手动运行，填入版本号和已验收 wheel 的 SHA-256。也可在仓库根目录执行以下 `verify` 命令，无需本地构建或上传。

[0.2.2 发布工作流](https://github.com/blackfaced/ai-workbench/actions/runs/52568710129) 从 [`setup-aiwb-v0.2.2`](https://github.com/blackfaced/ai-workbench/tree/setup-aiwb-v0.2.2) 对应的提交 [`d734262`](https://github.com/blackfaced/ai-workbench/commit/d734262cdc6f29cbfd3d2f8bd830160d9483079c) 构建并上传了 [`setup_aiwb-0.2.2-py3-none-any.whl`](https://pypi.org/project/setup-aiwb/0.2.2/#files)。[发布后复验](https://github.com/blackfaced/ai-workbench/actions/runs/52568710129/job/162657002497) 已通过。

```sh
python3.11 -B tools/environment/release_setup_aiwb.py verify --version 0.2.2 \
  --sha256 a87c215494a0188a6d07a7cedf922a3a1f886152cd79b4435a532caa01067fa2
```

脚本限次等待 PyPI 可见并核对下载文件。它从目标 wheel 读取 `PREVIOUS`，在两个独立的临时 HOME、空 uv 缓存和空 Git 项目中分别测试首次安装与升级回滚。预期输出 `PASS fresh installation` 和 `PASS upgrade, backup and rollback`。复验 0.2.2 时，从 0.2.1 升级，检查两个全局入口、备份及受管文件，回滚后用 0.2.1 检查。目标项目应保持不变。

如需核对回滚所用的 [0.2.1 正式包](https://pypi.org/project/setup-aiwb/0.2.1/#files)，使用该版本的摘要。此时复验的路径为 `0.2.0 → 0.2.1 → 0.2.0`。

```sh
python3.11 -B tools/environment/release_setup_aiwb.py verify --version 0.2.1 \
  --sha256 9b232677e80dafd558cba977e0f8f7c07949119ad4e07326d424484b66ce12db
```

## 首次启用自动发布

由仓库和 PyPI 项目维护者完成一次性配置。

1. 在 GitHub 为 `setup-aiwb-v*` 配置标签规则，仅允许发布维护者创建并限制更新和删除。在 `pypi` 环境仅允许匹配该模式的标签部署，按需设置审批人。先核对保护规则，再允许发布。
2. 在 PyPI 已有项目 `setup-aiwb` 的 Publishing 页面添加 GitHub Trusted Publisher。Owner 填 `blackfaced`，Repository 填 `ai-workbench`，Workflow 填 `publish-setup-aiwb.yml`，Environment 填 `pypi`。参见 [PyPI 配置](https://docs.pypi.org/trusted-publishers/adding-a-publisher/)和 [OIDC 发布权限](https://docs.pypi.org/trusted-publishers/using-a-publisher/)。
3. 仅 `publish` 任务持有 `id-token: write`。该任务不检出源码，只下载本次验收的唯一 wheel，复核文件名和摘要后交给 PyPA 发布动作。无需配置长期 PyPI Token。

## 正式发布与失败恢复

确认新版本的 `setup_aiwb/pyproject.toml`、`setup_aiwb/cli.py` 中的升级起点及相关测试已合入主线。维护者在确认要发布时，向远端推送指向该提交的 `setup-aiwb-vX.Y.Z` 标签，版本须为三段数字且与项目和 wheel 元数据一致。每个版本串行处理。

构建或回归失败时检查对应步骤，修复后重新验收。上传结果不明时先查 PyPI 上的文件和摘要。若已发布但验收失败，保留现有发行物，用原始摘要单独复验。若已确认发行物有误，修复后另发新版本。首次正式运行后记录 Actions 链接、标签、提交、升级起点、摘要、PyPI 链接和验收结论。

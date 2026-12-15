# 配置与来源

## 用法和边界

中文命令与兼容别名以 [Skill 命令表](../SKILL.md#命令) 为准；记录 ID、更正和撤回规则见 [记录命令](record-commands.md)。
- `读 任务名`：唯一匹配直接读取，同名先选。
- `读 任务名，看看我对 主题 的理解与疑问`：读回后调用固定版本的理解 Lens；普通“读”保持上下文恢复。
- 已读回唯一任务后，`记：原文` 保存这条明确指定的内容。
- `记一下刚才的讨论` 先预览精确摘要，用户确认后保存。

AIWB 维护触发词、名称/别名定位与客户端接线。项目接班用[任务恢复接口](resume.md)读取已选任务与项目证据。
MemoryNexus 的 `daily.py`、CLI、私有 binding 和 ledger 仍由其原安装 owner 管理。
本入口不加入默认 Profile。显式 [按任务同步](sync.md) 复用 MemoryNexus 的单次刷新；配对、传输配置和后台刷新由原入口管理。

## 安装与升级

按已固定的 AIWB 源版本中 `skills/README.md#installation-policy` 选择版本和客户端范围。
一般项目按项目启用；若 owner 明确要求在任意新 Codex 聊天按名称接续，可仅将本入口作为个人全局例外安装到 `~/.codex/skills/memorynexus-task-entry/`。
此例外不改变其他 Skill 的项目激活默认值。
Traex 按所选项目启用完整资源，例如 `<项目>/.trae/skills/memorynexus-task-entry/`，并用其原生 `skills/list` 与实际新会话分别验证。新写入需 owner 提供 `client:"traex"` 的独立私有 binding；它可指向同一已核验任务及 pinned 运行包，不能改写已有 Codex binding、运行包身份或个人默认索引来冒充接入。

交接仓库地址、完整源 SHA 或不可变包加内容摘要、下面的资源清单、仓根 Apache-2.0 LICENSE 与验证范围。
未提交的工作树不是已发布版本，不能以基线 SHA 冒充本次新增字节。

本 Skill 的完整资源为 `SKILL.md`、`scripts/lookup.py`、`scripts/binding_runtime.py`、`scripts/resume.py`、`scripts/brief.py`、`scripts/sync.py`、`references/setup.md`、`references/task-index.example.json`、`references/understanding-lens-source.json`、`references/record-commands.md`、`references/resume.md`、`references/sync.md`。
本页的 AIWB 安装约定是源仓导航，安装后按记录的固定源查阅；日常运行只需要本 Skill、名称目录和既有 MemoryNexus 绑定/运行包。
升级前比较目标的已登记摘要；无归属或有用户编辑时停止。备份原文件与清单，验证新资源完整后切换，保留备份用于恢复。
不复制个人目录进 Git，不修改 binding 或自动替换仍有 pending 请求的运行包。

## 显式绑定

直接使用已验证的原生安装包及当前明确选择的任务。先核对上游完整安装清单。可从本 Skill 的 `scripts/binding_runtime.py` 调用 `bound_entry({"task_id": task_id, "binding": absolute_binding}, pin=package_sha256)`。任务 UUID 和完整包摘要分别取自已选项目任务与可信安装记录，不从待核绑定反推。按返回路径读取上游 `SKILL.md`、同版 `PROTOCOL.md` 和 `references/daily-interface.md` 后遵循原协议。缺绑定、资源或核验失败时停止，不切换身份、创建任务或回退同名副本。读取路径不授予写权。

若本轮还要接续已有项目检查点，按[用显式绑定继续项目任务](resume.md#用显式绑定继续项目任务)执行只读恢复。

## 理解 Lens 资源

AIWB 只接线，Lens 规则仍由 MemoryNexus 维护。可选规则依赖的仓库、完整 revision、路径和 SHA-256 见 [来源清单](understanding-lens-source.json)，其版本与下方运行包版本独立。

启用理解入口时，从该仓库的固定 commit 导出源快照到 `~/.local/share/memorynexus/skill-sources/<revision>/`，保留原目录和 LICENSE，使 Lens 的相对引用仍指向同一版本。记录实际源身份与内容摘要，核对清单指定的 Lens 摘要；目标已存在时先验证归属和内容，避免覆盖用户改动。源快照仅供读取规则，不执行其中代码，也不加入客户端 Skill 自动发现目录。

这项接入不升级已绑定的 Python/helper/binary，不重新 pin binding。缺少可选规则时普通读/记仍沿用既有合同。维护验收分别记录入口资源校验、一次指定主题的真实只读试用、用户对观察是否有用的反馈；技术成功不等于用户已认可效果。

## 私有任务目录

默认文件为 `~/.local/share/memorynexus/task-index.json`；目录0700、文件0600。
以 [字段样例](task-index.example.json) 为模板，替换为已存在的真实 task ID 和 binding 绝对路径；样例本身不可用作任务绑定。
核对 binding.task_id 和原 task config 一致后再登记；owner 必须明确授权登记该任务。
项目接班使用的目录项须登记对应 Issue 的 GitHub `issue_url`。从项目原有定义或 owner 已核实的任务关联取得 URL。只按名称读取的既有目录项可省略该字段。
目录保存任务定位、绑定和 Issue 指针。任务正文、聊天及凭据留在原位置。
允许不同 task ID 使用同名/别名，查找会返回选择列表；同一 task ID 重复登记报错。
名称按 Unicode NFKC、大小写与空白规范化后精确匹配，不做模糊语义搜索或扫描其他目录。
未知任务不自动新建；读取失败不更换账本。没有已加载任务的“记”先问目标任务。

## 运行合同和验证

使用 owner 提供且验证过的 MemoryNexus 版本包及 pinned Python/binary/package 身份。
按绑定里的运行包版本查阅其随附的 `references/daily-interface.md`。新准备的运行包可查阅 [固定上游日常接口](https://github.com/blackfaced/MemoryNexus/blob/588105469069b0cfb735515beb5b2cb05eb6e536/integrations/task-memory/memorynexus-task-memory/references/daily-interface.md)。
该上游运行包保留 MIT 许可证，AIWB 不重分发其实现；它的版本身份与本适配层源身份分别记录。
`read`（含 record_ids）以及 `stage --action record|correct|retract` / `apply` 的 schema、授权、幂等和 pending 语义由原合同负责，本 Skill 仅映射用户意图。

源内可执行 `python3 -B -m unittest discover -s skills/memorynexus-task-entry/tests -v`。为恢复夹具设置 `AIWB_REPORT_RESUME_SIZES=1` 可同时报告读取次数和输入大小。
安装后先验证原生发现，再用仅含短任务名的新会话实际读回；明确正文的保存仅在隔离任务验收，保留实际 ID/状态和读回证据。
新增命令用私有隔离 index/binding/ledger 验证：列任务不打开 binding，读/接上/记保持原语义；列记录与单条读取保留状态和遗漏；改生成新修订，撤回整链后正文不再可用；看理解只显示，记忆帮助不读写账本。测试 index 显式用 `--index`，不注册到个人目录；被引用的中文命令正文不授权执行。成功路径与失败/冲突分别记录，helper 验收不冒充新客户端的自然语言路由验收。
同名查找测试只证明定位器返回选择，真实用户选择回合另记。
CLI 新会话不等于 Desktop 原会话下一轮或其他客户端已验收；本机、其他机器与新安装覆盖分别报告。
同步验收使用两端各自的隔离账本和未订阅对照任务。检查中文触发、两端原 ID、回执、断线和重试。公开结果记在对应 GitHub issue。

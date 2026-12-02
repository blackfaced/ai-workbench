# Agent 驾驭工程课程采纳方案

- Domain: coding, learning
- 用途：判断哪些课程建议已有工程依据，哪些还需要试点。[采纳决策表](#采纳决策表)记录理由和适用范围，[父规格 #161](https://github.com/blackfaced/ai-workbench/issues/161) 及子票记录执行进度。
- 阅读与核对范围：初评基线为 `e5e0c6e`，当时另核对了按需接入任务记忆与证据来源的 [PR #156](https://github.com/blackfaced/ai-workbench/pull/156)。结课补读于 2026-11-07 完成。本文对照[文档入库时的主线 `512f022`](https://github.com/blackfaced/ai-workbench/commit/512f0222bbf3f191db942778dc9fca785742a2b7)核对已合入的能力，各次试点结论仅适用于记录中的候选和客户端。

优先改善现有项目的任务启动与跨会话接班。预期收益是减少重复解释、上下文搬运和催问，同时维持交付质量。deliver-spec 与 implement 已分别承担整体交付和局部返修，双层循环的对应关系见[学习心得](agent-harness-learning.md)。首个试点以一次真实交付和针对性失败恢复检验方法。可比较的同类任务积累到 [#107](https://github.com/blackfaced/ai-workbench/issues/107)，节省量目前未知。

## 课程阅读范围与可采纳机制

课程来源为徐昊的[《Agent 驾驭工程之美》](https://time.geekbang.org/column/intro/101181701?tab=catalog)。2026-11-07 已读完 **34/34 篇页面文字**，包括开篇词、直播文字整理、01—30 讲、结束语和结课测试说明。最后补读了第 30 讲、结束语和测试说明。直播仅覆盖文字整理。工程效果另按项目试点核验。

下表分别记录课程机制与 AIWB 适配判断；后者是结合仓库约束提出的建议。这里不保存课程全文、插图或示例代码，也不将课程中提到的产品功能、统计数值和行业预测当作独立核验过的事实。

| 已读章节 | 值得采纳的机制 | AIWB 适配判断 |
| --- | --- | --- |
| [开篇词](https://time.geekbang.org/column/article/1007731) | 为重复任务组织意图、知识、检查和状态，积累可复用工作方式。 | 优先选择重复且可验收的真实任务试用，效果由项目证据判断。 |
| [直播回放文字整理](https://time.geekbang.org/column/article/1010742) | 区分通用执行循环与面向业务的外部配置，把专业经验接入行动与反馈。 | 把投入放在项目知识和可验证工具上，复用客户端执行能力。 |
| [01 操控循环](https://time.geekbang.org/column/article/1007794) | 任务安排与局部质量反馈分层；执行后根据检查结果调整。 | 让客户端负责执行循环；在项目中提供目标、检查入口和完成条件。 |
| [02 四个子系统](https://time.geekbang.org/column/article/1007826) | 从指令、工具与技能、环境、状态检查缺口；区分确定性检查与语义判断。 | 复用上下文配置、工具和测试；不能用模型自述代替运行结果。 |
| [03 从零搭建案例](https://time.geekbang.org/column/article/1009254) | 先设计任务分工与数据交换，再确定各组件读写的状态。 | 项目事实决定目录和数据归属；先跑通一个完整任务，不照搬示例目录。 |
| [04 封装技能](https://time.geekbang.org/column/article/1009998) | Skill 同时说明执行、检查、调整，以及与外部状态的交接。 | 状态输入、输出和写入方要明确；脚本调用与元数据按客户端实际能力验证。 |
| [05 六个最佳实践](https://time.geekbang.org/column/article/1010541) | 单一知识来源、分层读取、环境可复现、减少重复人工纠错。 | 根入口保持简短，指向项目真源；确定规则优先使用已有工具检查。 |
| [06 知识固化](https://time.geekbang.org/column/article/1011295) | 把试错得到的方法写入持久工件，并消除重复职责。 | 经验证的项目经验留在项目；有适用边界的通用机制才进入 AIWB。 |
| [07 需求模糊](https://time.geekbang.org/column/article/1012101) | 明确约束、完成条件和边界情况，减少执行中的猜测。 | 单次需求进入项目任务说明；只有长期适用约定进入项目指令。 |
| [08 隐式约定](https://time.geekbang.org/column/article/1012725) | 记录冲突时如何取舍及其理由，区分项目原则与模块决策。 | 复用工程原则与现有 ADR；不新增另一份同义宪章。 |
| [09 信息散落](https://time.geekbang.org/column/article/1013301) | 把外部知识视为需要维护的依赖，记录来源和更新条件。 | 在已有知识载体补来源、版本及复核触发；同步需识别冲突，不自动覆盖用户修改。 |
| [10 虚假胜利](https://time.geekbang.org/column/article/1014410) | 分离执行与完成判定，用原始记录核对实际覆盖。 | 验证器读取真实产物与独立依据；仅检查 Agent 自填统计不足以证明完成。 |
| [11 指令文件腐化](https://time.geekbang.org/column/article/1015204) | 规则需要适用条件、冲突处理和退役机制，治理不能只增加条目。 | 复用现有规则和经验生命周期，保留替代关系；不凭行数或新旧顺序裁决。 |
| [12 前馈痴迷](https://time.geekbang.org/column/article/1016080) | 添加要求时先明确怎样检查结果，再决定怎样指导执行。 | 用可执行检查或明确语义判据补反馈；写了检查说明仍不等于执行过检查。 |
| [13 反馈过载](https://time.geekbang.org/column/article/1016964) | 按对交付的影响区分反馈，压缩无关输出。 | 汇总优先呈现阻塞失败并链接原始日志；不得为收敛自行降低既有门禁。 |
| [14 上下文倾倒](https://time.geekbang.org/column/article/1017556) | 通过索引、分层、按需读取与有损压缩管理上下文。 | 先定位代码和资料，保留关键合同原文及摘要的回查路径。 |
| [15 上下文焦虑](https://time.geekbang.org/column/article/1018504) | 用有界阶段和检查点保存进度、理由、验证及未决事项。 | 复用客户端压缩与项目交接记录；恢复时核对候选和环境，不能只信摘要。 |
| [16 跨会话知识丢失](https://time.geekbang.org/column/article/1019406) | 进度和交付物之外，还要传递用户偏好、执行发现与决策。 | 区分事实、建议和已接受决策；经相应授权进入所属项目的现有知识载体。 |
| [17 状态污染](https://time.geekbang.org/column/article/1020113) | 临时执行数据与可复用知识分开，经证据核对后再整合。 | 明确写入所有权与采纳条件；多个 Agent 共享文件本身并不能保证隔离。 |
| [18 环境漂移](https://time.geekbang.org/column/article/1020522) | 记录并固定可控依赖，对不可控外部服务设接口边界。 | 复用固定提交的项目激活与环境检查；普通依赖声明、可变 tag 或镜像名不能直接视为锁定证据。 |
| [19 模式复制漂移](https://time.geekbang.org/column/article/1021042) | 新范例、架构检查、存量违规基线和逐步清理共同阻止旧模式扩散。 | 在授权改造范围建立增量检查；范例需可验证，不能借接触旧代码扩张重构范围。 |
| [20 Skills 最佳实践](https://time.geekbang.org/column/article/1021894) | 明确触发与相邻任务边界，按任务风险选择自由度，按职责拆分。 | 扩充既有正负触发用例；客户端元数据不可只按课程示例修改。 |
| [21 示例驱动与锚定](https://time.geekbang.org/column/article/1022682) | 用模板约束输出、流程图表达分支、结构图说明依赖边界。 | 只为具体难点增加范例或图，并配检查；保留项目已选流程与技术栈。 |
| [22 内建质量](https://time.geekbang.org/column/article/1023771) | 人确定方向与标准；按动作影响选择介入点；硬约束应有执行边界。 | 沿用实际客户端的权限机制和已有授权；不新增一套全局审批或工具网关。 |
| [23 自我改进](https://time.geekbang.org/column/article/1024389) | 评估触发、质量与效率；比较版本及不带技能的表现；据证据维护和退役。 | 将已有小规模对照经验复用到重要 Skills，明确净收益和失效条件。 |
| [24 Loop Engineering](https://time.geekbang.org/column/article/1024966) | 把目标、完成判据、进展和停止或升级条件放进长任务循环。 | 使用客户端已有能力；不能靠删要求、改判据或隐藏失败满足完成条件。 |
| [25 多 Agent 编排](https://time.geekbang.org/column/article/1025999) | 以固定分工、独立并行收益或上下文隔离解释拆分价值。 | 评估交接与验证成本；文件存在不等于本轮完成，单上下文的双角色不等于独立审查。 |
| [26 构造内部 Harness](https://time.geekbang.org/column/article/1026795) | 仅在既有循环、上下文或工具策略确实不满足需求时考虑定制。 | AIWB 保持配置工具定位；先证明具体缺口，不能把课程当作自建运行时的理由。 |
| [27 Agent First Workspace](https://time.geekbang.org/column/article/1027541) | 工作区提供目标、做法、状态、完成条件；导航连接原始事实、派生索引与经验。 | 用短入口指向代码、配置、项目文档和记录；避免维护另一份代码事实库。 |
| [28 课程自身的 Harness](https://time.geekbang.org/column/article/1028270) | 分离资料、提纲与成稿；自动收集和交叉核对支持人的观点判断。 | 学习资料索引服务于工程决策；提案、接受结论与实施结果分开，避免草稿污染约定。 |
| [29 遗留系统实践一](https://time.geekbang.org/column/article/1029430) | 从实际代码出发，以职责、接口、依赖、数据所有权组织知识，再补业务解释。 | 先用代码图定位边界，再核对源码与真实行为；不等待全量业务文档补齐才开始改进。 |
| [30 遗留系统实践二](https://time.geekbang.org/column/article/1029982) | 由具体任务暴露知识缺口；从接口追到分支和副作用，设计回归案例，以运行结果订正行为记录。 | 复用 test-design 的合同、调用关系和独立判据；未知行为先观察并标明待裁决，不能由实现和派生流程图共同决定正确答案。 |
| [结束语](https://time.geekbang.org/column/article/1030948) | Skill 或模板可承载循环结构，设计者仍须理解各环节失效的原因。 | 复用已验证流程，在授权范围自动诊断和返修。目标冲突、验收标准和重要取舍由相应负责人决定。 |
| [结课测试说明](https://time.geekbang.org/column/article/1030954) | 用选择题检查概念理解。 | 该页计入阅读范围，实际工程收益另由真实任务验证。 |

## 结课补读后的收敛（2026-11-07）

第 30 讲展示了将流程拆成 Skills 并从项目入口发现的做法。结束语保留了用 Skill 或模板固化结构的空间，强调维护者要能判断哪里失效、该改什么。AIWB 选择固化已验证的通用步骤，让项目绑定自己的输入和检查。

| 补充判断 | 复用位置 | 验收时看什么 |
| --- | --- | --- |
| 知识随任务补充 | 项目已有领域文档与测试设计；代码图定位后核对源码和实际入口 | 只补本次所需的分支、外部调用、状态变化与未知条件；派生图关联来源版本，代码变化后能定位需复核部分。 |
| 描述现状与认定正确分开 | [test-design](../skills/test-design/SKILL.md) 的旧合同、独立判据及未决缺口 | 当前行为与需求冲突时保留双方证据；探针观察不能直接升级为应保持的业务合同。 |
| 避免自我证明 | 既有验收记录、已核验样本、真实调用方与相关失败用例 | 至少用独立来源核对重要预期；选择能够识别目标错误的负例，不能只核对流程图和测试是否一一对应。 |
| 入口说明能做什么 | [项目上下文接入](../skills/setup-aiwb/references/project-context.md) 与项目原有导航 | 新会话从短任务找到适用入口、前置条件、产物与验证方式；只补导航缺口，不要求每个项目另写完整能力目录。 |
| 把人判断放在需要的位置 | 原有需求负责人、验收权限和客户端授权 | 常规取证、执行、诊断与有界返修自动推进；目标冲突、合同变更和未知业务含义交给相应负责人，不增加逐步确认。 |

本轮阅读核对发现，test-design 已明确禁止从实现倒推业务正确性，要求独立判据和能识别目标错误的用例。第 30 讲提供的是应用场景与反思角度，不能把这些已有要求重新包装成待建能力。试点实现和验收继续留所属项目；本轮没有修改试点票据或任务状态。

## 全文阅读后的方案补充

最初的三个增量方向仍适用，实施内容需要增加以下约束。它们是本次综合判断，不是声称仓库已缺少这些能力；落地时继续先检查已有实现。

| 补充点 | 最小落点 | 验收问题 |
| --- | --- | --- |
| 知识依赖与规则生命周期（09、11） | 在现有项目文档记录真源、版本或核验时间、适用范围、更新触发和替代关系。没有外部依赖的项目无需新增 SOURCE 文件。 | 来源变化后能否定位受影响规则？冲突是否显式保留？失效记录是否停止被当成当前规则？ |
| 反馈分级（10、12、13） | 用项目现有验收记录区分阻塞、需要裁决的建议和普通信息；摘要链接完整失败证据。 | 能否定位第一项真实阻塞？是否仍保留全部要求、首次失败和未执行项？ |
| 检查点与状态采纳（15、16、17） | 用项目原有交接载体记录候选、进度、决策理由、验证和未决事项；临时观察经核对再采纳。 | 新会话能否正确续做？能否拒绝过期结果、零处理假成功和未经验证的结论？ |
| 模式基线（19、21） | 一个可运行范例、少量架构不变量检查和必要的存量违规基线；新项目从零违规开始。 | 新增旧模式能否被拦住？是否保留旧合同？是否避免以扩大基线掩盖新违规？ |
| 有界执行与效果评估（20、23—26） | 在原生客户端能力内写清完成条件、无进展判据和实际可用的预算边界，沿用 Skill 对照验证。 | 能否报告尚未完成的部分并在边界处停止？新增 Skill 或多 Agent 是否有可观察收益？ |

已有工程先选一个反复出错的任务，验证改进能否解决它。新项目的导航、检查和范例在第二项目验证支持推广后，纳入选定的创建入口。长任务、多会话或外部知识依赖出现时，再启用相应的记录和维护方式。

## 已有能力与增量方向

| 需要解决的问题 | 现有入口或证据 | 建议的最小增量 |
| --- | --- | --- |
| 局部完成与整体交付脱节 | [deliver-spec 双层反馈](../skills/deliver-spec/SKILL.md#development-feedback-loops)、[上游 implement 来源](../skills/matt-pocock-skills.md#selected-source-handoff)、[规格交付触发 #167](https://github.com/blackfaced/ai-workbench/pull/167) | 两次 Claude Code 新会话在收到规格交付请求后自行加载 Skill，首次只读，计划获确认后实施。普通请求的实际入口见下方[采纳决策表](#采纳决策表)。[当次候选与观察](https://github.com/blackfaced/ai-workbench/issues/186#issuecomment-6856178056) |
| 规则难找、上下文丢失 | [setup-aiwb](../skills/setup-aiwb/SKILL.md)、[项目上下文](../skills/setup-aiwb/references/project-context.md)、[ADR 0013](../decisions/0013-project-owned-agent-context.md) | 接入时核对任务目标、执行入口、当前状态来源与完成条件是否都能找到；只补缺项。 |
| 做完但没有可靠验收 | [test-design](../skills/test-design/SKILL.md)、[self-test-report](../skills/self-test-report/SKILL.md)、[单 Issue 试用](single-issue-trial.md) | 将每个重要约束对应到现有测试或可观察证据；保留无法自动判定的人工标准。 |
| 反复纠正同一错误 | [reflect-bug](../skills/reflect-bug/SKILL.md)、[review-lessons](../skills/review-lessons/SKILL.md) | 沿用经验验证、收敛与退役；课程观点先作为候选，不能直接标成项目已验证经验。 |
| 不知道规则是否有收益 | [Writing Docs 对照验证](../docs/testing/writing-docs-2026-10-15.md)、[实际 Skill 调用观察](../docs/testing/evidence/spec-366/client-test-design/observations.md) | 复用已有对照和独立判据，补充重要 Skills 的负例、无技能对照与效率记录。不是从零搭建评估平台。 |
| Agent 模仿了过时实现 | [工程原则](../skills/engineering-principles/README.md)、项目自己的测试与调用方 | 在目标项目挑少量有效范例，说明适用边界、反例及对应测试；变更时复核范例，避免复制失效代码。 |

现有 Writing Docs 记录包含四类文档的新旧规则对照、独立盲审和 12 个请求的入口选择检查，是可复用的方法先例。它只支持其记录的样本与版本；不能把历史结果当作当前全部 Skills 的效果证明。

## 已有工程怎么优化

从一个反复出错或经常需要人工解释的真实任务开始，沿用[单 Issue 轻量试用](single-issue-trial.md)。不先重排整个仓库，也不要求补齐所有业务历史。

1. **还原当前行为。** 固定当前候选和运行环境，查入口、调用方、测试及必要历史。代码图用于发现；未覆盖的动态调用和未知业务原因明确保留。代码说明当前行为，需求和合同决定哪些行为应该保留。
2. **找最小缺口。** 判断是目标不明、来源冲突、环境不一致、反馈缺失，还是状态过期。每次先针对一个机制改进，便于判断效果。
3. **补导航与范例。** 在项目已有的领域文档、ADR 或测试指南中链接真实入口和一个有效范例。保留决策理由、边界和来源版本。
4. **补反馈。** 给该任务明确通过条件、失败时下一步及停止条件。能检测目标错误的检查应在改前失败、改后通过，并保留旧合同的回归覆盖；语义质量使用独立判据。
5. **用结果决定保留。** 在相同任务边界比较返工、缺陷、人工纠正和执行成本。无明确收益就简化或撤回；有效经验进入项目原有记录，通用改进再反馈 AIWB。

单仓以模块、公开接口和数据所有权组织索引；多仓才考虑系统级关系图。跨仓索引放所属系统认可的位置，每条派生关系关联仓库与提交，不把业务知识复制到 AIWB。

## 新工程怎样默认使用

第二项目验证了本机 Codex 从原票接班的流程。新项目试用选用本机 Git 创建独立的 Python 标准库 CLI 仓库，由项目维护根 `AGENTS.md` 和 `.scratch/` 本地 tracker。在准备存放新仓库的目录执行以下命令，示例使用尚不存在的目录名 `line-counter`。[入口选择](https://github.com/blackfaced/ai-workbench/issues/165#issuecomment-7333377954)

```sh
mkdir line-counter && cd ./line-counter && git init -b main
```

### 最小基线

| 项目工件 | 默认应具备的内容 | 验证方式 |
| --- | --- | --- |
| 简短 AGENTS 或该客户端的项目入口 | 项目用途、代码与文档地图、关键边界、检查入口链接 | 新会话实际加载；引用能解析；没有跨项目注入。 |
| 项目 `GLOSSARY.md` 或已有领域文档 | 核心名词、模块职责、所有权、尚未明确的问题 | 对照实际入口，保留未知原因。 |
| 本地与 CI 共用的检查入口 | 项目技术栈对应的构建、静态检查和必要行为测试 | 用一个小的真实功能跑通；未实现的占位命令不能报告通过。 |
| 项目测试指南与可靠范例 | 启动方法、隔离目标、测试数据来源、预期结果、清理办法 | 在声明环境执行并核对结果；具体账户与部署信息留在项目。 |
| 固定版本的必要 Skills | 完整元数据、资源、依赖、来源提交；按实际项目需要选用 | 原生发现、实际执行与任务验收分别验证。 |
| 任务与知识记录入口 | 项目 tracker、决策位置、经验维护方式 | 新会话能够找到当前事实；历史证据与当前结论区分。 |

目录沿用目标工程已有布局。新工程可以从 `AGENTS.md`、`GLOSSARY.md`、`docs/testing/`、原生项目 Skills 目录及技术栈已有的 test/check 命令开始。

### 复用现有接入路径

1. 从新仓根目录准备项目级 Skills。按[项目安装策略](../skills/README.md#installation-policy)，取 [AIWB `7f5eebb` 的 `setup-aiwb`](https://github.com/blackfaced/ai-workbench/tree/7f5eebbefe390b24de40bd0030c680a8f1e2d495/skills/setup-aiwb) 放入 `.agents/skills/setup-aiwb/`，保留正文、引用、脚本和模板，将 `clients/openai.yaml` 映射为 `agents/openai.yaml`。按[固定依赖准备说明](https://github.com/blackfaced/ai-workbench/blob/7f5eebbefe390b24de40bd0030c680a8f1e2d495/skills/setup-aiwb/references/matt-project-baseline.md) 将 [Matt `abeeaf9` 的完整包](https://github.com/mattpocock/skills/tree/abeeaf95660ba9e8b7c753eb38f441ca707a8823/skills/engineering/setup-matt-pocock-skills) 准备在同级 `setup-matt-pocock-skills/`。重复准备时复用已核准的包。遇到用户修改或同名非受管项，保留原文件并报告冲突。运行以下命令校验 Matt 包。

   ```sh
   python3 .agents/skills/setup-aiwb/scripts/verify_matt_baseline.py --project .
   ```

2. 为本机试用准备可离线读取的单票接班说明。在新仓根目录，将 `aiwb_checkout` 设为已审核且包含固定提交的 AIWB 检出目录的绝对路径。逐级进入项目目录，遇到软链或同名非目录即停止。

   ```sh
   (
     set -euC
     prefix=$(git rev-parse --show-prefix)
     test -z "$prefix"
     project_dir=$(pwd -P)
     for dir in docs upstream ai-workbench; do
       test ! -L "$dir"
       if [ ! -d "$dir" ]; then mkdir "$dir"; fi
       cd -P "./$dir"
       project_dir=$project_dir/$dir
       test "$(pwd -P)" = "$project_dir"
     done
     flow=single-issue-trial.md
     source_blob=b04a0914e962f11e63931bc234b0bee37bb4064c:workflows/single-issue-trial.md
     test ! -L "$flow"
     result=reused
     if [ ! -e "$flow" ]; then
       git -C "$aiwb_checkout" cat-file -e "$source_blob"
       git -C "$aiwb_checkout" cat-file blob "$source_blob" > "$flow"
       result=created
     fi
     test -f "$flow"
     test "$(git hash-object --no-filters -- "$flow")" = 24d0aa07e57a48a728f20d3bca4edba2db6be082
     printf '%s\n' "$result"
   )
   ```

   命令成功后，将输出、Git blob 摘要与[固定上游永久链接](https://github.com/blackfaced/ai-workbench/blob/b04a0914e962f11e63931bc234b0bee37bb4064c/workflows/single-issue-trial.md#接手进行中的单票)记入项目设置记录。`created` 表示本次新建，`reused` 表示只读复用，原文件的恢复与删除权仍归原所有者。失败或中断时保留现场，只记录失败。副本保持上游原文，其中的相对引用按需从同一固定提交查阅。

   从新仓根目录启动 `codex`，确认客户端发现本项目的 `setup-aiwb`，再用下句一次性设置项目。依赖校验或项目发现失败时，先修复相应入口。通用规则按需引用同一 AIWB 提交的 [engineering-principles](https://github.com/blackfaced/ai-workbench/tree/7f5eebbefe390b24de40bd0030c680a8f1e2d495/skills/engineering-principles)。

   在项目指令中保留重复准备的条件：当固定来源、接班副本、指针和检查入口均未改变时，只读校验并返回结果。发生写入时才备份受影响的内容。撤回前逐项核对受管文件和备份，遇到用户修改就退出，并保留文件。

   > 使用项目级 setup-aiwb 设置这个 CLI 项目。用根 AGENTS.md 指向项目导航、边界、领域文档、.scratch/ 原票与真实检查命令。接到“接上这张票”时，读取项目内 docs/upstream/ai-workbench/single-issue-trial.md 的“接手进行中的单票”一节。保留已有配置，并记录来源、版本和恢复方法。

   将“按行统计非空记录”的需求和调用者预期写入本地原票。此后新会话只需收到“接上 `.scratch/count-records/issues/01-count.md`”。按票交付后，运行项目检查 `python3 -m unittest discover -s tests -v`。调用者可执行 `printf 'x\n\nx\n' | python3 count_lines.py`，核对标准输出为 `2` 加换行且退出状态为 0。将实测结果记回原票。其他项目沿用各自的原票和检查命令，新 worktree 从自身根目录另行准备并验证加载。

3. 采用原生 worktree 启动的项目复用[现有启动集成](../skills/setup-aiwb/references/botmux-startup.md)。[#170](https://github.com/blackfaced/ai-workbench/pull/170) 支持特定版本的 pane 脚本启动方式。[#171](https://github.com/blackfaced/ai-workbench/pull/171) 让直接 CLI 启动在匹配条件下复用已验证结果。遇到不识别的启动方式时，客户端可带警告启动，项目上下文仍待验证。
4. [项目上下文渲染与固定版本安装](https://github.com/blackfaced/ai-workbench/pull/135) 已合入。[ADR 0014](../decisions/0014-project-context-declaration.md) 的决策状态仍为 Candidate。按[安装说明](../tools/environment/project-context-installation.md)选定版本和项目声明，缺少声明时沿用 `none`。实际加载和行为以所用客户端的证据为准。
5. [#169](https://github.com/blackfaced/ai-workbench/pull/169) 已从部分旧 Profile 移除重复安装项。新项目沿现有所有者的安装、更新与恢复路径激活。全量 `bootstrap.sh --apply` 仍可能安装所选 Profile 的用户级组件，项目初始化应使用项目入口。

普通任务默认使用客户端原生流程和项目检查；复杂 spec、多 Agent 协作、独立工作区或特殊门禁按需引入。

## 采纳决策表

同一建议随证据变化在原行更新理由。通用步骤由现有工作流或 Skill 维护。项目通过 `setup-aiwb` 绑定自身 tracker、任务入口、候选版本、检查命令和验收依据。脚本或 CI 执行确定性检查，客户端在已有授权内诊断和返修，目标或验收依据冲突时由负责人决定。

| 建议 | 已有能力 | 试点证据 | 采纳结论及适用边界 | 所属 Issue 或 PR |
| --- | --- | --- | --- | --- |
| 从短意图和任务入口可信接班 | [按任务名读写 #166](https://github.com/blackfaced/ai-workbench/pull/166)；项目也可从原 Issue 接班。 | [自然任务 #182](https://github.com/blackfaced/ai-workbench/issues/182#issuecomment-7268252332)只读接班零遗漏。首个试点验证了[普通请求和不达标的旧交付](https://github.com/blackfaced/ai-workbench/issues/163#issuecomment-7318438076)，也用合成登记验证了[重名时等待选择、明确名称后恢复定位](https://github.com/blackfaced/ai-workbench/issues/163#issuecomment-7331324195)。[第二项目](https://github.com/blackfaced/ai-workbench/issues/164#issuecomment-7331900663)用同一固定流程订正了一项真实交付记录。扩大验收目标后，新的 Codex 会话从原票独立查出实地验收仍缺证据；普通文档查询只读取了目标文件。 | **复用已验证的单票接班流程。** 项目按提交固定引用[接班说明](https://github.com/blackfaced/ai-workbench/blob/b04a0914e962f11e63931bc234b0bee37bb4064c/workflows/single-issue-trial.md#接手进行中的单票)，绑定原 tracker 和检查入口。迁移证据覆盖所选项目、本机 Codex、一次只读核查及一次订正后的复验。其他客户端、任务和长期收益待验。 | [最小派单 #109](https://github.com/blackfaced/ai-workbench/issues/109)、[首个试点 #163](https://github.com/blackfaced/ai-workbench/issues/163)、[第二项目 #164](https://github.com/blackfaced/ai-workbench/issues/164) |
| 用独立依据判定交付结果 | [test-design](../skills/test-design/SKILL.md) 核对合同与判据，[self-test-report](../skills/self-test-report/SKILL.md) 记录候选与实际覆盖。 | [报告交付 #111](https://github.com/blackfaced/ai-workbench/issues/111) 已主动交付候选绑定报告并核对账户读取权限。读者能否从交付消息直接打开、是否再次索要均未知。[状态判断回放 #222](https://github.com/blackfaced/ai-workbench/pull/222) 保留了未完成的回归结果。 | **直接复用验证方法。** 来源可读、依据对当前目标有效、目标已达成分别判定。即使摘要无冲突，交付仍可能停滞。订正后从入口重读，用当前合同、真实调用方预期或独立行为重新核验。 | [首个试点 #163](https://github.com/blackfaced/ai-workbench/issues/163)、[同类任务效果比较 #107](https://github.com/blackfaced/ai-workbench/issues/107) |
| 将验证有效的流程纳入选定的新项目入口 | [setup-aiwb](../skills/setup-aiwb/SKILL.md) 支持项目拥有的配置与固定来源。操作见[本机新仓接入路径](#复用现有接入路径)。 | [第二项目复验](https://github.com/blackfaced/ai-workbench/issues/164#issuecomment-7331900663)验证了从原票接班和目标变化后的复核。[新项目实测](https://github.com/blackfaced/ai-workbench/issues/165#issuecomment-7333744104)中，首次接班未读到远端说明。改用经 Git 校验的本地副本后，独立 Codex 从原票完成功能并通过调用者检查。重复准备保留原设置和已有备份。 | **采纳为本机 Git 新仓与 Codex 的项目级基线。** 建仓时准备一次，后续接手进行中的单票时按需读取。验证范围为所选 Python CLI、原生项目指令和本地 tracker。其他模板、客户端、机器及长期效果仍按各自证据判断。 | [第二项目 #164](https://github.com/blackfaced/ai-workbench/issues/164)、[新项目基线 #165](https://github.com/blackfaced/ai-workbench/issues/165) |

Skill 评估可以从一小组真实任务起步，覆盖正常触发、相邻负例、缺少前提、保留旧合同、发现失败后修正等不同机制。规模按风险扩展，不把课程建议的样本数当成每个项目的硬门槛。

对照保持任务、仓库候选、客户端、模型和工具权限尽量一致，比较当前版本、候选版本；要声称净收益时再加入不启用该 Skill 的组。这里不关闭安全或项目规则。每组使用独立上下文，重要结论使用重复样本，避免一次偶然成功决定默认值。

先看独立验收是否满足，再看误触发/漏触发、返工与人工纠正、耗时和可获得的 token/成本。无法取得的指标标为未知；模型自报分数、日志中出现 Skill 名称、文件非空都不能单独证明有效。沿用现有唯一验收记录，保留失败和版本差异。升级 Skill、客户端或模型时重验受影响用例。

## 吸纳时保留的边界

- 第 02 讲将 AGENTS 描述成高于用户输入，第 08 讲又给出用户指令高于项目约定的层级；两者不能同时作为通用规则。按真实客户端指令层级与本次授权处理。
- 第 04 讲对 `allowed-tools` 与脚本注册的说法、第 20 讲以删除 description 控制调用的说法，以及 `/goal`、`/loop`、`context: fork` 等写法，需要针对实际客户端与版本核验；不能直接改成 AIWB 的通用元数据或命令。
- 仓库能版本化输入和证据，不能保证随机模型输出一致；索引和导航同样会过期，需要来源与复核条件。
- 代码是当前实现的证据，不一定是业务意图或正确性的真源；需求、接口合同和实际运行证据必须一起看。
- 外部工作区、自动拉仓库、工具网关都是特定场景的实现选择；AIWB 继续让选定客户端负责计划、工具调用、审查与重做。
- 课程中的比例、阈值及示例检查不作为本项目已验证结论；硬约束依靠真实执行机制，质量判断依靠有边界的评估。
- 第 10、12、17 讲部分措辞将脚本、反馈或双层循环的效果说得过于绝对。验证必须检查输入来源与判据覆盖，状态隔离必须落实到写入边界；结构化记录和独立会话均不是正确性的保证。
- 第 18 讲的全局 Skill 禁用、第 19 讲的接触即清理、第 21 讲的全套失败处理，不能直接扩成跨项目要求；保留已有安装所有权、项目范围和对无关失败的证据报告。MCP 适配和依赖锁定也不能消除模型或外部服务的一切变化。
- 第 30 讲的流程图是有损的派生视图，不能作为“几乎无损”或完整覆盖的保证。探针失败可能揭示理解错误、实现缺陷或环境问题，应保留假设与观测并分类诊断；不能一概说成不是 bug，也不能改断言来迁就当前输出。
- 自动诊断和有界返修按客户端的实际执行权限运行。涉及目标、合同或接受何种质量取舍的决策，保留负责人和判断依据。
- 不复制课程正文或样例实现到可分发 Skills；只保留简短来源说明与独立设计的通用方法。

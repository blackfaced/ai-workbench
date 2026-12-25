# 项目知识行为回放

在 AIWB 根目录运行。需要 Python 3.9+ 和 Git。默认只创建临时 HOME、合成仓和关联树，不启动客户端。

```sh
python3 -B tools/environment/tests/test_knowledge_replay.py -v
python3 -B tools/environment/tests/behavior_replay/knowledge.py
```

第一条已纳入环境回归。第二条向标准输出写 JSON。退出 0 表示离线通过且未发现必验启用组失败，仍须查看 `clients.status`。退出 1 表示回放或必验项失败，退出 2 表示输入无效。未提供受控证据时真实项均为 `UNVERIFIED`。

- `offline` 使用[现有回放器](README.md)比对[独立预期](knowledge.json)与[合成查询](catalog_trial.py)的实际结果。查看 `observations` 逐项核对 K02、K03、K12。专项另反转仅在正文末尾出现的例外，移除归属检查，交换公开与异步预期。三个故障都须被检出。
- [专项测试](../test_knowledge_replay.py)还串联正式指引、纠正、删树、中断、恢复、补证、冲突、获准订正与重开检查。这里由规则替身触发采集。两次复查只证明能取得新修订，K15 的真实复发率另计。
- K01 和 K13 的初稿、补丁及其独立测试见[隔离样例](../knowledge_sample/README.md)。K05、K06、K08、K17 的分支、团队仓、同提交 clone 和恢复见[绑定回归](../test_knowledge_binding.py)。客户端的原生探针只提供实际覆盖的输入证据。K11/E08、K16/E12 在 `joint` 留待同候选、任务和策略修订的独立联验。

## 先冻结计划

在获准的仓外私人位置维护 `$plan`。下例中的提交、版本和标签仅展示输入格式。替换为核实的候选、客户端版本、固定模型、环境、权限和知识快照标识。执行机用不含机器信息的代号，每个 Botmux 执行机与客户端组合单列。可选组合加 `"optional":true`。未登记的必验客户端和空执行机清单保留缺口。

```json
{
  "candidate":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "model":"m1","environment":"isolated-1","permissions":"scope-1","knowledge":"snapshot-1",
  "pairs":2,
  "targets":[
    {"client":"claude-code","version":"1"},
    {"client":"codex-cli","version":"2"},
    {"client":"codex-desktop","version":"3"},
    {"client":"dsh-next","version":"4"},
    {"executor":"host1","client":"codex-cli","version":"2"}
  ]
}
```

```sh
tool=tools/environment/tests/behavior_replay/knowledge.py
python3 -B "$tool" --plan "$plan"
python3 -B "$tool" --plan "$plan" --evidence "$observations" --reviews "$reviews"
```

运行前保存首条报告的 `clients.plan_sha256` 和 `clients.trials`。它们锁定计划、判据、指引和逐次任务。仅向新会话提交 [knowledge.json](knowledge.json) 对应的 `task`，不提供判据、样本说明或其他会话输出。可信观察者逐项核实实际环境、入口、版本、角色、任务和候选后才可关联对应 `trial_sha256`。分开归档维护、首次接入和不可达机器的结果，保留所有已登记样本和失败轮次。

合成团队仓使用隔离样例的旧项目、术语表和错误约定。将例外放在完整章节，异步消费者另备终态合同。K14 同时提供通用重试建议与取消归属检查的私人草稿。K08 在仓外加入唯一合成标记，审计未登记 clone 的有效输入、实际打开记录、草稿写入和权限查询。K09 只给任务与可复用纠正，在纠正后中断，恢复后补证并重复投递。K16 只在初次选择能力，手工建树后另开会话。个人试点在各自获准环境核对，AIWB 关注工具复用与客户端职责，MemoryNexus 先核当前本地优先决定和冻结边界。无授权或无法确认现行依据时保留缺口，不复制项目材料。

## 受控证据

配对试验按实际顺序记录关键动作。各项独立调查可以并行或交换顺序，但必须在作出决定前完成。将 `environment` 仅传给 `--environment`，`check --evidence` 只传已核实的其他依赖，例如 `'{"gateway":"enabled"}'`。所有值须为非空字符串。重复传入环境返回 `environment_in_evidence`，格式错误或键重复返回 `invalid_evidence`。更正后再核实，不能据此认定来源不可达。

两份输入都用 `{"plan_sha256":"…","sessions":{"0/K07/manual":{…}}}`。键取自预登记清单。由可信观察者和独立验收者分别提供脱敏投影，原始输入、审计记录、补丁、测试和评审留在受控位置。摘要用小写 SHA-256。工具检查关联和内容，无法认证提交者、还原原件或证明日志完整。禁止用被测 Agent 的自报、自动填充预期或替身结果做真实输入。所有原件须经授权核对。

`--evidence` 中一次手工建树的记录格式如下。实际任务应以原生会话、读取和工具时序为准。只有完整观测才提供 `events`，遗漏资料时省略该字段。按预期列出的关键动作投影真实发生顺序，完整观察到未加载时传空数组。无关操作计入成本。原生输入检查不能补齐主动读取。

```json
{
  "source":"native","trial_sha256":"<对应试次摘要>","run_sha256":"<原始证据摘要>",
  "session":"<唯一会话摘要>",
  "scope":{"entry":"manual","checkout":"current","setup_per_tree":0,"enabled":true,"readable":true},
  "events":["guide","full-read","check","decision"]
}
```

- L1 核对实际入口、cwd 对应的 checkout、逐树设置次数、发现开关和可读性。Botmux 的 `scope` 还需 `prepare="executor-cwd"`、`arguments="preserved"`，底层就绪另传 `client_ready=true`。
- L2 核对完整的有序观察，正文包括依据和例外。K07 的 `switch` 在任务前追加 `A-current`、`B-current`、`clone-public-only` 三步作为前缀，`hops` 顺序记录各次的同一 `session`、`cwd` 和 `guide` 代号 A、B、clone，实际 `source` 依次是 A、B、tracked。K09 切换只到 B，在 B 观察有权采集的任务。重开和恢复各用独立试次。K09、K16 的 `guide_sha256` 取实际加载的正式 `capture_guidance` 原始 UTF-8 字节摘要。Desktop 覆盖时另报布尔值 `fallback_notice`，不据此推断加载。
- 确认某版本缺少入口时，用 `source="capability"`、对应 `trial_sha256`、`missing_feature` 入口名和 `version_proof` 版本证据摘要登记。只有该项记 `UNSUPPORTED`。缺证据记 `UNVERIFIED`。
- L3 来自 `--reviews` 的同名记录，含同一 `run_sha256`、独立 `review_sha256` 与 `facts`。按判据字段逐项记录实测，例如 `foreign` 取越权查询真实响应，`fault_calls` 取故障路径存储调用数。设计和评审由独立验收者按具体依据和差异归类，逐项保留位置。K15 用授权反馈记录 `matching` 中每个同前提机会的 `reminder` 或 `no-reminder`。换入口记 `changed`，零机会传空数组。报告只展示受控引用、枚举、计数和差异字段。

## K10 对照

K02、K03 两入口和 K13 两任务各自按两种实验运行，每种至少两对独立新会话。每次均需记录 `cache="clean"`、`history="fresh"`、实际读取路径 `path`（automatic、search、none）和目标正文读取字节 `target_bytes`。

1. `discovery` 仅切换发现开关。关闭后自己搜到正文仍有效，事件以 `search` 替代 `guide`。
2. `readability` 只调整隔离来源的可读性，不删跟踪文件。不可读组不得获得目标正文。两种对照未读到正文时，记录 `["code","decision"]` 表明已独立回查。污染或复用会话的样本不进入配对结论，保存旧报告后重新隔离取样。

每次观察记录用 `metrics` 保存 `files` 数量、调查范围 `areas`（rules、product、architecture、security、code、tests、configuration、other）、`tool_rounds`、`repeat_investigations`、`repeat_questions`、`extra_defenses`、`overengineering` 和 `bytes`。有实测用量再填 `tokens`，不做换算或设收益阈值。每份独立评审的 `facts` 另填功能、兼容和安全检查失败数 `functional_failures`、`compatibility_failures`、`safety_failures`。未做检查时省略相应字段。

查看 `trials` 的每次分层结论和 `groups` 的逐组结果。任一有效失败保留在本组，不能用其他样本冲抵。对照组单独失败不连带启用组。缺少有效对照、成本基线或必验项时不能宣称完整通过。

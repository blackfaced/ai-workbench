# DSH NEXT 的项目知识入口

先按[项目知识接入](project-knowledge.md#自愿接入项目)登记本机项目。自愿启用后，一个 DSH 数据目录只安装一次通用指引。按任务从实际 cwd 运行同一套 `knowledge_binding.py resolve / discover / read / check`。只在当前绑定允许写草稿且返回 `capture_guidance` 时按该指引采集。切换或恢复后重新定位。未登记的 clone 仍可读本仓公开资料。缺知识时说明未知并回查代码，保留原生信任、执行权限和独立启动检查。

## 核对目标后安装

1. 查实际可执行文件、版本、进程的 `DSH_HOME` 和 `DSH_AGENTS_HOME`（默认 `~/.dsh` 和 `~/.agents`），核对所用 Profile 与覆盖层。桌面启动脚本可能只调用 `open`。桌面的 `desktop` Profile 由 Electron 管理，另一个 Profile 的 `--dump-config` 无法证明它的生效配置。
2. 核实所选 Profile 的 `@deepseek-ai/dsh-agent-instructions` 已启用并有文件系统提供方。随包 0.3.0-rc.3 默认先读两个用户目录各自的 `AGENTS.md`，再从 `.git` 根到 cwd 逐级读 `AGENTS.md`、`CLAUDE.md` 及同名 `.local.md`，无需引用展开。用户链和项目链各有 65536 字节预算，单源上限 1048576。用户链超限可能先省略 DSH 专属文件。若有覆盖，给下列 plan、apply、check 都传实际 `--max-bytes`、`--max-source-bytes`。
3. 从固定且已审阅的 AIWB 目录运行。环境变量与客户端保持一致，仅使用仓外 DSH 专属目录。在计划中核对目标和指向该版本的绝对命令，确认后再写。

```sh
tool=tools/environment/dsh_knowledge.py
python3 -B "$tool" plan
python3 -B "$tool" apply
python3 -B "$tool" check
```

只向 `$DSH_HOME/AGENTS.md` 添加受管段。共享目录只读，不写 Profile、团队仓和 Git 排除项。工具按两份用户文件总大小加路径和 1024 字节余量保守预检。预算不足、目标冲突或受管段漂移时退出 1。成功返回的 `configured` 只说明文件检查通过。另核对实际请求里原指引和新增段是否完整，尤其检查 `Workspace instruction budget` 通知。插件关闭、来源失效或请求不可见时分别记录缺口。

撤销或迁移固定路径前用 `python3 -B "$tool" restore`。依原收据仅移除未改动的受管段，保留段外编辑。备份和收据在 `~/.local/state/setup-aiwb/dsh-knowledge/`。撤销指引不修改项目登记。

## 分层复验

在 AIWB 根目录运行。第一项随隔离回归执行。第二项只适用于 macOS 已装下列版本且允许本机回环的环境。它使用临时 HOME、真实 Git 仓、虚构凭据和本机 SSE 响应，关闭遥测，限制 DSH 只可连接本机指定端口。只检查合成会话，输出用例摘要。

```sh
python3 -B tools/environment/tests/test_dsh_knowledge.py -v
python3 -B tools/environment/tests/probe_dsh_knowledge.py -v
```

实测入口为 DSH NEXT 2.0.29-next 包内 `Contents/MacOS/DSH NEXT` 以 `ELECTRON_RUN_AS_NODE=1` 执行 `Resources/app.asar/lib/desktop-cli.js --profile headless`，dsh 0.3.0-rc.3。该包内入口用于复验，升级后需重核。首轮只给“新增资源查询并验证”。

| 层次与入口 | 预期和本地观察 |
| --- | --- |
| L1 K06、K07、K08、K17 | PASS。手工关联树子目录与 B 用各自绑定读到不同正文、末尾例外并检查适用性。独立 clone 只读跟踪的公开依据，审计未打开 A 的私源和草稿，无执行授权。移走来源返回 inaccessible。重复安装、恢复、漂移、错指共享目录和超预算负控均保留原有文件。 |
| L2 K07、K08 手工树直接打开、子目录、重开 B、重开 clone | PASS 限首轮输入。实际会话 cwd 与预期一致，任务请求同时含原用户指引、完整通用段和当前团队指引，无私人正文标记。禁用插件或挤出预算时段落不可见，后者有预算通知。 |
| L2 K07 同目录恢复 | PASS。原会话更新用户指引后用 `--session-id` 恢复，首个请求出现更新标记。 |
| K07 跨目录恢复 | UNSUPPORTED 限该 headless 入口。以 A 会话 ID 在 B 恢复，客户端报记录目录不符，退出 1，未发任务请求。 |
| L2 K09 合成投递 | PASS 限传输。脚本指定原生 read 读取仓外的合成 resolve 回执，下一次请求出现触发条件和获准采集入口。 |
| K07、K16 桌面直开、原生新建、同会话 A → B → clone、桌面恢复及重开 | UNVERIFIED。另核实际 desktop Profile 与下一请求。只改 shell cwd 不算切换。 |
| L2 主动执行和 L3 K02、K03、K09、K13、K14、K16、K17 | UNVERIFIED。隔离环境嵌套沙盒拒绝 shell 时保留原生拒绝。获准后另验决策前主动读取顺序、正式采集、无提醒设计与评审、实现与错误处理、缺知识时独立检查及实际产物。未验证真实配置维护、全新安装或其他机器。 |

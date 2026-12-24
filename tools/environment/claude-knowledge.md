# Claude Code 按项目发现知识

在每台设备上自愿启用一次。项目按[项目知识登记](project-knowledge.md#登记与只读检查)各自接入一次，关联工作树共用登记。以下命令使用默认用户目录 `~/.claude`，在经过审阅、路径稳定的固定 AIWB 版本中执行。

```sh
hook=tools/environment/claude_knowledge.py
python3 -B "$hook" plan
# 核对 settings、backup、事件和命令所用的 Python 与 AIWB 绝对路径，获准后安装
python3 -B "$hook" apply
python3 -B "$hook" check
```

先查看客户端版本、实际启用的设置来源、已有 Hook 和原生信任状态。保留权限、审批和其他启动检查。`check` 只核对本机登记和用户配置，缺登记、用户配置禁用 Hook 或配置冲突时退出 1。实际生效需用启用了用户设置的客户端从目标目录验证。

- `SessionStart` 在新建、恢复和压缩时用事件的实际 cwd 解析项目，给出项目、工作树和当前工具入口。设计、实现和评审在决策前用 `discover` 选择条目，用 `read` 读完例外和依据，再结合代码用 `check` 核实前提。只改文案时跳过无关正文。有私人草稿权并且登记返回采集指引时一并传递。
- `UserPromptSubmit` 重新核实绑定，作用域和指引未变时保持安静。未接入的项目新开时不注入。切入未登记项目、撤销接入或带历史恢复到未登记项目时，短提示要求丢弃旧规则和草稿权。历史消息仍在，跨保密边界请新开会话。来源不可达时说明未知并回查代码。
- `SessionEnd` 清理私有目录 `~/.local/state/setup-aiwb/claude-knowledge/sessions/` 中对应的会话摘要。异常退出可能留下摘要。该目录只存哈希。Hook 仅补充上下文，知识缺失时仍执行独立检查。

撤销或迁移版本时，先从原安装位置运行 `python3 -B "$hook" restore`。它只撤销登记过且保持原样的 Hook 组，保留其他设置的修改。安装时的用户设置备份在同一私有目录的上一级 `registration.json`，成功撤销后移除。出现冲突先核对记录，保留手工编辑。只想停用某个项目时用 `knowledge_binding.py disable --cwd "$repo"`。

## 隔离验证

`python3 -B tools/environment/tests/test_claude_knowledge.py -v` 在临时 HOME 和合成仓库验证登记、重复安装、撤销、事件输出、真实查询及采集指引传递。

macOS 上另可在只允许本机回环的沙箱运行以下客户端探针。先核实受管 Hook 可以处理合成任务。探针使用临时 HOME、假凭据、合成 Git 仓和回环响应，只有切换目录场景允许客户端执行夹具中的 `cd`。检查实际请求中的原生指令、原 Hook 标记、项目作用域及正文标记缺席，输出脱敏摘要。

```sh
sandbox-exec -p '(version 1)(allow default)(deny network*)(allow network* (local ip "localhost:*") (remote ip "localhost:*"))' python3 -B tools/environment/tests/probe_claude_knowledge.py
```

分别记录客户端版本、入口、实际 cwd 和任务输入。外部创建样例通过 Git 在仓外创建关联树。回环响应只能验证输入。真实模型是否在决策前读完条目、产物是否符合项目约束、是否按需采集，仍须独立验证。

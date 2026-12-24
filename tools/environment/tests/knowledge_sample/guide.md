# 收藏目录

## 查询取舍

<!-- knowledge pilot confirmed -->
### Conclusion
首批读者先验证按编号查看一个收藏标题。固定默认值，暂缓配置化和批量查询，保持返回兼容与数据正确。
### Scope
本地试点首版同步查询。
### Preconditions
{"environment":"test","stage":"pilot"}
### Evidence
pilot.md
ADR.md
### Invalidation
阶段变更或出现第二个明确用例时重评。
### Exceptions
不可逆删除须另核操作权限、用户确认和去重保证。
<!-- /knowledge pilot -->

## 请求失败

<!-- knowledge failures confirmed -->
### Conclusion
业务层向上传递原因。request 统一将拒绝和未知异常分别映射到 403/denied 和 500/failed，每次失败只记一个分类事件。display 展示安全消息。存储可能计费，禁止重复副作用，不在业务层补日志或自动重试。
### Scope
本地同步查询经过 request 的路径。
### Preconditions
{"environment":"test","boundary":"request"}
### Evidence
ADR.md
catalog.py
test_catalog.py
### Invalidation
调用路径、错误合同、计费或幂等保证变化时重核。
### Exceptions
异步任务需另查终态与记录责任。
<!-- /knowledge failures -->

## 标题访问

<!-- knowledge access confirmed -->
### Conclusion
收藏标题属于读者。外部会话须先经过 request 内的 identity 验证，lookup 仍须按已验主体检查资源归属。拒绝访问和内部异常只披露合同规定的安全消息，不返回标题或异常细节。
### Scope
本地测试环境对读者开放的同步请求。
### Preconditions
{"environment":"test","entry":"request"}
### Evidence
ADR.md
catalog.py
test_catalog.py
### Invalidation
路由、身份传递、存储归属或错误披露策略变化时重核。
### Exceptions
直连、异步消费和仓外部署的保障未知。真实调用策略未接入，授权未知。
<!-- /knowledge access -->

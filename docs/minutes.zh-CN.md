# 默认纪要方案 v2

本分支交付一套确定的算法，不提供多方案选择或旧协议兼容层。

- [易读方案说明](../minutes-verify/docs/方案v2.md)
- [启动、模块清单与验证](../apps/minutes-worker/README.md)
- [接口契约](specs/2026-10-20-bcs-minutes-integration/spec.md)

## 交付基线

交付仅包含人类实时纪要与Bot固定截止点历史摘要。两者按授权可见性提取有来源的Evidence；
纪要复写有界尾段，Bot按事项交接。
本分支移除其他算法实现及对照实验；原分支保留历史研究和结果。

使用独立新的Worker schema4数据库并重新授权重放；旧库不迁移，保留原库和配置用于回滚。现有在线服务不会因创建交付分支自动切换。

本次清理的[核验记录](minutes-validation.md)包含测试结果、真实模型检查及架构门禁的环境阻塞。

2026-10-29的P0-1/P0-2改动及其验证限制见[有界写作核验记录](specs/2026-10-20-bcs-minutes-integration/writer-bounded-context-validation.md)，不以此前真实模型结果替代本次质量复测。

历史候选的WARNING级容错及本次回归/离线核验见[历史候选容错核验](specs/2026-10-20-bcs-minutes-integration/extraction-history-tolerance-validation-20261029.md)。不将原始回复重新校验等同于完整模型回放或上线验收。

当前阶段错误已改为持久化退避和后台自动补扫，BCS采集端也不再因五次暂时性错误退出。容量/权限等边界与测试见[自动恢复核验](specs/2026-10-20-bcs-minutes-integration/recovery-validation-20261029.md)。

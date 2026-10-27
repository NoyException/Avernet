# 默认纪要方案 v2

本分支交付一套确定的算法，不提供多方案选择或旧协议兼容层。

- [易读方案说明](../minutes-verify/docs/方案v2.md)
- [启动、模块清单与验证](../apps/minutes-worker/README.md)
- [接口契约](specs/2026-10-20-bcs-minutes-integration/spec.md)

## 交付基线

代码基于`777b6deea`选定的完整条目时序版本，配合连续可见性提取、完整尾段复写与事项摘要。
本分支移除其他算法实现及对照实验；原分支保留历史研究和结果。

使用新的Worker数据库，BCS与Worker一起部署。现有在线服务不会因创建交付分支自动切换。

本次清理的[核验记录](minutes-validation.md)包含测试结果、真实模型检查及架构门禁的环境阻塞。

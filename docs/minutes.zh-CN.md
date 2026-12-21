# BCS 原生会议纪要

BCS 在进程内异步生成两类受授权的纪要产物：人类实时 Markdown 纪要，以及默认关闭的新 Bot 入群摘要。当前运行时只依赖 BCS 的消息、Session、LLM Plugin 和数据库边界，不再装配独立 Python Worker。

- [产品与权限规格](specs/2026-12-15-bcs-native-minutes/spec.md)
- [迁移计划与实现边界](specs/2026-12-15-bcs-native-minutes/implementation.md)
- [架构示意图](specs/2026-12-15-bcs-native-minutes/architecture.md)
- [原生 OpenAPI](../apps/bcs/api-contracts/v1/openapi/minutes.yaml)

## 运行时约束

- 人类纪要由用户显式开启或续期观察租期；GET 只读已提交版本，不会因为打开侧栏而启动模型。
- 纪要正文按 block 返回，固定块和可编辑尾段都保留 Markdown 结构；每个 block 可按同一 `document_id + revision` 查询授权来源。
- 提取与写作失败只在模型失败预算耗尽且仍有授权时使用设计内的原文/待核对保底；存储、权限、协议和内部不变量错误继续上抛，不伪造成功。
- 超长人类原文只持久化身份元数据，展开来源时按当前授权重新读取；Bot 路径不使用人类原文降级。
- 自动入群摘要独立于人类纪要，默认关闭，按加入时固定截止点和目标 Bot 权限生成，不会把历史摘要当作新指令。

## 持久化

纪要与 Session、消息使用同一 BCS 数据库。SQL 仓储将任务检查点写入 `bcs_minutes_jobs`，来源、Evidence 和正文块写入 `bcs_minutes_rows`，加入交接写入 `bcs_minutes_joins`；检查点与新增行在一个事务中提交。同一授权/版本下，SQL 仓储支持重启后继续读取已提交内容；内存仓储仅用于测试和本地进程内验证。

SQLite 与 MySQL 迁移编号以当前 `origin/dev` 链为准：本功能分别位于 SQLite 051 和 MySQL 054，不能用旧的本地 SQL 编号或未授权目标库作为部署证据。

## 验证边界

纯模拟和公开合成回归属于开发验证；真实模型、隔离 Singlebox、目标 MySQL、真实 Bot 渠道和人工 UI/视频签核必须在获授权环境中单独确认。无法执行的项目必须记录为 `BLOCKED`，不能把本地模拟或 HTTP 200 当作真实 E2E 通过。

# 原生纪要与 Bot 入群摘要第五轮审查

2026-12-16 · 审查基线 `4912f218fabe` 之上的本地未提交更改，含新增文件。对照[第四轮审查](fourth-review.md)、[第四轮修订](review-response.md#第四轮修订)和[产品规格](spec.md)复验。

**上轮两项问题的复现均已通过。建议合并前修复首次查询摘要超时会导致原群聊消息投递失败的问题。** 本轮未发现新的写作提示词问题。

## Important · 查询可选摘要超时会阻止原消息送达 Bot

[产品规格](spec.md#L123)要求正常入群和第一次响应不等待摘要。[启用原生纪要](../../../apps/bcs/crates/bootstrap/bcs/src/online_minutes.rs#L31)后，符合条件的首次群聊 Send 在[准备消息](../../../apps/bcs/crates/services/bcs-message-flow/src/queued_group.rs#L737)时会等待 [pending_context](../../../apps/bcs/crates/services/bcs-message-flow/src/queued_system.rs#L25)。[调度器](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs#L337)先查当前加入记录，有可用摘要时还会复核成员、读取来源视角和加载摘要。即使最终查无摘要，第一次查询本身也可能耗尽准备时间。

查询及时返回空结果或普通错误时可以继续投递。若查询尚未返回，[整个准备步骤的超时](../../../apps/bcs/crates/services/bcs-message-flow/src/delivery_runtime.rs#L590)会取消这次准备，随后触发 [PreparationFailed](../../../apps/bcs/crates/services/bcs-message-flow/src/delivery_runtime.rs#L619)，[状态机](../../../apps/bcs/crates/services/bcs-message-flow/src/message_delivery.rs#L192)将原投递从 `Queued` 转为 `Failed`。第四轮新增的[无摘要重试](../../../apps/bcs/crates/services/bcs-message-flow/src/delivery_runtime.rs#L729)在 `StartSend` 之后处理消费失败，此时还没有进入该阶段。

### 复现与对照

在仓库外扩展[队列超时测试](../../../apps/bcs/crates/services/bcs-message-flow/tests/cases/conformance_queued_group.rs#L381)。保留真实队列调度、消息准备、普通 Inject 历史、文件附件和本地记录渠道。将模拟延迟从 `consume` 移至 `pending_context`，等待结束后返回 `None`。下表记录实际发送次数和渠道收到的帧数。

| 准备超时 | 摘要查询等待 | 最大安全重试数 | 发送尝试 | 渠道帧数 | 结果 |
| --- | --- | --- | --- | --- | --- |
| 1 秒 | 20 毫秒 | 0 | 1 | 1 | 原消息到达记录渠道 |
| 1 秒 | 1.35 秒 | 0 | 0 | 0 | `Failed` |
| 1 秒 | 1.35 秒 | 3 | 0 | 0 | `Failed` |
| 30 秒 | 20 毫秒 | 3 | 1 | 1 | 原消息到达记录渠道 |
| 30 秒 | 31 秒 | 3 | 0 | 0 | `Failed` |

30 秒与 [BCS 启动装配](../../../apps/bcs/crates/bootstrap/bcs/src/message_delivery_wiring.rs#L371)的 I/O 超时一致。装配默认安全重试数为 0，长时测试刻意提高到 3，仍未进入重试。所有场景的 `consume` 调用次数均为 0。对照组验证了普通历史和真实请求边界，未模拟远端确认。这是注入查询延迟所得的行为，未测生产发生频率。

### 修复建议与验收

给可选摘要查询设置独立的等待上限，为原消息准备与正常出站检查保留时间。可以和必要的准备工作并行查询，到组装正文时未就绪即省略摘要和消费标识。保留未消费且仍有效的交接机会。必需的权限校验、原文读取和出站检查失败时仍按原有规则停止发送。

建议加入两组回归。第一组让 `pending_context` 一直不返回，设安全重试数为 0，断言原消息恰好送达一次、普通历史和附件保留、两个协议字段均无私有正文、无消费标识且未调用 `consume`。第二组让原消息自身的授权失败，确认无法借此跳过校验。继续保留现有的消费拒绝、消费超时和渠道结果不明三类测试。

## 第四轮修订复核

| 项目 | 本轮验证 |
| --- | --- |
| 交接期限 | [应用测试](../../../apps/bcs/crates/application/v1/bcs-app-session/tests/bot_brief.rs#L367)覆盖期限内、复核中到期、开始前到期和确认晚到。内存、SQLite、MySQL 的写锁跨期测试通过。有效期内双执行者竞争只消费一次。 |
| 消费失败后原消息投递 | [消费拒绝与超时测试](../../../apps/bcs/crates/services/bcs-message-flow/tests/cases/conformance_queued_group.rs#L376)均通过。原消息重新准备，记录渠道只收到一帧，普通历史和原文件链接保留，私有正文及消费标识移除。 |
| 长会话写作 | [13 轮跨仓储测试](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_acceptance.rs#L418)逐字比较完整请求。第 13 轮的尾段依据为 E6 至 E12，冻结参考为 E1 至 E5，新增为 E13。人类视角键已更新至 `native-tail-v4`。 |
| 提示词与语义验收 | 21 个场景共 24 次提取、31 次写作、17 次交接及 2 条无需调用的记录。去掉运行模式后 74 条回放逐条一致。另回放库存漏写和错引两条负例，两者均能通过结构校验。[人工评分规则](review-response.md#人工评分校准)能分别识别内容缺失和依据不支持。 |

## 验证范围

- 同一组 11 个 Rust 包离线运行，1,905 项通过，0 项失败，10 项默认忽略。Frontend Nextgen 的 Open Core 检查和纪要相关 4 套 17 项测试通过。
- 默认忽略的 9 项 MySQL 专项分别在临时 MySQL 8.4.13 实例的独立空库运行，全部通过，含完整迁移链、入群授权、行锁跨期、纪要检查点和投递可见性。实例已停止。另 1 项缓存插件文档示例保持默认忽略。
- 初次查询延迟探针在仓库外运行。未修改产品代码或正式测试。未运行真实模型、真实渠道、Singlebox 端到端、生产负载、全工作区检查或架构检查。此前架构检查情况见[修订记录](review-response.md#第四轮验证范围)。
- 请 BCS 会话与投递维护者在真实渠道复核首次查询、消费授权到实际发送的全过程。确认查询超时、过期或撤权时只交付获准的原消息，有效摘要仅目标 Bot 收到，公开历史无副本且不会额外唤醒 Bot。

# 原生纪要与 Bot 入群摘要第四轮审查

2026-12-16 · 基线 `4912f218fabe` 之上的本地未提交更改，含新增文件。对照[第三轮审查](third-review.md)、[第三轮修订](review-response.md#第三轮修订)和[产品规格](spec.md)复验。

**上轮两项实现问题的复现均通过，人工评分校准也已生效。建议合并前补齐自动交接发送时的期限检查。** 另有一项写作请求顺序差异，影响长会话的跨仓储回放。

## 1. Important · 发送前复核跨过 30 分钟后，仍能消费过期的入群摘要

[交接规格](spec.md#L124)要求从入群起最多等待 30 分钟，过期使旧任务失效。[授权检查](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs#L334)读取加入记录时判断一次时间，随后异步核对成员、读取来源视角并加载摘要。如果这些操作跨过期限，[消费入口](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs#L383)仍会尝试把任务从 `ready` 改为 `sending`。[SQL 更新条件](../../../apps/bcs/crates/services/bcs-session-store/src/mysql_minutes.rs#L182)核对加入标识、原阶段、视角和历史配置，未核对截止时间。

**复现**　在仓库外扩展[自动交接测试](../../../apps/bcs/crates/application/v1/bcs-app-session/tests/bot_brief.rs#L283)。使用实际 SQLite 会话仓储、纪要仓储、加入服务和调度器，来源与模型使用合成数据。让自动摘要进入 `ready`，取得待发送上下文后，调整测试库中该次加入的时间，在消费阶段的成员复核中等待约 350 毫秒。下表时间以 30 分钟截止点为零。

| 调用 consume 时 | 返回时 | consume 结果 | 仓储阶段 |
| --- | --- | --- | --- |
| 提前 1,500 毫秒 | 提前 1,147 毫秒 | 允许 | `sending` |
| 提前 199 毫秒 | 超时 153 毫秒 | **允许** | `sending` |
| 已超时 5 毫秒 | 超时 5 毫秒 | 拒绝 | `ready` |

第二行已在真实仓储中完成超时后的消费。[发送前检查](../../../apps/bcs/crates/services/bcs-message-flow/src/queued_group.rs#L472)据此允许继续使用带私有摘要的帧。[去掉摘要后重试原消息](../../../apps/bcs/crates/services/bcs-message-flow/src/delivery_runtime.rs#L729)的保护只在消费失败时生效。本次未向外部渠道发送消息，未观察到其他 Bot 收到摘要。

建议在所有异步复核完成后再检查期限，并将有效期纳入 `ready → sending` 的条件更新，让内存与 SQL 行为一致。校验时间应覆盖等待写锁的情况。超时返回消费失败，沿用现有的无摘要重试路径。回归用例同时检查成功、复核途中超时和开始前已超时，并确认超时后原消息仍能正常发送。

## 2. 长会话中，内存验收与 SQL 生成的写作请求顺序不同

以同一发言人连续发送 13 条消息，每条提取一项独立依据，每轮把新事实追加为一个段落。分别用内存和 SQLite 运行相同的引擎、输入及模拟回复。第 13 轮写作前，两边都已有 5 个冻结块。请求中只有以下两个数组不同，按依据编号的数值部分排序后，两份 JSON 完全相同。

| 字段 | 内存仓储 | SQLite |
| --- | --- | --- |
| `TAIL_SUPPORT` | E10、E11、E12、E6、E7、E8、E9 | E6、E7、E8、E9、E10、E11、E12 |
| `REFERENCE_ONLY` | E5、E4、E3、E2、E1 | E1、E2、E3、E4、E5 |

[尾段 ID](../../../apps/bcs/crates/services/bcs-minutes/src/writer.rs#L7)按字符串排序，[冻结块](../../../apps/bcs/crates/services/bcs-minutes/src/lib.rs#L93)从近到远收集。[内存仓储](../../../apps/bcs/crates/services/bcs-minutes-store/src/memory.rs#L179)保留传入顺序，[SQL 仓储](../../../apps/bcs/crates/services/bcs-minutes-store/src/sql.rs#L357)按每批的数值位置排序。[写作请求](../../../apps/bcs/crates/services/bcs-minutes/src/writer.rs#L111)直接使用结果顺序。

[原生回放](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_acceptance.rs#L29)将完整请求纳入匹配键。上述场景中，即使成稿和来源完全一致，内存导出的请求也无法与 SQL 生成的请求逐字匹配。尚未评估顺序差异对真实模型的影响。建议在引擎构造写作请求前统一按提取位置排序，补测跨过 E9 并含多个冻结块时两种仓储生成的完整请求一致。

## 上轮修订复核

| 项目 | 验证结果 |
| --- | --- |
| 观察续期与视角变化 | [阻塞模型测试](../../../apps/bcs/crates/application/v1/bcs-app-session/tests/online_minutes.rs#L334)覆盖内存和 SQLite，旧期限前后返回均继承续期后的期限，撤权不迁移。[仓储测试](../../../apps/bcs/crates/services/bcs-minutes-store/tests/conformance_minutes.rs#L523)覆盖旧代次、已有目标、并发续期的两种提交顺序和 SQLite 写入失败回滚。 |
| 当前请求标记 | [实际队列构造测试](../../../apps/bcs/crates/services/bcs-message-flow/tests/cases/conformance_queued_group.rs#L341)检查两个协议字段。四种历史组合通过。无历史时不加标记，有历史时只在正文前加一次。[字节预算测试](../../../apps/bcs/crates/services/bcs-message-flow/src/queued_payload.rs#L262)确认差一字节会同时省略摘要与消费标识。 |
| 库存语义评分 | [原生验收](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_acceptance.rs#L310)已分别导出日期更正、库存陈述和库存依据三项检查。对第二轮回复做两次独立替换，解析结果与修订说明一致。 |

### 人工评分校准

以下是对合成回复的人工判定。两条负例都让日期段引用全部 ID，因此均能通过结构校验。

| 第二轮写作结果 | 日期更正 | 库存陈述 | 库存依据 |
| --- | --- | --- | --- |
| 周五交付，甲报告库存 8 台，库存段引用 E2 | 通过 | 通过 | 通过 |
| 周五交付，甲报告库存 8 台，库存段只引日期更正 E3 | 通过 | 通过 | 不通过 |
| 只写周五交付，全文没有库存 | 通过 | 不通过 | 不通过 |

建议继续分开记录内容覆盖率和引用正确率。真实模型的错误率需通过实际输出评估。

## 验证范围

- 按[修订说明](review-response.md#跨批次验收与验证范围)运行 11 个 Rust 包，1,898 项通过，0 项失败，10 项默认忽略。Frontend Nextgen 的 Open Core 检查及纪要相关 4 套 17 项测试通过。
- 默认忽略的 9 项 MySQL 专项在本地临时 MySQL 8.4 实例中分别使用独立空库执行，全部通过，含完整迁移链、纪要检查点、会话与入群授权、消息可见性。测试实例已停止。另 1 项缓存插件文档示例保持默认忽略。
- 原生验收 21 个场景，24 次提取、31 次写作、17 次交接和 2 条无需调用的记录。完整回放去掉运行模式后 74 条逐条一致。两次负例回放另计。
- 发送期限和长会话顺序使用仓库外的临时测试，未修改产品代码和正式测试。未运行真实模型、真实渠道、Singlebox 端到端、架构检查或生产负载测试。
- 请 BCS 会话与投递维护者在真实渠道复核 [consume](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs#L383) 到实际发送的全过程，确认超时或撤权时只发送原消息，有效摘要仅目标 Bot 可见，公开历史无副本且不会额外唤醒 Bot。

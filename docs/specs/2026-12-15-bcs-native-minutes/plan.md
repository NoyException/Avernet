# 会议纪要迁移计划 · Python v2 到 BCS 原生 Rust

**2026-12-15 · 已在工作区实现，待发布验证**。主责 BCS，协作方为 Frontend Nextgen、Minutes Worker 和 minutes-verify。
先读 [产品与权限规格](spec.md)，尤其是第 2 节的口误和决策翻转示例。架构选择见 [ADR 0030 提案](../../adr/0030-bcs-native-minutes.md)。

## 目标与基线

在 BCS 内异步生成可溯源的人类纪要和默认关闭的新 Bot 入群摘要。聊天、入群和协作推进不等待提取或生成。
迁移后生产环境单独运行 BCS 即可执行纪要任务，无需 Python 服务、桥接进程或 Group Context。

下表记录分支 `4912f218f` 相对官方 dev `4eccd5214` 已有的实验能力，以及正式版需要补齐的部分。

| 边界 | 基线依据 | 迁移结果 |
| --- | --- | --- |
| BCS 装配 | [原生装配](../../../apps/bcs/crates/bootstrap/bcs/src/online_minutes.rs)，基线的 HTTP Worker 客户端已删除 | 进程内 Rust 调度和服务调用，移除 Worker 网络边界 |
| 消息历史 | [来源投影](../../../apps/bcs/crates/services/bcs-message/src/minutes.rs)、[历史契约](../../../apps/bcs/crates/service-api/bcs-service-api/src/application/v1/message.rs) | 统一历史授权，保留协作事件身份，限定扫描上界 |
| 生成算法 | [Worker 上下文](../../../apps/minutes-worker/CONTEXT.md)、[参数与协议](../../../apps/minutes-worker/algorithm.json)、[v2 说明](../../../minutes-verify/docs/方案v2.md) | Rust 实现有界提取、完整尾段复写、归档、交接与恢复，补强发言归属和过程保留 |
| 人类端 | [SessionMinutesService](../../../apps/bcs/crates/service-api/bcs-service-api/src/application/v1/minutes.rs)、[前端请求](../../../apps/frontend-nextgen/src/services/backendApi/collaboration/minutesController.ts)、[阅读侧栏](../../../apps/frontend-nextgen/src/pages/Workspace/components/GroupChatPane/SessionMinutesSidebar.tsx) | 保留启用、续期、只读和进度，增加版本绑定的来源定位 |
| Bot 端 | [BotBriefService](../../../apps/bcs/crates/service-api/bcs-service-api/src/application/v1/bot_brief.rs)、[显式准备与读取](../../../apps/bcs/crates/application/v1/bcs-app-session/src/bot_brief.rs) | 现有手动拉取不等于自动发送。新增受控的加入触发和私有投递，取消请求内的历史遍历 |
| 质量验证 | [语义验收集](../../../minutes-verify/acceptance/README.md)、[Worker 测试](../../../apps/minutes-worker/tests/) | Python 只作离线参照，补充时间过程、权限变化和故障恢复的 Rust 用例 |

## 实施顺序

### 1. 先锁定语义和权限，再移植模型调用

- 用下方验收矩阵准备公开合成消息、可见身份、预期来源和人工评审要点。先固定提取输入，再分别用标准 Evidence 测试纪要和交接，最后跑完整流。保留 v2 的历史结果，单独记录允许变化的措辞和新增要求。
- 对照 [历史服务](../../../apps/bcs/crates/services/bcs-message/src/lib.rs)、[状态机历史](../../../apps/bcs/specs/2026-09-21-state-machine-message-history/spec.md) 和 [现有纪要投影测试](../../../apps/bcs/crates/services/bcs-message/src/tests/minutes.rs)，为同一 Session、身份和时间边界比较可读消息集合。先固定正常历史的预期，再约束纪要来源为其中的业务子集。
- 特别核对状态机 HumanInput 提示、FullOnly 节点和补写消息。现有纪要测试对 Full 视角的条数断言不能单独证明每条消息都可读。逐条校验身份、归属、受众、展示选择和加入窗口，发现差异先解决契约冲突。
- 明确来源的稳定标识、坐标、发言者和脱敏策略。普通消息按真实消息 ID 去重，状态机补写按权威业务身份归并。审批、重发观点和正式发布不能被文本去重吞掉。

验收时应能对给定视角列出允许和禁止使用的来源。隐藏正文、引用、名称和推断性线索均不得进入模型请求与产物。

### 2. 建立原生执行与持久化边界

- 在 `bcs-service-api` 定义应用用例、核心服务与仓储端口。`bcs-app-session` 处理调用者授权、观察租期与入群编排。`bcs-message` 产生授权来源页。`bcs-minutes` 负责提取、写作、交接与校验，`bcs-minutes-store` 负责存取和并发控制。具体实现仅在 BCS bootstrap 选择。
- 在应用层编排 [LlmChatCompletionPort](../../../apps/bcs/crates/plugin-api/bcs-llm-api/src/lib.rs) 的调用，核心只处理有界输入和模型结果，HTTP 适配器不做业务判断。复用既有 Plugin API，Service API 和插件契约分别验证。
- 持久化观察意图、真实加入事件、任务租约、授权来源及依赖、Evidence、正文块与引用、摘要快照和投递关联。隔离环境、租户和视角。来源只保留必要数据，跟随原会话的保留与删除策略。新增独立编号的 SQLite/MySQL 迁移，提供内存实现做契约对照，不改已提交迁移。
- 按到期时间索引领取有限任务，分页追赶消息。连续提交来源页、提取批次、正文版本和投递意图，每阶段的输出与自身水位同事务。用租约代次和预期版本拒绝过期写入。正常聊天不为每条消息枚举所有观察者。以持久化任务和会话头部为准恢复，不能仅依赖进程内计时器。
- 模型和网络调用期间不持有数据库事务或业务锁。沿用 v2 每轮至多 3 次尝试、阶段失败后 5 至 300 秒退避、容量不足明确阻塞的行为。实测空轮询、最大批次、并发视角、连续失败时的查询次数、行数、池占用和聊天延迟，禁止按消息逐条查 Run、成员或引用。

验收时用可控时钟和假模型阻塞各阶段，聊天、入群、GET、Run 和 Session 结束仍能完成。杀进程、重启、重复领取和注入写失败后不跨越失败区间，不产生重复稿件。

### 3. 迁移 Evidence 与两种写作算法

| 环节 | 迁移起点 | 重点验证 |
| --- | --- | --- |
| 来源与提取 | 每页最多 20 个位置，Focus 最多 5 条，将连续且受众相同的消息分成一段。Reference 先鉴权，最近 10 条并补同受众至 5 条，合计最多 15 条 | 保留 32 KiB 参考预算和 96 KiB 序列化提取预算。Focus 不截断。只有 HISTORY 的合法重复候选按 v2 丢弃并汇总告警，未知来源使整个批次失败 |
| 人类纪要 | 每次最多 2 条新 Evidence，`tail-blocks-v1`，尾段目标 12 个 Markdown 源码行，完整结构冻结 | 保留整表、列表及代码块，固定稿只读参考最多 64 块、32 KiB。新依据有落点，口误可合并，重要旧判断及其出处不能随尾段复写消失 |
| Bot 摘要 | `matter-handover-v1`，固定加入截止点，按事项生成 summary 和 remaining | 先沿用 100 页、2,000 个扫描位置及 512 KiB 可见正文上限。不把旧指令变成新任务，不把过期结论当现状。容量不足时明确失败，不发送貌似完整的截断摘要 |

迁移 [提取提示词](../../../apps/minutes-worker/minutes_worker/extract_source_complete.txt)、[写作提示词](../../../apps/minutes-worker/minutes_worker/writer_system.txt) 和 [交接提示词](../../../apps/minutes-worker/minutes_worker/brief_matters_system.txt) 时，对提示词、算法和派生视图分别记录版本。
先验证同一批合法与非法模型响应在 Rust 中的解析、事务、预算与引用行为。再用新的时间过程样例调整语义，不要求 Rust 复刻旧模型的遗漏。

验收时分别检查确定性重放和自然语言质量。人工评审只需核对会议原文，检查说法是否有依据、归属是否准确、重要转折是否清楚。无需查证发言内容在现实中是否属实，模型自评不能替代评审。

### 4. 先交付人类纪要的完整阅读链路

保留 [GET/POST 会话纪要路由](../../../apps/bcs/crates/adapters/http/bcs-api-http/src/v1/openapi/routes/minutes.rs)。POST 授权开启或续期，GET 只读已提交版本，维持 `no-store`。状态展示区分进度、暂停、重试、阻塞、覆盖受限和完成。
沿用专用侧栏及安全 Markdown 渲染，切换身份或 Session 时清除旧文和待处理引用，读取失败隐藏旧结果。

基线响应只有整段 Markdown、数量、状态及水位。版本化读取增加正文块定位和来源查询，返回当前获准的发言者、发生时间与原文定位标识。块标识随同一版本返回，不让前端重新切分 Markdown 猜测对应关系。先确定兼容方式，再同步 Service API、OpenAPI、前端类型、消费者及越权测试。不得把脱离视角的内部 Evidence ID 作为读取凭证。

验收时用户能从固定段和尾段分别找到支持原文。更新或换身份期间的旧引用不会错指新内容。权限收缩后旧正文和旧引文均不可取回。

### 5. 单独交付默认关闭的入群摘要

- 统一 [OpenAPI 成员添加](../../../apps/bcs/crates/application/v1/bcs-app-session/src/lib.rs) 和 [旧成员入口](../../../apps/bcs/crates/adapters/http/bcs-http/src/routes/sessions/participants.rs) 的加入事实。存储层区分真实新增与幂等返回。开启时在成员变更的同一持久化边界记录可恢复的加入意图、成员关系标识、策略版本及加入序号。意图写失败明确报错，生成或投递失败不撤销已提交的加入。
- 开关按 Session 管理，复用已有管理授权。后端保存并强制执行，前端不做最终权限判断。关闭时作废尚未发送的旧任务，重新开启不能复活旧任务。
- 复用 [现有系统消息队列](../../../apps/bcs/crates/services/bcs-message-flow/src/queued_system.rs) 定向投递，校验首次发送、上下文绑定、队列恢复和安全重试。下游无法证明隔离或无法核对过期任务时禁止发送。不得假设每个适配器都支持即时 Inject，不能借群聊广播兜底。
- 已有手动 `bot-brief`、CLI 与调试入口在迁移期间保持原有鉴权边界，不用它们模拟自动入群。不因手动预览触发发送。正式发布前核对消费者，再决定旧调试入口的退场时间，涉及移除时另行更新兼容契约。

验收时保持人类纪要关闭，单独测试自动摘要。默认关闭时新增自动任务、模型调用及摘要投递均为零。开关开启后，同一次加入最多产生一份有效交接，允许先收到正常消息再补充摘要。

### 6. 切换与回滚

1. 先在隔离环境使用合成数据和获授权回放，验证 SQLite、真实 MySQL、BCS 契约、工作台和队列路径。启用前核对消息持久化与各协作域 cutoff。覆盖不完整的会话不得显示完整成功。
2. 使用独立的新存储和派生版本，不直接导入 Python schema4 的生成结果或待投递任务。历史确需重建时，以当前合法授权重新读取来源。历史加入事件不触发补发。
3. 在测试范围先开启人类阅读，再单独验证开启入群摘要。新旧实现不同时投递。完成切换后删除生产装配中的 `bcs-minutes-client`、Worker URL/Token、Python 服务启动项及依赖，更新配置校验、契约、模块导航和部署说明。
4. 回滚先关闭新任务及未发送投递，撤销在途执行者的提交资格，保留已发送去重记录。恢复上一个兼容版本及其独立数据，或保持功能关闭。不得把新数据交给旧 Worker 解释，也不通过新增兼容桥回滚。

## 验收矩阵

以下是验收标准，实际验证范围见[实施记录](implementation.md)。过程类用例要检查每个可见版本，不能只看收尾稿。口误与翻转分别在同批、跨提取批次、尾段重写和跨冻结边界下验证。

| 场景 | 必须观察到的结果 |
| --- | --- |
| 甲判断 X，后来证实 X 错误 | 仍写明甲曾作此判断，附出处。无来源证明的真伪不写成既定事实 |
| 甲转述乙的说法，丙质疑，未形成共识 | 归属落在甲的转述和丙的质疑，不补乙的直接表态或集体结论 |
| 当场修正口误，旧值无独立意义 | 尾段只保留修正值即可。修正句缺少对象时引用必要前文。跨冻结时按规格追加必要纠正 |
| 规格示例 41 至 45，迅速推翻已影响行动的决定 | 人类读者能看出原判断、原决定、准备行为、撤回和新决定，各有出处。截止 44 的 Bot 不得提前获得 45 |
| 方案 A 改 B 又改回 A，或提出后未被采纳 | 有意义的中间方案和异议仍可见，最终状态明确。没有说明原因时不杜撰理由 |
| 新成员只能看到改期，看不到旧讨论或变更原因 | 只写可读内容，不因旧版本、参考前文或引用泄露被隐藏的判断与数字 |
| 同一 Session 交错普通消息、临时 Run、重试和人工输入 | 按真实 Run 归属区分阶段、发布和验收。失败、补写、重复投影和 Run 结束均不提前结束整场纪要 |
| 未开启历史持久化、消息撤回、授权降级 | 不从其他来源补齐。明确覆盖限制或失效，旧版本、直接引用及缓存都不能绕过当前权限 |
| 重复邀请、同序号退群重入、生成期间关闭、排队期间撤权 | 只有新且有效的加入可以投递。旧代次即使生成成功也作废。其他 Bot、公开历史和人类侧栏均看不到私有交接 |
| 模型超时、数据库故障、进程重启、发送状态不明 | 主流程不等模型，持久化失败可观测。恢复从已提交位置继续，不重复发布或假定已消费 |

## 验证记录

当前工作区已包含 Rust 生成链路、SQL 迁移、授权读取、工作台来源与入群开关。
[实施记录](implementation.md) 给出实际投递条件和发布前尚需核对的范围。[审查回复](review-response.md) 说明尾段协议从 `tail-blocks-v1` 到 `tail-blocks-v2` 的调整、权限修订与原生验收方法。原 Worker 只作离线对照。

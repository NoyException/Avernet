# 人类可读纪要、Bot 入群摘要与 LLM 提示词复审

2026-12-15 · 基线 `4912f218fabe` · 审查对象为修订后的本地未提交更改，含新增文件。关联[初审](research.md)、[修订回复](review-response.md)和[产品规格](spec.md)。

**建议暂缓合并。** 初审列出的七个具体场景已有针对性修订。复审发现，跨批次纠错仍能删除无关事实，一次不一致的成员快照能终止自动交接，已失效的手动预览无法在原截止点重新生成。另有观察到期后的重复模型调用和取消记录密集时的查询开销。

## 需要优先修复

### 1. Important · 更正合同日期可以连带删除库存信息

[写作候选生成](../../../apps/bcs/crates/services/bcs-minutes/src/writer.rs#L16)按来源事件匹配即时纠正。同一条原话拆成多条依据后，每条符合条件的旧依据都能与同一条新依据配对。[解除校验](../../../apps/bcs/crates/services/bcs-minutes/src/writer.rs#L222)只对旧 ID 去重，允许同一个替代 ID 解除多条不同的旧依据。

用两批消息实测，内存和 SQLite 都接受了以下过程。

| 步骤 | 输入或结果 |
| --- | --- |
| 第一批 | 甲说“暂估周四交合同，库存还有8台。”提取 E1 合同日期、E2 库存，两项均为 `state`。两段正文均提交。 |
| 第二批 | 甲说“口误，合同是周五交。”E3 引用前文和本轮消息。程序同时给出 E1 → E3 和 E2 → E3 两个 `immediate_correction` 候选。 |
| 模拟错误回复 | `released` 原样列出两个候选，正文只留“甲预计周五交合同。”并引用 E3。解析和提交均成功，库存及其引用从正文消失。 |

[提示词](../../../apps/bcs/crates/services/bcs-minutes/src/writer_system.txt#L23)已经禁止无关替换。[现有测试](../../../apps/bcs/crates/services/bcs-minutes/src/tests.rs#L23)覆盖单项口误和无关更新不能抹去决定。本次验证的是程序对错误回复的容忍范围，未测真实模型的犯错概率。底层 Evidence 仍在，读者看到的成稿漏项。

建议同一个原始事件对应多条活跃事实时，默认不提名有歧义的即时解除。正文可只写正确日期并保留日期的两个出处，库存仍须单独保留。单纯限制每个替代 ID 只能使用一次仍可能删错唯一一项。补测误删 E2、同时删除 E1 和 E2 均被拒绝，并检查失败后成稿位置不变。

### 2. Important · 无关成员恰好在两次读取之间加入，会终止自动交接

[来源读取](../../../apps/bcs/crates/services/bcs-message/src/minutes.rs#L41)先读 Session，再读授权快照。Chat 中其他成员在两次读取间加入时，即使目标 Bot 的权限、加入锚点和历史都没变，[全量成员比较](../../../apps/bcs/crates/services/bcs-message/src/minutes.rs#L58)也会返回 `Forbidden("Session authorization changed")`。正常稳定读取时，[Chat 视角键](../../../apps/bcs/crates/services/bcs-message/src/minutes.rs#L275)已排除无关成员，无法保护发生在生成键之前的这次失败。

[应用错误映射](../../../apps/bcs/crates/application/v1/bcs-app-session/src/lib.rs#L990)保留 Forbidden。[调度器](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs#L26)将其归为永久撤权，[首次调度失败](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs#L293)把加入事件写成 `expired`，下次执行时间为最大值。

两次读之间的时序由代码推导。在调度器入口注入一次同类错误，再恢复正常来源，实测首次返回 `Revoked`，再次观察后仍为 `expired`，没有可领取任务。未在数据库中制造并发入群。

建议对不一致快照做有界重读，仍不一致时返回可重试的冲突。每次都重新核对目标成员、授权及截止点，确认撤权仍须终止。补测在两次读之间加入其他 Bot，以及目标 Bot 在此时退群两个相反场景。

### 3. Important · 恢复授权后，同一截止点的手动预览一直返回未开始

以同一调用者和同一消息标记发起预览，首次返回 `pending`。后台读源被拒一次后恢复原视角，连续三次重新提交均返回 `not_started`，每次调度均无任务可领。内存与 SQLite 结果相同。上一项的瞬时快照冲突也能触发此路径。

[手动预览](../../../apps/bcs/crates/application/v1/bcs-app-session/src/bot_brief.rs#L74)复用视角和截止点生成的键。[失效处理](../../../apps/bcs/crates/services/bcs-minutes/src/lib.rs#L335)设置 `expired` 并停止调度，[读取](../../../apps/bcs/crates/services/bcs-minutes/src/lib.rs#L450)隐藏旧结果。此次修订允许唤醒 `blocked`，但 [SQL](../../../apps/bcs/crates/services/bcs-minutes-store/src/sql.rs#L104) 和[内存](../../../apps/bcs/crates/services/bcs-minutes-store/src/memory.rs#L25)都不会重新调度观察期限和执行时间同为最大值的 `expired` 快照。

建议仅在重新鉴权成功的手动 POST 中，为已失效的同键预览原子创建新一代任务，清除旧来源和进度并阻止旧执行者提交。GET 保持只读。自动交接、正常退避和已完成预览均应保持现有行为。

## 其他已验证问题

### 4. 人类观察到期后仍会重新调用模型，续期后短时间内无法领取

[准备阶段](../../../apps/bcs/crates/services/bcs-minutes/src/lib.rs#L152)检查观察期限。[模型重试循环](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs#L149)每次重查访问权，却没有在发送前重新检查人类观察期限。

内存和 SQLite 均复现。将观察剩余时间设为 200 毫秒，首个模拟请求等待 300 毫秒后返回无效内容。三次请求相对到期时间分别为 −199、+101、+101 毫秒。随后调度返回 `Storage`，立即续期后仍无法领取。[SQL 保存条件](../../../apps/bcs/crates/services/bcs-minutes-store/src/sql.rs#L200)阻止了过期结果提交，也阻止失败路径释放执行租约。执行租约从领取起为 180 秒。

建议在每次真正发送前复核有效观察期限，覆盖执行期间已经续期的情形。到期按暂停处理，按代次安全释放执行租约，保留上一个已提交位置。分别测试未续期、在途续期和到期后立即续期。

### 5. 大量取消记录使元数据查询反复遍历历史候选

此次修订缓存了 Chat 窗口下界。[版本查询](../../../apps/bcs/crates/services/bcs-message-store/src/mysql.rs#L342)仍会取回上界内所有编辑、删除和取消候选，并逐条计算投递可见性。[来源元数据](../../../apps/bcs/crates/services/bcs-message/src/minutes.rs#L113)也执行该查询，[一次人类纪要 GET](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes.rs#L38)前后各执行一次。

在最小 SQLite 表上使用仓库的 049 迁移、原查询和可见性谓词。2,000 条消息中，分别令 0、200、2,000 条存在一个已取消目标和一个已完成目标。单次版本查询分别返回 0、200、2,000 行，参与最终哈希的均为 0 行。最后一种数据分布下，一次 GET 两次合计取回 4,000 行候选。这里测量了返回行数，未测生产延迟。

建议补充取消密集场景的查询计数，按来源增量维护实际可见性变化，让截止点版本查询有界。继续保留多目标中已有成功投递时版本不变、截止点之后的无关变化不影响快照两项约束。

## 初审逐项复核

| 初审项目 | 复核结论 |
| --- | --- |
| 1 私有日志 | 两个内置客户端的私有诊断测试通过。外部注入插件仍需单独核验。 |
| 2 尾段误删 | 旧决定未经解释消失的原例已被拦截。多事实共用来源仍有第 1 项缺口。 |
| 3 首次领取前扩权 | 加入时固定历史配置，扩大窗口后不能领取原任务。第 2 项涉及读取一致性。 |
| 4 无关投递导致失效 | 多目标中已完成投递的原例保持版本稳定。第 5 项涉及查询开销。 |
| 5 预览恢复 | `retrying` 继续轮询，`blocked` 可显式恢复。第 3 项涉及 `expired`。 |
| 6 原文与程序说明 | 活动说明与展示原文分离，来源面板相关测试通过。 |
| 7 重复解析窗口 | 普通消息下复用窗口下界。版本查询的成本另见第 5 项。 |

## 提示词与验收

[提取](../../../apps/bcs/crates/services/bcs-minutes/src/extract_source_complete.txt)补充了口误、质疑、转述和已影响行动的对照。[写作](../../../apps/bcs/crates/services/bcs-minutes/src/writer_system.txt)明确区分时间先后与因果。[交接](../../../apps/bcs/crates/services/bcs-minutes/src/brief_matters_system.txt)区分迟到产出、取消、部分交付和审批。[私有上下文](../../../apps/bcs/crates/services/bcs-message-flow/src/queued_system.rs#L31)把历史放进单行 JSON，并标出当前请求。

[原生验收](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_acceptance.rs#L132)按层隔离提取误差。18 个场景、54 个分层探针导出 60 次模拟请求和 2 条无需模型调用的记录。完整回放去掉运行模式后逐条一致。**25 次写作请求的 `RELEASE_CANDIDATES` 全为空**，因此这套回放尚未覆盖模型如何选择解除对象。单项纠正已有 Rust 单元测试。

建议增加真正分两次提取、两次成稿的样例。首轮同时给出日期和库存，第二轮只改日期。正例要求成稿有周五和 8 台，库存仍可溯源。反例让模型误选库存或全选候选，要求拒绝提交。再让另一位成员先据此行动，检查改期后能否保留原安排、行动和撤回过程。

## 本次验证范围

- 相关 Rust 目标通过 732 项，3 项 MySQL 测试按默认设置忽略。第一次运行时 Anthropic 回环连接诊断用例失败，针对本机地址设置 `NO_PROXY` 后整组通过。Frontend Nextgen 的 Open Core 检查和 4 套 17 项测试通过。
- 另运行上述合成回放、临时 Rust 探针和 SQLite 查询。探针在仓库外运行，未加入正式回归套件。未修改产品代码。
- 本轮未独立复跑 MySQL、Singlebox 端到端、真实渠道投递或真实模型人工评分。[修订回复](review-response.md)另有作者的 MySQL 记录。请 BCS 会话与投递维护者在真实渠道复核 [pending_context 与 consume](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs#L371) 到私有请求的交付，确认仅目标 Bot 可见、公开历史无副本、撤权后不发送且不会额外唤醒 Bot。

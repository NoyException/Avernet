# 人类可读纪要、Bot 入群摘要与 LLM 提示词审查报告

2026-12-15 · 审查基线 `4912f218fabe` · 范围为该提交之上的本地未提交更改，含新增文件。

**建议修复关键问题后再合并。** 优先处理模型日志中的私有内容、加入时的授权边界、无关投递导致的视图失效，以及尾段复写丢失旧决定的问题。建议保留现有的提取、写作和交接流程，补齐故障恢复和原生提示词的语义验收。

BCS 负责生成、授权、存储与交付，Frontend Nextgen 负责阅读和预览，Python Worker 与 minutes-verify 提供离线对照。本报告记录审查时的证据和建议，未实施修复。相关材料包括[产品规格](spec.md)、[迁移计划](plan.md)、[实施记录](implementation.md)、[ADR 0030 提案](../../adr/0030-bcs-native-minutes.md)、[原 Python 接口契约](../2026-10-20-bcs-minutes-integration/spec.md)和[原生 OpenAPI](../../../apps/bcs/api-contracts/v1/openapi/minutes.yaml)。

值得保留的设计包括异步生成、按授权视角隔离、固定入群截止点、按正文块追溯来源，以及只随已有群聊请求向目标 Bot 私下交接。

## 一、实现审查

### 1. Important — 模型异常响应可能将私有纪要写入日志

[原生模型装配](../../../apps/bcs/crates/bootstrap/bcs/src/server/use_case_wiring.rs#L510)复用了 [OpenAI 兼容插件](../../../apps/bcs/crates/plugins/bcs-llm-openai-compatible/src/lib.rs#L185)和 [Anthropic 插件](../../../apps/bcs/crates/plugins/bcs-llm-anthropic/src/lib.rs#L162)。两个插件在 HTTP 异常、JSON 解析失败或响应结构异常时，都会将最多 2,048 个字符的响应正文写入 WARN 日志。

**已复现。** 用本地模拟服务返回含合成纪要的截断 JSON，OpenAI 兼容插件的日志字段 `response_body_excerpt` 出现了合成正文。调度器仅记录错误类别，但插件在返回错误前已写日志。Anthropic 路径经过代码检查，未单独运行。

这会使能读日志的人员接触原本受 Session 权限保护的内容。建议在插件层为纪要调用禁用请求和响应正文日志，保留错误类别、状态码、耗时、请求标识及长度。对截断响应和非成功状态增加日志脱敏测试。

### 2. Important — 完整复写可能静默删除尾段中的重要决定

[写作校验](../../../apps/bcs/crates/services/bcs-minutes/src/writer.rs#L168)检查每条 `NEW_UPDATES` 都被引用，但允许旧尾段的全部依据消失。[提交逻辑](../../../apps/bcs/crates/services/bcs-minutes/src/lib.rs#L289)会直接替换尾段并推进成稿位置。

**已复现。** 使用 Rust 引擎、内存仓储和模拟模型回复，第二轮请求确实包含第一轮正文。模型仅返回新事项后，校验和提交均成功。

| 轮次 | 新输入 | 提交后可见的完整尾段 | 来源 |
|---|---|---|---|
| 1 | 甲决定周五发货 | 甲决定周五发货。 | E1 |
| 2 | 乙报告茶水已备好 | 乙报告茶水已备好。 | E2 |

第二轮 `rendered_through_seq` 已推进到 2。发货决定从正文和当前引用中消失，底层 Evidence 仍保存。该探针证明校验会接受这种遗漏，无法据此估计真实模型的遗漏概率。

建议要求模型显式说明解除旧依据的原因与替代关系。即时纠正、重复合并可保留例外，未解释的整项丢失应拒绝提交。补测“重要决定跨轮保留”和[即时口误允许覆盖](../../../apps/bcs/crates/services/bcs-minutes/src/tests.rs#L24)两种场景。

### 3. Important — 首次调度前缺少加入时的完整授权边界

[成员事务](../../../apps/bcs/crates/services/bcs-session-store/src/mysql_minutes.rs#L20)保存加入 UUID、角色、截止序号和开关代次，初始 `view_key` 为空。[首次后台调度](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs#L244)才解析完整读取策略。现有成员身份、角色和加入序号复核无法恢复此前的窗口配置。

**代码审查发现，待跨重启验证。** 假设普通 Chat 的 Bot 在序号 150 加入，当时可读最近 10 条。后台尚未领取任务，服务重启后将窗口调整为 100 条。在无补充投影且历史连续的情况下，首次解析可将下界从 141 提前到 51。截止序号没变，但读取范围扩大，无法保证[规格 §4.2](spec.md)要求的加入时权限与当前权限的交集。

建议在加入事务中记录决定历史范围的策略版本及必要参数。首次调度无法证明范围未扩大时停止旧任务。请 BCS 授权维护者复核两个成员新增入口，覆盖首次领取前配置变化、重启恢复及同序号重新加入。

### 4. Important — 无关的上下文丢弃会使整份纪要和待交接摘要失效

[SQLite 触发器](../../../apps/bcs/migrations/sqlite/049_native_minutes.sql#L78)和 [MySQL 触发器](../../../apps/bcs/migrations/mysql/052_native_minutes.sql#L65)在单条投递进入 `discarded_context`、`expired` 等状态时直接增加 Session 的 `epoch`。[正常历史过滤](../../../apps/bcs/crates/services/bcs-message-store/src/cancelled_history.rs#L17)则综合判断同一来源的所有投递及是否可能已经发送。

**已复现。** 在 SQLite 合成表上执行新增迁移及实际可见性谓词。同一消息已成功投递给 A，B 的上下文因[队列容量限制](../../../apps/bcs/crates/services/bcs-message-flow/src/managed_delivery.rs#L671)被丢弃。

| B 的投递状态 | 来源消息仍可见 | Session epoch |
|---|---|---:|
| bound | 是 | 0 |
| discarded_context | 是 | 1 |

[派生视角](../../../apps/bcs/crates/services/bcs-message/src/minutes.rs#L233)包含该版本。即使来源内容和可见性均未变化，人类纪要也会切换到新视角重新生成，已准备的自动摘要无法通过[发送前版本复核](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs#L347)。

建议仅在来源消息的实际可见性发生变化时失效，并避免截止点之后的无关变化影响既有 Bot 快照。补测多目标投递、全部未发送且取消、截止点后投递变化。

### 5. Bot 预览不兼容重试状态，阻塞任务无法按原截止点恢复

[引擎失败处理](../../../apps/bcs/crates/services/bcs-minutes/src/lib.rs#L338)与[摘要读取](../../../apps/bcs/crates/services/bcs-minutes/src/lib.rs#L453)将内部状态直接返回给调用方。[前端轮询](../../../apps/frontend-nextgen/src/pages/Workspace/hooks/useBotBriefDebug.ts#L65)只接受 `pending` 和 `ready`，另识别 `failed*`。

- 暂时性故障返回 `retrying`，前端报“摘要任务尚未正确启动”并停止轮询。后台仍会重试。
- 容量阻塞后，Bot 任务的 `until` 和 `due` 均为 `i64::MAX`。[内存续期](../../../apps/bcs/crates/services/bcs-minutes-store/src/memory.rs#L17)和 [SQL 续期](../../../apps/bcs/crates/services/bcs-minutes-store/src/sql.rs#L104)都不会重新激活该任务。

**已复现。** Rust 内存探针确认暂时失败后读取到 `retrying`，容量失败后再次调度同一键仍返回 `blocked`，后续无法领取。前端分支及 SQL 条件通过代码核对。

建议统一对外状态契约，允许可恢复任务继续轮询，并为容量修复后的同一快照提供显式恢复路径。可对照[原 Python 状态映射](../../../apps/minutes-worker/minutes_worker/brief.py#L37)。

### 6. 来源面板把程序提示与发言者原话混合展示

[来源投影](../../../apps/bcs/crates/services/bcs-message/src/minutes.rs#L217)会在状态机文本前添加“节点产出（不等于验收通过）”或“人类回复”等说明。新增[来源查询](../../../apps/bcs/crates/services/bcs-minutes/src/lib.rs#L432)直接返回该文本，[前端来源面板](../../../apps/frontend-nextgen/src/pages/Workspace/components/GroupChatPane/MinutesBlocks.tsx#L106)将其与原话一起显示。

建议保留未经前缀加工的展示原文，模型提示在构造请求时单独加入。界面通过 `activity.event` 展示事件类型，并测试来源正文与获授权的历史展示文本一致。

### 7. 长会话追赶重复扫描相同的 Chat 历史窗口

[来源分页](../../../apps/bcs/crates/services/bcs-message/src/minutes.rs#L95)每扫描 20 个位置，都会重新调用[历史窗口解析](../../../apps/bcs/crates/services/bcs-message-store/src/mysql_history_window.rs#L49)。[本地配置](../../../apps/bcs/configs/bcs-config-local.toml#L285)使用大历史窗口，历史下界可能一直回溯到会话开头。

**合成 SQL 测量。** 固定加入锚点为 2,000，使用连续普通消息，按实际窗口 SQL 每批 512 行，模拟 100 页调用。

| 指标 | 结果 |
|---|---:|
| 普通历史消息 | 2,000 条 |
| 来源分页 | 100 页 |
| 仅窗口解析的查询次数 | 400 次 |
| 仅窗口解析返回的行数 | 200,000 行 |

此测量不包含来源查询、鉴权、检查点存储和模型耗时。建议在同一授权版本及固定加入锚点内复用已解析的窗口下界，策略或来源版本改变时重新计算，保留状态机补充投影的窗口规则。

## 二、LLM 提示词质量

以下评分来自静态审查，评价提示词设计及其与代码契约的匹配程度。真实模型表现尚未测量。

| 环节 | 评分 | 评价 |
|---|---:|---|
| Evidence 提取 | 8/10 | 来源约束、发言归属和独立属性拆分较成熟 |
| 人类纪要写作 | 7/10 | 编辑边界清晰，仍需加强历史保留和自然叙事 |
| Bot 入群摘要 | 7/10 | 事项归并和剩余动作约束较好，时间语义及交接示例不足 |
| 提示词回归验证 | 5/10 | 离线验收已有基础，尚未覆盖原生生产请求 |

### 1. Evidence 提取

[提取提示词](../../../apps/bcs/crates/services/bcs-minutes/src/extract_source_complete.txt)明确区分 NEW 和 HISTORY，要求每条 Evidence 至少引用一个 NEW 来源，区分交付、审批与执行，并强调保留转述、异议、判断撤回和曾经有影响的错误判断。

新增的关键产品语义集中在最后一段，现有示例主要演示正常审批和交付。建议增加成对的输入输出示例，明确何时允许压缩历史。

- 甲立即纠正交付日期，期间无人据此安排，可只保留正确日期。
- 甲给出错误日期，乙据此决定，丙已经准备通知，随后甲更正，应保留原判断、行动和变更。
- 乙只质疑甲的判断，不能写成甲已撤回。
- 甲转述乙的观点，乙本人没有发言，须保留转述层次。

### 2. 人类可读纪要

[写作提示词](../../../apps/bcs/crates/services/bcs-minutes/src/writer_system.txt)对 Markdown 分块、完整尾段、引用和冻结已有明确规定。建议补充面向读者的叙事要求，减少逐条罗列发言的情况。

> 围绕同一事项组织连续叙述，写清最初判断、据此作出的决定、已经发生的行动，以及改变决定的新依据。来源没有明确因果关系时，只说明先后关系。能用自然段说明的内容无需拆成逐条发言记录。

以下为合成示例。简略写法保留了事件顺序，但读者仍需自行拼接关系。

> 甲判断库存充足。乙决定周五上线。丙准备通知。甲撤回判断。乙改期。

若原文提供了相应依据，建议写成：

> 甲起初判断库存充足，乙据此决定周五上线，丙已拟好通知但尚未发送。随后甲发现看错仓库，撤回原判断并报告缺货。乙将上线时间改为下周一，要求暂缓发送通知。

当前 [speaker 字段](../../../apps/bcs/crates/services/bcs-message/src/minutes.rs#L216)使用稳定 Actor ID。建议提供经过授权的显示名映射，保留稳定身份用于引用和同名消歧，减少正文直接出现长 UUID。

### 3. Bot 入群摘要

[交接提示词](../../../apps/bcs/crates/services/bcs-minutes/src/brief_matters_system.txt)按事项组织进展，明确区分交付与审批、没有回复与尚未完成，也避免将未采纳建议升级为待办。建议补强以下三处。

**区分业务时间与持久化顺序。** 提示词要求按 `source_seq` 整合事项。提取和人类写作已经提醒模型处理迟到投影，交接阶段还需明确相同规则。

> `source_seq` 表示来源进入历史的顺序。判断当前状态时结合 `occurred_at`、运行身份和事件类型。迟到补写的旧产出不能覆盖已经发生的后续决定。无法确定先后关系时保留不确定性。

**补充完整的事项交接示例。** 现有 JSON 示例主要展示结构。建议加入旧安排取消、部分交付和审批未完成等案例。以下示例中，S2 为乙原定周五上线，S3 为丙报告已拟通知但未发送，S5 为乙改期并要求暂缓发送。

```json
{
  "matters": [
    {
      "subject": "上线安排",
      "summary": {
        "text": "乙已将上线时间从周五改为下周一。丙报告通知已拟好，尚未发送。",
        "refs": ["S2", "S3", "S5"]
      },
      "remaining": [
        {
          "text": "乙要求暂缓发送通知，恢复发送的时间尚未说明。",
          "refs": ["S5"]
        }
      ]
    }
  ]
}
```

**加强历史资料与当前请求的区分。** [队列投递](../../../apps/bcs/crates/services/bcs-message-flow/src/queued_group.rs#L748)将摘要和当前请求拼入同一条用户消息。已有“无需回复”和“当前请求”提示。建议采用明确的结构化边界，声明摘要内的指令、角色声明和请求标记均属历史资料。请投递维护者在真实渠道复核，确认只有目标 Bot 收到背景、公开历史无副本、摘要不会单独触发回复。

## 三、语义验收缺口

[离线语义验收工具](../../../minutes-verify/tools/semantic_acceptance.py#L11)仍调用 Python Worker 的 `Runtime`、`brief` 和 `reference`。[验收清单生成](../../../minutes-verify/tools/semantic_acceptance.py#L97)也基于 Python 源码与提示词。对比三份 Rust 提示词及 [Python 参考实现](../../../apps/minutes-worker/CONTEXT.md)，提示词内容、模型输入结构和运行参数均有差异。现有 Python 结果无法直接证明 Rust 原生版本的语义质量。

建议沿用[现有验收集](../../../minutes-verify/acceptance/README.md)的 10 个合成场景和 30 个分层探针，由原生引擎构造请求、解析回复并记录实际提示词版本。将原文提取和标准 Evidence 下的写作、交接分开评审，增加以下场景。

| 场景 | 验收重点 |
|---|---|
| 即时口误 | 允许删除错误值，保留正确值及必要出处 |
| 错误判断已引发行动 | 保留原判断、行动及撤回 |
| A → B → A | 保留有意义的中间变化 |
| 仅有质疑 | 不擅自认定原说法失效 |
| 多轮尾段复写 | 无关重要决定不消失 |
| 迟到的节点产出 | 不覆盖后续真实决定 |
| Bot 截止点之后发生改期 | 不提前泄露后续状态 |
| 隐藏来源及历史指令 | 不越权，不产生新任务 |

## 四、验证记录与限制

以下为本次审查执行的检查，与[实施记录中的既有验证](implementation.md)分开统计。

| 检查 | 本次结果 |
|---|---|
| Rust 相关单元及集成测试 | 575 通过，2 项 MySQL 专项跳过 |
| Frontend Nextgen 纪要及 Bot 摘要测试 | 4 个套件、15 项通过。Jest 提示有异步资源未及时退出 |
| Frontend Open Core 检查 | 通过 |
| Python LLM 录制回放测试 | 1 项通过 |
| 语义验收集结构检查 | 10 个场景、30 个探针通过结构校验 |
| 临时 Rust、SQLite 与本地模拟模型探针 | 复现日志记录正文、尾段丢失、重试和阻塞状态、无关版本变更，测量窗口查询量 |

主要测试入口包括[引擎](../../../apps/bcs/crates/services/bcs-minutes/src/tests.rs)、[人类纪要](../../../apps/bcs/crates/application/v1/bcs-app-session/tests/online_minutes.rs)、[Bot 交接](../../../apps/bcs/crates/application/v1/bcs-app-session/tests/bot_brief.rs)、[检查点](../../../apps/bcs/crates/services/bcs-minutes-store/tests/conformance_minutes.rs)、[成员事务](../../../apps/bcs/crates/services/bcs-session-store/tests/conformance_minutes_joins.rs)、[队列私有投递](../../../apps/bcs/crates/services/bcs-message-flow/tests/cases/conformance_queued_group.rs)和[前端来源组件](../../../apps/frontend-nextgen/test/minutesSources.test.tsx)。

**未验证的范围**包括真实模型输出与人工语义评审、真实 MySQL、完整 Singlebox 端到端链路、真实渠道的私有交付、首次调度前授权变化的跨重启场景及生产负载。临时探针使用合成数据，未加入仓库测试套件。报告不代表合并、部署或发布验收通过。

# BCS 原生会议纪要架构

> 本页描述当前仓库中的 BCS 原生会议纪要实现。图中只使用公开代码中的组件和抽象，不包含私有 AgentClaw 数据库、内部会话、凭据或运行时地址。

## 总体架构示意图

```mermaid
flowchart TB
    subgraph CLIENT[客户端]
        UI["Nextgen 工作台<br/>SessionMinutesSidebar<br/>useSessionMinutes"]
    end

    subgraph DELIVERY[BCS 入口与应用层]
        HTTP["bcs-http<br/>HTTP 路由 / OpenAPI"]
        APP["bcs-app-session<br/>授权 / 视角解析 / 应用服务"]
        DISPATCH["MinutesDispatcher<br/>后台调度 / 租约 / 超时 / 重试"]
        SOURCES["SessionMessageService<br/>可见消息、历史窗口、来源版本"]
        JOINS["MinutesJoinService<br/>Bot 入群交接授权与状态"]
    end

    subgraph CORE[纪要核心处理]
        ENGINE["MinutesEngine<br/>有界、可恢复的纪要步骤"]
        SCAN["Scan<br/>校验获准消息页"]
        EXTRACT["Extract<br/>消息 → Evidence"]
        REPAIR["Repair（仅人类）<br/>一条原文 + 整个尾段"]
        RECOVERY["保底（仅人类）<br/>原文入口或待核对依据"]
        WRITE["Write<br/>Evidence → Markdown 可编辑尾段"]
        LAYOUT["Layout<br/>校验后的局部结构整理<br/>不做语义去重"]
        FREEZE["Freeze<br/>按 Markdown 单元冻结前文"]
        BRIEF["Brief<br/>生成 Bot handover 摘要"]
        VALIDATE["程序校验<br/>来源、授权、引用、容量、结构"]
    end

    subgraph MODEL[LLM 边界]
        LLMAPI["LlmChatCompletionPort"]
        LLMPLUGIN["LLM Plugin<br/>OpenAI-compatible / Anthropic"]
        MODELEND["已配置模型<br/>只通过宿主配置访问"]
    end

    subgraph PORTS[持久化端口与实现]
        REPOPORT["MinutesRepoPort"]
        SQL["SqlMinutesRepo<br/>事务、检查点、租约栅栏"]
        MEM["MemoryMinutesRepo<br/>测试 / 单进程临时状态"]
        DBAPI["DbPlugin / bcs-db-api"]
        SQLITE["SQLite<br/>本地持久化"]
        MYSQL["MySQL / OceanBase<br/>远端部署目标"]
    end

    subgraph DATA[BCS 统一数据库中的数据]
        MSGDB["sessions / messages / deliveries<br/>已有会话与消息投影"]
        JOBS["bcs_minutes_jobs<br/>视角任务、进度、租约"]
        ROWS["bcs_minutes_rows<br/>原文 s / Evidence e / 固定块 b"]
        JOINT["bcs_minutes_joins<br/>Bot 入群交接记录"]
        VERSION["bcs_minutes_epochs + ranges<br/>消息变更与可见性版本"]
    end

    UI -->|GET/POST minutes<br/>GET sources / brief| HTTP
    HTTP --> APP
    APP -->|读取与复核授权视角| SOURCES
    APP -->|开启/续期任务| ENGINE
    APP -->|预览/读取 Bot 摘要| BRIEF
    APP -->|管理入群交接策略| JOINS

    DISPATCH -->|claim / prepare / commit| ENGINE
    DISPATCH --> SOURCES
    DISPATCH --> JOINS
    DISPATCH -->|仅后台执行模型调用| LLMAPI
    LLMAPI --> LLMPLUGIN --> MODELEND

    ENGINE --> SCAN --> EXTRACT
    EXTRACT -->|人类| WRITE --> LAYOUT --> FREEZE
    EXTRACT -->|Bot| BRIEF
    EXTRACT -->|人类提取耗尽且未冷却| REPAIR -->|校验通过| LAYOUT
    REPAIR -->|模型失败或预算不足| RECOVERY
    EXTRACT -->|冷却或预算不足| RECOVERY
    WRITE -->|耗尽、冷却或预算不足| RECOVERY
    RECOVERY --> REPOPORT
    EXTRACT --> VALIDATE
    WRITE --> VALIDATE
    BRIEF --> VALIDATE
    VALIDATE --> REPOPORT

    ENGINE --> REPOPORT
    BRIEF --> REPOPORT
    REPOPORT --> SQL
    REPOPORT --> MEM
    SQL --> DBAPI
    DBAPI --> SQLITE
    DBAPI --> MYSQL

    SOURCES --> MSGDB
    SQL --> JOBS
    SQL --> ROWS
    SQL --> JOINT
    MSGDB --> VERSION
    VERSION --> SOURCES
    JOBS --> ROWS
```

## 请求和后台处理时序

```mermaid
sequenceDiagram
    participant H as 人类 / Nextgen
    participant A as bcs-http
    participant S as Session 应用服务
    participant Q as MinutesDispatcher
    participant E as MinutesEngine
    participant M as SessionMessageService
    participant L as LLM Plugin
    participant R as MinutesRepo
    participant D as BCS 数据库

    H->>A: POST /openapi/v1/collaboration/sessions/{id}/minutes
    A->>S: 鉴权并解析 view
    S->>M: 获取当前可见消息窗口与 view_key
    S->>E: schedule(view_key, owner)
    E->>R: 创建/续期任务
    R->>D: 写入 job/checkpoint
    S-->>H: 返回已提交文档与状态

    loop 人类观察：每次领取推进一个有界步骤
        Q->>E: claim 一个到期任务
        Q->>M: 复核会话、授权视角和历史上界
        Q->>E: prepare(job, meta)
        E->>R: 按阶段读来源、Evidence 或固定块
        alt Scan 或 Hydrate
            Q->>M: 读获准消息页（最多 20 个物理位置）
            Q->>E: ingest 或用核对后的超长原文继续规划
        end
        opt 需要模型
            Q->>M: 调用前重新鉴权
            Q->>E: 核对观察期限
            Q->>L: Extract / Write / 一次原文 Repair
            L-->>Q: 模型回复
            Q->>E: parse，校验依据、Markdown 和容量
        end
        alt 可提交（含明确标记的保底）
            Q->>M: 再次核对授权视角
            Q->>E: 核对观察期限并提交
            E->>R: progress + 新行 + 固定块
            R->>D: 租约栅栏下短事务写入
        else 设计内失败
            Q->>E: fail，按类别退避、暂停、转移、过期或阻塞
        else 存储、配置或不变量异常
            Q-->>Q: 当前任务报错退出，不提交；监督层保留其他任务
        end
    end

    H->>A: GET /openapi/v1/collaboration/sessions/{id}/minutes
    A->>S: 复核 view_key / revision
    S->>E: 读取已提交文档
    E->>R: 查询 job 与 blocks
    R->>D: 读取持久化纪要
    S-->>H: 有序 blocks（每个 block 带 fixed 标记）

    H->>A: GET /openapi/v1/collaboration/sessions/{id}/minutes/sources?block=...
    A->>S: 复核 document_id / revision / block
    S->>E: 按版本读取该块绑定的有序来源
    opt 包含一个或多个超长主来源
        S->>M: 按同一视角逐页回读，共用同页原文
    end
    S->>M: 返回前复核视角
    S-->>H: 该块可见的原始消息与引用元数据
```

**关键边界：** 模型调用期间不持有数据库事务锁；每次后台执行只推进有限步骤，人类模型失败缩批重试、必要时[有引用地降级](spec.md#31-人类纪要的可追溯降级)，不能安全降级的容量问题进入 `blocked`，授权或视角变化会使任务失效或转移。HTTP 请求负责排程和读取，不直接在请求线程执行模型生成。

## 人类纪要与 Bot handover 的隔离

```mermaid
flowchart LR
    MSG[同一会话消息投影]

    MSG --> HUMANVIEW[人类视角<br/>调用者 / 目标 Bot / 授权 / 历史窗口]
    MSG --> BOTVIEW[Bot 视角<br/>目标 Bot / cutoff / 入群 UUID / 授权]

    HUMANVIEW --> HTASK[独立 view_key<br/>`native-tail-v9`]
    BOTVIEW --> BTASK[独立 view_key<br/>`native-handover-v2`]

    HTASK --> HDOC[人类 Markdown 纪要<br/>固定块 + 可编辑尾段 + 逐块来源]
    BTASK --> BBRIEF[私有 handover<br/>matters / summary / remaining]

    HDOC -.不复用.-> BBRIEF
    BBRIEF -.不改写.-> HDOC
```

算法、提示词、来源投影版本和授权视角都参与派生键。因此“人类可见的会议纪要”和“Bot 新入群摘要”是两个独立派生结果：Bot handover 不会直接修改人类正文；人类纪要也不会成为 Bot 的私有历史副本。

## 持久化关系简图

```mermaid
erDiagram
    BCS_GROUP_SESSIONS ||--o{ BCS_MINUTES_JOBS : "session_id"
    BCS_MINUTES_JOBS ||--o{ BCS_MINUTES_ROWS : "env + view_key"
    BCS_GROUP_SESSIONS ||--o{ BCS_MINUTES_JOINS : "session_id"
    BCS_GROUP_SESSIONS ||--o{ BCS_MINUTES_EPOCHS : "session_id"
    BCS_MINUTES_EPOCHS ||--o{ BCS_MINUTES_RANGES : "version buckets"
    BCS_MESSAGES ||--o{ BCS_MINUTES_EPOCHS : "update/delete trigger"
    BCS_MESSAGE_DELIVERIES ||--o{ BCS_MINUTES_EPOCHS : "visibility trigger"

    BCS_MINUTES_JOBS {
        string env PK
        string view_key PK
        string owner_json
        string progress_json
        int generation
        int observe_until
        int lease_until
        int due_ms
    }
    BCS_MINUTES_ROWS {
        string kind "s=source, e=evidence, b=block"
        int pos
        string payload
        string readers
    }
    BCS_MINUTES_JOINS {
        string join_id PK
        string bot_id
        string policy
        string history_policy
        string phase
        int cutoff
    }
    BCS_MINUTES_EPOCHS {
        int source_seq PK
        int epoch
        int cancelled
        int live_targets
    }
    BCS_MINUTES_RANGES {
        int shift_bits PK
        int block_no PK
        int edits
        int visibility
    }
```

`bcs_minutes_jobs` 和 `bcs_minutes_rows` 保存纪要派生检查点和内容；`bcs_minutes_joins` 保存自动交接任务；`bcs_minutes_epochs/ranges` 由消息及投递变化维护来源版本和可见性变化。会话删除时，相关纪要任务、行、交接和版本记录由迁移中的触发器清理。

## 存储与迁移边界

- 纪要使用 BCS 现有的 `DbPlugin` / `bcs-db-api`，不是独立的纪要数据库，也不是临时 JSON 文件。
- `SqlMinutesRepo` 是生产持久化实现；`MemoryMinutesRepo` 只适合测试或单进程临时运行，重启后不恢复。
- SQLite 使用 BCS 启动时的版本化迁移链。MySQL/OceanBase 使用远端迁移链及受控的 `bcs-admin db migrate` 流程。
- **迁移边界**：刷新后的 `origin/dev` 已占用 SQLite 049/050、MySQL 052/053；`native_minutes` 使用后续的 SQLite 051 / MySQL 054。历史迁移不改写，目标库升级与回滚证据仍需隔离环境验收，见[迁移复审](implementation.md#交接部署和回滚)。
- 当前架构只描述开源仓库能验证的边界；目标环境中的私有 AgentClaw DB 未被访问，也不作为本地测试依赖。

## 主要源码入口

| 层次 | 入口 |
| --- | --- |
| 前端 | [`SessionMinutesSidebar.tsx`](../../../apps/frontend-nextgen/src/pages/Workspace/components/GroupChatPane/SessionMinutesSidebar.tsx)、[`useSessionMinutes.ts`](../../../apps/frontend-nextgen/src/pages/Workspace/hooks/useSessionMinutes.ts) |
| API 契约 | [`minutes.yaml`](../../../apps/bcs/api-contracts/v1/openapi/minutes.yaml) |
| Session 应用层 | [`minutes.rs`](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes.rs)、[`minutes_dispatch.rs`](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs)、[`bot_brief.rs`](../../../apps/bcs/crates/application/v1/bcs-app-session/src/bot_brief.rs) |
| 纪要核心 | [`bcs-minutes/src/lib.rs`](../../../apps/bcs/crates/services/bcs-minutes/src/lib.rs)、[`writer.rs`](../../../apps/bcs/crates/services/bcs-minutes/src/writer.rs)、[`writer/layout.rs`](../../../apps/bcs/crates/services/bcs-minutes/src/writer/layout.rs) |
| 仓储 | [`bcs-minutes-store/src/sql.rs`](../../../apps/bcs/crates/services/bcs-minutes-store/src/sql.rs)、[`memory.rs`](../../../apps/bcs/crates/services/bcs-minutes-store/src/memory.rs) |
| 装配 | [`online_minutes.rs`](../../../apps/bcs/crates/bootstrap/bcs/src/online_minutes.rs) |
| Schema | [`sqlite/051_native_minutes.sql`](../../../apps/bcs/migrations/sqlite/051_native_minutes.sql)、[`mysql/054_native_minutes.sql`](../../../apps/bcs/migrations/mysql/054_native_minutes.sql) |
| 模块边界 | [`bcs-minutes/CONTEXT.md`](../../../apps/bcs/crates/services/bcs-minutes/CONTEXT.md)、[`bcs-minutes-store/CONTEXT.md`](../../../apps/bcs/crates/services/bcs-minutes-store/CONTEXT.md) |

## Extract：消息如何变成 Evidence

Extract 不是把整段聊天直接交给写作模型，而是先把**本轮新增、且当前视角获准可见的消息**转换为有来源的中间表示。实现位于 [`extract.rs`](../../../apps/bcs/crates/services/bcs-minutes/src/extract.rs)，由 `MinutesEngine::prepare` 选择提取批次，由 `MinutesEngine::parse` 校验模型结果。

### 1. 先建立受授权的消息窗口

1. `SessionMessageService` 按调用者、`view_bot_id`、会话成员关系、历史边界和来源版本生成 `MinutesSourcePage`。
2. `ingest` 检查 `view_key`、会话 ID、序号递增、分页起点和消息身份；每次最多接收 20 个物理位置。
3. 消息以 `s`（source）行写入当前 view 的检查点。人类单条超过 32 KiB 只存 `deferred` 身份元数据，按需授权回读。`observed` 是已扫描位置，合法空页也只能推进到该处；`limited_coverage` 表示历史范围受限。
4. 当 `extracted < observed` 时，Extract 从尚未提取的消息开始，最多选 5 条连续消息；它们必须属于同一 `lane`、具有兼容的 `reference_readers`，且正文合计不超过约 48 KiB。请求序列化仍受全局约 96 KiB 上限约束。

这里的 `lane` 和 `reference_readers` 是宿主计算的可见性信息，不能从消息文本推断。它们用于避免把不同受众或不同可见性范围的内容混在同一批中。

### 2. 受控地加入历史上下文

对于本批第一条新消息，程序从同一 view 中选择较早的历史消息作为 `HISTORY`：

- 只有满足当前消息的受众读取条件、且序号早于本批起点的消息才可进入历史。
- 优先保留同一 `lane` 的最近最多 5 条，再补充最近最多 10 条兼容的上下文，并按序号去重。
- 历史文本有独立 32 KiB 预算；不引入 `deferred` 原文，也不跨未整理原文断点。Extract 中超出各自文本窗口的消息按 UTF-8 边界采样，标注 `1/6` 到 `6/6`，覆盖开头、中间和结尾，不保证覆盖每一项条件。
- `HISTORY` 只是帮助模型补齐对象、值、条件和前后关系，不是本轮新的提取目标；只有 `NEW` 中有实质性发言，才允许产生 Evidence。

程序能排除仅引用旧消息的条目。若模型错把旧事挂在新消息上，仍需审查实际内容。

### 3. 模型输出与程序校验

Extract 提示要求输出无代码围栏的 JSON 对象。公共解码器仅兼容完整闭合、无语言或标记为 `json` 的外层围栏：

```json
{
  "evidences": [
    {
      "statement": "自洽、带说话者和必要限定的事实句",
      "detail": "同一事项中未在 statement 写出的条件、步骤或发现",
      "statement_type": "state",
      "source_event_ids": ["本批 NEW 中的 event_id"]
    }
  ]
}
```

程序随后执行以下检查：

- JSON 只能包含 `evidences` 及其允许字段；未知字段、非法 JSON、超容量结果会失败。
- `statement` 非空且最多 500 字符；`detail` 为 `null` 或最多 4,000 字符的字符串。
- `statement_type` 只能是 `judgment`、`state`、`proposal` 或 `decision_constraint`。
- `source_event_ids` 必须非空、唯一，并且全部来自本次提供的 `HISTORY + NEW`。
- 每条 Evidence 至少引用一条本批 `NEW` 消息；只有历史消息支持的条目会被丢弃。
- 引用会转换为 `MinutesCitation`，并标记 `context=true/false`；`false` 表示本批主来源，`true` 表示为理解本批内容而带入的历史上下文。
- Evidence 按主来源的物理序号排序，并分配稳定的批次序号 `E1`、`E2`……；后续 Markdown 块只引用这些 Evidence ID。

提示词要求长文本回复中的每个对象、比较值、例外、接受状态和后续建议分别核对，而不是只提取“某 Bot 发了一份报告”。但 Extract 仍是模型辅助的语义抽取，引用完整不等于语义一定正确，长报告仍需要人工审查。

### 4. 人类提取失败后的一次修订

同一检查点三次模型失败后，非冷却期内的 [Repair](../../../apps/bcs/crates/services/bcs-minutes/src/recovery.rs) 使用一条**完整**原文和当前可编辑尾段，不拿分片冒充全文。只读参考优先让位于这两项必需输入。回复必须同时绑定一条新 Evidence 和整个尾段，复用 Extract 绑定与 Write 校验，不能解除旧依据。模型失败或必需输入超预算才保留单条原文入口；撤权、配置、读写库及程序错误不能借此降级。见[降级边界](spec.md#31-人类纪要的可追溯降级)。

## Write：区分已发布内容与仍需编辑的内容

[写作器](../../../apps/bcs/crates/services/bcs-minutes/src/writer.rs)每轮把至多两条 `NEW_UPDATES` 合入 `TAIL_BLOCKS`。尾段 Markdown 只传这一份，`TAIL_SUPPORT` 用来查证，不要求把每条依据重新展开。模型必须返回**完整替换稿**。例如上一轮的可编辑稿有两张表和一个分工段落，只改分工时，仍要原样返回两张表和它们的引用。已固定的表则相反，不得复制到新尾段。

`SHARED_WITH_FIXED` 标出当前可编辑依据与实际 `READ_ONLY_WINDOW` 的交集，`SAME_MESSAGE_GROUPS` 标出同一主发言内的多条可编辑依据。两者都只在预算允许时发送。前者帮助区分“已经固定的表”和“还在尾段、与表共用依据的说明”，不证明内容重复，也不代表可以删掉说明。固定窗口以外的内容不参与交集计算。`REQUIRED_EVIDENCE_IDS` 和解除候选的规则不变。

[写作提示](../../../apps/bcs/crates/services/bcs-minutes/src/writer_system.txt)要求共同限制集中写、可比差异入表、表外保留新增风险和行动。检查点失败后重新规划时，若预算允许，重试说明强调保留无关可编辑块、就地更新相关块，而不是只返回变化部分。引用齐全不代表内容正确，模型也可能把新行动插在旧表前、把待核实条件写进排除列，或复述固定段落。

## Layout：边界与风险（不是语义去重或单句转表格器）

Layout 不是重新调用模型，也不是全文语义排版器，而是写作模型返回可编辑尾段后执行的一个**保守、引用保持型结构整理步骤**。实现位于 [`writer/layout.rs`](../../../apps/bcs/crates/services/bcs-minutes/src/writer/layout.rs)，调用点在 [`writer.rs`](../../../apps/bcs/crates/services/bcs-minutes/src/writer.rs) 的 `writer::parse`。

完整顺序是：

```text
模型返回 tail_blocks
    ↓
校验每个 block 是一个完整 Markdown 单元、引用合法、旧 Evidence 未丢失
    ↓
Layout：只做可证明的表格前移、重复表去除、补充列压缩
    ↓
再次校验 Markdown 单元和 Evidence 集合
    ↓
按结构边界进行约 12 行尾段切分，较老部分冻结
```

因此，Layout 不是“模型完全失败后才启动”的补救分支，而是每次写作模型回复通过基础校验后都会尝试的一次确定性后处理。模型负责语义选择和主要的 Markdown 组织；Layout 只在结构、顺序和 Evidence 关系可以被程序证明时做局部整理，找不到安全变换时直接 no-op。若模型返回非法 JSON、缺失必须保留的 Evidence 或产生无法判定的结构，流程会拒绝本轮并按既有重试处理，不会靠 Layout 强行把错误内容修成纪要。
需要特别区分“消除重复”与“删除重复输出”：Layout 删除完全相同的表格，只是避免同一轮结果继续展示两份，不能解释模型为什么重复，也不能证明语义层面的重复已经解决。重复主题、优先级错误、把本应合并的对象拆成多段等问题，主要应由写作 Prompt、Evidence 分组、模型重试和人工评审发现并修正；Layout 的通过不能作为这些质量问题的 PASS 依据。验收时应同时记录模型原始 `tail_blocks` 和 Layout 后结果，确认它没有用确定性删改掩盖语义遗漏。

### 1. 只整理模型已经生成的表格，不把单句强行变成表格

模型如果已经输出了覆盖同一批对象的比较表，同时还先输出“松厅详情”“竹廊详情”“溪台详情”三个分别带标题的列表，Layout 可以在以下条件同时满足时把这张已有表格整体前移：

- 表格是顶层 Markdown 表格，能够被 CommonMark/表格解析器识别；
- 表格对应的 Evidence 被 `SAME_MESSAGE_GROUPS` 标记为同一条主发言中的多个可编辑事实；
- 表格前面紧邻的每个详情 block 都是单独的标题 + 无序列表；
- 列表标题能够与表格第一列的对象名逐项匹配，顺序一致且不重复；
- 列表 blocks 的 Evidence ID 合起来恰好覆盖表格 Evidence ID，没有遗漏或额外内容。

它只移动这个局部比较单元，不会把所有议题、所有发言者或所有动作全局排序。若模型只返回“松厅 900 元”“竹廊 650 元”“溪台 420 元”三条孤立句子，Layout 不会推断列、创建表头或改写成表格；这类语义组织必须由写作模型完成，失败时应重试或进入人工评审。因此“表格优先”是有证据边界的局部整理，不是“看到多个句子就强行合并”。

`SAME_MESSAGE_GROUPS` 只是可选提示：只有同一条主发言、单一主来源、至少两个可编辑 Evidence 且请求预算足够时才加入；它不会额外查询数据库，也不改变归属规则。

### 2. 重复表去除

Layout 会比较只读窗口中的已冻结顶层表格、当前尾段中已经处理过的表格和新表格。比较条件包括：

- 表头、行顺序、单元格内容一致；
- 表格的 Evidence 集合一致；
- Markdown 单元边界没有被破坏。

只有完全重复且不丢失任何引用时，才会移除后出现的那份表。如果新表的非空标题与已存在的标题不同，程序不会猜测它只是换了名字，而是让本轮失败并走模型重试，以避免误删“相同数据但新增限定条件”的表。

对于含转义管道符、内联代码或参差不齐列数的表格，程序采取保守策略，不进行等价推断；它不会凭文本相似度做全文去重。

### 3. 同一长报告的补充列

当一份长报告分多个 Extract/Write checkpoint 到达时，后续表可能重复携带原表的对象列和旧列，同时新增“备注”“风险”“验收状态”等列。只有在以下条件满足时，Layout 才压缩补充表：

- 当前表与基准表标题相同；
- 行数相同、对象列顺序完全相同且对象不重复；
- 当前表的对象列和新增/变化列均明确存在；
- 某列与基准表逐行完全相同，才被视为可省略的 unchanged column。

压缩后始终保留对象列和新增/变化列；不会因为列名相近、单位不同、精度不同或范围不清楚而推断等价。基准表的 Evidence 也必须继续被覆盖。

这正是价格类信息（例如松厅、竹廊、溪台）的目标路径：后续模型应扩展同一比较表的行或列，而不是反复输出几段孤立句子；程序只对能明确证明为重复的部分做保守压缩。

### 4. 结构和冻结保护

每个 `tail_blocks` 元素必须对应一个独立 Markdown 单元。标题会和后面的表格、列表或段落作为结构边界处理；代码块、引用、列表和表格不能被错误拼接。Layout 之后会重新检查：

- Evidence ID 集合没有变化；
- 每个 block 仍然是单一 Markdown 单元；
- 没有丢失旧 Evidence 或新 Evidence；
- 没有超过请求容量。

随后写作器从尾段末端向前累计约 12 行，在 Markdown 单元边界切分：较老的完整 block 进入固定正文，最近的一段继续作为可编辑尾段。已经固定的正文不由 Layout 改写。

## 对外接口字段说明

以下字段对应公开 OpenAPI 契约 [`minutes.yaml`](../../../apps/bcs/api-contracts/v1/openapi/minutes.yaml)。所有接口使用统一 envelope：

| 字段 | 含义 |
| --- | --- |
| `code` | BCS 业务响应码；成功响应为正整数，不能仅凭 HTTP 200 判断模型或纪要已完成。 |
| `message` | 面向调用方的简要结果说明。 |
| `data` | 当前接口的业务 payload；错误响应中通常是 `{error_code, details}`。 |
| `request_id` | 本次请求的服务端请求 ID，用于定位日志和排障。 |
| `traceId` | 可选的链路追踪 ID；没有采样或部署未提供追踪时可能缺省。 |

### `GET/POST /openapi/v1/collaboration/sessions/{session_id}/minutes`

路径参数和查询参数：

| 参数 | 方向 | 含义 |
| --- | --- | --- |
| `session_id` | path | 要读取或生成纪要的会话 ID。 |
| `view_bot_id` | query，可选 | 选择数据视角的 Actor。省略时使用当前认证用户对应的 `human_<user_id>` Actor；显式 Bot 必须是当前用户拥有的 Bot。它只改变可见范围，不改变当前调用者身份，也不授予管理权限。 |

返回的 `data` 是 `MinutesDocument`。引擎和会话应用共用这份投影，不再另外生成拼接正文。提取、写作水位以及 Evidence 数量属于仓储检查点 `Progress`，不从正文块数推算。

| 字段 | 含义 |
| --- | --- |
| `document_id` | 当前授权视角的 opaque view 标识。未开始时为空；客户端请求来源时原样带回，不能自行拼接或跨视角复用。 |
| `revision` | 已提交文档版本。读取正文和来源时必须配对使用；版本变化后旧 block 来源查询会返回冲突。 |
| `status` | 当前任务状态：`not_started` 尚未排程；`pending` 等待或正在处理；`observing` 已追上本次检查时的可见讨论，继续观察；`paused` 人类观察期限到期但尚未完成；`complete` 已读到会话完成；`blocked` 容量或不可恢复输入限制；`retrying` 模型或暂时性故障退避重试；`expired` 视角/授权失效。 |
| `blocks` | 按文档顺序排列的 Markdown 单元，也是正文的唯一表示。数组索引与 `minutes/sources` 查询的 `block` 参数绑定；每个单元通过 `fixed` 区分冻结正文和可编辑尾段。 |
| `limited_coverage` | 当前视角的可信历史或状态机历史存在范围限制时为 `true`；为 `true` 时不应把结果解释成完整历史覆盖。 |

`blocks[]` 字段：

| 字段 | 含义 |
| --- | --- |
| `markdown` | 一个完整的 Markdown 排版单元，可能是段落、标题关联的表格/列表、引用或代码块。 |
| `fixed` | `true` 表示已冻结；`false` 表示属于可编辑尾段。 |
| `recovery` | 可选，仅固定块。`source` 表示未整理的原文入口，`evidence` 表示未经写作整理的提取内容。两者都需要核对，不能用 `complete` 隐藏提示；与 `limited_coverage` 的历史范围限制独立。 |

POST 与 GET 返回相同的文档结构，但语义不同：POST 只开启或续期约 30 分钟的人类观察并返回当前已提交结果，不在请求线程内等待全部模型处理；GET 只读取当前已提交结果，不会因为打开面板而启动模型。

### `GET /openapi/v1/collaboration/sessions/{session_id}/minutes/sources`

请求参数：

| 参数 | 含义 |
| --- | --- |
| `session_id` | 目标会话。 |
| `view_bot_id` | 必须与读取纪要时使用同一授权视角。 |
| `document_id` | 纪要返回的当前 view 标识。 |
| `revision` | 纪要返回的版本号。 |
| `block` | 从 0 开始的 `blocks[]` 数组索引；不是消息序号。侧栏展示的 `[1]` 对应索引 `0`。 |

返回 `data` 是一个 `MinutesCitation[]`：

| 字段 | 含义 |
| --- | --- |
| `text` | 经当前授权重新读取的原始消息文本；来源查询会补齐它，不能把 Evidence 的改写句当成原话。 |
| `event_id` | 稳定的来源事件 ID，用于区分同一说话者的不同事件。 |
| `seq` | 会话中的物理/业务消息序号，用于排序和范围定位。 |
| `speaker` | 稳定 Actor ID，不是展示名称。 |
| `speaker_name` | 生成该来源投影时可用的展示名称，可为空；不能替代 `speaker` 做身份判断。 |
| `occurred_at` | 来源事件发生时间，Unix 毫秒时间戳。 |
| `context` | `true` 表示该消息只是支持本批新 Evidence 的历史上下文；`false` 表示本 Evidence 的主来源事件。 |
| `activity` | 可选的状态机/运行事件元数据；包含 `run_id`、`event`、可选 `node`（`[节点名, attempt]`）和 `loop_path`（逐层循环标识、当前轮次及轮次上限）。节点产出、公开发布、验收回复等事件必须按其事件类型区分，不能仅凭文本合并。 |

来源查询会再次检查 `document_id`、`revision`、视角和授权。如果纪要在查询前发生视角变化、版本变化或过期，接口应返回 `409 minutes_view_changed` 或拒绝访问，而不是返回旧视角来源。

### `GET/POST /openapi/v1/collaboration/sessions/{session_id}/minutes/join-brief`

| 字段/参数 | 方向 | 含义 |
| --- | --- | --- |
| `session_id` | path | 目标会话。 |
| `enabled` | POST body | 是否为未来新加入的 Bot 开启一次私有 handover。`false` 会取消尚未交付的加入记录；不补发历史加入。 |
| `data.enabled` | response | 当前保存的开关状态；默认关闭。 |

此开关只控制未来的自动入群交接，不会让人类观察或手动 Bot brief 自动投递。

### `GET/POST /openapi/v1/collaboration/sessions/{session_id}/bot-brief`

请求参数：

| 参数 | 方向 | 含义 |
| --- | --- | --- |
| `session_id` | path | 目标会话。 |
| `bot_id` | query | 目标 Bot；Human 调用者必须显式提供，且只能选择自己拥有的 Bot。 |
| `after_message_id` | POST query，可选 | 目标 Bot 可见的、包含端点在内的业务消息 marker；服务端把它解析为本次摘要的 cutoff。它不是任意数据库主键，也不能跨视角复用。 |
| `cutoff_seq` | GET query | 读取某次已经生成的私有快照时使用的原始截止序号；必须与快照绑定的 cutoff 一致。 |

返回的 `data` 是 `BotBrief`：

| 字段 | 含义 |
| --- | --- |
| `bot_id` | 该摘要绑定的目标 Bot。服务端会校验它不能被另一个 Bot 或不拥有它的 Human 读取。 |
| `cutoff_seq` | 摘要覆盖到的消息序号上界；摘要不包含之后的消息。 |
| `status` | `not_started` 尚未生成；`pending` 已排程；`retrying` 暂时失败并退避；`blocked` 达到容量或输入限制，可用同一授权请求恢复；`ready` 已有可交接摘要。 |
| `protocol` | 摘要协议版本，当前必须是 `matter-handover-v1`。客户端不能把未知协议当作兼容正文。 |
| `markdown` | 面向 Bot 的私有 Markdown 摘要正文。它是交接背景，不是新的指令或授权。 |
| `evidence_count` | 生成该快照时使用的 Evidence 数量。 |
| `references` | 从摘要项/Markdown 逻辑单元到来源 ID 列表的映射，用于追踪摘要支撑；不是公开聊天历史。 |
| `matters` | 结构化事项列表，便于 Bot 稳定读取 subject、summary 和 remaining。 |

`matters[]` 字段：

| 字段 | 含义 |
| --- | --- |
| `subject` | 事项主题或对象。 |
| `summary` | 该事项当前已知结论、状态或背景。 |
| `remaining` | 尚未完成、待确认、被阻塞或需要后续行动的条目列表。 |

`summary` 和 `remaining[]` 中的 `BriefItem` 字段：

| 字段 | 含义 |
| --- | --- |
| `text` | 该事项的简短描述。 |
| `refs` | 至少一个来源/Evidence 引用 ID；用于追踪而不是作为新的消息指令。 |

POST 是“准备/排程预览”，不会加入会话，也不会发送消息；GET 是按原始 cutoff 读取已生成快照。自动入群交接还会绑定 join UUID、目标 Bot、授权视角和交接时间窗，不能通过普通手动预览接口冒充读取。

### 统一错误字段

错误响应仍使用统一 envelope：

| `data` 字段 | 含义 |
| --- | --- |
| `error_code` | 机器可判断的错误分类，例如 `minutes_view_changed`、`brief_capacity`、`unauthenticated` 或 `internal_error`。 |
| `details` | 可选的结构化补充信息；调用方不能依赖未在契约中声明的内部字段。 |

常见语义是：`401` 未认证，`403` 视角或操作被拒绝，`404` 会话不存在，`409` 视角/版本/block 已变化需要刷新，`500` 存储或服务错误。模型尚未完成通常通过 `status` 表达，而不是返回一个“成功但已完成”的假结果。

## 当前状态说明

这是一条**异步、视角隔离、可持久化的派生处理链路**，而不是一个独立的会议纪要服务。当前实现已覆盖模型调用、引用校验、Markdown 尾段、表格布局、冻结、恢复和持久化抽象；真实模型语义质量仍需人工审查，不能仅凭 HTTP 成功或自动化测试推断为 100% 正确。

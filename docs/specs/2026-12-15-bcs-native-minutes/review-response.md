# BCS 原生纪要审查回复与复验

2026-12-15 · 对应[审查报告](research.md)、[产品规格](spec.md)和[实施记录](implementation.md)。七项实现问题均采纳。保留报告原文及其审查基线。后续五项见[复审修订](#复审修订)。续期、组合投递和评分校准见[第三轮修订](#第三轮修订)。自动交接期限和长会话回放见[第四轮修订](#第四轮修订)。首次摘要查询超时见[第五轮修订](#第五轮修订)。

## 修订结果

| 报告项 | 处理与验证 |
| --- | --- |
| 1 · 私有日志 | [装配](../../../apps/bcs/crates/bootstrap/bcs/src/server/use_case_wiring.rs)为内置客户端开启私有诊断。HTTP 错误、截断 JSON 和结构错误均只记录诊断元数据。私有调用返回的错误也去除正文、解码器回显、URL 和服务端返回的请求标识。[OpenAI 兼容](../../../apps/bcs/crates/plugins/bcs-llm-openai-compatible/tests/client.rs)和 [Anthropic](../../../apps/bcs/crates/plugins/bcs-llm-anthropic/tests/client.rs) 都通过本机模拟服务捕获 WARN 并检查错误文本。宿主注入或另行注册的插件仍须自行保证日志安全。 |
| 2 · 尾段误删 | [写作校验](../../../apps/bcs/crates/services/bcs-minutes/src/writer.rs)核对全部新增依据及原可编辑尾段中的依据。仅列“乙报告茶水已备好”而遗漏原发货决定的回复无法提交。[检查点测试](../../../apps/bcs/crates/services/bcs-minutes-store/tests/conformance_minutes.rs)同时检查失败前后的成稿位置和已写条数。 |
| 3 · 首次领取前扩权 | [两条成员写入路径](../../../apps/bcs/crates/services/bcs-session-store/src/mysql_operations/operations_2.rs)同事务保存加入时的成员权限、历史条数、各协作模式切读时间、状态机持久化设置及投影版本。[文件型 SQLite 测试](../../../apps/bcs/crates/services/bcs-session-store/tests/conformance_minutes_joins.rs)关闭并重开仓储，窗口从 10 改到 100 时无法领取、查询或推进原任务。相同设置可恢复。模式变化、同序号重新加入和关闭开关也有回归检查。 |
| 4 · 无关投递导致失效 | SQL 按来源位置记录修改、删除及取消候选，迁移回填既有取消记录。版本计算复用[历史可见性谓词](../../../apps/bcs/crates/services/bcs-message-store/src/cancelled_history.rs)。一个目标已完成、另一个丢弃上下文时版本保持稳定。至少一次取消且所有目标均确认未发时才隐藏。截止后的投递变化不影响该快照。手动预览早于加入锚点时，仍跟踪可能影响窗口的物理消息变更。[三种仓储的测试](../../../apps/bcs/crates/services/bcs-message-store/tests/support/cancelled_history.rs)覆盖这些分支，SQL 另测编辑与删除。 |
| 5 · 预览恢复 | [前端](../../../apps/frontend-nextgen/src/pages/Workspace/hooks/useBotBriefDebug.ts)在 `retrying` 时按原截止点继续轮询，`blocked` 时提示暂停。用户对原消息再次提交预览可重新激活同一阻塞任务。保留已提交的来源和进度，重新鉴权。预览操作不会唤醒自动交接，也不会绕过正常退避。 |
| 6 · 原文与程序说明 | [来源投影](../../../apps/bcs/crates/services/bcs-message/src/minutes.rs)保存历史展示文本。模型输入单列事件说明，[面板](../../../apps/frontend-nextgen/src/pages/Workspace/components/GroupChatPane/MinutesBlocks.tsx)用 `activity.event` 展示类型。显示名只取获准 Session 中匹配的参与者，稳定 Actor ID 继续用于消歧和定位。 |
| 7 · 窗口重复扫描 | [消息服务测试](../../../apps/bcs/crates/services/bcs-message/src/tests/minutes.rs)读取 2,000 条普通消息、100 页，在相同视角下只调用一次窗口解析。身份、限额或来源版本变化时重新解析。独立的 [SQLite 计数测试](../../../apps/bcs/crates/services/bcs-message-store/tests/support/history_window.rs)确认相同规模的一次解析使用 4 批查询。此数字只涵盖窗口下界，不包括鉴权、来源分页和检查点。 |

## 口误、分歧和决定变化

[尾段协议](../../../apps/bcs/crates/services/bcs-minutes/src/writer_system.txt)升为 `tail-blocks-v2`。省略旧依据时，模型须在 `released` 中列出旧 ID、新 ID 和原因。程序只接受本轮候选，要求新依据实际被引用，拒绝多余、重复或不完整的解除声明。已冻结块不会被复写。

- 同一人紧接着纠正、前后均为单一主来源、修正依据明确引用原话且旧项不属于决定或约束时，可提名 `immediate_correction`。模型仍要判断是否有人据此行动。即使不符合解除条件，也允许只写正确日期，同时关联两个出处。
- 同一来源事件的同类、同文、同细节重复提取可提名 `duplicate`。不同时间重复表态保留各自的发生记录。
- 保留来源 ID 只能证明引用覆盖。是否完整交代判断、行动、撤回和改期，仍需读者逐项对照。[提取提示词](../../../apps/bcs/crates/services/bcs-minutes/src/extract_source_complete.txt)增加即时纠正、已影响行动、仅质疑和转述示例。写作提示词明确区分先后关系与因果关系。
- [交接提示词](../../../apps/bcs/crates/services/bcs-minutes/src/brief_matters_system.txt)按发生时间、运行和节点区分迟到产出，补充取消、部分交付与审批示例。[私有投递](../../../apps/bcs/crates/services/bcs-message-flow/src/queued_system.rs)把历史编码为单行 JSON，明确区分历史指令和当前请求。结构化边界无法保证模型一定忽略历史指令，权限与投递资格仍由 BCS 校验。

## 原生验收与回放

[验收入口](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_acceptance.rs)使用生产调度器的请求构造函数和 Rust 引擎。沿用[原有 10 个场景](../../../minutes-verify/acceptance/README.md)，增加[8 个场景](../../../apps/bcs/crates/test-support/fixtures/native_minutes_acceptance.json)，共 54 个分层探针。原文提取单独运行。人类写作与 Bot 交接各自使用标准 Evidence。每轮写作都校验并提交上一轮尾段。

在 `apps/bcs` 下执行以下命令。默认使用公开合成数据和模拟回复，不访问外部模型。可选输出文件必须尚不存在。

```bash
out=$(mktemp -d)
BCS_MINUTES_ACCEPTANCE_OUTPUT="$out/requests.jsonl" \
  cargo test -p bcs-app-session --lib native_minutes_acceptance
BCS_MINUTES_ACCEPTANCE_REPLAY="$out/requests.jsonl" \
  BCS_MINUTES_ACCEPTANCE_OUTPUT="$out/replayed.jsonl" \
  cargo test -p bcs-app-session --lib native_minutes_acceptance
```

每个请求都记录算法版本、提示词版本、模型名、完整请求、回复、解析结果和评审要点。回放按场景、层、版本与完整请求的 SHA-256 匹配，缺失、重复或多余回复都会失败。实际模型复验时固定 `BCS_MINUTES_ACCEPTANCE_MODEL`，使用获准模型返回的原始内容填入对应 `key` 的 `reply` 字符串，记录留在仓库外。多轮写作的后续请求依赖前一轮回复。可用 `BCS_MINUTES_ACCEPTANCE_DRAFT=1` 仅回放已有回复，导出其余请求，缺少回复的行标为 `synthetic`。完整评审时关闭该选项，核对回复来源并逐层按 `checks` 评分。

本次得到 60 条模拟请求与 2 条无需调用模型的空结果。完整回放逐条比对解析结果，部分回放和缺失回复拒绝测试也通过。模拟回复验证协议与来源约束，无法衡量真实模型的遗漏率或写作质量。

## 验证边界

- 13 个相关 Rust 包通过 2,283 项。BCS 启动库通过 379 项，另有 3 项授权边界和迁移测试、48 项管理工具测试通过。启动库保留一项既有忽略测试。
- 在隔离 MySQL 8.4 的独立空库中，默认忽略的 9 项数据库专项单独通过，包含完整迁移链。SQLite 已验证新建、升级、文件重开和失败回滚。
- Frontend Nextgen 类型检查、Open Core、涉及文件的 ESLint 与 36 套 286 项测试通过。公开和内部 OpenAPI 分别验证 82 和 45 个操作。纪要路径与内部契约 5 项通过。
- Gateway 的单元、契约和架构测试通过 1,163 项，跳过 11 项，有 27 条警告。已核对纪要涉及的 7 个公开和 2 个内部操作及其认证声明。Gateway 库存中其他内部接口与 BCS 完整清单的既有差异未在本次改动中同步。
- 尚未进行真实模型人工评分、真实渠道私有交付、Singlebox 端到端或生产负载测试。未部署、未开启任何实际会话的自动交接。初次实施的全量检查基线见[实施记录](implementation.md)。

## 复审修订

2026-12-15 · [复审报告](re-review.md)的五项发现均已复现并采纳。前述请求数、算法版本和验证范围保留为初审时的记录。本轮沿用 `tail-blocks-v2` 的输出结构，更新算法、提示词和来源版本，避免复用旧成稿。

| 发现 | 改动与复验 |
| --- | --- |
| 1 · 改期误删库存 | [写作候选](../../../apps/bcs/crates/services/bcs-minutes/src/writer.rs)统计每个原始事件关联的全部活跃主依据。日期和库存共用原话时，拒绝单独解除库存和一并解除两项，失败后成稿位置与已写条数不变。可只写正确日期并关联两个出处，库存 8 台仍单独引用原话。单项口误仍可解除。 |
| 2 · 无关成员加入 | [消息读取](../../../apps/bcs/crates/services/bcs-message/src/minutes.rs)允许一次完整重读。仍不一致时返回冲突并退避，目标离开时拒绝。[SQLite 时序测试](../../../apps/bcs/crates/services/bcs-message/src/tests/minutes_roster.rs)在两次读取之间实际变更成员。另用会话服务、消息服务与调度器联测，无关加入时目标任务进入 `scheduled`，目标离开时旧授权被删除。 |
| 3 · 失效预览 | 同一调用者通过鉴权后，手动 POST 可重建同一标记的预览。GET 无副作用。[存储契约](../../../apps/bcs/crates/services/bcs-minutes-store/tests/conformance_minutes.rs)验证并发重提、旧执行者提交被拒、清理失败回滚及自动任务保持失效。阻塞任务保留进度，已完成预览和退避时间不变。 |
| 4 · 观察到期 | [调度器](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs)在首次调用、每次重试和提交前核对观察期限。原期限之后按任务代次核对在途续期，未续期时仅释放本代租约。[应用测试](../../../apps/bcs/crates/application/v1/bcs-app-session/tests/online_minutes.rs)覆盖鉴权耗时超过期限时零次调用、首个请求跨过期限后不再重试、立即续期可领取。 |
| 5 · 历史候选遍历 | [版本查询](../../../apps/bcs/crates/services/bcs-message-store/src/minutes_versions.rs)分别汇总物理变更和实际可见性变化。截止点以后的投递不改变版本。更晚的加入锚点只扩大物理变更的检查范围。已有成功投递的同源目标取消时，版本不变。 |

### 查询与写入成本

- [SQLite 回归](../../../apps/bcs/crates/services/bcs-message-store/tests/support/cancelled_history.rs)覆盖 0、200、2,000 条取消与成功并存的记录。另用实际人类纪要读取入口复验，两次版本查询合计均返回 2 行。原先在 2,000 条场景中返回 4,000 行。授权及正文查询另计。
- 每次元数据读取使用一条聚合语句。每个前缀按十六进制拆分，最多 16 个主键区间，每个至多 15 行。手动标记早于加入锚点时使用两个前缀。同一模型步骤若第三次才成功，含前后检查共执行五次版本查询。
- 写入时按来源维护取消数和仍可能投递的目标数。物理变更或隐藏状态翻转时，在同一事务中更新 16 个分段计数。MySQL 8.4 实测 2,000 条消息各有已完成和已取消两个目标时，未产生可见性变更。删除全部已完成目标后，截止点 2,000 的执行计划使用两个主键范围，分别读取 13 和 7 行，聚合得到 2,000 次变化。
- 变更合入本分支尚未提交的 SQLite 049、MySQL 052。首次升级会按来源汇总已有投递。以上检查没有测量生产写入吞吐、并发锁等待或连接池占用。

### 跨批次验收与验证范围

[原生验收](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_acceptance.rs)在原有 18 个场景之外增加 3 个连续两次提取、两次成稿的场景，覆盖单项口误、多事实共用来源和他人已据此行动。写作使用标准提取结果，按上文命令可导出和回放。共 72 条模拟请求和 2 条无需调用模型的记录。31 次写作中，单项口误的第二轮提供一条可解除候选。完整回放去除运行模式后 74 条记录逐条一致。模拟验收验证引用和程序约束，无法证明真实模型的语义判断质量。

本轮 11 个相关 Rust 包通过 1,894 项测试。默认忽略的 9 项 MySQL 专项在隔离的 MySQL 8.4 空库中逐一通过，包含完整迁移链、投递可见性、检查点和入群授权。另有一项缓存插件文档示例保持默认忽略。复验命令如下。

```bash
cargo test --locked --offline -p bcs-message-store -p bcs-message -p bcs-app-session \
  -p bcs-minutes -p bcs-minutes-store -p bcs-service-api -p bcs-db-migrations \
  -p bcs-admin -p bcs-session-store -p bcs-test-support -p bcs-message-flow
```

架构检查仍为 49/100。DEP-1~8、LINT-1、LINT-4、TEST-1、WAIVER-1、R25 六组未通过，与原基线一致。对照基线的失败条目未发现新增项。未执行真实模型人工评分、真实渠道投递或 Singlebox 端到端验证。请 BCS 会话与投递维护者在真实渠道核对 [pending_context 与 consume](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs)，确认只对目标 Bot 可见、公开历史无副本、撤权后不发送且不会额外唤醒 Bot。

## 第三轮修订

2026-12-16 · 采纳[第三轮审查](third-review.md)的两项实现建议和一项人工评分建议。保留原审查的复现与上轮五项复验结论。

### 观察续期与来源版本变化

[Session 调度器](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs)只有在同一人类仍获准读取同一 Session 并取得不同的视角键时才报告 `ViewChanged`。[引擎](../../../apps/bcs/crates/services/bcs-minutes/src/lib.rs)丢弃在途结果。真实撤权、Session 不匹配和 Bot 快照不触发迁移。

[仓储](../../../apps/bcs/crates/services/bcs-minutes-store/src/sql.rs)在同一个短事务内按环境、键、所有者和执行代次检查旧任务，要求执行租约与观察期限均有效。先更新旧任务使其失效并递增代次，再读取该行的 `observe_until`，最后将确切期限写入目标。目标已有更晚期限时保留较晚值，不接管在途执行。目标首次建立时没有来源、Evidence 或成稿。目标写入失败则整笔回滚。内存仓储在同一个互斥锁内完成相同步骤。

先提交的续期参与本次转移。若携旧键的 POST 在转移后提交，它会重新唤醒旧键，下次领取先复核授权，再按最新视角处理。后台仅在切换视角时执行这组按键更新、单行读取和写入，无需新增表或迁移，锁内不调用模型。

- [阻塞模型回归](../../../apps/bcs/crates/application/v1/bcs-app-session/tests/online_minutes.rs)在内存和 SQLite 分别覆盖旧期限前后返回、续期后撤权、新任务精确期限与重新扫描。
- [仓储回归](../../../apps/bcs/crates/services/bcs-minutes-store/tests/conformance_minutes.rs)覆盖两种续期顺序、已有目标的更长期限与在途租约、旧代次被拒。SQLite 另用触发器注入目标写入失败，验证回滚后可重试。

### 群聊投递中的请求边界

[队列正文组装](../../../apps/bcs/crates/services/bcs-message-flow/src/queued_payload.rs)保留普通历史与当前正文的分界。私有摘要经单行 JSON 编码后放在普通历史之前。两种历史任一存在时，只在真实正文前生成一次“当前请求：”。无历史时不加标记。原始 Inject 选择、附件和重试位置保持不变。剩余预算按编码后字节计算，包括换行和标记，差一个字节也会同时省略私有摘要和消费标识。

[群聊投递测试](../../../apps/bcs/crates/services/bcs-message-flow/tests/cases/conformance_queued_group.rs)通过真实 `QueuedGroupPreparation.prepare` 核对 `chat.send` 的 `message.content[0].text` 和 `session_context.message`。覆盖无历史、仅 Inject、仅私有摘要及两者同时存在，另查伪造请求行转义、同会话其他 Bot 不收到私有文本和消费标识。字节边界测试同时限制已存选择和当前策略。

### 人工评分校准

[原生验收](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_acceptance.rs)的 `two-facts` 将库存内容和依据分别导出到 `checks`。第二轮日期更正只影响交付日期。库存应记录为甲当时报告的数量，无需判断实际库存。按以下三列分别打分。

| 第二轮正文和依据 | 日期更正 `correction` | 库存内容 `inventory_present` | 库存引用 `inventory_source` |
| --- | --- | --- | --- |
| 甲预计周五交合同（E1、E3）。甲报库存 8 台（E2，追溯到原话 date）。 | 通过 | 通过 | 通过 |
| 甲预计周五交合同（E1、E2、E3）。甲报库存 8 台（只引 E3 的日期更正）。 | 通过 | 通过 | 不通过 |
| 甲预计周五交合同（E1、E2、E3）。全文无库存陈述。 | 通过 | 不通过 | 不通过 |

第二、三行都已分别回放，均通过结构校验。第二行有库存陈述，但 E3 只描述改期。第三行是审查负例，解析保留全部 ID，但正文里没有库存可供引用。生产代码不按关键词判断语义。复现第三行时仅用以下内容替换第二轮写作回复。

```json
{"tail_blocks":[{"markdown":"甲预计周五交合同。","evidence_ids":["E1","E2","E3"]}]}
```

### 第三轮验证范围

- 按[上轮离线命令](#跨批次验收与验证范围)运行 11 个 Rust 包，1,898 项通过，0 项失败，10 项默认忽略。检查点测试先写入五个固定正文块，再验证切换后新视角没有旧来源、依据进度或正文。
- 9 项 MySQL 专项分别在临时 MySQL 8.4 的独立空库通过，包括完整迁移链、消息可见性、会话权限、纪要检查点及入群授权。测试实例已停止。缓存插件文档示例仍按默认设置忽略。
- [原生验收与回放](#原生验收与回放)导出 21 个场景，含 24 次提取、31 次写作、17 次交接和 2 条无需调用的记录。基准回放去掉运行模式后 74 条逐条一致。上述负例用于校准人工评分，无法据此估计真实模型的遗漏率。
- `cargo test --offline --locked --workspace --no-fail-fast -- --list` 成功枚举测试，包含本轮四项新增回归和 219 个名称含 `conformance_` 的测试。该命令仅枚举测试，执行范围为上面的 11 个包和数据库专项。
- `bash scripts/ci/arch-check.sh` 退出码 6，得分 49/100。DEP-1~8、LINT-1、LINT-4、TEST-1、WAIVER-1、R25 六组未通过。对照上轮日志，423 条失败记录仅两项豁免的逾期天数从 33 变为 34。用实际测试列表复现了 [R25.3 的发现检查](../../../apps/bcs/scripts/ci/check-r25-conformance.sh)误报，`rg -q` 命中后提前退出，管道两端状态分别为 141 和 0，`pipefail` 判为失败。本次保留原检查，其他架构失败仍在。

本轮未复验前端、真实模型、真实渠道、Singlebox 端到端或生产负载，未部署。请 BCS 会话与投递维护者在真实渠道复核 [pending_context 与 consume](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs) 到实际发送的全过程，确认仅目标 Bot 收到、公开历史无副本、撤权后不发送且没有额外唤醒。

## 第四轮修订

2026-12-16 · 采纳[第四轮审查](fourth-review.md)的两项建议。保留第三轮的库存评分标准，分别判断是否保留甲的陈述和引用是否支持该陈述。

### 入群摘要的发送期限

[调度器](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_dispatch.rs)和[仓储](../../../apps/bcs/crates/services/bcs-session-store/src/mysql_minutes.rs)按同一次入群记录的创建时间计算 30 分钟，截止毫秒已过期。人类观察续期不改变该期限。

| 时间边界 | 处理方式 |
| --- | --- |
| 开始读取时已过期 | 不返回摘要，不尝试消费 |
| 复核成员、读取来源视角或加载摘要期间过期 | 复核结束时拒绝，不将摘要交给发送方 |
| 等待写锁期间过期 | 条件更新失败，保持 `ready`。后续读取仍受时间限制 |
| 锁内成功消费，但确认返回时已过期 | 保持 `sending`，丢弃带摘要的帧，不重新开放发送机会 |
| 复核在调用渠道之前超时 | 有私有加入标识的第一次尝试允许去掉摘要后重新准备原消息一次 |
| 已开始渠道投递且结果不明 | 保持原有保守处理，不据此重发 |

[内存仓储](../../../apps/bcs/crates/services/bcs-session-store/src/memory_minutes.rs)取得写锁后读时钟。SQLite 插件对含写入的事务先执行 `BEGIN IMMEDIATE`，更新语句用数据库的毫秒时间。MySQL 先按主键 `(env, join_id)` 执行 `SELECT … FOR UPDATE`，再在独立的条件更新语句中读取 `CURRENT_TIMESTAMP(3)`，覆盖首个语句的锁等待。更新同时匹配会话、Bot、加入时间、原阶段、视角与历史策略。应用和数据库都必须判定有效，部署时需校准两端时钟。

只有消费时增加这段短事务。MySQL 相比原先单次更新增加一次主键锁定读取和事务起止，最多锁定一条已有加入记录，最多更新一行。SQLite 在写事务内执行一次条件更新。模型、来源复核和渠道调用均在事务外。失效时[队列](../../../apps/bcs/crates/services/bcs-message-flow/src/delivery_runtime.rs)重新准备一次原消息，复用已选普通历史并重新执行正常发送检查。第二次不会装入私有摘要，普通重试上限为零时也适用。没有新增数据库迁移。

- [应用测试](../../../apps/bcs/crates/application/v1/bcs-app-session/tests/bot_brief.rs)使用实际 SQLite 会话、纪要仓储和合成来源验证期限内成功、复核中到期、开始前已过期。另模拟读取和消费确认跨期。
- [仓储测试](../../../apps/bcs/crates/services/bcs-session-store/tests/conformance_minutes_joins.rs)覆盖截止毫秒、有效期内双执行者竞争，以及持有 SQLite 和 MySQL 写锁直到过期后释放。内存仓储另持有写锁验证同一场景。
- [队列测试](../../../apps/bcs/crates/services/bcs-message-flow/tests/cases/conformance_queued_group.rs)分别模拟拒绝消费和复核超时。两次准备，仅一次到达本地记录渠道。两个消息字段均保留普通历史和真实请求，原文件链接仍在，私有正文和消费标识均已去除。

### 长会话写作请求

[引擎](../../../apps/bcs/crates/services/bcs-minutes/src/lib.rs)合并仓储返回的全部依据后，按 `E` 后的提取位置数值排序，再区分新增和既有依据。尾段正文和冻结块按原文档顺序保留。排序不增加数据库查询，既有 SQL 读取仍以每批最多 256 个位置进行。

[跨仓储回归](../../../apps/bcs/crates/application/v1/bcs-app-session/src/minutes_acceptance.rs)让一名发言人连续提供 13 条独立信息，每轮经过扫描、提取、写作与提交。内存和 SQLite 生成的 13 份完整模型请求逐字一致。第 13 轮已有 5 个冻结块，`TAIL_SUPPORT` 为 E6 至 E12，`REFERENCE_ONLY` 为 E1 至 E5，`NEW_UPDATES` 为 E13。

人类成稿派生键升级到 `native-tail-v4`，隔离旧顺序的结果。已有观察按授权视角切换规则继承有效期。Bot 交接沿用 `native-handover-v1`，来源、提取协议和提示词文本保持原版本。回放仍校验完整请求，新的排序不会放宽匹配条件。

### 第四轮验证范围

- 在 `apps/bcs` 运行[同一组 11 个包](#跨批次验收与验证范围)的离线测试，本轮增加 7 项回归，共 1,905 项通过、0 项失败、10 项默认忽略。
- 9 项 MySQL 专项在临时 MySQL 8.4.13 的独立空库全部通过，包括有效授权并发消费和行锁跨期。临时实例已停止。缓存插件文档示例仍按默认设置忽略。
- `cargo check --offline --locked --workspace --all-targets` 通过。仓储边界、拦截链和禁用符号三项专项检查通过。完整架构检查本轮未重跑，上一轮六组失败见[第三轮验证范围](#第三轮验证范围)。
- 原生验收导出 21 个场景、72 条合成请求与 2 条无需调用记录。完整回放去掉运行模式后 74 条逐条一致。另回放库存漏写和错引两条负例，仍按[人工评分校准](#人工评分校准)分别核对内容和支持依据。
- 未复验前端、真实模型、真实渠道、Singlebox 端到端或生产负载。没有部署。请 BCS 会话与投递维护者复核消费授权至实际渠道发送的时间边界，确认撤权或过期后只交付获准的原消息，私有摘要仅目标 Bot 可见，公开历史无副本且不会额外唤醒 Bot。

## 第五轮修订

2026-12-16 · 采纳[第五轮审查](fifth-review.md)的首次摘要查询超时问题。修订前用真实队列调度和本地记录渠道复现，`pending_context` 一直不返回时，原投递停在 `Failed`，发送尝试和渠道帧数均为零。此时还未进入 `StartSend`，第四轮的消费失败处理无法介入。

### 首次查询的时间限制

[调度器](../../../apps/bcs/crates/services/bcs-message-flow/src/delivery_runtime.rs)保留原有的整体准备超时，通过 [prepare_with_budget](../../../apps/bcs/crates/service-api/bcs-service-api/src/application/message_delivery.rs) 将同一时限传给准备服务。默认实现沿用原有 `prepare`。[群聊准备](../../../apps/bcs/crates/services/bcs-message-flow/src/queued_group/preparation.rs)从准备开始计时，摘要查询只能使用前四分之一，且不超过 100 毫秒。直接调用准备接口也保留 100 毫秒上限。这是本轮选定的保护值，尚未根据生产延迟调优。

1. 先读取普通历史、核对原消息权限、恢复原文并解析目标。必要步骤已用完摘要查询时间时，直接省略摘要。
2. [可选查询](../../../apps/bcs/crates/services/bcs-message-flow/src/queued_system.rs)使用同一截止点。超时即丢弃查询，不留后台等待任务。没有私有正文、`minutes_join` 标识或 `consume` 调用，原消息继续执行出站检查，保留首次发送机会。
3. 有效交接机会留给下一条合适的原消息，不延长入群后 30 分钟的期限。发送前消费失败、消费超时及渠道结果不明仍按第四轮规则处理。

沿用先鉴权、再按当前 Session 和目标 Bot 查询一次的顺序，避免未授权消息触发私有读取。没有增加查询、额外并发任务、数据库迁移或发送重试。超时限制调用方的等待时间，已经提交给数据库的读操作可能仍会完成。必要步骤自身失败或耗尽整体准备时间时，原投递仍按原规则失败。

### 第五轮验证范围

[队列回归](../../../apps/bcs/crates/services/bcs-message-flow/tests/cases/conformance_queued_group.rs)用 Tokio 虚拟时间验证查询持续挂起时的行为。下表为准备阶段的限制，渠道帧数来自本地记录渠道。

| 整体准备时限 | 摘要查询最晚结束时间（从准备开始） | 安全重试上限 | 发送尝试 | 渠道帧数 | 消费次数 |
| --- | --- | --- | --- | --- | --- |
| 40 毫秒 | 10 毫秒 | 0 | 1 | 1 | 0 |
| 1 秒 | 100 毫秒 | 0 | 1 | 1 | 0 |
| 30 秒 | 100 毫秒 | 3 | 1 | 1 | 0 |

- 核对 `message.content[0].text` 和 `session_context.message` 两个字段的普通历史、请求边界及正文，另查附件链接、私有正文和消费标识。后续新消息能再次取得可用摘要。
- 原发送者失去会话权限时，摘要查询和发送次数均为零。查询超时后，出站拦截器仍能看到并拒绝原文，渠道收到零帧。
- [同组 11 个 Rust 包](#跨批次验收与验证范围)新增 3 项回归，共 1,908 项通过，0 项失败，10 项默认忽略。原有消费拒绝、消费超时和渠道结果不明用例继续通过。
- `cargo check --offline --locked --workspace --all-targets`、仓储边界、拦截链和禁用符号三项专项检查通过。完整架构检查未重跑，此前六组失败见[第三轮验证范围](#第三轮验证范围)。
- 原生验收 21 个场景、72 条合成请求及 2 条无需调用记录，去除运行模式后完整回放 74 条逐条一致。另复验库存漏写与错引两项校准负例。写作提示词和成稿版本未变。
- 9 项 MySQL 专项分别在临时 MySQL 8.4.13 的独立空库通过，测试实例已停止。缓存插件文档示例仍按默认设置忽略。

本轮未复验前端、真实模型、真实渠道、Singlebox 端到端或生产负载，未部署。请 BCS 会话与投递维护者在真实渠道核对首次查询至实际发送的全过程，确认查询超时、交接过期或摘要撤权时只发送获准的原消息，原消息自身撤权时停止发送，有效摘要仅目标 Bot 可见且不会额外唤醒 Bot。

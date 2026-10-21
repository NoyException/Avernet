# BCS 接入源码核对与实施落点

本文件保留实施前的源码调研记录；当前已实现范围与验证结果见 [implementation.md](implementation.md)。

核对日期：2026-10-20。基线：`79c9bbfe323bbbe1f25a14011c80d269ed963cde`。这是静态源码研究，不是已运行的端到端验证。总体方案见 [spec.md](spec.md)。

## 1. 分支与目录事实

- 原工作区 `/Users/noy/project/Avernet` 保持原状，含未提交的实验材料，不在其上切分支或清理。
- 新 worktree：`/Users/noy/project/Avernet-bcs-minutes-integration-20261020`。
- 新分支：`feat/bcs-minutes-integration-20261020`，跟踪 `origin/dev`。
- `git fetch origin master` 返回远端不存在该 ref；查询远端 HEAD 为 dev，随后实际 fetch dev 并创建 worktree。基线提交日期为 2026-10-20，主题为 `fix(workflow): clarify recovery actions and paginate automation history (#2926)`。
- 当前主线目录为 `apps/bcs`、`apps/frontend-nextgen` 等，不能照旧实验文档的 `src/bcs` 路径实施。
- 已执行 `devops/hook/install_git_hooks.sh`，脚本报告安装为 repository scope；没有新增源码 diff。未创建提交或推送。

## 2. 当前能力与差距

下列路径均相对仓库根目录。行号会随实现变化，优先使用所列符号定位。

| 领域 | 已核对源码 / 符号 | 当前事实 | 接入含义 |
| --- | --- | --- | --- |
| canonical 来源 | `apps/bcs/crates/contracts/bcs-domain/src/message.rs`：`PersistedMessage` / `NewMessage` | 有 message_id、session_seq、owner_bot_id、visibility_domain、audience、status、created_at、run_id | 来源不需要从网页或 Bot 历史反向拼接；派生 provenance 应保留这些字段 |
| 序号分配 | `apps/bcs/crates/services/bcs-message-store/src/mysql.rs`：`append_message` | 同一事务内更新会话 current_msg_seq、读取序号并插入正文 | 可按提交来源顺序建立增量处理，但仍须定义固定上界和可靠扫描完成状态 |
| 现有 repository | `apps/bcs/crates/service-api/bcs-service-api/src/port/repo/message.rs`：`MessageRepoPort` | 支持按 ID 读取、批量 ID 读取、current_seq、倒序 UI 历史分页 | 缺按 session_seq 正向分页且带固定 B 的摘要来源契约；不能直接轮询最新页 |
| 历史权限 | `apps/bcs/crates/services/bcs-message/src/lib.rs`：`compute_session_history_query`、`compute_visible_from_seq`、`human_message_view` | 同时考虑策略、worker/manager、owner、新参与者窗口、Human scope；Chat 窗口另有物理位置解析 | 权限不是一个 Public/Private 布尔值；摘要需复用/抽取同一授权规则，不复制一份近似 SQL |
| Human 权限 | `apps/bcs/crates/contracts/bcs-domain/src/message.rs`：`HumanMessageView::allows`；`apps/bcs/crates/services/bcs-message-store/src/mysql_visibility.rs` | Participant 视角区分 Chat / MW / StateMachine / A2A 与 directed audience，Full 是 Human 投影规则的一部分 | 单看 audience 或 Full 字段都不足以判定 Bot 权限；owner 与历史窗口仍需组合 |
| V1 历史入口 | `apps/bcs/crates/application/v1/bcs-app-session/src/message.rs`：`SessionMessageService::list_with_options` | 解析 view actor，检查其会话成员，再调用历史服务；StateMachine 另有路径 | 新纪要读入口应复用身份/成员校验，不让 adapter 自己决定 actor 权限 |
| 入群发起 | `apps/bcs/crates/application/v1/bcs-app-session/src/lib.rs`：`add_participant` | 成员添加后发送 BotJoined；notify 失败仅 warn，不撤销成员添加 | 不是可靠初始化 barrier，不能用 notify 返回成功证明摘要先于后续消息 |
| 另一入群入口 | `apps/bcs/crates/adapters/http/bcs-http/src/routes/sessions.rs`：`add_session_participant` | legacy 路由也生成 BotJoined | 自动摘要应统一在应用能力或可靠成员事件之后处理，不能只补一个 HTTP handler |
| 成员持久化 | `apps/bcs/crates/services/bcs-session/src/application/sessionmanagementserviceimpl_2.rs`：`add_participant`；`apps/bcs/crates/services/bcs-session-store/src/mysql_operations/operations_2.rs`：`add_participant_with_event` | 可持久化成员添加事件，记录 participant_join_seq，使用预期 participants 做并发校验 | 可复用成员事件与事务边界，但还没有摘要任务/初始化 Send gate；join_seq 不能未经并发测试直接当新契约的原子截止点 |
| 现有入群内容 | `apps/bcs/crates/services/bcs-system-message/src/producers/bot_joined.rs`：`BotJoinedMessageProducer::produce`、`fetch_history` | 新 Bot 收到 PerRecipient / Inject 的群上下文；其他 Bot 收公共短通知。历史由 Driver 身份与视角取最近 10 条，每条最多 200 字符；失败 fallback group.messages | 私有投递形态可复用；历史输入不能直接复用为目标 Bot 的授权摘要，更不能把 fallback 视为权限正确的完整来源 |
| managed System admission | `apps/bcs/crates/services/bcs-message-flow/src/queued_system.rs`：`QueuedSystemAdmission::admit` | managed SessionContext、私有 BotJoined Inject 标记 required_context，系统消息复用既有投递事务和 Bot/session lane；StateMachine 返回不走此队列分支 | 可用于自动模式的私有摘要载体，但不是新增任务之前的 Send gate，也不保证所有策略/目标均支持 |
| 上下文大小 | `apps/bcs/crates/services/bcs-message-flow/src/queued_payload.rs`：`required_context`、上下文选择逻辑 | required 初始化上下文不能静默截掉，超出字节预算会失败 | 摘要预算必须包含外壳、群信息和其他 required context，不能只限制 LLM 文字数 |
| 系统调度边界 | `apps/bcs/crates/services/bcs-system-message/CONTEXT.md` | dispatcher 先尝试 queue admission；成功后不对 managed recipients 重发；持久化受理与确认交付不同 | 新摘要不另走直连 Bot 路径；重试不能把已入队消息再发送一次 |
| 完成文本 | `apps/bcs/crates/services/bcs-message-flow/CONTEXT.md`；`src/bot_event/persistence.rs`、`src/run_reply.rs` | 完成段重建与内部 run_reply / 人类展示文本有区别 | 先定义允许的来源类型并去重，不把 chunk/tool/internal summary 一概送进提取器 |
| Event 机制 | `apps/bcs/crates/services/bcs-eventing/src/resource_authorizer.rs`、`src/projection.rs`；`apps/bcs/crates/services/bcs-message-flow/src/queued_admission.rs`：`prepare_message_event` | 有 Group 订阅权限、metadata/full 投影和内容大小限制；message.created 的构造分支不提供完整摘要来源所需的 owner/audience/session_seq 契约 | 事件可作为唤醒提示，不当作全量、完整且按接收者授权的正文总线；从 canonical 源补齐，不能只接一个 full webhook 就完成集成 |
| 事件覆盖 | `apps/bcs/crates/services/bcs-message-flow/src/group_flow/persistence.rs`：`try_persist_group_message` | legacy 消息事件分支受消息类型、策略、factory 配置约束 | 不能假设所有历史消息都有相同 message.created；以来源游标补读为权威 |
| 用户界面 | `apps/frontend-nextgen/src/pages/Workspace/GroupWorkspaceArea.tsx`；`src/services/workspace/groupChatHistoryPaginator.ts`；`src/services/backendApi/collaboration/sessionController.ts` | 当前 nextgen 有会话侧栏/面板，历史请求携带当前 identityId 作为 view_bot_id | 适合增加纪要面板，复用现有会话/身份选择；不是在每个 lane 单独放一张网页 |

表格中 `src/...` 的短写路径，沿用该行完整 crate 或 app 前缀。

### 额外应核实的边界

`MySqlMessageStore::get_current_seq` 当前查询只带 session_id，未显式带 env；其他正文读取可见 env 条件。本轮未修改此实现，也未断言已存在实际跨环境泄漏。新来源快照契约必须显式环境隔离，并测试同 session ID 多环境场景，不能不审计就直接复用它作安全截止点。

现有成员 join_seq 在更新事务前由读取的 candidate.current_msg_seq 组装；现有 participants CAS 不等于已经给出新 Bot 初始化和消息流之间的线性化点。自动模式需要事务级并发测试并补齐初始化状态，不把现有记录字段改名就当 barrier 已存在。

## 3. 算法迁入基线

本轮没有重新选择算法。输入来源为现有实验和上一轮算法架构文档：

- 本地方案：`minutes-verify/docs/方案.md`（原工作区未提交材料，新主线不自动包含）。
- 实验根：`/Users/noy/project/minutes-verify-experiment-20261010/experiments/`。
- 用户纪要：`FOCUS5-MINUTES-RESULTS.md`、`run_focus5_minutes.py`、`example_tail_minutes.py`、`independent_edit_minutes.py`、`structural_window_minutes.py`。
- Bot 摘要：`default-bot-brief.json`、`bot_brief.py`、`bot_brief_runtime.py`、`bot_brief_writer.py`、`BOT-BRIEF-CURRENT.md`。
- Bot 默认标识为 `handover-v1`，prompt SHA256 为 `46a87316310367f562cfe94528b0345b771a9ee5559c50158fb66afb391f54f0`；四数组协议，非 flat items 候选。

接入前需把最小运行代码、选定 prompt、参数与针对契约的测试带入分支并记录版本，去除实验入口/硬编码路径/数据依赖；禁止直接依赖旁边 worktree 的绝对路径。尤其不能依据旧的人类纪要默认 selector 误选已经被用户替换的历史版本。本轮没有复制 BCS 私有会话、数据库、凭证或生成 HTML 到新分支。

## 4. 具体实施落点（待审批，不是已新增模块）

1. **契约先行**：在 `bcs-service-api` 定义摘要应用能力与 Worker 输出/输入端口；在现有 repo port 中补受限的正向来源扫描，不把用户 UI 历史接口改造成内部全量导出。新增/修改的 trait 同步更新 CONTEXT 和 conformance tests。
2. **纯领域规则**：保留在 service/core 层的来源选择、截止点、水位、失效与状态转移；不依赖 HTTP、SQL 实现或模型客户端。应用层编排授权、Worker 调用和投递。
3. **存储**：Memory 与 MySQL 的同一正向读取契约；首期 Worker 派生状态可单实例持久化保存，但明确不是生产多实例保证。生产持久化由明确的 repository/plugin 契约承载，不能让 BCS 服务直接操作 Worker 的 SQLite 文件。
4. **外部 Worker**：一个 Python 运行入口，只装载选定算法；接受 BCS 已授权的有界任务与版本，返回带来源的派生结果。协议支持失败、空结果、过期，不需要连续 agent 会话。
5. **传输与装配**：HTTP adapter 只做 DTO；外部 Worker client 不进 core；bootstrap 组装，所有 endpoint/凭证经配置注入。内部服务身份仅授权灰度会话，不能拿用户的 Bot token 作为全局服务凭证。
6. **前端**：在 nextgen 会话区域增加纪要面板与服务接口封装；先轮询 revision，无需改现有聊天 WS protocol。遵守 frontend 的 spec approval 流程。
7. **自动 Bot 交接**：在 session member 应用边界补可靠初始化，复用 system-message 与 message-flow 的 managed queue；同时核对 legacy 和 V1 调用路径。没有对应功能的 legacy/策略先不启用，不增加 transport 特判散布各路由。

不预先创建十几个空 crate、第二套队列、第二套 leader election 或独立权限数据库。实现应从 A+B 的单会话闭环反推最少文件改动；只有边界确定后再决定是否需要新 crate。

## 5. 实现阶段测试矩阵

| 测试层 | 内容 | 运行时机 |
| --- | --- | --- |
| 纯单元 | 水位、来源归一化、权限条件、版本失效、来源 refs、尾段冻结、超时降级 | 每个对应实现变更 |
| Memory/MySQL conformance | 正向固定 B 分页、重复/缺口、同时间戳、env 隔离、CAS、持久化错误、成员并发 | 来源/持久化契约实现时 |
| 应用与权限 | 当前 actor/owned bot、Human scope、窗口边界、Fact/Relation 参考权限、生成期间撤权 | 用户纪要与摘要应用实现时 |
| Worker 协议 | 无效 JSON 有限重试、合法空结果、来源失败不推进、预算、幂等任务、失败不吞写入 | Worker 接入时 |
| 真实模型 | 同一真实 Chat 流双输出，核对关键点与捏造；快照中途读，验证稳定/延迟；仍按来源判断不能只看 Markdown 美观 | 垂直切片跑通后自动执行，记录模型/参数/输入版本 |
| 投递集成 | V1/legacy 入群、WS/Provider、并发 Send、required_context 预算、超时/离线/Unknown、退出重入、重启/切主 | 自动模式 C 实现时 |
| UI / E2E | 当前身份视角、会话切换、权限改变清缓存、Markdown 安全、生成滞后、错误与重试 | 面板实现时 |

运行相关 crate 的定向 Cargo tests/check、架构 gate，并在跨模块功能完成后运行受影响模块及 Singlebox/E2E；MySQL 契约必须在真实 MySQL 上验证，不以 Memory pass 替代。不得为引入功能而放宽 gate，不运行 BCS 全局 cargo fmt。

## 6. 本轮验证与未完成事项

本轮仅创建分支/worktree、安装 hooks、阅读源码并新增设计文档。已检查文档相对链接、关键路径、diff 空白与工作区变化；没有业务源码变更。

**尚未运行** Cargo、MySQL conformance、Singlebox、前端测试或真实模型接入测试；尚未建立 Worker 服务、API、UI 或 Bot 初始化 barrier，因此目前没有可声称已接入的真实会话结果。下一步是评审 spec 的历史授权边界与 A+B 范围，再按契约实现最小闭环。

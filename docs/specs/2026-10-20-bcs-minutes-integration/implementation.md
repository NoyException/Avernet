# 在线 Evidence 与人类可读纪要：首轮实现

日期：2026-10-20；协作来源扩展：2026-10-21。分支：`feat/bcs-minutes-integration-20261020`。
初轮只接 Evidence 持续生成和用户实时纪要；2026-10-21 已追加 Bot 显式历史摘要切片，见 [Bot 接入说明](bot-brief.md)。
本页描述实际代码及原型限制，优先于设计稿中尚未实现的后续能力。

## 已实现的链路

```text
当前用户 / 自己拥有的 Bot 视角，显式开启
    → Session 应用层鉴权
    → Chat / ManagerWorker / StateMachine canonical 消息按 session_seq 升序读取（每页最多20条）
    → owner + 历史窗口 + Human scope 过滤
    → 当前授权视角生成 view_key
    → 本地受保护 Worker API 持久化来源
    → 按相同权限 lane 提取 Evidence（每批最多5条来源，最多10条同lane参考）
    → 完成当前来源批次后，按 source_seq 排序
    → 每次最多2条 Evidence，独立调用完整复写编辑尾段
    → N12 结构窗口固定前缀，保留完整表格/列表/代码块
    → 前端每3秒读取已持久化纪要及三段处理进度
```

BCS 来源观察与 Worker 模型处理解耦：ingest 先保存再返回，不等待 LLM。
没有修改普通消息持久化和 Bot 路由；不开启功能时不会调用模型。
没有新增 Fact/Relation、动态分章、语义校验器或修复链。

### 关键文件

- `apps/bcs/crates/services/bcs-message/src/minutes.rs`：复用历史权限规则的来源投影。
- `apps/bcs/crates/application/v1/bcs-app-session/src/minutes.rs`：持续观察和读结果的前后二次授权。
- `apps/bcs/crates/services/bcs-message-store`：Memory/MySQL/SQLite 的有界正向读取。
- `apps/bcs/crates/external-clients/bcs-minutes-client`：单次、有认证、无重定向的 Worker 客户端。
- `apps/bcs/crates/bootstrap/bcs/src/online_minutes.rs`：可选组件装配与配置校验。
- `apps/minutes-worker`：标准库 Python Worker、已选提示词、结构窗口、SQLite 进度和测试。
- `apps/frontend-nextgen/src/pages/Workspace/components/GroupChatPane/SessionMinutesSidebar.tsx`：会话侧栏面板。

## 使用方式

详细启动命令见 [Worker README](../../../apps/minutes-worker/README.md)。

1. 使用相同的 `BCS_MINUTES_WORKER_TOKEN` 启动 Worker 与 BCS；仅 BCS 配置 `BCS_MINUTES_WORKER_URL`。
2. 启动此分支 BCS 和 nextgen 前端，进入启用 canonical 消息持久化的 Chat / ManagerWorker / StateMachine Session；状态机还须开启 history persistence。
3. 会话头部点击“实时纪要”，再点击“开启 / 续期（30分钟）”。
4. 继续聊天，面板持续显示固定正文、可修订尾段和已读取/已提取/已成稿序号。
5. 关闭面板不会立即停止后台观察；观察租期为30分钟，到期需续期。BCS 重启也需要重新开启。

接口：

- `GET /openapi/v1/collaboration/sessions/{sid}/minutes?view_bot_id=...`：只读取当前授权视角，不启动生成。
- `POST` 同路径：显式开启/续期观察，同时允许重试此前已耗尽的模型失败。
- 不配置 Worker 时返回 `minutes_disabled`；不支持的会话失败关闭，不退回 Bot 自有 transcript。
- Gateway Principal 与应用层授权均保留。Worker 不向浏览器开放、不接收浏览器身份声明。

## 算法与实验基线的关系

提取提示词保留选定 Focus5 版本的原文；完整复写提示词保留 matched generic example 版本。
迁入文件及来源摘要记录在 `apps/minutes-worker/algorithm.json`，不依赖实验 worktree 的绝对路径。
没有复制实验会话、数据库、评审结果或私有配置。

为使在线原型有明确边界：

- 提取 Reference 首轮仅来自同一个权限 lane，未放开跨 lane 的权限父集上下文。
- 来源正文单条限制32 KiB，提取输入按字节预算收缩批次/参考窗口，不截掉已接收正文。
- 模型请求整体限制128 KiB。尾段有效依据完整保留；容量不足时显式暂停，不静默漏掉旧依据。
- 当前 conservative support 可能同时支持固定区与尾段，长会话仍可能膨胀。这是继承的算法限制，不以隐式丢依据掩盖。
- 提取失败不推进；合法空结果可推进。写稿失败保留已提取 Evidence 和上一版正文。
- 模型传输/格式/来源错误最多尝试3次，耗尽后暂停；不因3秒轮询反复重试。用户续期可明确重试。
- 会话完成且扫描排空后直接固定剩余尾稿；重复 flush 不增加版本或模型调用。

## 状态与持久化

SQLite 的 sources、evidence、views 按 view_key 隔离。来源、Evidence、写稿进度分阶段提交，
网络请求不占有数据库事务。Worker 重启后可从已有 Evidence 接着写，不重提已完成来源。
BCS 观察租约是进程内状态，不宣称已实现持久化订阅；恢复后由用户重新开启。

Evidence 保存原文出处、source_seq、类型、细节和实际 Reference 依赖。当前仅在受保护
Worker 本地数据库供审计，不新增公开 Evidence 列表接口。人类纪要从 Evidence 直接写，
并不等待 Fact/Relation 路径完成。

读取纪要时先授权，读取 Worker 结果后再次验证 view_key。权限成员、身份或窗口变化
产生另一份视角，旧结果不通过用户接口返回。前端切会话/身份即清空旧状态，读取失败
隐藏旧正文；禁用模型 Markdown 原始 HTML、自动图片请求并净化链接/HTML。

## 验证记录

已执行：

- 受影响 BCS crate 的定向测试 **508项通过**（Session 应用、消息权限、HTTP adapter、Memory/SQLite store、Worker client）。
- 完整 BCS bootstrap `cargo check -p bcs --lib --offline`，通过，存在基线 warnings。
- Python 单元及本地 HTTP 测试 **11项通过**，覆盖合法空结果、错误重试、来源校验、跨 lane 隔离、顺序、断点恢复、结构冻结与 flush。
- nextgen 类型检查、lint、纪要 Hook 与 SafeHtml 测试 **5项**、Open Core 检查、前端结构 guardrails 与实际生产 build，通过。
- 真实模型 `DeepSeek-V4-Flash-0731` 的合成会话分批验证，详见 [validation.md](validation.md)。

架构 runner 也实际运行：配置单元测试138项通过，但总 gate 未通过。
`check-deps.sh` 在已有脚本第36行出现未绑定变量；环境未安装 ripgrep，多个检查跳过，
CFG 检查依赖 rg 的文本检查也报告失败。未修改/放宽这些检查，不将其记作全绿。

尚未完成：真实 MySQL 合约、完整 Singlebox 群聊 E2E、浏览器人工交互验收、前端全量测试。
不能把“编译、定向测试和真实模型探针通过”表述为完整产品栈联调通过。

## 原型边界与后续

1. 仅单个 Worker 进程；最多16个并行观察视角。没有多实例 Worker fencing、持久化 BCS 订阅、全局租约或生产部署编排。
2. 不可变 canonical 业务文本路径：Chat、MW，以及状态机节点产出、HumanInput 请求/回复与公开结果。工具、内部 run_reply、运行面板、system opening、Direct A2A 和旧 transcript 不纳入；细则见 [collaboration-support.md](collaboration-support.md)。
3. 尚未接来源召回/删除变更流。扫描到非 normal 来源会拒绝，但已处理历史的后台原地编辑并没有可靠失效通知；因此本轮只允许不可变来源灰度，不用于支持历史改写/召回的部署。现有成员/权限变化会重新授权，二者不可混为一谈。
4. LLM 耗时、队列积压和请求预算会影响实时性。3秒是观察/显示周期，不是承诺模型3秒内完成。
5. 当前 BCS 历史窗口策略也作用于所选阅读身份；没有固定 join_seq 的视角，其窗口可能随会话增长而移动。窗口/成员变化会使旧 view_key 失效，需重新开启，不能为了保住旧稿绕过权限。这一限制需要整栈灰度时重点验证。
6. 纪要是模型生成内容，仍允许小模型少量错误。当前没有新增语义校验层，不将协议验证冒充内容准确率保证。
7. `bootstrap/server.rs` 是基线已有7070行文件，本轮仅改变3处装配表达式且不增行；未借此扩大重构，未新增 size waiver。其他本轮新增/修改源码均在1000行以内。

下一步启动同机完整栈，分别验证 Chat、MW 与一次性状态机的真实入站/回复、HumanInput 和面板联调；
持久化观察与完整历史失效机制仍为后续能力。协作扩展的实际测试记录见 [collaboration-support.md](collaboration-support.md)。

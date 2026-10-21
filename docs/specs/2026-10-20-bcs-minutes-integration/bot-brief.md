# Bot 上文摘要：显式快照原型

日期：2026-10-21。与用户实时纪要共用可选 Worker，但任务和结果隔离。

**当前新快照默认已改为按事项组织，详见 [事项协议](bot-brief-matters.md)。** Worker 仍兼容存量四栏目结果；当前 BCS 接口只选择新协议，不新增旧协议选择器。

## 实际行为

```mermaid
flowchart LR
    A[Bot 原生凭证 / Gateway 人类身份] --> B[BCS 验证身份、成员及目标 Bot 权限]
    B --> C[按目标 Bot 历史可见性固定截止点 B]
    C --> D[Worker 按权限 lane 提取 Evidence]
    D --> E[按事项一次生成交接摘要]
    E --> F[BCS 再授权后返回私有结果]
```

新入群 Bot 的私有 GroupContext 增加拉取说明。Bot 可以显式请求自己的摘要，之后按返回的 B 轮询。
摘要不写入群聊、不广播，也不自动作为一次工作指令触发 Bot。**目前没有自动生成/投递、没有入群初始化屏障**；
不能保证 Bot 第一次业务回复前已经读取摘要。B 是准备请求时的当前已提交位置，不是入群事务的 join_seq。

没有在 BotJoined 里直接 await 模型：成员加入与后续 Send 之间尚无原子屏障，慢调用反而会让新消息越过初始化。
下一步若要自动注入，必须在既有投递通路内实现初始化顺序，而不是另发一条异步摘要消息。

## 如何使用

在 Bot 自己已有凭证环境中：

```bash
bcs-cli session brief <session-id>
# 首次响应给出 cutoff_seq，pending 时按该值读取，不要不停重新 POST：
bcs-cli session brief <session-id> --cutoff-seq <B>
```

命令默认通过原生 Bot 路径验证已有 Bearer 凭证，不需要伪造 Gateway 身份。
人类通过已认证 Gateway 使用 `--bot-id <owned-bot-id>`，只允许读取其拥有且已在会话中的 Bot 的视角。
目标 Bot 权限不是人类全视角权限。服务未配置时显式失败。

| 路径 | 认证与操作 |
| --- | --- |
| `/api/v1/collaboration/sessions/{sid}/bot-brief` | 原生 BotSelf 认证，只能自己的 Bot；POST 准备，GET 必须有 `cutoff_seq` |
| `/openapi/v1/collaboration/sessions/{sid}/bot-brief?bot_id=...` | 已验证的 Gateway Principal，自身 Bot 或拥有该 Bot 的人类；相同操作 |

原生路由与 `/bots/me` 一样不依赖 Gateway 签名中间件，但不是免认证路由。
Actor header 只是现有认证流程中的选择器，不能替代凭证。接口返回 `Cache-Control: no-store`。

## 来源与输出

- 仅使用目标 Bot 的 canonical 历史投影，复用 owner、可见性域、角色和历史窗口，不扩展历史授权。
- BotJoined 的近期原文也改为按新 Bot 视角读取；失败时不再退回 driver/全量群历史。
- 快照键绑定环境、目标 Bot、权限策略、算法和 B；准备与读取均重新授权，策略变化时旧结果不可读。
- 只把来源序号不超过 B 的可见内容送入 Worker；扫描缺口与合法空 Evidence 都能完成快照。
- Focus5 按权限 lane 提取；来源顺序完成后，按 source_seq 整理 S1…依据。
- 当前输出 `matters` 数组，每项为 subject、summary(text/refs)、remaining(text/refs)；旧四栏目 handover-v1 保留兼容。
- refs 必须非空、有效且不重复；返回 Markdown 和 S 引用到原始事件 ID 的映射。协议合法不代表语义一定正确。
- 当前输入没有 Fact/Relation 归并，也没有角色相关性排序；role_description 为空、relations 为空。不是实验完整检索路径的冒充复现。

## 容量、持久化与失败

BCS 每次准备最多扫描100页，每页20条，合计最多2000行、512 KiB 可见正文。
先有界缓冲，完整且策略未变才开始 Worker 任务；每页 ingest 前再检查授权，不持锁跨网络。
每页读取及授权都有现有存储成本；准备开销随页数线性增长，不是常数时间接口，未验证大并发性能。
Worker 最多1000条 Evidence、2000条来源、48 KiB 摘要请求输入；超限显式失败，不静默截断。
模型传输/格式/引用错误最多3次尝试，没有语义修复或额外校验器。

Worker SQLite 追加独立 brief_jobs 表，保留不可变 Bot/B 绑定及结果；不会改历史 DDL 或将用户纪要转为 Bot 任务。
完成的摘要不会在恢复扫描中误送入人类尾稿编写器。模型 I/O 不占数据库事务。
现有单进程处理池限制仍适用，不新增队列服务或分布式缓存。

状态为 `not_started`、`pending`、`ready` 或 `failed_model_or_protocol`。
相同 B 与策略重复准备幂等；失败任务不会因普通 GET 或重复准备无限重跑，当前没有公开的指定旧 B 重试接口。
中途准备失败可能留下未完成任务；没有自动垃圾回收。超时不能解释为 Bot 已消费。

## 安全与原型限制

每次 API 请求前后校验身份/策略，过期结果不返回；Worker 本身不持有 Bot 凭证，不能主动再授权。
因此撤权后已经交付给 Worker 的数据可能继续完成模型处理，但不能经 BCS 再读出，不能声称实现了每次模型重试前的实时撤权。
来源原地编辑/召回的可靠失效流仍未接入，只能用于不可变 canonical 来源灰度；不要把成员撤权检查当作内容修改检测。
历史窗口移动会让旧快照不可访问。运行数据库、日志、模型配置不入库。

## 验证与下一步

四个受影响核心 crate 的419项定向回归通过，另有 Worker、CLI client、原生 HTTP 和授权快照测试。
真实 Flash 探针使用 BCS 权限投影导出的合成 ManagerWorker 来源：Worker 视角2条、Manager 视角3条。
两者保留“日产能20单、超出延期”；Worker 未收到另一 Worker 私有结果。
第二次实测仍将“核算护理套餐产能”推断为 mgr 的职责，将产能报告说成“设定上限”；第一次还推断了未明确的后续任务。
这说明接口可用但摘要语义仍有小模型偏差，本轮没有针对探针修改提示词或补语义修复。

已有 CLI 全套测试中的 add_member 子进程在本机被 SIGKILL，重试仍失败；新 CLI client 契约测试通过，不宣称全量 CLI 全绿。
架构全量 gate 的既有脚本/rg 环境问题、MySQL 全链路和自动入群投递验收均未解决。
真实服务联调结果另记 [validation.md](validation.md)，与合成模型探针分开报告。

状态整合与单/多消息的后续真实模型对照见 [当前状态与消息时序](bot-brief-state-evaluation.md)。该轮仅针对四栏目提示词/消息组织，未晋升；后续按事项协议的选择另见 [事项版](bot-brief-matters.md)。

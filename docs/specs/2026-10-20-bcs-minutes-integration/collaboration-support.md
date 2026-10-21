# Manager-Worker 与状态机在线纪要扩展

日期：2026-10-21。用户要求在启动店庆案例前先补齐协作纪要。
本轮只扩展来源投影，不修改选定的 Evidence / 完整尾稿复写提示词，不加语义修复链。
Bot 入群摘要、自动开启新会话、跨会话汇总均不在本轮范围。

## 来源与权限

| 场景 | 纳入 | 约束 |
| --- | --- | --- |
| Chat | 已持久化普通 chat 文本 | 保留 owner、加入历史窗口、Human scope |
| ManagerWorker | chat 业务文本（包括持久化任务描述与 Worker 展示稿） | Manager / Worker 沿用现有 owner 策略；内部 run_reply 不纳入，避免和展示稿重复 |
| StateMachine | 节点产出、HumanInput 请求与回复、公开 chat 结果 | 必须开启历史持久化并满足状态机 cutoff；不读 run snapshot 补源 |
| Chat / MW 内 one-shot | 同上，按每条消息的 StateMachine 域识别 | 不是把所在群所有内容当成 Chat 公开消息 |

MW Worker 只读自身 owner 行和自身 `task-display:` 展示行；Manager 读公共及自身 owner 行。
Human Participant 在协作会话先查看所有 owner，再按消息 Domain/Audience 保留公开或定向给自己的内容；
Human Full 保留既有 MW owner 策略，不额外扩大到其他 Worker 的私有副本。
独立 StateMachine 沿用 runtime history 的 Any owner / 无 Chat 加入窗口，Human scope 仍逐条生效。
Full 只表示该视角有权查看，不表示可以跨视角复用生成结果。

每条被允许的业务来源仍携带原始 event_id、session_seq、speaker、occurred_at 和权限 lane。
提取只引用同 lane 的参考；纪要合并当前视角的全部合法 Evidence，用户不必逐 lane 翻阅。
状态机节点产出加“节点产出（不等于验收通过）”来源标签；HumanInput 请求标为待确认，
回复标为人类回复（含新版以 output 存储的回复）。这些是来源类型标签，不是额外的语义判断或提示词补丁。

不纳入：工具调用、工具结果、内部 run_reply、运行面板、system opening、Direct A2A、附件正文、
旧 Provider transcript。公开最终结果和私有节点产出是不同的合法来源，可能有相同文字；
本轮不做跨类型机械删重，避免删掉审批或最终发布的独立事实。
缺少 canonical 持久化时拒绝，不能把只读到少量旁路记录冒充完整协作历史。

## 顺序、结束与失效

- 按 canonical `session_seq` 升序推进；同批 lane 全部提取完成后再写纪要。
  `occurred_at` 是原始业务时间，不作为读取游标。延迟持久化的节点事实按其实际落库序号进入；
  不承诺跨 Store 按业务时间回排，也不改写已固定正文。
- 每页仍最多扫描20行，包括隐藏/跳过的行；整页均不可见也推进扫描边界，避免阻塞后续公开结果。
- 只在整个 Session Completed 且当前 head 排空后 flush；某个节点或 one-shot run 完成不触发全会话结束。
  不修改 Runtime 的 outbox/恢复协议；Worker 只处理已投影进 canonical store 的事实。
- 读取前后二次授权、30分钟显式观察、角色/成员/窗口变化换 view_key、失败有限重试均不变。
- 来源策略升级至 v2，旧 Chat-only 成稿不会直接冒充新增来源已处理；首次开启新视角会重新生成。
  不删除旧 Worker 记录，不涉及数据库迁移。
- 历史原地编辑/召回的完整失效流仍未实现，仅支持不可变来源灰度；不能据本次权限测试宣称解决召回安全。

## 架构影响与数据访问成本

仅扩展 `GroupMessageHistoryService.minutes_sources` 的已授权来源语义及派生视角版本，
消费者为 Session facade 和原 Worker，HTTP DTO / Worker wire shape 不变。
没有新 Plugin API、配置字段、DB 表或消息路由分支；Memory/MySQL/SQLite 扫描接口不变。
回滚代码会回到旧来源版本，不应继续展示 v2 成稿为旧策略结果。

每个 tick 仍是授权元数据读取、读取 Worker 水位、有界来源读取、Worker ingest。
每次来源投影在 MessageService 内读取一次 Session、Group、head，Chat 若需历史窗口再查一次窗口锚点；
其外层 Session facade 还会加载一次 Session 并解析已授权 actor。实际 DB round trips 取决于现有
repo cache / store 实现，不将一次 repository 调用等同于一次 DB 查询，不增加逐来源 DB 查询。
SM/MW 扫描每页最多20行，无节点/run 逐条查表、全 workflow 扫描或跨 Store 等待事务。
负载上限仍16个活跃视角，成功观察3秒、持续失败15秒退避且最多5次；模型锁/数据库事务边界不变。
更多权限 lane 会增加提取模型调用，这是可见性隔离的代价，本轮不合并不同 lane 来省调用。

## 验证

### 本轮实际执行

- 来源定向测试9项通过：Chat 回归、MW Manager/Worker、Human Participant/Full 切换、
  独立 SM 与 Chat/MW one-shot、独立与混合会话的 persistence/cutoff、隐藏页水位、无 fallback。
- 受影响 BCS 模块回归514项通过（上述9项包含在内）；状态机 runtime history 定向回归60项通过。
- Worker 单元/本机 HTTP 测试11项通过，包括同 lane Reference、来源顺序、重试、断点恢复与零调用 flush。
- 完整 BCS bootstrap `cargo check -p bcs --lib --offline` 通过，仍有基线 warnings。
- 本轮没有修改前端，沿用上一轮已通过的类型检查、lint、build 和5项面板相关测试，未重复全量前端测试。
- `git diff --check` 通过；本轮新增/修改的来源源码、契约源码和真实模型探针均少于1000行。

### 真实模型，不等同完整产品 E2E

从上述 Rust 测试显式导出四份**合成数据**经 BCS 权限过滤后的实际 `MinutesSourcePage`，
再由真实 Worker Runtime 调用已配置模型 `DeepSeek-V4-Flash-0731` 提取和成稿。
不是人工另造一份“已过滤”数据送模型；但未经过真实 Gateway/HTTP/四 Bot 编排。

| 授权视角 | 业务来源数 | Evidence 数 | 排空结果 |
| --- | ---: | ---: | --- |
| MW Human Participant | 2 | 2 | complete |
| MW Human Full | 3 | 3 | complete |
| SM Human Participant | 3 | 3 | complete |
| SM Human Full | 5 | 4 | complete |

四份都在 Session END 后固定剩余尾稿，editable 为空，rendered 到达输入 head。
模型输入/输出中未观察到 Participant 越权混入其他人的回复或 Full-only 成本测算。
SM Full 的“其他人的私有回复”样例本身没有具体业务内容，未形成独立 Evidence；
不能仅据5→4认定关键遗漏，也不能以此宣称关键点留存100%。

人工检查示例：SM Participant 写“验收状态：已接受”“采购状态：仍待外部执行，尚未完成”；
SM Full 另保留“单日20单，尚待复核”，没有把节点产出自动改成专业验收通过，
也未把接受方案改成采购已经执行。MW Full 保留内部测算35元，Participant 未见该测算。
本轮不据这些小样例调整提示词或声称总体准确率。

复现：在 apps/bcs 使用唯一的新导出文件运行
`BCS_MINUTES_SYNTHETIC_PAGES=/tmp/fresh-pages.jsonl cargo test -p bcs-message minutes -- --test-threads=1`；
再按 `apps/minutes-worker/tests/smoke_collaboration_real.py` 的说明运行真实模型探针。
导出文件采用追加方式，重复运行请选新文件，避免混入旧轮结果。
本机本轮结果分别保存在 `/tmp/avernet-collaboration-pages-20261021.jsonl`、
`/tmp/avernet-collaboration-real-20261021.json`，不提交运行数据。

### 未验证

真实 MySQL 部署、完整店庆四 Bot 路由/任务/HumanInput E2E、浏览器人工操作、
长会话质量/并发压力和完整历史召回失效均未完成。案例服务仍未启动。
先前架构 runner 的基线脚本错误和缺 rg 环境未在本轮修改，不能宣称全仓 CI 全绿。

# 实时纪要与Bot历史摘要：默认方案 v2

算法说明见 [方案 v2](../../minutes-verify/docs/方案v2.md)，模块清单及提示词摘要见
[algorithm.json](algorithm.json)。本目录只保留该方案，不提供算法切换参数。

## 组成

| 功能 | 实现 |
| --- | --- |
| 可见性连续小段提取、最近10条安全前文＋补足5条同lane前文 | `reference.py`、`reference_budget.py`、`runtime.py` |
| 有界只读前文＋结构完整的12行目标编辑窗口、带来源映射的完整尾段 | `writer.py`、`markdown_units.py`、`store.py` |
| 固定截止点、按事项交接的Bot摘要 | `brief.py`、`brief_matters.py` |
| 持久化待处理队列、退避恢复与公平调度 | `recovery.py`、`processor.py` |

Worker只提供人类实时纪要和Bot固定截止点历史摘要，均通过BCS接入。
BCS集成契约见 [接口说明](../../docs/specs/2026-10-20-bcs-minutes-integration/spec.md)。

## 启动

需要Python3.12（仅标准库）、支持`json_each`的SQLite及模型配置文件。当前状态版本为**schema4**。同版本可续跑；从旧版本升级必须使用**新的数据库文件**并重新授权重放。
不打开、不迁移旧schema，不提供旧Writer协议或旧四栏摘要兼容层。

```bash
# 以下变量由同机BCS和Worker共用；凭证不打印、不提交。
export BCS_MINUTES_WORKER_TOKEN="$(openssl rand -hex 32)"
export BCS_MINUTES_WORKER_URL=http://127.0.0.1:18931
mkdir -p "$HOME/.local/state/avernet-minutes-v2-schema4"

PYTHONPATH=apps/minutes-worker python3.12 -m minutes_worker.server \
  --db "$HOME/.local/state/avernet-minutes-v2-schema4/state.sqlite" \
  --port 18931 --env-file /path/to/local-model.env
```

配置文件包含`OPENCLAW_OPENAI_BASE_URL`、`OPENCLAW_OPENAI_API_KEY`和
`OPENCLAW_OPENAI_MODEL_ID`。Worker仅监听回环地址，接收授权消息页；前端不直接访问Worker。
在启用canonical持久化的会话中开启“实时纪要”即可观察生成。Bot摘要按固定截止点准备和读取。

Reference先筛选当前view中、早于Focus且符合可信受众要求的来源，再计算最近10条及同lane补足5条
（最多15条）。不合格消息不占任何候选名额；不再先截取200条混合消息。无合格前文时正常NEW提取，
同lane也不能绕过已知受众限制。数据库可向更早历史扫描，但只返回至多15条候选正文。
Reference正文最多32KiB；超限先将长参考消息节选为头尾并明确标记省略，再减少较远参考。
条数目标可以降级，权限不可放宽，Focus新消息不裁剪。请求记录包含节选的字符位置与排除ID；
序列化提取消息最多96KiB，必要时缩小完整Focus批次，不跳过未处理消息。

Writer使用唯一内部协议`tail-blocks-v1`：模型完整复写尾段，每个完整Markdown结构单元
携带支持它的Evidence ID；块间分隔由程序补足，模型不必在块尾添加换行。
程序校验每块及渲染后的完整结构和引用，不接受拆开的表格行或列表；
所有新Evidence必须有去向，再按N12固定前缀。
尾段active仅保留剩余块的支持ID并集，共享依据继续保留，固定段独占依据释放，不删除原始Evidence。

完整固定稿单独追加存储，热状态不含全稿。模型仅接收最近最多64个固定单元中的连续后缀，
正文与其完整参考Evidence按32KiB保守预算装箱；未提供的历史段数/字节数明确标记。
单次序列化写作消息最多96KiB，真实模型请求封装仍校验128KiB。完整尾段、必要依据和新更新
不节选；先去掉可选前文，再将完整新更新从2条减到1条。仍放不下时，立即进入
`failed_writer_capacity`，不调用模型、不推进成稿水位、不提前固定或拆开大表格。
历史很长但尾段工作集很小时仍可推进；任意巨大的单个结构单元不保证可容纳。

BCS人类纪要视图绑定`tail-blocks-v1-n12-collaboration-v3`，HTTP字段和Bot事项协议不变。
BCS与Worker须协调升级，在独立新库重新授权重放；原服务配置和数据库保留用于回滚，
不要将旧库换个文件名后复用。此变更不会自动回补P0-1之前已经跳过且推进水位的Evidence。

Worker单实例运行。模型/协议每轮最多3次，耗尽进入`retry_wait`，按5/10/20/40/80/160/300秒
退避后自动续跑，后续最长每300秒一轮，不因轮数耗尽而永久终止（实际执行还受排队和模型响应时间影响）。确定性容量失败不重复调用模型，
须修复容量条件后显式`POST /retry`。自动恢复期间仍提供此前已提交的纪要，不伪造新进度。
数据库写入失败不返回成功，固定块追加和尾段/依据/水位/revision在一个事务提交，模型调用不持锁。
提取回复先完整校验。唯一可丢弃的候选是：字段、正文和来源格式均合法，但全部来源
只属于本次实际提供的HISTORY。这类候选汇总记录WARNING（`extraction_history_only_discarded`，
仅含丢弃/保留数量，不含正文或来源ID），不触发重试或失败暂停，其余合法NEW证据继续处理。
全部被过滤时按合法空回复推进，不保证NEW信息已完整提取。未知/未提供来源、非法字段或
正文仍使整份回复失败，不能当作历史重复跳过。各连续可见性小段分别重试，本批所有小段
成功后才将保留的Evidence与提取水位原子提交；任一真实错误或写入失败不提交部分结果。
会议结束排空剩余消息并固定尾稿，不额外重写全稿。

## Evidence字段

提取模型只返回`statement`、`statement_type`、`detail`、`source_event_ids`。身份归属、数值、
条件、分歧和不同完成阶段仍写在陈述及细节里；每条入库Evidence至少引用一条NEW来源。
额外字段（即使值为null）会使整份回复失败。Worker不提供约束记忆或历史检索入口。

## 验证

```bash
PYTHONPATH=apps/minutes-worker python3.12 -m unittest discover -s apps/minutes-worker/tests
PYTHONPATH=apps/minutes-worker python3.12 apps/minutes-worker/tests/smoke_v2_real.py \
  --env-file /path/to/local-model.env --output /path/outside/repo/verification
```

真实探针仅使用公开合成内容，记录全部请求、回复与重试，验证本分支唯一方案的运行链路。

本次有界写作的测试与验证限制见[2026-10-29核验记录](../../docs/specs/2026-10-20-bcs-minutes-integration/writer-bounded-context-validation.md)。

### 指定BCS导出真实回放

```bash
PYTHONPATH=apps/minutes-worker python3.12 apps/minutes-worker/tests/replay_selected_real.py \
  --env-file .env.local --input minutes-verify/bcs_session_selected \
  --output /tmp/minutes-bcs-replay-new-run --assume-session-public
```

这是显式联网测试，有模型调用成本；仅在获准使用该配置和对话数据时执行。凭证仅进程内部加载，
不打印或复制env内容。输入受众未知时必须显式接受离线假设，不用于验证真实授权或向用户发布。
全新schema4库、调用与正文快照写在仓库外，默认在首次`retry_wait`/阻塞时保存现场，不回退。目标目录必须不存在。

需要验证退避恢复时，可显式增加`--max-recovery-rounds 5`：每组最多续跑5个失败轮次，
真实等待持久化`next_retry_at`后调用原生产Runtime，不调用人工retry、不快进时钟、不注入故障。
达到探针上限仍保存原待恢复状态和队列，不算完成。`recovery.json`记录等待、错误分类和阶段
提交前后水位；这是阶段驱动回放，不替代后台调度、BCS租约或重启的端到端验证。

2026-10-29首次真实回放仅3/10完成，见
[首次BCS10核验记录](../../docs/specs/2026-10-20-bcs-minutes-integration/writer-bcs10-real-validation-20261029.md)。
随后整体重写Writer说明与通用示例，冻结输入34/34在原有重试内成功；完整BCS10复测
**7/10完成，仍未通过上线验收**，剩余1个Writer分隔失败及2个提取协议失败。
改写方式、失败实验、质量边界和新产物见[说明与示例核验](../../docs/specs/2026-10-20-bcs-minutes-integration/writer-clarity-validation-20261029.md)。

### 块间分隔与提取说明修复

块间分隔已改为程序负责，不要求模型为每块添加换行。新增NEW/HISTORY清晰说明与通用示例后，
原05/08冻结失败输入均首次通过；最终新库回放中01、05、08均20/20完成。
整体仍7/10完成，其他会话还有Writer格式/分块和提取历史重提失败，**P0仍未通过上线验收**。
未选用的空回复版本、146项回归及最新产物见[分隔与提取核验](../../docs/specs/2026-10-20-bcs-minutes-integration/writer-spacing-extraction-validation-20261029.md)。

```bash
PYTHONPATH=apps/minutes-worker python3.12 apps/minutes-worker/tests/replay_extraction_requests_real.py \
  --env-file .env.local --baseline /tmp/minutes-writer-clarity-bcs10-final-20261029 \
  --output /tmp/minutes-extraction-frozen-new-run
```

此对照只替换提取system，原始user字节、解析器与三次尝试不变；空数组还须单独做语义复核，
不能仅用格式通过率给质量背书。旧Writer提示词对照工具现在也检查Writer解析代码摘要，
不允许将本次程序分隔变更误标为“只改提示词”。私有产物仍必须写在仓库外。

### 仅历史候选的WARNING容错

本次仅收窄提取失败条件，不新增提示词、协议分支或数据库迁移。人类纪要与Bot摘要共用此策略；
该次修复本身没有增加自动恢复；当前重试耗尽后的行为见下文“可恢复处理”。
回归与原始失败回复的离线核验见[历史候选容错核验](../../docs/specs/2026-10-20-bcs-minutes-integration/extraction-history-tolerance-validation-20261029.md)。

以上“只改提示词”的冻结对照必须使用解析代码摘要一致的基线；本次已修改解析器，不能用旧基线
运行该对照或将离线重新校验算作模型重跑成功。先前的7/10仍是历史实测结果。

### 可恢复处理

服务启动后每秒补扫持久化`work_queue`，不依赖新的消息、GET或人工点击。每视图串行，
两条处理线程、最多16个排队/运行视图；满额只延后调度，已提交来源仍返回202。
每轮调度最多32个阶段，队列轮转避免热视图占满处理器；超过16个视图也会继续补扫。

- 网络超时、限流、服务错误、损坏JSON、非法引用/Markdown、暂时性写入故障等：记录错误，
  保留来源/Evidence/正文/水位，在到期后重试原阶段。输入/实现错误也保留可修复的待处理任务，
  但持续错误仍需修正根因，不能承诺盲目重试一定产出。
- 进程退出或重启：从原子提交的队列与`retry_state`恢复，不丢弃任务，不重复提交已消费内容。
- 如果磁盘故障连重试记录都写不进去：明确记录安全错误日志，后台用内存退避，原始持久化队列
  保留；存储恢复后重新补扫。未提交的来源页仍返回500，由BCS重新投递，不假装已接收。
- 容量硬上限：保留`failed_writer_capacity`/`failed_input_capacity`、原稿和待处理队列；修复限制后
  可用原有`POST /retry`立即恢复。该接口也可提前结束普通退避，不修改授权绑定或来源。
- BCS观察端在30分钟租约有效期内，对暂时性错误按15/30/60秒重试，不再因连续五次失败退出。
  权限撤销、视图变更和租约到期仍按安全规则停止；BCS重启后仍须重新开启/续期观察。

schema4初始化即创建恢复元数据表和队列索引。所有阶段进度、完成出队和恢复元数据清除同事务。
HTTP字段不增删：人类纪要等待恢复时为`retry_wait`，Bot摘要继续返回`pending`；容量阻塞保留失败状态。
日志只含视图key短标记、阶段、固定错误类别、异常类型、HTTP状态码和重试信息，不记录正文、凭证、
端点或原始异常文本。

实现、故障矩阵、恢复边界与测试记录见[自动恢复核验](../../docs/specs/2026-10-20-bcs-minutes-integration/recovery-validation-20261029.md)。
真实回放探针默认在`retry_wait`/容量阻塞时保存现场并停止；可显式指定有限恢复轮数，
不自动进行无限轮模型调用，不把等待恢复算作完成。这与在线服务的持续补扫有意区分。


### 自动恢复后的BCS10重跑

2026-10-29使用相同10组导出、全新数据库、原生产Runtime与真实模型回放，
显式允许每组最多5次恢复dispatch：**10/10均20/20完成**。BCS-05两处Writer卡点
实际经历3次跨轮恢复，按5/5/10秒等待后成功；BCS-09丢弃1条仅历史候选并保留2条新证据，
未中断。共150次模型调用，194项Worker回归通过。

这只是链路完成率：抽查仍发现06禁言预期、07早期实质内容、09清理指令/确认的遗漏，
不等于语义质量或上线验收通过。数据、错误分类、恢复水位及限制见
[本轮BCS10真实核验](../../docs/specs/2026-10-20-bcs-minutes-integration/recovery-bcs10-real-validation-20261029.md)。

### 参考候选资格与语义验收集

2026-11-04修正Reference候选预算：受众不合格来源既不挤占最近名额，也不挤占同lane补充名额，
长串不可见消息不再导致固定回看上限错误。未改提示词、HTTP字段或schema3，也不自动回补旧水位之前的遗漏。
回归和测试限制见[本轮核验](../../docs/specs/2026-10-20-bcs-minutes-integration/reference-eligibility-validation-20261104.md)。

[统一语义验收集 v1](../../minutes-verify/acceptance/README.md)包含10个公开合成场景、30个分层探针。
原文→Evidence与标准Evidence→纪要/Bot摘要分别运行，人工按预先标定的要点评审；
没有语义评审的结果始终为pending，协议通过和运行完成不等于语义通过。

# 可信 Reference 候选接入（2026-10-22）

## 目的与当前状态

接入前一轮选出的信息表达候选，不增加 Fact/Relation、语义判官或逐条补救链。已有默认 same-lane-v1 保留；balanced-source-v2 通过启动参数选用。质量判断与真实服务部署状态分开记录。

## 数据边界

```mermaid
flowchart LR
    A[BCS 原始消息与当前历史权限] --> B[当前视图获准源 + 可信可读者集合]
    B --> C[按 lane 与可读者分组的 Focus]
    C --> D[安全 Reference 选窗 + 单次提取]
    D --> E[Evidence]
    E --> F[单次全编辑区复写的实时 Markdown]
    E --> G[固定截点的事项历史摘要]
```

本轮对MW/SM的可读者集合，由 BCS 复用实际 owner、Human scope、WorkerTaskDisplay 规则计算；不是解析 lane 文本，也不是只检查当前 Bot 看不看得到。Reference 必须已在当前视图获准，且可读者覆盖该 Focus 的全部可读者。会话成员、权限、窗口等变化会改变视图身份。当前实现对不超过64人的MW/SM视图提供元数据；大群与普通Chat安全退回同lane。Chat每人入群窗口不能廉价地机械比较，暂不扩展其参考权限。

这是当前会话权限下的集合，不授予未来加入者权限。未来成员与策略变化须重新投影，不能复用旧权限快照。StateMachine 的 Bot 现有历史规则仍为 Any；本次未放宽该规则，也不把其原先可见的私有节点产出误报为新泄漏。

## 提取与窗口

1. 原始物理 source_seq 单调推进，最多5条获准源／49,152字节一批。
2. Focus 按 lane 和可信可读者集合分组；Reference 必须早于该组第一条 Focus。
3. 新候选取最近10条安全消息，再补较早同 lane 至5条；去重并按原始时序排列，最多15条。
4. Reference 正文上限32 KiB，不静默截掉承诺保留的依据；当前跨 lane 搜索限最近200条源。如果更早仍有数据且无法得到10条安全参考，明确失败。缺少权限元数据时直接用索引取同 lane，不被其它 lane 的噪声挤掉。
5. 提示词把 HISTORY 与 NEW 明确分开，要求借入的对象、数值、条件同时有原始 ID 引用。保留未解决请求与阻塞，不推断后续完成。
6. 输出协议与原来相同；仍只有有限格式／传输重试。原解析器仍可能剔除部分非法候选，必须在评估中查看原始响应，不能把格式通过当作语义正确。

已知结构限制：同一批内，NEW 被按 lane 分组后，组内较晚消息可能缺少期间另一 lane 的前文；“早于组首”的 Reference 无法包含它。当前未为本轮案例专门修改分组、提示词或追加校验。

## 兼容、切换与回滚

- Source DTO 的 reference_readers 为可缺省字段；旧页面缺失时不扩大参考权限。
- 源策略升级 v3，派生视图与 v2 分开。新 Worker 本地 SQLite 仅作 additive extraction_policy 升级，已经处理过的旧任务绑定旧策略。
- 每个新任务首次处理时绑定启动时选定的策略，重启或切换默认不会在半份纪要中更换提取器。旧结果不重新标记为新候选结果。
- 试用：Worker 启动参数 `--extraction-policy balanced-source-v2`。保留旧默认与 `--extraction-policy same-lane-v1`。若需同一会话重新回放对照，使用独立状态库，保留原快照，不删除或覆盖旧数据。
- Human writer、N12结构单元固定、END零调用flush及事项摘要协议均不变。未部署新 BCS/Worker 时，不声称线上已运行此候选。

## 成本与验证边界

BCS每页最多20条源。MW/SM仅增加最多20×64次内存可见性检查，无新增数据库查询。实现审查发现，Chat现有窗口解析在SQL仓库中按512行分页，最多容纳16384条补充记录；默认窗口100时，单个入群锚点极端可需33次查询。逐参与者解析会形成查询放大，因此本轮普通Chat仍同lane，不新增其它成员窗口查询。未来如需普通Chat的跨lane参考，应先提供真正的批量窗口端口，而非堆缓存或逐成员查询。

Worker使用同lane有界索引查询与最多201条源的有界回看；不在网络／模型IO期间持有事务。预算、持久化、模型／协议失败均不前移处理进度。失败保持可见，未增加自动语义修复。

本轮包括人工编写业务流的真实权限投影与真实模型配对，以及独立真实Bot会话采集后经新版BCS核心实现投影的回放。后者保留原始位置／业务文本／owner／domain／audience，非业务正文脱敏，内部源ID在内存仓库回放时重新生成。它验证核心实现到Worker链路，不等于新版本HTTP服务已部署或完整Singlebox E2E。

具体原始请求、结果、NE_char、人工判读及默认决策在独立报告 `reference-integrated-20261022`，不混入旧交付包。


## 2026-10-22 follow-up: contiguous Focus and selected demo

The paired follow-up compares **balanced-source-v2** and
**balanced-contiguous-v3**, not the legacy server default. Both arms freshly ran
the same6 synthetic and5 real permission views (22 streams /419 model requests).
Prompts, reference budgets, model settings and downstream writers are identical.
V3 partitions each bounded Focus5 batch into chronological contiguous runs keyed
by lane+trusted readers, never combines a lane across another run. Earlier safe
runs in the same stored batch can consequently appear as Reference. All calls
must succeed before extraction commits; source order and finite retries remain.

This corrects deterministic reference blindness, with no judge/repair stage.
At most5 extraction calls and <=5 bounded reference queries of each kind per
batch; worst case unchanged vs five distinct v2 lanes, average calls rise. No BCS
hot-path DB changes beyond the already reviewed reader metadata. Ordinary Chat
still uses same-lane fallback.

Selected for this **local opt-in WAIC demo** and next candidate development: v3.
Keep v2 rollback and leave generic server default at same-lane-v1; do not relabel
existing views. Synthetic calls83->95, real118->123; real NE_char0.1759->0.2544,
so stability is worse in this sample, not a blanket victory. West-site approval
now cites its prior same-batch scope; real data first writer no longer computes
an unreported27 capacity. Important checked constraints retained, while unsupported
inquiry ownership and pending/empty semantics persist. Review is retrospective,
one round, not blind accuracy or a repair of every important semantic defect.

Independent artifacts in the original checkout:
`minutes-verify/examples/bcs_session_selected/replay/reference-contiguous-20261022/`.
Historical preview is specified separately in historical-brief-debug.md; it is not
a change to visibility grants or an automatic Bot injection barrier.

# 仅历史候选的WARNING容错核验（2026-10-29）

## 问题与范围

P0-1的整份校验将“不含NEW引用”与真正的非法来源同样处理。模型即使在第三次尝试中
已经返回合法的新证据，只要混入一个历史重提候选，整个批次仍会暂停。

根据本次确认，仅将**字段、正文和来源格式均合法，且全部来源属于本次实际提供的
HISTORY**的候选降为WARNING并丢弃。不是恢复旧实现对任意非法条目的静默跳过。

## 行为与兼容性

- `runtime.parse_evidence`先校验每个候选的字段、内容和来源范围，再过滤仅历史候选。
  任一真实校验错误仍拒绝整份回复，不提交合法子集。
- 整份回复通过后，汇总发出一个WARNING：`extraction_history_only_discarded`，只含
  `discarded_count`和`retained_count`；不打印正文、来源ID、凭证或模型端点。
- 保留的NEW候选不受影响，无需因历史候选重试；全部被过滤时按合法空回复处理并允许推进。
  该行为有意优先保证实时推进，**不证明NEW信息已完整提取**。
- 人类纪要与Bot摘要共用解析器。多个连续可见性小段仍全部成功后才原子提交保留证据和水位。
  日志表示回复过滤，不代表整个批次或数据库已经提交；写入失败依旧回滚并报失败。
- 未知/未提供来源（含权限或预算排除的来源）、重复/空来源、字段/内容错误以及损坏JSON
  不适用容错，仍按原有最多三次尝试处理。未改变Writer校验或容量策略。
- 未改提取提示词，未新增可选算法或运行参数；`algorithm.json`记录唯一选定过滤策略。
  HTTP、Evidence字段、schema3及视图绑定不变，无本次数据库迁移。
- 本次未部署或重启在线服务。已暂停的任务仍须显式`POST /retry`，普通轮询不自动解除失败；
  历史已推进并遗漏的内容不会自动回补。回滚代码也不会自动恢复已过滤的候选。

## 自动化验证

就近回归：

```bash
PYTHONPATH=apps/minutes-worker:apps/minutes-worker/tests python3.12 -m unittest \
  test_extraction_atomicity test_extraction_tolerance test_extraction_replay \
  test_default test_online test_brief -q
```

**45项通过**，覆盖：混合/全历史过滤、聚合WARNING级别及日志隐私、普通合法/空回复不告警、
非法历史候选不被静默跳过、未提供来源继续失败、失败回复不发过滤告警、正常新证据顺序、
无额外重试、前两次协议失败后第三次过滤成功、人类纪要继续生成、Bot摘要共享策略、
数据库中途写入失败回滚及原有跨小段原子性。

完整Worker回归（含本机回环HTTP测试，不调用真实模型）：

```bash
PYTHONPATH=apps/minutes-worker python3.12 -m unittest discover -s apps/minutes-worker/tests -q
```

**158项通过**。本次未修改BCS Rust代码，未重复运行BCS或全仓库门禁。

## 真实回复的离线重新校验

使用此前获准回放所保留的原始回复和原始NEW/HISTORY窗口；不读取`.env.local`，不联网，
不新增模型调用，不修改原始产物。旧解析器从先前保存的`before-runtime.py`函数快照载入。
这是一项**程序容错变更的离线校验**，不是只改提示词的对照，也不是新一轮完整模型回放。

### 最新完整回放的43份提取回复

基线：`/tmp/minutes-boundary-extraction-bcs10-final-20261029/`。

| 结果 | 数量 |
| --- | ---: |
| 旧规则接受 | 35 |
| 新规则接受 | 37 |
| 新增接受，仅因合法历史候选被过滤 | 2 |
| 仍拒绝，均为JSON解析失败 | 6 |

旧规则接受的35份解析结果逐项保持不变；输入文件摘要核验无改动。这些回复来自历史调用，
不能由37/43推导会话完成率或语义质量。

### 先前05/08及最新09的终止回复

| 基线/会话 | 调用 | 新规则结果 | 丢弃历史候选 | 保留NEW候选 |
| --- | --- | --- | ---: | ---: |
| writer-clarity / BCS-05 | 011、012、013（每份） | 接受 | 5 | 9 |
| writer-clarity / BCS-08 | 010 | 接受 | 5 | 8 |
| writer-clarity / BCS-08 | 011 | 接受 | 1 | 2 |
| writer-clarity / BCS-08 | 012 | 仍拒绝：8个候选缺少`detail`字段 | 不提交 | 不提交 |
| boundary-extraction / BCS-09 | 010、011 | 仍拒绝：JSON不完整 | 不提交 | 不提交 |
| boundary-extraction / BCS-09 | 012 | 接受 | 1 | 2 |

`writer-clarity`指`/tmp/minutes-writer-clarity-bcs10-final-20261029/`，
`boundary-extraction`指上述最新完整回放目录。08的012此前先被历史引用错误挡住，
放宽该条件后仍存在真实字段错误，不应进一步静默丢弃。此前历史记录不改写为成功。

### BCS-09隔离批次的真实Runtime复现

在全新schema3库中准备原始1–10消息作为Reference；准备阶段用明确的空提取桩推进，
因此不是重建此前纪要或做完整语义回放。随后将原始Focus11–15及原始010/011/012回复
送入真实`Runtime.step`：

- 三次请求的system/user逐字节匹配原始请求；前两次JSON错误仍重试；
- 第三次汇总一个WARNING，丢弃1条历史候选，提交2条NEW证据；
- 提取水位由10推进到15，状态为`writing`，没有第四次提取调用；
- 未运行后续Writer或剩余16–20消息，不宣称BCS-09整场完成。

## 私有产物与剩余边界

本次产物在仓库外：`/tmp/minutes-history-only-tolerance-20261029/`，包含
`manifest.json`、`parser-audit.json`、`targeted-failures.json`、`remaining-rejections.json`、
`isolated-runtime-bcs09.json`、隔离状态库及`summary.json`。
审计脚本为`/tmp/audit_minutes_history_tolerance.py`，不读取模型配置；manifest固定原始输入、
旧/新代码与脚本摘要。私有对话及数据库不加入源码。

旧冻结提取工具的解析代码摘要保护保持不变；本次修改`runtime.py`后，它应拒绝将旧基线
称为“只改提示词”。目前最近一次完整真实回放仍为历史的7/10，不更新为本次成功率。

Writer格式/分块、JSON不完整、语义遗漏或归因错误仍可能导致暂停或质量问题。本次仅解决
历史重提候选不应拖垮实时批次的问题，不以容错代替提取完整性、授权或上线验收。

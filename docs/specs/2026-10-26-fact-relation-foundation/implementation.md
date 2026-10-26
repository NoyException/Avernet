# 最小候选实现与本轮实验口径

状态：候选，未接入在线服务。基于35f286124，不修改旧检索实现、默认预算、Evidence提取和writer。

## 协议及边界

新增纯函数模块`minutes_worker/fact_relations.py`，只处理宿主提供的快照：

1. `visible_snapshot`从原始Evidence先做授权、截止和连续处理位置投影，再重建单成员Fact。
   输入曾有全局归并时先解散，不沿隐藏成员推导等价。候选仅绑定这一获准view，不做全局索引。
2. `messages`给出按source_seq排列的引用原文、说话者、Evidence全文及Fact成员表。
   多来源Evidence在最大出处序号位置出现；context依赖也必须获准且不晚于边界。
3. `parse_merges`只接收`equivalent_sets`，保留Evidence原对象，不生成代表句。
   所有条目恰好归属一个Fact，未提及条目保留单成员；组间不交叠，性质不能混合。
4. `parse_relations`验证端点、两侧依据、scope和修订方向；scope是短文本，不做大字段本体。
   作用范围及原文支持的正确性仍由离线人工评估，ID合法不冒充语义正确。

`fact-relation-candidate-v1`为独立实验JSON：`schema`、`snapshot`（无旧Relation的v1基础快照）、
`scoped_relations`。每条关系含`relation_type/source_fact_id/target_fact_id/scope/basis_evidence_ids`。
专门encode/decode校验往返；旧retrieval-snapshot-v1不会接受它，不将新scope悄悄丢掉后交给旧渲染。
既有网络Service/Plugin API、数据库与客户端无变化。正式消费需另行完成版本化接入及一致性测试。

## 两种粒度如何公平处理

同一套提示词、协议、原文输入和校验，不为各case或粒度写分支规则。
分别引用两种冻结Evidence自己的ID建立人工参照，不能直接复用另一粒度的Fact/关系ID。

原有原子化有时将一份长报告放在一个Evidence中；局部重合不能归并整条。
事项v1分开部分属性，但也有长报告，不能预设每条都已是单一命题。
同一原文重复，在两种方案中可能分别表现为完整重复、简略“重复通知”或已在上游聚合；
因此可归并集合与应有跨Fact关系数量可以不同，不要求两边产出同样数量的Fact或边。

## P0参照与调用冻结

冻结文件`reference.json`含18个同源输入的hash、37个选定归并对（4正、33负）、
两个字段更正关系锚点、4个无跨记录关系锚点。它是**选定锚点**，不是全量聚类/图真值。
先前结果已被看过，人工非盲；正例召回仅对锚点统计，不报全量图召回。
另对本轮所有实际提出的归并对/关系逐条人工核对，避免未标注的预测自动判错或判对。

9条完整BCS×2粒度，各做一次归并、一次单成员关系提取、一次归并后关系提取，最多54个逻辑请求。
另复用4个明确标注的合成案例，独立统计12个逻辑请求，不混入真实BCS指标。
BCS-03维持两组共同排除，不重跑提取。输出/网络错误均最多3次重试，原始失败留档；
归并失败会阻塞归并后关系分支，不能退回单成员冒充归并成功。

本轮为P0-P2基础验证，不生成新的Bot回答，不更改BM25/预算，不开展P3下游2×2。
只有人工核对基础质量后才判断是否进入P3；不能把压缩率或边数增加直接当Bot质量提升。

## 再现

```sh
PYTHONPATH=apps/minutes-worker python3.12 -m unittest discover -s apps/minutes-worker/tests
PYTHONPATH=apps/minutes-worker python3.12 apps/minutes-worker/tests/compare_fact_relations_real.py \
  --inputs <上轮冻结inputs目录> --output <已放置冻结reference的新目录> --env-file <模型配置>
```

恢复任务绑定实际请求、模型、代码、提示词及输入hash；仅允许同输入恢复，不挑回答重跑。
真实原文/模型请求只保存在获准本地目录，不提交仓库。

## 实施结果与布局对照

已完成上述P0-P2。后续仅改变输入布局的`compare_fact_relation_layout_real.py`把Fact归属
移到每条Evidence旁，系统提示词与成员不变；没有观察到真实关系召回收益。
`report_fact_relations.py`与`report_fact_relation_layout.py`重算请求和结果hash，
要求所有预测归并对与关系都有显式人工评分，缺少评分直接失败。
详见decision.md。正式语义实验110次实际调用，另有44次JSON适配失败前的调用完整归档。

本地编码输出是可JSON序列化结构，严格解码输入是JSON读取后的结构（array为list）；
冷启动与恢复都经过实际JSON序列化边界的测试，不能将内存tuple直接当外部array输入。

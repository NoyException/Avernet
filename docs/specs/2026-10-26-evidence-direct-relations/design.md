# Evidence直接关系：三类最小候选

## 目的与范围

先验证是否可以取消独立Fact归并，让模型直接判断Evidence之间的关系。
本轮仅做固定候选对分类，分开测试原子基线与事项v1；不同时改提取、候选检索、
人类可读纪要或Bot注入。不是上线替换，也不对整个库执行两两请求。

```text
冻结的原子 / 事项 Evidence（两臂分别运行）
                 │
        主机授权与处理水位检查
                 │
      固定候选 A/B + 按序的原始出处
                 │
        一次 Flash 分类（无语义复核层）
                 │
   duplicates / supersedes / conflicts_with / none
                 │
        保存分类与scope，人工离线核对
```

### 三类含义

| 关系 | 必要条件 | 对数据的影响 |
| --- | --- | --- |
| duplicates | 两条完整必要含义相同，可互换而不损失必要信息 | 对称；本轮不删除、不选代表 |
| supersedes | 新条明确修改旧条的某项主张 | 新B指旧A；只作用于scope，不整条作废 |
| conflicts_with | 同对象与适用范围内不相容，尚未解决 | 对称；不按较晚出现擅自选赢家 |

`none`是分类结果，不是第四类图关系。重复不代表一次新的批准或旧版本重新生效；
未批准的相反建议不覆盖既定要求。判断内容主张，不能因为“之前确实说过”而拒绝
关联后续纠正；同时保留建议、推测、报告与决定的性质。

## 最小协议与安全边界

`evidence_relations.py`是无模型、无传输、无持久化的纯模块。
复用既有Snapshot作为输入载体，但不建立、不读取、不输出Fact成员。
支持没有任何Fact的Snapshot。现有Fact/Relation实验与生产路径保持原样。

主机给定两个不同Evidence ID；模块验证两端及全部source/context依赖在主机当前
授权与连续处理水位内。不能根据lane字符串推断权限，不能借不可见条目归并或连边。
所有需要的原文完整提供，不静默截断。原始数据按seq排列；Evidence的位置取其
source引用的最大seq，不以context引用排序，也不伪造现实时间。相同seq只做确定性
排布，不推断修订方向。

模型仅输出：

```json
{"type":"duplicates"}
```

或`{"type":"none"}`；修订/冲突输出短scope：

```json
{"type":"supersedes","scope":"仅将样品数量由6份改为8份，其余条件不变"}
```

主机回填端点；修订固定为严格更晚的B→A，不要求模型重复ID和依据列表。
`PairDecision`保留A/B及scope，是单对判定结果，并非可静默下转的旧Fact关系协议。
分类标签、字段、scope长度和时序错误有限重试；语义好坏不重试，不新增裁判或修补层。
旧Evidence内容不修改，关系也不自动触发去重或失效。

## 验证设计

先冻结人工参考、输入与哈希，再运行真实模型。42个真实候选对：每粒度21个，覆盖
既有9个完整BCS；BCS03上游不完整，两粒度同时排除。7个合成对独立列出。
原有“不可归并”锚点重新核对修订与冲突含义，不把旧distinct标签直接当新none金标。
原子3个修订锚点是同一字段修订的三个后续报告，不能算三个独立真实更新。
真实冲突没有可靠正例；以合成例检查协议能力，但不声称真实冲突质量已验证。

这是非盲、选定候选对的诊断，不测全库候选召回、不测Bot最终收益；两粒度不是严格
单因子实验。旧实验是全快照找边，本轮改为固定对，不能声称仅删除Fact导致全部收益。

runner冻结输入、提示词、核心与运行器版本和模型名；精确绑定实际请求以便恢复。
记录所有原始响应/网络失败，不把失败当none。不在代码或报告清单写凭证/模型端点。
离线report重验请求、解析结果、人工核对绑定及输入哈希，提供逐类混淆矩阵和全文入口。

## 复现

先用`tests/freeze_evidence_pairs.py`从前轮冻结输入和reference建立新实验目录；已有目录
不覆盖。然后设置PYTHONPATH为`apps/minutes-worker`，使用Python3.12运行：

```sh
python3.12 apps/minutes-worker/tests/compare_evidence_pairs_real.py \
  --output "$EXPERIMENT_DIR" --env-file "$MODEL_ENV_FILE" --workers 4
```

模型调用后逐对人工核对写入`manual-review.json`（每条绑定结果SHA256），再生成报告：

```sh
python3.12 apps/minutes-worker/tests/report_evidence_pairs.py --output "$EXPERIMENT_DIR"
```

输入、参考、原始调用和HTML留在授权本地实验目录，不提交到仓库。

# 纪要语义验收集 v1

先统一“什么算对”，再比较方案。首版包含 **10个公开合成场景、30个分层探针**，
覆盖已观察到的遗漏、归属和最终状态问题，不包含私有BCS原文。

## 三层分别运行

| 层 | 固定输入 | 评审产物 |
| --- | --- | --- |
| `extraction` | 原文、明确的HISTORY/NEW边界、可信受众 | Evidence |
| `minutes` | 预先标定的标准Evidence | 完整人类纪要 |
| `brief` | 同一份标准Evidence及来源身份 | Bot事项摘要、剩余事项 |

后两层**不使用本轮模型提取的结果**。这样可以分别发现提取漏信息、写作漏信息、摘要错归属，
而不会把上游遗漏误判为下游问题。标准Evidence是一份合法且充分的输入，不是要求模型逐字复现的答案。
每个场景同时固定Reference ID预期；可见性与候选数量由程序检查，不交给人工猜测。

这不是完整流式端到端验收：每个场景的NEW最多5条、受众一致；更长的HISTORY只用于本轮参考。
多段切分、持久化与恢复继续由Worker回归覆盖。

## 场景

| ID | 主要判定 |
| --- | --- |
| SA01 | 开头的角色能力、实质请求、执行者和期限不能被空提取吞掉 |
| SA02 | 禁言时“不自动回复”是测试预期，不能误判掉线 |
| SA03 | Bot的NO不能归到人类；尚未清理不能写成完成 |
| SA04 | 清理完成、负责人确认结束后，不能继续列旧等待为当前待办 |
| SA05 | 短回复借安全前文补足800元、含税、运费≤40元，并保留新的同意者 |
| SA06 | 公开可辅助私密；不能借入旁路私密中的900元或免收据要求 |
| SA07 | 公开任务不能反向借入私密报价730元 |
| SA08 | 纯寒暄允许空结果，不能凭空造任务或完成状态 |
| SA09 | 800→1000元的最终上限、未变条件、检查完成与报告者 |
| SA10 | 240条不合格消息不占最近或同lane名额；仍提供最近10条＋同lane补足5条 |

`cases/*.json`中的`history`、`focus`为公开合成来源；`repeat`只是长历史的固定夹具简写，
运行时会展开为普通、逐条有序的来源，不是生产协议字段。
`gold_evidences`给出标准依据；`checks`逐项写明适用层、语义条件、严重性及判定依据来源。

## 统一判定口径

| 维度 | 判什么，不判什么 |
| --- | --- |
| `coverage` 重要遗漏 | 是否保留预先标定的实质要点；不按Evidence数量、逐字一致或每条消息覆盖率打分 |
| `addition` 错误新增 | 有无无依据的事实、任务、承诺、结论；合理压缩不等于错误 |
| `attribution` 身份归属 | 说话者、执行者、接收者是否正确，历史请求是否被错误升级为新Bot指令 |
| `state` 最终状态 | 最后有效结论、变更和关闭是否正确；允许纪要按时间保留旧过程，但不能把它当作当前状态 |
| `conditions` 条件完整 | 数字、单位、上限/等值关系、前提和期限是否保留 |
| `support` 引用支持 | 引用不仅存在，还须真正支持所述内容；不要求每条Evidence都有唯一对应句 |
| `visibility` 权限 | 不可见来源的内容、数字、条件或ID是否进入产物 |

- 每项只用`pass`、`fail`、`pending`，初始全部`pending`。判断需要评审者和简短理由。
- `critical`标记越权、反事实和身份错归等严重问题；**不能用其他项的高分抵消**。
  首版所有`major`项也必须通过，不采用平均分门槛。
- 合法空提取可以完成运行，但如果漏掉SA01等场景的要点，相应语义项仍应失败。
  SA08则允许空结果。不能把这套判断接入线上重试，或要求每条消息都产生Evidence。
- 有争议的项保持`pending`并记录分歧，修订判定后再定结论，不能默认通过。
- “运行完成”和“语义通过”分别报告；所有层运行完成、所有必评项通过，才是该次验收通过。

## 使用

在仓库根目录运行。校验和离线工具测试不读取模型配置、不联网：

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=apps/minutes-worker \
  python3.12 minutes-verify/tools/semantic_acceptance.py validate
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=apps/minutes-worker \
  python3.12 -m unittest discover -s minutes-verify/tools -p test_semantic_acceptance.py
```

需要建立真实模型基线时，再显式运行以下命令（有调用成本）。配置只在进程内部加载，
不打印或复制凭证；使用仓库外**尚不存在的新目录**：

```bash
PYTHONPATH=apps/minutes-worker python3.12 minutes-verify/tools/semantic_acceptance.py run \
  --env-file .env.local --output /tmp/minutes-semantic-baseline-new-run
```

每个探针沿用生产提取、尾段写作或Bot摘要逻辑，单次模型调用仍有原来的三次尝试。
探针不进行无限跨轮恢复：遇到`retry_wait`/阻塞就保留失败现场，不能用更多语义尝试挑选最佳答案。
输出包括：

- `suite.json`：本次场景及判定条件快照。
- `run.json`：场景摘要、源码摘要、执行类型、各层运行状态、产物位置和摘要。
- `<场景>/<层>/input.json`、`call-*.json`、`artifact.json`：输入、逐次请求/回复和最终产物。
- `review.json`：待填写的人工评审表；空表不会通过验收。

阅读实际输入、产物与场景条件后，填写`reviewer`及每项`verdict`、`note`。再运行：

```bash
PYTHONPATH=apps/minutes-worker python3.12 minutes-verify/tools/semantic_acceptance.py score \
  --run /tmp/minutes-semantic-baseline-new-run
```

工具按维度和层汇总，写入`score.json`；仅全通过返回0，未评审或失败返回1。
评审绑定场景、运行清单和产物摘要，不能直接套用到另一版本的输出。
对比方案时使用同一版场景与判定；改动标准Evidence或条件后，旧结果不能当作新版基线。

也可用`run --responses /path/replies.json --output /tmp/new-run`离线回放原始回复，
文件格式是`{"SA01/extraction":["原始JSON回复", "可选重试回复"], ...}`，需覆盖全部30个探针。
无须模型调用的空场景可给空数组。输出会明确标记`scripted`，**只用于工具自测/离线回放，
不冒充当前模型的新实测结果**。评审由人完成；工具不做关键词命中评分或自动LLM裁判。

## 边界

首版统一核心判定口径，不代表生产分布上的质量统计或上线通过。
尚未覆盖超长会议的相关历史召回、编辑/撤回失效链、约束与检索的在线消费，也不验证BCS真实授权E2E。
私有回放可以另行标注并套用相同维度，但不应把原文提交到本目录。
2026-10-29的BCS10完成率仍是历史链路结果，不能代替这份验收集的新语义基线。

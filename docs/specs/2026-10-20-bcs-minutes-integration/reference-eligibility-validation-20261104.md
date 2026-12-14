# Reference资格预算修复与语义验收集（2026-11-04）

## 本轮变更

旧实现先读取最近201条未筛选来源，再从前200条中找合格参考；大量不可见消息既能挤掉
更早的安全前文，也能导致固定的`horizon`错误，持续重试无法消除根因。同lane补充查询
也先LIMIT10再检查受众，可能静默少补。

现改为SQLite中先检查当前view、早于Focus及可信受众包含关系，再分别LIMIT：最近10条，
同lane补充候选5条；合并去重，按原始顺序提供，至多15条。缺少可信受众时仍只用同lane
前文；有可信受众时，同lane不能例外。不合格来源不占任何候选名额；历史耗尽且没有参考
是正常NEW-only提取，不进入重试。

32KiB正文与96KiB序列化预算、头尾节选、Focus完整消息策略均不变。本轮没有修改提示词、
模型协议、HTTP字段、恢复策略或schema3，不自动回补旧水位之前的遗漏。

实现使用`json_each`，部署SQLite须支持JSON函数。本机SQLite为3.53.1，查询计划分别使用
`(view_key,seq)`主键索引与`sources_lane(view_key,lane,seq)`索引。只有至多15条候选正文返回
Python；为找到合格来源，数据库仍可能向更早历史扫描，不承诺固定的数据库扫描成本。

## 回归结果

新增回归在修复前复现了`horizon`错误、同lane补足遗漏，以及人类Runtime进入`retry_wait`。
修复后覆盖：

- 401条不可见历史不再触发候选预算耗尽；没有参考仍调用一次正常提取。
- 最近安全来源被401条无关私密消息隔开，仍能选出正确的最近10条。
- 同lane中夹有401条受众不符消息，仍补足5条合格同lane来源，总候选15条。
- 同lane、跨lane均不能绕过已知受众限制；缺元数据、未来和其他view来源不能混入已知受众参考。
- 受众ID作为绑定值处理，不拼接SQL或JSON路径；候选正文JSON反序列化不超过15次。
- 人类纪要与Bot摘要均在长串不可见历史后完成提取，并分别推进到`complete`、`ready`。
- 既有可见性连续段、预算裁剪与实际上下文依赖回归继续通过。

| 实跑项目 | 结果 |
| --- | --- |
| Worker全量回归 | **202/202通过**，含HTTP、恢复、提取、Writer与Bot摘要 |
| 验收工具与报告工具回归 | **27/27通过**，其中语义验收工具18项、既有报告工具9项 |
| 验收夹具校验 | 10场景、30分层探针、214项必评条件；来源与标准Evidence合法，Reference预期一致 |
| 三层脚本模型自检 | 30/30运行完成；**语义全部pending**，不是模型质量基线 |
| 静态检查 | Python AST、`git diff --check`通过；工作树新增/修改的57个源码文件均少于1000行 |

全量Worker第一次在沙箱内运行时，8项HTTP测试因禁止绑定回环端口报`PermissionError`；
允许本机回环端口后完整重跑202项通过，没有跳过或弱化这些测试。

命令：

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=apps/minutes-worker \
  python3.12 -m unittest discover -s apps/minutes-worker/tests -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=apps/minutes-worker \
  python3.12 -m unittest discover -s minutes-verify/tools -p 'test_*.py' -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=apps/minutes-worker \
  python3.12 minutes-verify/tools/semantic_acceptance.py validate
```

本地日志：

- `/tmp/minutes-reference-worker-tests-20261104.log`
- `/tmp/minutes-reference-tool-tests-20261104.log`
- `/tmp/minutes-semantic-toolcheck-20261104-r1/`：脚本模型自检的输入、逐次调用、产物与待评审表。
  执行类型明确为`scripted`，`score.json`为`execution_status=complete`、`semantic_status=pending`。

## 统一语义验收

见`minutes-verify/acceptance/README.md`。10个场景为公开合成内容，不复制私有BCS原文；
分别运行原文→Evidence、标准Evidence→纪要、标准Evidence→Bot摘要。
下游输入固定为标准Evidence，避免上游遗漏污染下游判定。

按重要遗漏、错误新增、身份归属、最终状态、条件、引用支持及权限逐项人工评审，保留
评审者与理由，未评审不默认通过；严重错误不能被平均分抵消。合法空提取仍可推进运行，
但实质信息遗漏应在相应语义项中失败，不将判定接入线上重试。

本轮未读取`.env.local`，未进行真实模型调用，未重跑私有BCS10或BCS授权E2E。
当前没有这份验收集的真实模型语义基线；2026-10-29的10/10只是历史链路完成率，不能复用为
本次Reference变更或本验收集的实测结论。下一次方案对比应固定本验收集，先建立真实输出及人工评审基线。

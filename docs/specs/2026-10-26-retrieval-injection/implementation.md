# 检索注入原型：实现与使用

2026-10-26。实现位于隔离实验分支，未修改BCS、线上默认、在线数据库或现有人类纪要/入群摘要流程。

## 本次实现的边界

已实现P0闭环及P1/P2的离线调用适配：

- 授权快照投影后进行中文双字词项、标识符词项的BM25召回；搜索statement及detail。
- Fact成员分别匹配、取最佳匹配作为入口；一个等价Fact选择一条可见支持，其他必要关系依据仍保留。
- 命中旧条目不预先删除；沿替代与冲突关系双向扩展可见连通分量，不只取一个对端或一跳。
- 关系basis必须有Evidence引用；端点、依据和解释依赖均须获准且不晚于连续处理位置。
- 整组预算、循环/节点/边/耗时上限、缺口提示；不裁掉更新后单独给旧值。
- 内容按来源序号排列，同源Evidence保持输入顺序；日期未知不拿序号伪造日期。
- 自动入口与主动入口共用检索函数；当前上下文覆盖去重，不记“历史曾送达就永不提醒”。
- 明确区分ok、empty、incomplete及输入/执行错误；CLI错误返回failed，不吞写入失败。
- 本地JSON快照CLI、公开合成示例和契约测试。

**尚未实现**：嵌入向量/RRF、完整语义Fact归并、在线Fact/Relation持续生成、BCS轮次钩子、原生Bot工具注册、自动在线注入、跨会话检索。没有向用户声称这些功能已上线。

## 调用方式

内部调用者使用已由宿主授权的不可变Snapshot：

```python
from minutes_worker.retrieval import RetrievalTurn
from minutes_worker.retrieval_models import Budget

turn = RetrievalTurn(snapshot, Budget(max_chars=3000))
automatic = turn.automatic(current_task, recent_context=(recent_message,))
queried = turn.search_history("之前约定的采购条件是什么？")
# 只有rendered_context交给模型；scope/groups/limits留在宿主调试数据。
```

本地CLI用于模拟宿主，不是远程接口，Bot不能自行选择任意快照文件：

```sh
PYTHONPATH=apps/minutes-worker python3.12 -m minutes_worker.retrieval_cli \
  --snapshot apps/minutes-worker/tests/fixtures/retrieval-snapshot-v1.json \
  --query legacy_v1 --mode automatic
# --mode tool 使用同一核心；--max-chars 可调预算，不能扩大权限。
```

退出码：0=ok/empty，2=incomplete，1=无效输入或读取失败。JSON输出是给宿主的诊断协议，不应整份作为Bot记忆传入，否则工程ID及元数据既分散注意力又绕过正文预算。

## retrieval-snapshot-v1输入契约

| 字段 | 来源及含义 |
|---|---|
| session_id / view_id / permission_version | 宿主绑定的会话、目标视图及权限版本，不从query获取 |
| cutoff_seq | 本轮固定截止位置T |
| processed_through_seq | Evidence/Fact/Relation均处理完成的连续位置H，不能取lane最大值 |
| authorized_event_ids | 宿主授权源；字符串或lane不用于推断ACL |
| sources | 原始ID、源序号、作者、正文、可选为空字符串的时间文字 |
| evidence | 陈述、detail、四类性质、全部支持来源及上下文依赖 |
| facts | 等价成员Evidence列表，不接收全局代表句或全局嵌入 |
| relations | 两端Fact、类型、basis_evidence_ids；自由文本basis不构成安全依据 |
| context_evidence_ids / context_relation_ids | 本轮上下文已经完整承载的依据/关系，不是历史投递清单 |

所有source_event_ids和context_event_ids都必须在授权且已处理的来源中，Evidence才进入投影。上下文依赖采用保守口径：冻结提取结果记录的全部Reference可能参与措辞解释，无法证明只用某一个时不擅自缩减。

Relation本身没有“全局有效”或“新者必胜”状态；部分变更保留旧条件，由原句说明其范围。环形supersedes链返回不完整，不自行挑一端修复。timeout_s是边界检查式软期限，单次分词/评分不抢占，不能当作硬实时保证。不可见关系被整个投影去掉，不通过诊断暴露存在秘密更正。

新关系引用契约仅用于本原型，未迁移旧独立模块的数据库。旧Relation缺结构化出处时不能直接导入冒充安全关系。宿主集成前还需版本化Service API、真实授权投影和一致性测试，不将本地文件协议当生产API。

## 代码划分

| 文件 | 职责 |
|---|---|
| retrieval_models.py | 有界快照、依据模型和预算验证 |
| retrieval.py | 投影、关系扩展、整组选择、双入口 |
| retrieval_text.py | 固定词项策略、BM25及确定性时间渲染 |
| retrieval_io.py / retrieval_cli.py | 严格本地JSON适配与运行入口 |
| test_retrieval*.py | 契约、安全反例及实验适配测试 |
| compare_retrieval_real.py | 冻结Evidence→单成员Fact→真实关系提取→自动注入对照 |
| compare_retrieval_tool_real.py | 真实模型自主选择查询的单工具协议模拟 |

没有新增公共网络API、数据库表、运行时环境变量读取或路由依赖。模型配置仅在显式测试入口加载。

## 真实模型实验口径

每组每问题单次，DeepSeek-V4-Flash-0731，人工非盲观察，不能宣称统计显著或未见集泛化。

- 使用上轮冻结的粗粒度/事项v1 Evidence，不重跑提取，不将评分表给模型。
- 10条BCS均检查输入：BCS-03两组上游不完整，单列排除，不能拿部分结果冒充完整检索。
- 其余9例×2种粒度；另4个明确标注的合成例，总计22个输入。
- Fact先采用单成员基线，不宣称已完成语义去重。
- 关系真实单次提取，协议错误最多3次重试；输入先做授权投影，禁止引用投影外ID。
- 相同问题比较无记忆、纯词项、词项+Relation，均使用3000字符正文预算、5个依据组上限。
- 历史原文离开Bot短上下文，仅提供问题及可选检索记忆。这是冷启动/遗忘压力测试，不是连续群聊在线E2E。
- 主动工具对9个事项v1和4个合成例模拟，模型自己决定查询并形成query，最多一次。使用本地JSON工具协议而非生产原生function calling。

完整输出位于获准本地目录`tmp/retrieval-injection-20261026/final/`，HTML入口将实验条件分开展示。原始输入/响应、提示词及代码hash、失败/排除和基础设施修正说明保留；不提交真实会话和凭据。

## 再现

```sh
PYTHONPATH=apps/minutes-worker python3.12 -m unittest discover -s apps/minutes-worker/tests
PYTHONPATH=apps/minutes-worker python3.12 apps/minutes-worker/tests/compare_retrieval_real.py \
  --frozen <冻结实验的runs目录> --env-file <模型配置文件> --output <新隔离目录>
PYTHONPATH=apps/minutes-worker python3.12 apps/minutes-worker/tests/compare_retrieval_tool_real.py \
  --experiment <上述目录> --env-file <模型配置文件>
```

结果恢复绑定输入/提示词及实际Bot请求；不覆盖已保存语义失败。旧实现输出只有在原始请求及记忆逐字等价时才能复用。报表的正式调用数与实际发生的所有探索/修正调用分开统计。

## 本轮运行结果与取舍

- 94项本地单元/契约测试通过，所有新增源码单文件小于1000行；compileall及diff检查通过。
- 66份自动对照回答、13次主动工具测试均完成。正式模型调用114次（关系22、回答66、主动26）；包括归档修正尝试的已捕获去重请求共148次。
- BCS-05回调流程、BCS-07配置、BCS-10过程值与最终结果区分得到明显补偿；但事项v1的BCS-01后续自述、BCS-02条件动作、BCS-06分工被词项排名/组数上限漏掉。重要Evidence仍在，缺口发生于检索窗口。
- 自动注入中粗粒度9/9、事项8/9为受限状态，主要达到5组上限。Bot有时把“没返回”写成“原历史没有”，不完整提示尚不能保证语义安全。
- 18个BCS Fact集合关系模型均输出空；4个合成例共5条边，存在漏边和范围/解释错误。不能把实际相同注入上的回答波动当作Relation增益。
- 不宣布两种粒度胜负，不切换线上默认。下一步先测多要点查询覆盖和阶段连续性，再做词项/混合召回及独立关系增益对照。

首轮逻辑时间校验、同源Evidence随机ID排序和主动工具误传调试payload的问题及其修正均有归档。8份因排序改变的请求重新运行，58份逐字等价请求复用；主动工具改为只传正文后13例重跑，旧结果不覆盖、不计正式结果。没有按回答好坏挑选输出。

本轮未运行BCS Rust/前端及全栈E2E，因为没有改动或部署这些模块。原生工具注册、真实授权投影和在线轮次自动注入仍是后续集成工作，而非本轮声称完成的范围。

## 后续：组数限制的单因素对照

显式`Budget(max_groups=None)`或本地CLI的`--no-group-limit`可取消依据组数上限，
其余字符、整组关系闭包、授权及展开安全约束不变；与`--max-groups`互斥。默认仍为5组。
36份重新调用的配对回答与预先冻结29点核对结果见
`../2026-10-26-retrieval-budget-ablation/decision.md`。
该候选有明确检索保留收益，但没有升级线上默认，也不主张某种Evidence粒度全面获胜。
报告入口脚本`tests/report_retrieval_budget.py <独立实验目录>`要求显式人工评分、重算
渲染正文和实际请求hash，缺失评分不能默认通过。真实产物不提交仓库。

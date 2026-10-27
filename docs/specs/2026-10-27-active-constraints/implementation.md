# 当前约束平面：最小原型

## 已实现

- `constraints.py`：不可变Version / Revision / Ledger，验证出处、严格修订时序与会话；
  授权投影先于停用旧版本，支持明确解除和多父修订。每个可见目标独立应用修订，
  不因同条修订里有不可见目标就隐藏全部合法修改，也不向读取者返回秘密目标ID。
- `constraint_updates.py`：单批一次写入协议。updates表达新增或带replaces的修订，
  withdrawals表达明确解除；主机分配ID。没有自由执行指令或自动语义修补。
- 读取时只从投影后的当前候选检索，保留来源顺序，整体要求不裁半；预算或覆盖不足
  返回incomplete。并不保证BM25能召回所有适用条件，不把当前候选全集等同于检索结果。
- 沿用host授权Snapshot输入，不依赖Fact。旧Evidence不修改，普通历史检索不改动。
- 账本在内存中构造成功后一次返回；真实实验使用JSON留档。没有新增生产数据库、HTTP
  API或BCS自动注入钩子，不声称生产持久化事务已实现。

## 输入及安全契约

- 主机提供同一会话的完整来源/Evidence引用目录、当前授权事件和连续处理位置，模型
  只看到获准版本及本批依据。引用目录不是模型输入，不能把全Snapshot直接发给模型。
- 读取过去截止点时，未来版本仍可留在账本，但不参与投影。context依赖同样受授权和
  截止约束；写入不能在较早批次读取未来context，即使宿主快照已经包含它。
- 每个版本与替代边共享明确依据；取所有Evidence的source/context依赖作为安全闭包。
  文本语义是否实际由这些依据支持仍依赖写入模型，不把结构校验当事实校验。
- 新批不得跳过该来源区间已授权的Evidence。处理位置只描述当前账本的写入进度，不能
  作为全局多lane完成度。在线多授权写入、撤权后的回补/重放及完整水位协议未实现。
- 合法的公开自述版本不必继承秘密祖先的依赖；但必须显式覆盖它确实替代的旧版本，
  不能穿过不可见祖先推断停用。这一点当前模型存在漏连，详见decision.md。
- 没有隐式到期推断、自动分歧解决、通用实体归并、向量服务或视图缓存。

## 调用形态

```python
ledger = Ledger(snapshot.session_id, 0)
# 调用方通过现有Model/retry执行messages并将响应交给parse；核心不持有模型/环境配置。
prompt = messages(ledger, snapshot, new_evidence_ids)
next_ledger = parse(ledger, snapshot, new_evidence_ids, response_text)
# next_ledger整体持久化后才能发布对应处理水位，不能分开写旧版本失效与新版本。
active, visible_versions, visible_revisions = project(next_ledger, reader_snapshot)
result = retrieve(next_ledger, reader_snapshot, current_task)
# 仅rendered_context送给Bot，内部版本与出处留给宿主诊断。
```

`messages/parse`是候选内部协议，不是已发布的Service/Plugin API。格式/传输错误最多3次
重试，最终失败停止该流，不以空更新冒充成功；不按语义表现重试或选择输出。

## 复现与恢复

```sh
PYTHONPATH=apps/minutes-worker python3.12 -m unittest discover -s apps/minutes-worker/tests
PYTHONPATH=apps/minutes-worker python3.12 apps/minutes-worker/tests/compare_constraints_real.py \
  --output "$NEW_OUTPUT" --env-file "$MODEL_ENV_FILE" --bcs-inputs "$FROZEN_INPUTS"
```

runner先冻结7组合成流及BCS07两种粒度参考，再按source位置顺序调用，流之间可并发。
本轮故意逐位置更新以暴露累计错误，不代表线上固定批大小。恢复绑定旧账本、输入、实际
消息、模型和代码版本；JSON线上/内存边界规范化已由fresh/resume测试覆盖。

输出目录须保持独立；改变实现或参考不能覆盖旧目录。只要实际消息相同，展示/JSON留档
的修正不需要择优重新生成语义结果；本轮两次完整模型运行均保留，不挑较好者拼合。
人工核对文件逐流绑定结果hash，report校验实际请求与逐批解析结果后生成离线页面。

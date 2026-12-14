# 方案v2实现入口

- [算法说明](../../../minutes-verify/docs/方案v2.md)
- [Worker启动与模块职责](../../../apps/minutes-worker/README.md)
- [接口契约](spec.md)

BCS负责授权投影，Worker按来源顺序处理连续可见性小段；生成内容由BCS返回前端或目标Bot。
人类纪要使用`writer.py`的`tail-blocks-v1`完整尾段＋结构来源映射；`store.py`将固定块
只追加存储，按尾段块支持ID重算active。归档只读窗口及完整参考Evidence有界，必需输入
不可裁剪，容量失败不推进水位。Bot摘要仍使用固定截止点与事项协议。

Worker提取、纪要和摘要各自保留进度。单次提取的Evidence与来源进度原子提交；模型调用
不持有数据库事务。仅引用实际提供HISTORY且其他校验均通过的候选丢弃并汇总WARNING，
不触发重试或暂停；过滤后为空仍可推进。其他非法候选仍整份拒绝，写入失败仍回滚。
真实阶段错误进入持久化退避，由后台自动补扫续跑；容量阻塞须修复后显式重试。
会话结束排空剩余输入并固定尾稿，完成出队与尾稿提交同事务。

Worker只负责这两种产物，Evidence为其内部数据，不对外提供记忆或检索入口。

持久化为schema4，拒绝旧库；BCS人类视图版本`tail-blocks-v1-n12-collaboration-v3`。
部署和回滚要求见[接口契约](spec.md)，实现与验证边界见[核验记录](writer-bounded-context-validation.md)。

自动恢复由`recovery.py`与`processor.py`负责；schema4初始化时创建恢复元数据和持久化队列，
BCS观察端不再因五次暂时性错误退出。兼容性和验证边界见[自动恢复核验](recovery-validation-20261029.md)。

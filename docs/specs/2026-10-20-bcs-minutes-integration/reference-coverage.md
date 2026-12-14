# 可见性参考窗口

提取按原始顺序组成受众一致的连续小段。前段成功后，本批较早的安全来源也可作为后段
参考。Reference先选最近10条安全来源，再补足同lane至少5条，最多15条、32KiB。

跨lane参考要求Focus的所有受众都在Reference受众中。缺少可信读者信息时，只能使用
同lane前文。BCS在Manager–Worker与状态机会话中提供读者信息，当前最多64名参与者；
普通Chat沿用同lane前文。Worker不解析lane名称来猜测权限。

资格检查先于候选条数预算：只考虑当前view中、早于本轮Focus的来源；有可信受众时，
同lane和跨lane均须满足受众包含关系。不合格来源既不占最近10条名额，也不占同lane补足
名额，不能先截取200条未筛选消息再过滤。向前查找至名额满足或历史耗尽；没有合格前文时
正常以NEW提取，不因跨lane噪声进入重试。

数据库按view/seq和lane索引范围向前查找，在SQLite中筛选后LIMIT，仅返回至多15条候选正文；
这限制的是返回量，不保证固定的数据库扫描量。部署SQLite须支持JSON函数；状态库版本见接口契约。
Reference正文仍受32KiB及序列化96KiB预算约束，超限按头尾节选、减少参考、必要时无参考降级；
不得放宽可见性或节选Focus。

安全窗口与预算回归见`apps/minutes-worker/tests/test_reference.py`及`test_reference_budget.py`；
统一语义判定另见`minutes-verify/acceptance/README.md`，不参与线上重试。

# 可见性参考窗口

提取按原始顺序组成受众一致的连续小段。前段成功后，本批较早的安全来源也可作为后段
参考。Reference先选最近10条安全来源，再补足同lane至少5条，最多15条、32KiB。

跨lane参考要求Focus的所有受众都在Reference受众中。缺少可信读者信息时，只能使用
同lane前文。BCS在Manager–Worker与状态机会话中提供读者信息，当前最多64名参与者；
普通Chat沿用同lane前文。Worker不解析lane名称来猜测权限。

候选来源回看最多200条，无法满足承诺覆盖或超出正文预算时明确失败，不静默缩减。
提取语义和安全窗口的测试见`apps/minutes-worker/tests/test_reference.py`。

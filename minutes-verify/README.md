# 默认方案 v2

当前 BCS 原生实现请从[真实模型与 Singlebox E2E 检验包](e2e/README.md)开始，逐项预期见[验收卡](e2e/checks.md)。下文是历史离线方案。旧交付工具会包含会话和调用产物，请勿用于内部回放报告。

- [算法说明](docs/方案v2.md)
- [可运行实现、启动与测试](../apps/minutes-worker/README.md)
- [接口与接入范围](../docs/specs/2026-10-20-bcs-minutes-integration/spec.md)

本交付分支只保留方案v2。实验数据、原始会话、运行数据库和模型凭证不随源码交付。

## 统一语义验收

[验收集 v1](acceptance/README.md)包含10个公开合成场景、30个分层探针：
原文→Evidence、固定标准Evidence→人类纪要、固定标准Evidence→Bot摘要。
按重要遗漏、错误新增、归属、最终状态、条件、引用与权限逐项人工判定，未评审不默认通过。
`tools/semantic_acceptance.py`负责场景校验、分层执行及评审汇总；不做关键词评分，不参与线上重试。

## 本地交付包

当前版以10页可翻阅的方案图解为入口，展示可见性分lane、提取、尾段写作、结构归档、Bot交接、
权限与恢复流程。支持全屏、总览和横版PDF；实验结果、会话对照、源码与逐调用产物
保留在查阅页。此前补充实验与结果见
[交付核验](../docs/specs/2026-10-20-bcs-minutes-integration/handoff-validation-20261029.md)。

- `tools/build_handoff.py`：从已完成的实验目录生成报告；`--help`查看输入参数。
- `tools/check_report_browser.mjs`：用本机Chrome检查幻灯片和会话页面，生成横版PDF、截图和核验记录。
- `tools/verify_handoff.py`：检查本地链接、源码摘要、文件校验，并可打包zip。
- `tools/verify_background_restart.py`、`tools/verify_long_writer.py`：离线运行实验。
- `apps/minutes-worker/tests/handoff_real.py`：获准后补跑真实Bot摘要与采购场景。

私有会话和实验输出写到仓库外，模型配置不随包交付。

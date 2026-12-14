# 本地交付工具

报告生成与打包仅依赖Python3.12标准库，静态页面不加载外部资源。
浏览器核验与PDF导出另需Node22和本机Chrome。实验和交付目录使用仓库外的新路径。

## 生成报告

在源码仓库根目录运行，传入已完成的实验目录：

```bash
PYTHONPATH=apps/minutes-worker python3.12 minutes-verify/tools/build_handoff.py \
  --human /tmp/minutes-recovery-bcs10-real-20261029-r1 \
  --supplement /tmp/minutes-handoff-supplement-real-20261029-r1 \
  --restart /tmp/minutes-handoff-background-restart-20261029-r1 \
  --long /tmp/minutes-handoff-long-writer-20261029-r1 \
  --inputs minutes-verify/bcs_session_selected \
  --worker-log /tmp/minutes-handoff-worker-tests-20261029.log \
  --bcs-log /tmp/minutes-handoff-bcs-tests-20261029.log \
  --output /tmp/minutes-handoff-new-report
```

生成前会校验各实验的生产源码摘要。`--repo`可指向完整源码根目录。
模型配置不作为打包输入；输入、产物和当前源码按指定目录收集。

## 图解汇报与PDF

`implementation.html`是11页16:9图解：可见性lane与安全参考、流程图、尾段更新对照、归档依据示意、热状态曲线、
Bot事项卡、权限时间线和失败恢复时间线。方向键翻页，O切换总览，F进入全屏。
所有图形由本地HTML/CSS/SVG绘制；详细实验继续在查阅页。

生成HTML后，运行下面的浏览器检查与PDF导出，再做文件校验和打包：

```bash
node minutes-verify/tools/check_report_browser.mjs /tmp/minutes-handoff-new-report
# 非macOS或Chrome安装位置不同，可将Chrome可执行文件路径作为第二个参数。
```

脚本检查1440×900与1366×768逐页布局、390像素手机布局、翻页/目录/全屏/总览，
以及10组会话时间轴，生成`方案图解.pdf`和`validation/`下的截图、`browser-check.json`。
只打开本地报告，不调用模型或读取模型配置。

## 检查并压缩

```bash
python3.12 minutes-verify/tools/verify_handoff.py /tmp/minutes-handoff-new-report --write --zip
python3.12 minutes-verify/tools/verify_handoff.py /tmp/minutes-handoff-new-report
```

报告旁边得到zip及SHA-256。`--write`记录包内检查结果并刷新文件清单；不加该参数验证已有清单。

## 离线实验

```bash
PYTHONPATH=apps/minutes-worker python3.12 minutes-verify/tools/verify_background_restart.py \
  --output /tmp/minutes-restart-new-run
PYTHONPATH=apps/minutes-worker:apps/minutes-worker/tests python3.12 minutes-verify/tools/verify_long_writer.py \
  --output /tmp/minutes-long-new-run
python3.12 -m unittest discover -s minutes-verify/tools -p test_report_tooling.py
```

真实Bot摘要和四功能场景的入口为`apps/minutes-worker/tests/handoff_real.py`。
获准运行后，可用`audit_supplement.py`只读重新校验全部回复。

## 分层语义验收

`semantic_acceptance.py`复用生产逻辑运行三层探针，`semantic_corpus.py`校验公开夹具、
标准Evidence和Reference预期。使用步骤、人工判定口径及10个场景见
[验收集 v1](../acceptance/README.md)。离线测试：

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=apps/minutes-worker \
  python3.12 -m unittest discover -s minutes-verify/tools -p test_semantic_acceptance.py
```

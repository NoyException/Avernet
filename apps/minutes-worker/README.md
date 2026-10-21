# BCS 在线 Evidence 与实时纪要 Worker

这是**可选、单实例、显式开启的 canonical 会话灰度原型**。它不参与普通聊天路由，
新增独立的 Bot 固定快照摘要任务，不通过人类尾稿编写器生成。
Bot 的显式调用、权限和限制见 [Bot 接入说明](../../docs/specs/2026-10-20-bcs-minutes-integration/bot-brief.md)。当前接入及限制见
[implementation.md](../../docs/specs/2026-10-20-bcs-minutes-integration/implementation.md)。

## 启动

需要 Python 3.12（仅标准库）和已配置模型服务。不要将运行数据或凭证放进仓库。

```bash
# 在同一个终端生成本次本地服务共享凭证；不打印、不写入源码。
export BCS_MINUTES_WORKER_TOKEN="$(openssl rand -hex 32)"
export BCS_MINUTES_WORKER_URL=http://127.0.0.1:18931
mkdir -p "$HOME/.local/state/avernet-minutes"

# 从 apps/minutes-worker 启动；env-file 仅读取已有的三项模型配置。
python3.12 -m minutes_worker.server \
  --db "$HOME/.local/state/avernet-minutes/state.sqlite" \
  --port 18931 --env-file /path/to/local-model.env
```

模型配置为 `OPENCLAW_OPENAI_BASE_URL`、`OPENCLAW_OPENAI_API_KEY`、
`OPENCLAW_OPENAI_MODEL_ID`。也可直接通过环境提供，服务不会记录它们。
URL 采用现有 OpenAI-compatible chat-completions 地址；调用不跟随重定向。

在**具有相同两个 BCS_MINUTES 环境变量**的另一个终端启动此分支的 BCS。
然后启动 nextgen 前端，打开一个启用 canonical 持久化的 Chat / ManagerWorker / StateMachine Session，
点击会话头部“实时纪要”，再点击“开启 / 续期”。
状态机须启用 history persistence；普通群中的 one-shot 也按消息域过滤。
支持与排除的业务来源、权限及测试边界见 [协作扩展](../../docs/specs/2026-10-20-bcs-minutes-integration/collaboration-support.md)。不要把 Worker URL 配到浏览器。

- Worker 只监听 `127.0.0.1`，供同机 BCS 使用；远程部署需自行配置 HTTPS 与访问控制。
- 一次开启在 BCS 后台观察 30 分钟；面板关闭后仍继续。到期需续期。
- Worker 每页先持久化来源再返回 202；后台生成 Evidence 与纪要。
- 按钮同时提供显式重试：协议/传输最多三次失败后暂停，不因普通轮询无限重跑。
- BCS 重启后需重新开启观察；Worker 重启恢复已收到的待处理来源和成稿进度。
- 完整会话结束后排空并直接固定剩余尾稿，不额外调用模型。

## 测试

```bash
python3.12 -m unittest discover -s tests -v

# 显式真实模型探针：仅发送文件中列出的合成内容，不发送项目会话。
PYTHONPATH=. python3.12 tests/smoke_real.py \
  --env-file /path/to/local-model.env --output /tmp/online-minutes-smoke.json
```

SQLite 保存 sources、evidence、views 及进度，均按宿主生成的 view_key 隔离。
其中 Evidence 含 statement、类型、detail、原始 source_event_ids、source_seq，
以及生成时用到的 context_event_ids 与 lane；这些是本地审计数据，不是公开接口。
不要手工更改已持久化来源或同时启动多个 Worker 进程共享一个数据库。

Bot 摘要的状态整合与按序多消息对照探针见 [实验说明](../../docs/specs/2026-10-20-bcs-minutes-integration/bot-brief-state-evaluation.md)。
该页仅为旧四栏目实验；当前新快照默认已改为 [按事项组织](../../docs/specs/2026-10-20-bcs-minutes-integration/bot-brief-matters.md)，仍为单次模型调用。

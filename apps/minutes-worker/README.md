# 实时纪要与约束记忆：默认方案 v2

算法说明见 [方案 v2](../../minutes-verify/docs/方案v2.md)，模块清单及提示词摘要见
[algorithm.json](algorithm.json)。本目录只保留该方案，不提供算法切换参数。

## 组成

| 功能 | 实现 |
| --- | --- |
| 可见性连续小段提取、最近10条安全前文＋补足5条同lane前文 | `reference.py`、`reference_budget.py`、`runtime.py` |
| 固定前文＋结构完整的12行目标编辑窗口、完整复写尾段 | `runtime.py`、`markdown_units.py` |
| 固定截止点、按事项交接的Bot摘要 | `brief.py`、`brief_matters.py` |
| 完整条目版本、先授权再取最新状态 | `constraint_items.py`、`constraint_item_updates.py` |
| Evidence历史检索、词项匹配、完整记录预算 | `retrieval.py`、`retrieval_io.py` |

前两类可读内容已接入BCS；约束更新和两类检索提供库函数，尚未接入Bot在线轮次。
BCS集成契约见 [接口说明](../../docs/specs/2026-10-20-bcs-minutes-integration/spec.md)。

## 启动

需要Python3.12（仅标准库）及模型配置文件。为此交付版本使用**新的数据库文件**，
不载入其他实验版本的状态，也不提供旧算法或旧四栏摘要兼容层。

```bash
# 以下变量由同机BCS和Worker共用；凭证不打印、不提交。
export BCS_MINUTES_WORKER_TOKEN="$(openssl rand -hex 32)"
export BCS_MINUTES_WORKER_URL=http://127.0.0.1:18931
mkdir -p "$HOME/.local/state/avernet-minutes-v2"

PYTHONPATH=apps/minutes-worker python3.12 -m minutes_worker.server \
  --db "$HOME/.local/state/avernet-minutes-v2/state.sqlite" \
  --port 18931 --env-file /path/to/local-model.env
```

配置文件包含`OPENCLAW_OPENAI_BASE_URL`、`OPENCLAW_OPENAI_API_KEY`和
`OPENCLAW_OPENAI_MODEL_ID`。Worker仅监听回环地址，接收授权消息页；前端不直接访问Worker。
在启用canonical持久化的会话中开启“实时纪要”即可观察生成。Bot摘要按固定截止点准备和读取。

Reference正文最多32KiB；超限先将长参考消息节选为头尾并明确标记省略，再减少较远参考。
条数目标可以降级，权限不可放宽，Focus新消息不裁剪。请求记录包含节选的字符位置与排除ID；
序列化提取消息最多96KiB，必要时缩小完整Focus批次，不跳过未处理消息。

Worker单实例运行。模型/协议失败最多3次，随后暂停，需显式重试；数据库写入失败不返回成功。
会议结束排空剩余消息并固定尾稿，不额外重写全稿。

## 验证

```bash
PYTHONPATH=apps/minutes-worker python3.12 -m unittest discover -s apps/minutes-worker/tests
PYTHONPATH=apps/minutes-worker python3.12 apps/minutes-worker/tests/smoke_v2_real.py \
  --env-file /path/to/local-model.env --output /path/outside/repo/verification
```

真实探针仅使用公开合成内容，记录全部请求、回复与重试，验证本分支唯一方案的运行链路。

# 实时纪要与Bot摘要：接口契约

默认算法见 [方案v2](../../../minutes-verify/docs/方案v2.md)。本分支仅包含该方案。

## 职责与调用方向

BCS负责原始消息、身份、授权、来源顺序与会话生命周期。Worker只处理宿主交付的授权
消息页，生成Evidence、纪要及固定截止点摘要，不读取BCS数据库，不参与消息路由。
前端和Bot调用BCS应用服务；BCS通过Worker客户端调用回环HTTP接口。

BCS的`BotBriefService`属于Service API。`MinutesWorkerPort`是应用层向外调用的业务端口，
HTTP客户端负责序列化；算法不依赖HTTP。没有新增Plugin API或BCS数据库迁移。

## Worker接口

所有请求使用启动时共享的Bearer凭证，Worker仅监听`127.0.0.1`。

| 接口 | 请求与结果 |
| --- | --- |
| `POST /ingest` | 保存授权来源页并启动后台处理，成功返回202 |
| `GET /views/{view_key}` | 读取固定正文、编辑尾段、Evidence数和来源处理进度 |
| `POST /brief` | 绑定Bot、截止点与事项摘要协议，成功返回202 |
| `GET /brief/{view_key}` | 读取固定截止点摘要或处理状态 |
| `POST /retry` | 对已失败任务显式重试，不改变授权绑定 |

来源页包含`view_key`、`session_id`、`after_seq`、`scanned_through_seq`、`head_seq`、
`completed`与`events`。每个来源包含唯一ID、`seq`、说话者、正文、时间、lane及可信的
`reference_readers`。lane不是权限表达式；跨lane参考由实际受众包含关系决定。

处理位置不能跳过来源页空隙。相同消息重放须与原消息完全一致。空的授权页也会推进已扫描
位置；未授权消息不出现在来源列表中。每页最多20条，提取每批最多5条，纪要每批最多2条Evidence。

## 提取预算

Reference先按可信受众筛选，再按预算选取。正常使用最近10条安全消息并尽量补足5条同lane
前文，最多15条。32KiB正文预算不足时，长参考保留头尾并明确标记中段省略，仍不足再减少
参考，允许无Reference继续提取。降级请求包含实际参考ID、原文UTF-8字节数、保留的Unicode
字符区间（左闭右开）及预算排除ID；只有实际提供的Reference才允许成为Evidence的来源或
上下文依赖。原始存储不截断，可见性不降级。

序列化提取消息最多96KiB，为模型128KiB请求封装留余量；包含系统提示词、消息头、JSON转义
及降级说明。Focus不裁剪，必要时缩小完整消息批次；单条超限明确失败，不推进提取水位。
本变更不修改HTTP响应、Evidence结构、数据库版本或Bot摘要协议。人类纪要与Bot摘要的提取
共用此策略；写纪要的固定/编辑区预算与本节Reference窗口无关。

## 事项摘要

唯一协议是`matter-handover-v1`。输出包含：

- `bot_id`、`cutoff_seq`、`status`、`protocol`；
- `matters`：每项有`subject`、`summary(text,refs)`与`remaining(text,refs)[]`；
- `markdown`、`evidence_count`与短引用到原始消息的`references`映射。

正文不显示短引用编号。未开始、等待、就绪与失败分别返回明确状态。调用者在准备与读取
前后校验当前权限及Bot绑定；权限变化后不复用原结果。历史预览以可见业务消息选择截止点，
使用当前授权，不模拟当时入群资格。

## 存储与升级约定

Worker状态库为schema2，仅接收新的状态库或本版本自己创建的库；不迁移其他算法的库。
摘要只接受事项协议，BCS类型不再接受四栏结果或缺少协议的结果。部署时Worker与BCS同步
升级，旧实验服务和数据库保留在各自分支/运行目录，不覆盖或自动转换。

## 检索边界

约束条目更新、最新可见状态与Evidence历史检索目前是纯库函数。它们不通过上述接口
自动注入Bot轮次，也不修改BCS权限。检索输入使用`minutes-evidence-v2`，不含Fact或Relation。

## 验证位置

Worker的`test_http.py`覆盖鉴权、后台消费及摘要准备/读取；`test_brief*.py`覆盖截止点、
引用、失败重试和重启。BCS的`bot_brief_wire.rs`覆盖唯一摘要协议；`bcs-app-session`与
`bcs-minutes-client`测试覆盖宿主授权、绑定及客户端。真实模型探针使用公开合成流，
记录全部调用，不将运行成功等同于语义满分。

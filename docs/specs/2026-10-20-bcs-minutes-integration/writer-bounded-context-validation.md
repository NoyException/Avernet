# 有界纪要写作：实现与核验

日期：2026-10-29。范围：已批准的[P0-2方案](writer-bounded-context-plan.md)，保留此前P0-1
整份提取回复校验与跨小段原子提交。本文不替代2026-10-27的历史验证记录，也不沿用旧提示词得分。

## Problem

旧Writer每次传全部固定稿，并将所有已消费Evidence永久并入active；即使当前尾段很小，
累计历史仍会撞到请求或1000条依据上限。旧BODY协议不能判断依据是否已只属于固定区，
热状态还会每轮解析/写回完整归档。仅截取最近Evidence可能丢掉仍支持当前尾段的旧条件。

## Solution

- `writer.py`提供唯一`tail-blocks-v1`：完整尾段按Markdown结构单元映射到本次提供的
  Evidence，拒绝未知/重复/空引用、漏引新更新、粗粒度合并、拆开的结构、孤立标题和
  可识别的未闭合围栏代码。沿用保守Markdown子集解析器，不宣称实现完整CommonMark AST。
- 程序按N12固定完整块，active重算为剩余尾段的支持ID并集。跨固定/尾段共享ID保留，
  固定区独占ID释放；Evidence及完整固定稿保留。提示词保留寄送/检查/排班接续示例并
  改写为来源映射，manifest锁定协议、提示词、Markdown解析器摘要及预算。
- 模型仅接收最近固定块的有界只读后缀、其完整参考Evidence及省略统计，不接收全部历史。
  至多64个候选，正文与依据32KiB保守预算，再以实际序列化消息96KiB校验；模型封装128KiB。
  必需尾段/依据/新更新不裁剪，先去掉可选前文，再将完整更新2→1；仍超限立即进入
  `failed_writer_capacity`，不调用网络、不推进成稿水位、不提前固定或拆大结构。
- `store.py`使用schema3：固定块只追加保存，hot document不含全稿；Evidence按view内
  唯一ID精确批量读取。归档、尾段/active、written/rendered/revision同事务提交，
  模型调用不持有DB锁/事务。失败回滚、重启继续消费、完成时零模型调用flush。
- BCS人类视图绑定`tail-blocks-v1-n12-collaboration-v3`。HTTP结果字段与Bot事项协议不变，
  未增加BCS数据库迁移、权限规则或配置项。

### 数据访问成本

每次写作先读热视图、任务绑定及最多2条新Evidence；活跃支持ID按128条分批，先读
ordinal/字节元数据，检查水位与预算后再读完整记录（两阶段各至多ceil(ID数/128)次）。
可选归档先读最多64条长度元数据，再一次批量取选中正文；参考依据同样分批读取。
消费水位在精确ID元数据读取后校验，不把ordinal范围条件放进SQL，避免SQLite在多个ID时
选择随历史增长的范围扫描。EXPLAIN断言检查真实热路径查询使用Evidence ID索引。
归档每个新固定块一次INSERT，随后一次热状态UPDATE，同一短事务；无逐ID或逐归档块读取。
单实例至多2个后台处理线程，数据库锁仅覆盖这些有界读取/写入，不覆盖模型调用。

正常工作集查询数测试上限为10次SELECT；260个支持ID验证为3个元数据批次＋3个正文批次，
不是260次查询。10004条历史末尾也验证相同量级的热路径读取与有限请求大小。
这些是本地SQLite与确定性夹具的访问形状测试，不是生产并发/吞吐压测。
完整纪要GET仍会读取全稿，其响应体积上限、Bot一次性摘要容量不在本次修复范围。

## Validation

实际执行：

| 检查 | 结果 |
| --- | --- |
| Worker完整单元/协议/临时回环HTTP测试 | **119通过**，含P0-1回归 |
| BCS service-api/app-session/minutes-client | **342通过**，45个测试套件，无失败或忽略 |
| 合成10004条Evidence / 5002次Writer调用 | 持续推进，active不超过4个ID，热document小于4KiB，每次请求≤96KiB；结束完整归档10004项，flush不新增模型调用 |
| 结构、预算、事务与恢复 | 整表/列表/代码、Unicode及JSON转义、共享/很早依据、完整更新2→1、容量无推进、模型三次失败、归档INSERT/水位UPDATE/最终flush写失败回滚、重启及旧schema2原样拒绝通过 |
| HTTP与版本契约 | 人类写作/结束读取字段不变；Bot事项协议回归通过；BCS新key精确绑定、与旧key隔离且重复读取稳定 |
| 静态检查 | `git diff --check`、Python AST/compileall通过，全部新增/修改源文件≤1000行 |
| BCS架构总门禁 | **2通过、11跳过、2失败**；未放宽或更改检查 |

命令：

```bash
PYTHONPATH=apps/minutes-worker python3.12 -m unittest discover -s apps/minutes-worker/tests -v
(cd apps/bcs && cargo test -p bcs-service-api -p bcs-app-session -p bcs-minutes-client --offline)
bash apps/bcs/scripts/ci/arch-check.sh
PYTHONPATH=apps/minutes-worker python3.12 -m compileall -q apps/minutes-worker/minutes_worker apps/minutes-worker/tests
git diff --check
```

完整Worker测试在允许临时回环监听的环境运行。架构检查也在沙箱外重跑，排除了本地遥测
HTTP测试的监听权限问题：配置相关138项测试通过，但总门禁仍被以下既有问题阻塞：

- DEP脚本第36行shell变量解析异常（unbound variable）；
- CFG静态覆盖检测依赖未安装的ripgrep，因而报告缺少覆盖；
- 其他跳过涉及ripgrep、cargo-public-api、非PR上下文及未解析到的远端基线。

## Compatibility and risk

部署须协调更新BCS与Worker，并使用独立新schema3库，按当前授权重新重放来源。
旧schema2会在DDL前拒绝，不能改名后复用；没有旧Writer协议fallback或静默迁移。
保留原版本服务配置、二进制与原库用于回滚；不自动修补P0-1之前已跳过且推进水位的历史。
本次没有切换或重启在线服务。

**初次确定性验证时未运行真实模型质量复测**：当时未配置模型端点、凭证和模型ID。
长流使用确定性RollingModel，其他协议夹具为Script；不能视为真实LLM已稳定遵循新协议，
也不能证明重要信息无遗漏、来源归因正确、远距离回访质量或Normalized Erasure不回退。
上线前仍应配置模型，使用相同冻结样例对比旧/新协议，保留全部请求、回复、重试与评分依据。
没有运行前端/Singlebox整栈E2E或生产负载测试；不宣称任意巨大的单个结构单元可装入有限请求。

## Spec

- [现行接口及存储契约](spec.md)
- [默认方案v2](../../../minutes-verify/docs/方案v2.md)
- [Worker入口与启动](../../../apps/minutes-worker/README.md)

## 后续真实回放（2026-10-29）

用户提供配置和BCS10数据后已运行78次真实调用，**仅3/10会话完整完成**：6个会话停在
Writer结构单元来源映射，1个停在提取夹带仅历史来源的非法条目。并非预算或传输失败。
因此代码实现和确定性回归完成不代表P0-2已通过上线验收；此前“未配置模型”的条件现已解除。
完整结果、质量边界和复现命令见[BCS10真实回放](writer-bcs10-real-validation-20261029.md)。
回放工具及凭证不落盘/受众不放宽等6项单元测试另行补充，完整Worker回归本轮125项通过，未改变生产算法。

## 后续说明与示例改写（2026-10-29）

按照用户要求整体重写Writer说明并使用单个通用示例，不累积测试场景禁令。最终冻结输入
34/34在原有三次内成功；新库BCS10完整回放7/10完成，仍有1个Writer分隔失败与2个提取失败，
不视作上线验收通过。原始数据、失败实验、132项Worker回归及质量限制见[新核验记录](writer-clarity-validation-20261029.md)。

## 后续程序分隔与提取说明修复（2026-10-29）

本记录保留原运行与当时代码。01已改为程序补足块间分隔，05/08经NEW/HISTORY说明及通用示例
改写后，三个会话在最终新库回放中均20/20完成。整体仍7/10完成，失败会话与原因不同，
未视作上线通过。未选用版本、146项回归、冻结对照及最终代码复核见[最新记录](writer-spacing-extraction-validation-20261029.md)。

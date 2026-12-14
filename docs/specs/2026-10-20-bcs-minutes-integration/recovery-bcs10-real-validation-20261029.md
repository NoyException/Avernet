# 自动恢复后的BCS10真实回放（2026-10-29）

## Problem

历史候选WARNING容错与持久化恢复已经有离线/故障注入测试，但此前完整真实模型回放仍是
7/10，不能将旧结果或单元测试称为本次改动后的真实完成率。本轮重新处理原来的10组导出，
验证真实模型失败后的继续处理，同时区分运行完成与内容质量。

## Solution

本轮没有修改生产实现、提取/Writer提示词或模型配置，只给测试探针增加显式有限恢复：

```bash
PYTHONPATH=apps/minutes-worker python3.12 apps/minutes-worker/tests/replay_selected_real.py \
  --env-file .env.local --input minutes-verify/bcs_session_selected \
  --output /tmp/minutes-recovery-bcs10-real-20261029-r1 \
  --assume-session-public --max-recovery-rounds 5
```

- 全新独立schema3库，每组最多5次恢复dispatch，并发2；默认不加参数仍在首次等待时保存现场。
- 每轮仍调用原生产Runtime，最多3次模型尝试；耗尽后读取持久化到期时间、真实等待再调用。
  不调用`resume`/人工retry，不改数据库状态、不快进时钟、不注入失败，不跳过来源或Evidence。
- 上限是本次探针的成本限制，不是在线服务的永久轮数限制；达到上限保留队列/失败现场，不算成功。
- 仍是阶段驱动，不是通过生产HTTP/后台Worker调度器进行的完整BCS E2E。
- 输入为相同10组、631条原始导出，经原有筛选去重得到200条聊天消息，每组20条。
  原始文件摘要、模型标识、两类system摘要与上次完整回放一致；本次生产代码及探针摘要保存于manifest。
- 原始受众为空，显式使用离线session-public假设，不证明真实授权。凭证仅测试进程内部加载，
  不打印或复制env内容。数据库、请求、回复、正文和快照均留在仓库外。

## Validation

### 真实回放结果

**10/10 complete，所有组observed/extracted/rendered均20/20，非等待或伪成功。**
上次完整回放为7/10；本轮也完成了上次未完成的04、07、09。

| 会话 | 最终状态/水位 | 提取调用 | Writer调用 | 总调用 | 跨轮恢复dispatch |
| --- | --- | ---: | ---: | ---: | ---: |
| BCS-01 | complete / 20/20 | 4 | 14 | 18 | 0 |
| BCS-02 | complete / 20/20 | 4 | 15 | 19 | 0 |
| BCS-03 | complete / 20/20 | 4 | 8 | 12 | 0 |
| BCS-04 | complete / 20/20 | 4 | 11 | 15 | 0 |
| BCS-05 | complete / 20/20 | 4 | 23 | 27 | 3 |
| BCS-06 | complete / 20/20 | 4 | 7 | 11 | 0 |
| BCS-07 | complete / 20/20 | 4 | 5 | 9 | 0 |
| BCS-08 | complete / 20/20 | 4 | 11 | 15 | 0 |
| BCS-09 | complete / 20/20 | 4 | 6 | 10 | 0 |
| BCS-10 | complete / 20/20 | 4 | 10 | 14 | 0 |
| 合计 | 200/200 | 40 | 110 | 150 | 3 |

40份提取回复全部通过现行解析器；Writer 92份接受、18份拒绝。其中13份回复带最外层JSON
代码围栏而不是裸JSON，5份将多个Markdown结构单元装入单块。本轮没有放宽Writer协议；
这些真实错误仍记录并重试。没有网络/HTTP错误或容量阻塞。

模型具有波动，本轮通过不证明历史失败输入已不可能再出现，也不是单变量提示词对照。

### BCS-05实际恢复

两处Writer卡点，共3次跨轮dispatch；都是模型自己返回围栏，并非注入：

1. `call-016..018`连续3次围栏失败。保留written=21、rendered=15、revision=11、extracted=20。
   计划5秒退避，实际等待4.999秒；`call-019`成功，written=23、rendered=18、revision=12。
2. 下一阶段`call-020..022`连续3次围栏失败。保留written=23、rendered=18、revision=12。
   计划5秒退避，实际等待4.998秒；`call-023..025`仍失败，所有阶段水位保持不变。
3. 同一阶段计划10秒退避，实际等待9.995秒；`call-026`成功，written=25、rendered=20、revision=13。
   后续正常排空，最终完整完成。

三次等待合计19.992秒，其中两次dispatch成功提交阶段，一次继续等待。成功阶段清除恢复计数，
所以第二处卡点先从5秒重新开始，再升至10秒。两处卡点各自的失败与恢复调用messages逐字相同，
没有换提示词、删除更新或截断必需输入。失败快照断言document/written/rendered/revision/extracted
均未推进。最终该组恢复行与队列均清空。

### BCS-09实际WARNING容错

`call-008`处理NEW seq11..15时，整份回复合法但包含1条仅引用实际HISTORY的候选。
该候选被丢弃并记录1条WARNING，另外2条NEW支持的Evidence保留，提取水位正常推进；
没有模型重试或`retry_wait`。这证明容错路径本轮实际发生，但不保证NEW信息完整。

### 不变量与成本边界

所有组均验证：固定前缀不可变、active等于当前尾段支持集合、失败不推进阶段、
结束零模型调用、归档逐字不改、完成幂等。最终10个库均无retry_state残留或work_queue积压。

- 最大序列化messages：60,644字节，低于96KiB。
- 最大实际请求envelope：60,757字节，低于128KiB。
- active支持集合最大7；热document最大2,970字节。
- 最终保留162条Evidence。来源引用检查只证明引用存在，不证明语义正确或信息全覆盖。

### 仍存在的内容质量缺口

抽查发现以下实际遗漏；因此**10/10是链路完成率，不是语义质量通过率**：

- **BCS-06**：seq19的禁言模式/不自动回复测试预期没有进入Evidence和纪要，之前的遗漏仍存在。
- **BCS-07**：前两批NEW（seq1..5、6..10）分别返回合法空Evidence，遗漏早期实质信息，
  包括角色/能力介绍及seq9的请求。后续虽概括部分重复能力，不能视作早期行为已完整提取。
- **BCS-09**：最后一批seq16..20返回空Evidence，seq17清理指令和seq20确认没有进入纪要，
  成稿仍停在此前等待确认的阶段。格式合法不能替代最终状态忠实性。

没有对全部162条Evidence逐条做人工语义评分，也不将缺少某个source ID一概认定为错误；
简单确认、重复回复和控制信号可能合理省略。下一项质量工作应针对重要NEW行为、控制/状态变化
的覆盖与归属建立验收，而不是仅凭完成状态或继续增加盲目重试宣布上线通过。

### 回归与检查

```bash
PYTHONPATH=apps/minutes-worker python3.12 -m unittest discover -s apps/minutes-worker/tests -q
```

**194项通过**，包含2个新增探针回归：按5/10秒持久化到期时间恢复并最终成功，
以及达到探针上限时保留原水位、retry_state和队列而不声称完成。合成单元测试使用模拟时钟；
上文真实回放使用真实时钟。

`git diff --check`、修改/新增Python AST检查、源码1000行限制检查通过；最大源码317行。
本轮不改BCS生产代码，未重跑Rust全量、架构门禁或Singlebox；此前门禁限制见
[自动恢复实现核验](recovery-validation-20261029.md)，不能称为全仓CI或线上故障验收。

### 私有产物

- 全量索引：`/tmp/minutes-recovery-bcs10-real-20261029-r1/index.html`
- 汇总：同目录`summary.json`、`audit.json`、`manifest.json`。
- 每组：`minutes.md`、`sources.json`、`evidence.json`、`result.json`、`state.sqlite`、
  `snapshots.json`、`call-*.json`、`recovery.json`、`audit.json`。
- 安全运行日志：`/tmp/minutes-recovery-bcs10-real-20261029-r1.log`。
- 只读审计：`/tmp/audit_minutes_recovery_bcs10_20261029.py`及对应`-audit.log`。
- 回归日志：`/tmp/minutes-recovery-rerun-worker-tests-20261029.log`。

产物和原始数据不提交仓库；本轮未部署或重启任何在线服务。

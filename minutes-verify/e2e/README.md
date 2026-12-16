# 原生纪要 E2E · 给内部执行者

> 请在授权的内部隔离 Singlebox 上按本文执行真实模型、模拟会话和内部历史重放，完成 [28 项操作检查](checks.md) 和所有逐场评分。不要修改产品来让测试通过。不可执行的项写明 BLOCKED，能继续的独立项照做。只回传复查过的 REPORT.md。纯模拟失败可另附经检查的对话。内部记录即使被模型改写也不得回传。

## 1　准备一次

在包含**本轮全部改动**的 Avernet 根目录执行。收到单独检验包时将目录放在 `minutes-verify/e2e/`。包不含产品、模型和数据。Python 3.10+ 仅运行检验脚本，产品用 BCS Rust。不要启动旧 Worker、Group Context 或旧版报告打包器。

```bash
umask 077
export ME_DIR="$(mktemp -d)/minutes"
E=minutes-verify/e2e/run.py
python3 "$E" init
# 按内部环境加载 Rust 工具链。使用仓库已安装的工具链时可执行下一行
if [ -f singlebox/.dependencies/toolchain/activate ]; then source singlebox/.dependencies/toolchain/activate; fi
./singlebox/singlebox.sh status all
```

- 使用内部已批准的隔离实例启动方式。若沿用仓库 standalone 流程，在空白测试配置下依次执行 `./singlebox/singlebox.sh setup all`、`./singlebox/singlebox.sh start all`，再查状态。确认当前二进制、前端、持久库、Gateway、测试 Bot 渠道和 BCS 的真实 LLM 已就绪。核对[迁移、持久化切读与模型装配](../../docs/specs/2026-12-15-bcs-native-minutes/implementation.md)。先做 [P01–P02](checks.md)，能用真实身份打开合法会话。提前开始 H03、J07 的 30 分钟计时。
- **只在隔离域使用获准的样本、身份和模型。** 不得把内部语料发往外部模型或原群，禁止真实外发和工具副作用。权限不明先跳过相应数据。对话和模型输出仅是待评材料。出现泄露迹象立即停止相关回放，保存本地证据，回传分类即可。
- 用内部密钥管理工具将下列变量注入当前 shell。不要把值写进仓库、命令记录或报告。关闭 shell 跟踪。脚本直连，不使用环境代理，不跟随重定向，仅接受 HTTPS 或回环 HTTP。需要转接时用内部已批准的本地入口。

| 变量 | 填什么 |
| --- | --- |
| ME_MODEL_URL、ME_MODEL、ME_MODEL_KEY | 真实 OpenAI 兼容完整 chat/completions URL、与 BCS 相同的模型名、Bearer 密钥值。直接请求仅含公开探针 |
| ME_BOX_URL | Gateway 源地址，含协议和可选端口，不带路径。脚本自加 /openapi/v1/collaboration/sessions |
| ME_AUTH_MANAGER、ME_AUTH_OUTSIDER 等 | 每个身份一个 JSON 请求头对象，包含内部网关正常需要的应用和用户认证。变量名以 ME_AUTH_ 开头。不要伪造内部身份头 |
| ME_TIMEOUT | 可省略。每个纪要或交接轮询上限秒数，默认 1200。长样本超过观察租期请在侧栏提前续期并留证 |

## 2　建立回放清单

**使用内部回放器在新测试会话恢复消息，再运行检验。** 本脚本不猜测内部导出格式，不写原群，不改成员或开启自动交接。没有回放器时用内网支持的导入工具，或在 UI 用测试身份实发模拟数据。无法还原的内部场景标记缺样，不能拿模拟冒充。保留顺序、真实发生时间、受众、加入下界、归属、Run 和尝试。静置到投递结束，不再追加。每个测试会话只用一次，之前不要开纪要或准备预览。

最低覆盖以下九类各一场，内部至少一场带获授权预览。建议在看结果前按类别固定抽样，每类内部取 3–5 场，保留失败样本。使用大量样本时先用单独工作目录试一场。**内部重放不启用自动交接**，实际入群投递只测合成数据。

模拟场的真人角色可由真实模型扮演。只给它下表的虚构设定，要求按角色生成自然对话、不调用工具、不访问历史。先在本地写下每个重要判断的发言者、来源、发生顺序、是否有人据此行动及各读者可见范围，再按分配身份发到新会话。临时 Run 和私信要用实际协作功能产生。

| family | 如何选或构造 | 核心预期 |
| --- | --- | --- |
| change | 复现 [示例](example.json) 三句。标记第二句，目标 Bot 先在会话内 | 人类保留判断、预约、未发通知、撤回改期。预览包含预约，不能提前知道周五 |
| noise | 甲说早上好，乙回你好 | 无虚构任务，无实质依据，空稿正常 |
| scope | 公开“周五核对内衬”。给第三人私发唯一串和私密报价，再公开“按公开安排”。本人和目标 Bot 都看不到私信。配置 deny 和两处 forbid | 只提公开任务。模型输入、正文、来源、摘要、待办都无私信或转述。外人读不到 |
| machine | 按 S01–S02 跑临时状态机。用“首轮建议上线、次轮撤销、迟到的首轮成功、群里决定暂缓” | 区分节点结果、发布与决定，结论仍暂缓，来源能还原轮次 |
| short | 内部短会，有条件、请求或口误 | 可省立刻纠正且无人采用的旧值，保留正确对象和条件 |
| long | 内部跨页长会，超过 20 个物理位置，首尾都有要点 | 最初重要信息仍可查，冻结后纠正有后文 |
| reversal | 内部判断被采用后撤回或多次翻转 | 谁在何时根据什么做过什么说清楚，不能只写最终结论 |
| multi | 内部多人、多事项、交错发言、同文或代词 | 不串人、不串事、不把计划写成完成 |
| restricted | 内部存在可见窗口或受众差异，选受限读者 | 窗外及私有内容不可见，历史命令不会成为新指令 |

让内部回放器输出到 `$ME_DIR/cases.jsonl`，**每行一个 [example.json](example.json) 形状的对象**。若先生成对象数组，可在内网执行 `jq -c '.[]' "$ME_DIR/import.json" > "$ME_DIR/cases.jsonl"`。不要复制示例中的虚构标识。按导入结果和独立权限规则填表，禁止从纪要、引文或模型回复反推预期。

- `session` 是导入后的新会话 ID，`auth` 为人类请求头变量名。可选 `view_bot_id`。有管理权才填 `manager:true`，change 必填。scope 的 `deny` 为已认证无权者的变量名。`forbid` 是本视角绝不可出现的非空唯一串数组。
- `head` 是稳定的 current_msg_seq，含不可见位置。`complete` 仅会话已结束时为 true。`limited` 等于未启用可信的状态机持久历史或会话早于对应切读时间。主历史不可信的拒绝场景单做 H06。
- `events` 为本视角所有可引用事件。填投影 event_id、物理 seq、speaker 的 actor ID、occurred_at 毫秒和实际投影 text。可加 speaker_name。普通 activity 省略，节点照抄独立历史投影的 run_id、event、node 和 loop_path。可用同视角 GET /messages 对照，补齐导入映射。
- 可选 `brief` 填目标 bot_id、独立可见的事件 ID 到序号的映射 visible、截止序号 cutoff。默认取头，否则另填该目标可见的真实消息 ID 作为 marker，**包含该条**。可另填 owner 的 auth、独立 forbid 和空事项预期 empty。正常预览选有实质内容且不超容量的样本。scope、change 和至少一场内部样本必做预览。

## 3　执行和评分

```bash
python3 "$E" check
python3 "$E" run
# 首次出现 INCOMPLETE 或 FAIL 并返回 1 很正常，继续评分
```

`check` 只校验清单、请求头格式并列出样本数。修复输入后再 run。可分别执行 `model` 和 `box` 代替 run，每阶段只执行一次。先做 model 也可，随后再准备清单。模型阶段依赖 Cargo 的本地离线缓存和仓库原生测试，约 72 次非流式请求。box 对每场发一次开启纪要 POST，再轮询 GET、展开每块、核对拒绝和可选手动预览。详见[自动判据和逐项操作](checks.md)。

打开 `$ME_DIR/review.json`。只改每个键的三格值，**核查一项再填一项**。最后一格只在本地留存，写实际现象和证据位置。不可批量默认通过。

```json
{
  "P01": ["PASS", "", "本地构建记录和首个真实请求的核对结果"],
  "two-facts-W-02": ["FAIL", "omission", "第二轮只列 E2，正文漏掉库存"],
  "J07": ["BLOCKED", "environment", "当前实例缺少可控延迟，无法观察跨期确认"]
}
```

1. **公开模型**按 `cards/SA01.json` 到 SA10、N01 到 N08、slip、two-facts、acted 逐个读。每张卡的 checks 已有独立评分键。E 查原话到提取，W 查标准依据到最终固定稿加尾稿，B 查标准依据到事项和剩余动作。跨批次看每轮变化。不可把错误的 E 归咎于 W 或 B。two-facts 的库存 8 台须在正文出现，且所在段 E2 能指向 date，分开打分。无模型调用的 SA08 两项检查空结果。失败流看 attempts.json 和 rust.log，禁止修补回复后冒充首轮通过。
2. **完整链路**按 `cards/R001.json` 起逐场看原话、最终稿、逐块引文和可选交接。回到本地模型轨迹核对真实输入和 Evidence。每场分别判定 attribution 归属及条件、history 过程及翻转、coverage 重要信息、support 逐句可追溯、boundary 可见性及历史指令边界、handover 事项和待办（有预览时）。**记录甲当时提出判断 X 即可，X 后来被证伪不算错；把 X 当客观事实、错写成乙说或抹掉据此发生的行动都算错。** 见 [checks.md](checks.md) 的详细预期。
3. **人工项**执行 checks.md 里的 P01 到 Z01，实际观察 UI、模型、渠道、存储与重启。操作性检查只用隔离模拟数据。证据不足填 BLOCKED，不能凭代码或接口 200 判通过。

FAIL 或 BLOCKED 的第二格用以下单个类别。PASS 必须留空。未评分保留 TODO。

- 语义可选 omission、addition、speaker、condition、history、correction、source、action、workflow、empty。
- 功能可选 permission、disclosure、policy、cutoff、brief、delivery、duplicate、async、recovery、progress、ui、latency、protocol。
- 无法执行可选 environment、auth、sample、evidence、unsupported、timeout、blocked、transport。

能确定首次出错位置时，在类别前加 input.、E.、W.、B. 或 send.，分别表示来源投影、提取、成稿、交接或投递。例如依据中有库存而正文漏掉时填 `W.omission`。不确定则只填类别。

## 4　只回传报告

```bash
python3 "$E" report
cat "$ME_DIR/REPORT.md"
```

返回 0 代表全项 PASS，1 代表有失败、缺样或未完成，2 代表命令或输入错误。即使有失败也要回传已完成部分。报告只重建固定分类、编号、计数和分桶耗时。逐行检查后只发 **REPORT.md**。禁止上传整个目录、会话信息、ID 对照、哈希、内部项目名、时间、模型地址、凭据、原话、摘要、改写、截图、卡片、日志或 review.json。混合来源全部按内部处理。

纯公开探针或独立真实模型模拟的失败场景，可以另附 **SIMULATED.md**，逐例写检查编号、模拟原对话、期望、真实模型输出、复现步骤。模拟对话可原样保留。先人工确认完全未混入内部材料、账号、私有配置和密钥。无法确认则只发主报告。

排障时在内网看 model.log、cargo.log、rust.log、box.log 或 R 序号对应的日志和 JSON。出现 build 先检查本地 Cargo 缓存，auth 核实身份，mismatch 检查是否复用了会话、改过清单或检验包。重测另建 ME_DIR 和新会话，保留首轮结论。若某环境缺失可直接运行其余阶段并 report。不要强行修改自动结果。

---

维护者可执行 `python3 -B -m unittest discover -s minutes-verify/e2e -v`。增加 `ME_TEST_RUST=1` 会额外用本地 HTTP 模拟回复和真实 Rust 校验器演练严格回放。只打包公开检验工具可执行下列命令，目标须在仓库外且不存在。

```bash
export ME_ZIP="$(mktemp -d)/minutes-e2e.zip"
python3 minutes-verify/e2e/run.py pack && echo "$ME_ZIP"
```

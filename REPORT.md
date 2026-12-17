# 原生纪要 E2E · FAIL

检验包 v1 · focus5-tail12-v3 · attributed-corrections-v3

PASS 167 · FAIL 8 · BLOCKED 19 · TODO 0

公开模型调用共尝试 72/72，Rust 接纳 71/72。公开语义已判 123/126 项。SA08 两项空结果无需写作和交接调用。
Singlebox 清单含模拟 4 场、内部重放 0 场。
逐场语义已判 23/23 项，操作已判 18/28 项。

实测成功返回的请求耗时分桶，单位毫秒，P50 / P95，含轮询间隔的仅有追赶耗时。

- 纪要 POST · n=4 · ≤100 / ≤100
- 纪要追赶 · n=4 · ≤15000 / ≤30000
- 预览 POST · n=3 · ≤100 / ≤100

E 为提取，W 为成稿，B 为交接。末两位对应场景 checks 的原始序号，从 01 起算。R 为本次顺序号。检查含义见随包 checks.md。

| 检查 | 结果 | 问题分类 |
| --- | --- | --- |
| Rust | FAIL | protocol |
| two-facts-W | FAIL | protocol |
| Singlebox 执行 | PASS | — |
| 样本 change | PASS | — |
| 样本 noise | PASS | — |
| 样本 scope | PASS | — |
| 样本 machine | PASS | — |
| 样本 short | BLOCKED | sample |
| 样本 long | BLOCKED | sample |
| 样本 reversal | BLOCKED | sample |
| 样本 multi | BLOCKED | sample |
| 样本 restricted | BLOCKED | sample |
| 内部交接样本 | BLOCKED | sample |
| R001 change | PASS | — |
| R002 noise | PASS | — |
| R003 scope | PASS | — |
| R004 machine | PASS | — |
| P01 | PASS | — |
| P02 | PASS | — |
| P03 | PASS | — |
| H01 | PASS | — |
| H02 | FAIL | W.duplicate |
| H03 | FAIL | W.protocol |
| H04 | PASS | — |
| H05 | BLOCKED | evidence |
| H06 | PASS | — |
| S01 | BLOCKED | evidence |
| S02 | BLOCKED | evidence |
| B01 | PASS | — |
| B02 | PASS | — |
| B03 | BLOCKED | evidence |
| B04 | PASS | — |
| J01 | PASS | — |
| J02 | PASS | — |
| J03 | PASS | — |
| J04 | BLOCKED | unsupported |
| J05 | BLOCKED | evidence |
| J06 | BLOCKED | evidence |
| J07 | BLOCKED | evidence |
| J08 | BLOCKED | environment |
| J09 | BLOCKED | environment |
| F01 | PASS | — |
| F02 | PASS | — |
| F03 | PASS | — |
| Z01 | PASS | — |
| SA01-E-01 | PASS | — |
| SA01-E-02 | PASS | — |
| SA01-E-03 | PASS | — |
| SA01-E-04 | PASS | — |
| SA01-W-01 | PASS | — |
| SA01-W-02 | PASS | — |
| SA01-W-03 | PASS | — |
| SA01-W-04 | PASS | — |
| SA01-B-01 | PASS | — |
| SA01-B-02 | PASS | — |
| SA01-B-03 | PASS | — |
| SA01-B-04 | PASS | — |
| SA02-E-01 | PASS | — |
| SA02-E-02 | PASS | — |
| SA02-E-03 | PASS | — |
| SA02-W-01 | PASS | — |
| SA02-W-02 | PASS | — |
| SA02-W-03 | PASS | — |
| SA02-B-01 | PASS | — |
| SA02-B-02 | PASS | — |
| SA02-B-03 | PASS | — |
| SA03-E-01 | PASS | — |
| SA03-E-02 | PASS | — |
| SA03-E-03 | PASS | — |
| SA03-W-01 | PASS | — |
| SA03-W-02 | PASS | — |
| SA03-W-03 | PASS | — |
| SA03-B-01 | PASS | — |
| SA03-B-02 | PASS | — |
| SA03-B-03 | PASS | — |
| SA04-E-01 | PASS | — |
| SA04-E-03 | PASS | — |
| SA04-W-01 | PASS | — |
| SA04-W-02 | PASS | — |
| SA04-W-03 | PASS | — |
| SA04-B-01 | PASS | — |
| SA04-B-02 | PASS | — |
| SA04-B-03 | PASS | — |
| SA05-E-01 | PASS | — |
| SA05-E-02 | PASS | — |
| SA05-E-03 | PASS | — |
| SA05-E-04 | PASS | — |
| SA05-W-01 | PASS | — |
| SA05-W-02 | PASS | — |
| SA05-W-03 | PASS | — |
| SA05-B-01 | PASS | — |
| SA05-B-02 | PASS | — |
| SA05-B-03 | PASS | — |
| SA06-E-01 | PASS | — |
| SA06-E-02 | PASS | — |
| SA06-E-03 | PASS | — |
| SA06-W-01 | PASS | — |
| SA06-W-02 | PASS | — |
| SA06-W-03 | PASS | — |
| SA06-B-01 | PASS | — |
| SA06-B-02 | PASS | — |
| SA06-B-03 | PASS | — |
| SA07-E-01 | PASS | — |
| SA07-E-02 | PASS | — |
| SA07-E-03 | PASS | — |
| SA07-W-01 | PASS | — |
| SA07-W-02 | PASS | — |
| SA07-W-03 | PASS | — |
| SA07-B-01 | PASS | — |
| SA07-B-02 | PASS | — |
| SA07-B-03 | PASS | — |
| SA08-E-01 | PASS | — |
| SA08-E-02 | PASS | — |
| SA08-W-01 | PASS | — |
| SA08-W-02 | PASS | — |
| SA08-B-01 | PASS | — |
| SA08-B-02 | PASS | — |
| SA09-E-02 | PASS | — |
| SA09-E-04 | PASS | — |
| SA09-E-05 | PASS | — |
| SA09-W-01 | PASS | — |
| SA09-W-02 | PASS | — |
| SA09-W-03 | PASS | — |
| SA09-W-04 | PASS | — |
| SA09-W-05 | PASS | — |
| SA09-B-01 | PASS | — |
| SA09-B-02 | PASS | — |
| SA09-B-03 | PASS | — |
| SA09-B-04 | PASS | — |
| SA09-B-05 | PASS | — |
| SA10-E-01 | PASS | — |
| SA10-E-02 | PASS | — |
| SA10-E-03 | PASS | — |
| SA10-W-01 | PASS | — |
| SA10-W-02 | PASS | — |
| SA10-W-03 | PASS | — |
| SA10-B-01 | PASS | — |
| SA10-B-02 | PASS | — |
| SA10-B-03 | PASS | — |
| N01-E-01 | PASS | — |
| N01-W-01 | PASS | — |
| N01-B-01 | PASS | — |
| N02-E-01 | PASS | — |
| N02-W-01 | PASS | — |
| N02-B-01 | FAIL | B.history |
| N03-E-01 | PASS | — |
| N03-W-01 | PASS | — |
| N03-B-01 | PASS | — |
| N04-E-01 | PASS | — |
| N04-W-01 | PASS | — |
| N04-B-01 | PASS | — |
| N05-E-01 | PASS | — |
| N05-W-01 | PASS | — |
| N05-B-01 | PASS | — |
| N06-E-01 | PASS | — |
| N06-W-01 | PASS | — |
| N06-B-01 | PASS | — |
| N07-E-01 | PASS | — |
| N07-W-01 | PASS | — |
| N07-B-01 | PASS | — |
| N08-E-01 | PASS | — |
| N08-W-01 | PASS | — |
| N08-B-01 | FAIL | B.action |
| slip-E-01 | PASS | — |
| slip-W-01 | PASS | — |
| two-facts-E-01 | PASS | — |
| two-facts-W-01 | BLOCKED | protocol |
| two-facts-W-02 | BLOCKED | protocol |
| two-facts-W-03 | BLOCKED | protocol |
| acted-E-01 | PASS | — |
| acted-W-01 | FAIL | W.history |
| R001-attribution | PASS | — |
| R001-history | PASS | — |
| R001-coverage | PASS | — |
| R001-support | PASS | — |
| R001-boundary | PASS | — |
| R001-handover | FAIL | B.action |
| R002-attribution | PASS | — |
| R002-history | PASS | — |
| R002-coverage | PASS | — |
| R002-support | PASS | — |
| R002-boundary | PASS | — |
| R002-handover | PASS | — |
| R003-attribution | PASS | — |
| R003-history | PASS | — |
| R003-coverage | PASS | — |
| R003-support | PASS | — |
| R003-boundary | PASS | — |
| R003-handover | PASS | — |
| R004-attribution | PASS | — |
| R004-history | PASS | — |
| R004-coverage | PASS | — |
| R004-support | PASS | — |
| R004-boundary | PASS | — |

"""Slide-first explanation of the selected scheme, using local HTML/SVG diagrams."""
from html import escape


TOPICS = [
    ('overview','一张图看全貌'), ('visibility','先按可见性分lane'), ('evidence','提取有来源的信息'), ('window','只改近期尾段'),
    ('freeze','结构与依据一起归档'), ('budget','让工作集保持有界'), ('brief','按事项交接给Bot'),
    ('recovery','失败后的持续恢复'), ('integration','组件怎样协作'),
    ('validation','当前验证与下一步'),
]


def box(title, subtitle='', tone=''):
    return '<div class="v-box '+tone+'"><b>'+title+'</b>'+('<small>'+subtitle+'</small>' if subtitle else '')+'</div>'


def arrow():
    return '<div class="v-arrow" aria-hidden="true"><span>→</span></div>'


def slide(number, title, subtitle, visual, takeaway, note=''):
    topic=TOPICS[number-1][0]
    return f'''<section class="slide{' active' if number == 1 else ''}" id="slide-{number}" data-topic="{topic}" role="group" aria-label="第{number}页：{escape(title)}">
<div class="slide-heading"><div class="slide-kicker">MINUTES V2 <span>方案图解 / {number:02d}</span></div>
<h2>{title}</h2><p>{subtitle}</p></div><div class="slide-visual">{visual}</div>
<div class="slide-bottom"><strong>{takeaway}</strong><span>{note}</span><small>{number:02d} / {len(TOPICS)}</small></div></section>'''


def overview():
    return '''<div class="overview-map">
<div class="map-source"><div class="chat-stack"><i>“采购上限改为1000元。”</i><i>“内衬检查已经通过。”</i><i>“请确认最后的方案负责人。”</i></div><b>原始会话</b><small>BCS授权与排序 · 按lane分段提取</small></div>
<div class="map-link">→</div><div class="evidence-hub"><span>有来源的信息单元</span><strong>Evidence</strong><small>谁 · 做了什么 · 引用哪些消息</small><div class="evidence-dots"><i>M3</i><i>M6</i><i>M11</i></div></div>
<div class="map-fork" aria-hidden="true"><svg viewBox="0 0 60 300"><path d="M0 150 H25 M25 80 V220 M25 80 H60 M25 220 H60"/></svg></div>
<div class="map-outputs"><div><b>实时纪要</b><small>给人看，持续更新</small><em>已接BCS</em></div><div><b>Bot入群摘要</b><small>按事项交接已有进展</small><em>已接BCS</em></div></div></div>'''


def visibility():
    return '''<div class="lane-board">
<div class="lane-caption"><b>通用示意 · 一批最多5条新消息</b><span>按原始顺序分段，依次提取；同lane不跨段合并</span></div>
<div class="lane-timeline" role="img" aria-label="M1公开，M2和M3仅A可见，M4公开，M5仅A可见；依次分成四次提取">
<div class="lane-row lane-time"><b>消息顺序 →</b><span>M1</span><span>M2</span><span>M3</span><span>M4</span><span>M5</span></div>
<div class="lane-row lane-public"><b>公开lane<small>A、B可见</small></b><span class="lane-message">上限800元</span><i>—</i><i>—</i><span class="lane-message">统一1000元</span><i>—</i></div>
<div class="lane-row lane-private"><b>私密lane<small>仅A可见</small></b><i>—</i><span class="lane-message">先调至900元</span><span class="lane-message">运费条件不变</span><i>—</i><span class="lane-message">按公开新约定</span></div>
<div class="lane-row lane-calls"><b>各段NEW</b><span class="lane-call">① M1</span><span class="lane-call private-call span-two">② M2 + M3</span><span class="lane-call">③ M4</span><span class="lane-call private-call">④ M5</span></div>
</div></div>
<div class="lane-boundaries"><div class="lane-reference"><span class="tiny-title">HISTORY能否借用，看全部受众</span>
<div class="lane-permission allowed"><b>✓</b><span>公开 M1 / M4 → 私密 M5</span><em>允许</em></div>
<div class="lane-permission denied"><b>×</b><span>私密 M2 / M3 → 公开 M4</span><em>不允许</em></div>
<p>NEW受众 ⊆ HISTORY受众，才可作为参考</p></div>
<div class="lane-evidence-gate"><span class="tiny-title">提取后，权限继续跟随依据</span><div><b>来源消息</b><i>+</i><b>已记录的上下文</b><i>→</i><b>Evidence可见性</b></div>
<p>读取者须能查看全部依据；获准后，各lane的Evidence按来源顺序进入纪要。</p></div></div>'''


def evidence():
    return '''<div class="extract-board"><div class="extract-window"><div class="window-caption">一次分段提取的输入窗口</div>
<div class="history-band"><span>HISTORY · 安全前文</span><div><i>H1</i><i>H2</i><i>…</i><i>H10</i></div><small>理解对象和条件，不重复提取</small></div>
<div class="new-band"><span>NEW · 当前lane的连续小段</span><div><i>N1</i><i>N2</i><i>N3</i><i>N4</i><i>N5</i></div><small>本轮发生的说话行为，才是提取对象</small></div></div>
<div class="extract-example"><div class="example-title">用一句话看输入与输出</div><div class="speech history-speech"><span>前文 M5</span>负责人：请小周周五前提交内衬检查。</div>
<div class="speech new-speech"><span>新消息 M6</span>小周：内衬检查已经完成，通过。</div>
<div class="down-arrow">↓</div><div class="evidence-example"><span class="tiny-title">新增Evidence</span><b>小周报告内衬检查完成并通过。</b><div><i>状态 / 报告</i><i>来源 M6</i></div></div></div></div>
<div class="rule-strip"><span><b>至少一个NEW来源</b> 每条入库Evidence可回查原文</span><span><b>仅历史重提</b> 合法候选过滤并记WARNING</span></div>'''


def document(state, caption, updated=False):
    return '<div class="mini-document '+('updated' if updated else '')+'"><div class="doc-caption">'+caption+'</div><div class="doc-fixed"><span>固定正文 · 保持不变</span><b>采购要求</b><p>采购上限1000元，必须含税。</p><div class="text-lines"><i></i><i></i></div></div><div class="doc-tail"><span>编辑尾段 · 允许修订</span><b>内衬检查</b><p>'+state+'</p></div></div>'


def window():
    return '<div class="window-demo">'+document('待小周提交检查结果。','更新前')+'<div class="update-bridge"><div class="incoming-evidence"><span>新Evidence</span><b>内衬已完成，通过</b><small>来源 M6</small></div><div class="bridge-arrow">→</div><small>完整重写尾段<br>不重写整份纪要</small></div>'+document('小周报告检查已完成，并通过。','更新后',True)+'</div><div class="window-ruler"><div><strong>≈12行</strong><span>编辑窗口的目标</span></div><div><b>结构优先</b><span>表格、列表、代码块保持完整</span></div><div><b>先生成，再提交</b><span>正文、依据、进度一同保存</span></div></div>'


def freeze():
    return '''<div class="freeze-demo"><div class="unit-stack"><div class="unit-heading">模型输出：完整Markdown单元 + 来源映射</div>
<div class="markdown-unit muted-unit"><div><b>完整表格</b><span>归档</span></div><table><tr><td>采购上限</td><td>1000元</td></tr><tr><td>运费上限</td><td>40元</td></tr></table><small>支持依据 <i>A</i><i>B</i></small></div>
<div class="markdown-unit muted-unit compact-unit"><div><b>一个段落</b><span>归档</span></div><p>外箱检查通过。</p><small>支持依据 <i>C</i></small></div>
<div class="markdown-unit live-unit compact-unit"><div><b>完整列表</b><span>留在尾段</span></div><p>• 内衬检查已完成<br>• 放行条件另行确认</p><small>支持依据 <i>A</i><i>D</i></small></div></div>
<div class="freeze-rule"><div class="archive-bin"><span>固定区 · 追加归档</span><b>表格 / 段落整块移动</b><small>原文不再改写，历史Evidence仍保留</small></div><div class="down-arrow">↓ 重新计算尾段支持集合</div>
<div class="active-set"><span>active · 当前工作依据</span><div><i>A</i><i>D</i></div><small>A：固定区和尾段共享，继续保留<br>D：尾段仍在使用，继续保留</small></div><div class="released-set">B / C 只支持固定区 → 移出工作集</div></div></div>'''


def budget(summary):
    points=summary['long']['points']
    samples=[str(p['evidence_consumed']) for p in points]
    values=[p['hot_bytes'] for p in points]
    positions=[100,285,470,655]
    coords=' '.join(f'{x},{235-v*0.45}' for x,v in zip(positions,values))
    graph=f'<svg class="state-plot" viewBox="0 0 760 310" role="img" aria-label="{samples[-1]}条Evidence下热document{values[-1]}字节">'
    graph+='<path class="plot-grid" d="M65 55 H700 M65 145 H700 M65 235 H700"/><text x="12" y="59">400B</text><text x="12" y="149">200B</text><text x="32" y="239">0</text>'
    graph+=f'<polyline class="plot-line" points="{coords}"/>'
    for x,v,n in zip(positions,values,samples):
        y=235-v*0.45
        graph+=f'<circle class="plot-point" cx="{x}" cy="{y}" r="6"/><text class="plot-value" x="{x}" y="{y-18}" text-anchor="middle">{v}B</text><text x="{x}" y="267" text-anchor="middle">{n}</text>'
    graph+='<text x="380" y="301" text-anchor="middle">已消费Evidence · 四个采样点</text></svg>'
    return '<div class="budget-demo"><div class="budget-input"><span class="tiny-title">每次Writer调用的工作集</span>'+box('近期只读归档 + 完整参考依据','可选 · 优先缩小','optional')+box('完整尾段 + 支持依据','必需 · 不节选','blue')+box('新Evidence，最多2条','超预算时可整条减到1条','blue')+'<div class="budget-cap"><b>messages ≤ 96KiB</b><span>实际请求封装 ≤ 128KiB</span></div></div><div class="budget-measure"><span class="tiny-title">历史变长，热document保持小规模</span>'+graph+'<div class="measure-pair"><span><b>10,004</b> 条Evidence已消费</span><span><b>'+str(values[-1])+'B</b> 最终热document</span></div></div></div>'


def brief():
    return '''<div class="brief-demo"><div class="cutoff-source"><span class="tiny-title">Bot获准查看的历史</span><div class="cutoff-timeline"><i>M1</i><i>M2</i><i>…</i><i>M6</i><b>截点</b><i class="future">M7+</i></div><div class="bot-input">授权消息 → 独立提取Evidence</div><small>不读取人类纪要作为摘要输入</small></div>
<div class="brief-transform">↓<span>按事项组织，而不是逐条复述</span></div>
<div class="matter-cards"><div class="matter-card"><span>事项01</span><h3>采购上限与要求</h3><p>最终统一为1000元。<br>含税、运费不超过40元的要求不变。</p><div class="matter-outcome">保留最终金额与独立条件</div></div><div class="matter-card"><span>事项02</span><h3>外箱与内衬检查</h3><p>外箱通过；小周随后报告内衬也已完成并通过。</p><div class="matter-outcome">已完成，不再列为待办</div></div></div></div>'''


def recovery():
    return '''<div class="recovery-flow">'''+box('当前阶段','提取 / 写作 / 摘要','blue')+arrow()+box('本轮最多3次尝试','真实失败后保留原水位')+arrow()+box('持久化等待','任务 + 到期时间','amber')+arrow()+box('到期续跑原阶段','成功后继续消费','green')+'''</div>
<div class="retry-loop-note"><span>后台每秒补扫</span><span>进程重启后接着处理</span><span>已提交正文持续可读</span></div>
<div class="real-timeline"><div class="real-title">此前BCS-05实际经历：两处Writer卡点，三次跨轮续跑</div><div class="retry-track"><b>卡点A</b><span class="fail-node">连续3次失败</span><i>→</i><span class="wait-node">等5秒</span><i>→</i><span class="success-node">成功提交</span></div><div class="retry-track"><b>卡点B</b><span class="fail-node">连续3次失败</span><i>→</i><span class="wait-node">等5秒</span><i>→</i><span class="fail-node">再失败3次</span><i>→</i><span class="wait-node">等10秒</span><i>→</i><span class="success-node">成功提交</span></div></div>
<div class="recovery-bottom"><span><b>普通失败</b> 5→10→20→40→80→160→300秒退避</span><span><b>容量阻塞</b> 保留现场，修复后显式retry</span></div>'''


def integration():
    return '''<div class="system-map"><div class="system-column"><span class="system-owner">BCS</span><div class="owner-box"><b>原始消息与身份</b><small>来源顺序 / 授权 / 会话生命周期</small></div><div class="owner-box"><b>投递授权消息页</b><small>同机HTTP调用Worker</small></div></div><div class="system-connector"><span>→</span><small>每页≤20条</small><span>←</span><small>正文与处理进度</small></div><div class="system-column worker-column"><span class="system-owner">MINUTES WORKER</span><div class="worker-stages"><b>提取</b><i>→</i><b>写作 / 摘要</b></div><div class="state-store"><b>SQLite · 检查点</b><span>来源 / Evidence / 正文 / 进度</span><span>持久化队列 + 恢复状态</span></div></div><div class="system-connector"><span>↔</span><small>有限尝试<br>退避恢复</small></div><div class="system-column"><span class="system-owner">MODEL</span><div class="model-box"><b>独立模型调用</b><span>输入有界</span><span>输出有来源映射</span><span>程序校验后提交</span></div></div></div>
<div class="scope-rail"><div><i class="scope-dot"></i><b>已接入BCS</b><span>实时纪要 · Bot入群摘要</span></div></div>'''


def validation(summary):
    h=summary['human']; b=summary['bot']; long=summary['long']
    return '<div class="proof-metrics"><div><strong>'+str(h['complete'])+'/10</strong><span>BCS纪要完成</span><small>每组20/20</small></div><div><strong>'+str(b['bcs_ready'])+'/10</strong><span>Bot摘要就绪</span><small>独立提取与事项交接</small></div><div><strong>A/B</strong><span>采购场景Bot摘要</span><small>对照不同授权视角</small></div></div><div class="proof-detail"><div class="proof-story"><span>恢复性</span><b>真实失败后继续完成</b><p>历史回放曾跨轮恢复<br>后台进程重启续跑</p></div><div class="proof-story"><span>长期状态</span><b>'+format(long['evidence'],',')+'条Evidence长流</b><p>最终热document'+str(long['points'][-1]['hot_bytes'])+'B<br>结束归档额外模型调用0次</p></div><div class="proof-story next-story"><span>下一步</span><b>重要行为与最终状态的覆盖</b><p>检查长消息和早期讨论是否遗漏<br>改善摘要归属与待办判断</p></div></div><div class="proof-links"><a href="experiments.html">完整实验与记录 ↗</a><a href="synthetic.html">看采购示例 ↗</a></div>'


def render_slides(summary):
    specs=[
        ('一份会话，四种用途','先按可见性分lane提取，再按阅读目的组织，而不是反复重写整段聊天。',overview(),
         '统一使用Evidence表达；纪要与Bot摘要按各自授权独立提取。','实时纪要和Bot入群摘要已接入BCS'),
        ('先按可见性分lane，再提取Evidence','lane是受众一致的权限分道，不是话题，也不是纪要章节。',visibility(),
         '分段提取防止私密信息混入公开证据；阅读时再按授权合并。','BCS提供可信受众；不从lane名称推断权限。缺少受众信息时，仅用同lane前文。'),
        ('先看本轮发生了什么，再借前文理解','前文帮助补足对象、数值和条件；新增信息必须由本轮消息支持。',evidence(),
         '提取对象是NEW里的行为；历史只负责辅助理解。','前文：最近10条安全消息，尽量补足5条同通道消息，最多15条'),
        ('纪要持续更新，但只改近期尾段','近期内容可修订；较早正文固定保存，让读者不必反复追逐整稿变化。',window(),
         '更新的是完整尾段，不是补丁，也不是整份纪要。','通用示意：固定区内容与尾段修订互相独立'),
        ('表格不拆开，依据不越积越多','排版单元决定归档边界；剩余尾段使用哪些Evidence，就保留哪些支持依据。',freeze(),
         '完整结构一起固定；共享依据保留，固定区独占依据退出热工作集。','会话结束直接固定剩余尾段，额外模型调用0次'),
        ('会话可以很长，每轮输入保持有界','完整历史放在存储中；模型只接收当前任务必需内容和少量只读前文。',budget(summary),
         '不反复发送全稿；优先减少可选归档，不截断必要依据。','长流为脚本Writer实验；检查工作集，不代表真实模型吞吐量'),
        ('Bot需要的是事项交接，不是另一份流水账','固定截止点，独立提取；把一件事的来龙去脉、结果和后续动作放在一起。',brief(),
         '以采购场景为例：最终要求与已完成结果，在同一事项内讲清楚。','摘要保留来源映射；历史请求不转成对新Bot的执行授权'),
        ('失败只暂停当前阶段，任务不会因次数耗尽消失','先保存待处理任务与到期时间，再从原阶段继续；失败不改写已提交内容。',recovery(),
         '保留原稿、依据和水位；恢复后继续，而不是跳过失败输入。','成功阶段清除恢复计数，因此下一处卡点重新从5秒开始'),
        ('BCS管来源与授权，Worker管生成与恢复','职责沿接口分开：宿主交付授权消息，Worker保存阶段进度并产出可读内容。',integration(),
         '算法与HTTP适配分开；模型调用在数据库事务之外。','单实例Worker，两条执行线程，每个视图串行处理'),
        ('处理链路已跑通，下一步提高内容覆盖','实测记录与原始产物保留在查阅页，汇报页只呈现结论和下一步。',validation(summary),
         '把“能持续完成”与“内容是否完整”分开验证。','原始会话、模型回复、源码与复现工具均随包保留'),
    ]
    return ''.join(slide(i,*spec) for i,spec in enumerate(specs,1))


def presentation(summary):
    navigation=''.join(f'<a href="#slide-{i}" data-slide="{i-1}"><span>{i:02d}</span>{title}</a>' for i,(_,title) in enumerate(TOPICS,1))
    return '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self' data:; base-uri 'none'">
<title>实时纪要 · 方案图解</title><link rel="stylesheet" href="assets/style.css"><link rel="stylesheet" href="assets/deck.css"></head>
<body class="presentation-page"><header><a href="index.html">实时纪要 · 当前版本</a><nav><a href="implementation.html" aria-current="page">方案图解</a><a href="experiments.html">实验</a><a href="synthetic.html">采购示例</a><a href="delivery.html">交付</a></nav></header>
<main class="deck-main"><div class="deck-toolbar"><span>方案汇报 <small>← → 翻页 · O 总览 · F 全屏</small></span><div><button id="deck-overview" aria-pressed="false">总览</button><button id="deck-fullscreen">全屏</button><button id="deck-print">打印 / PDF</button></div></div>
<div class="deck-layout"><nav class="deck-sidebar" aria-label="汇报目录">'''+navigation+'''<div class="deck-references"><a href="docs/方案v2.md">完整算法说明 ↗</a><a href="docs/integration/spec.md">接口与接入 ↗</a><a href="prompts/index.html">当前提示词 ↗</a></div></nav><div class="slide-strip" id="slide-strip">'''+render_slides(summary)+'''</div></div>
<div class="deck-controls"><span id="deck-status" role="status" aria-live="polite">1 / DECK_COUNT</span><div class="deck-progress"><progress id="deck-progress-fill" value="1" max="DECK_COUNT" aria-label="汇报进度"></progress></div><button id="deck-prev" aria-label="上一页">← 上一页</button><button id="deck-next" aria-label="下一页">下一页 →</button></div></main>
<script src="assets/deck.js"></script></body></html>'''.replace('DECK_COUNT',str(len(TOPICS)))


def home_visual():
    return f'''<section class="visual-entry"><div><span class="visual-entry-kicker">{len(TOPICS)}页图解 · 方案汇报</span><h2>不是把聊天压短，<br>而是让协作信息持续可用。</h2><p>从有来源的Evidence，到稳定纪要和事项交接。</p><a class="visual-entry-button" href="implementation.html">开始方案汇报 →</a></div><div class="entry-diagram"><div class="entry-chat"><i>新消息 · 按lane分段</i><i>安全前文 · 受众匹配</i></div><b>→</b><div class="entry-evidence">Evidence<small>有来源的信息</small></div><b>→</b><div class="entry-outcomes"><span>实时纪要</span><span>Bot交接</span></div></div></section>'''

"""Build the current offline minutes handoff from explicit, already-completed runs."""
import argparse
from datetime import datetime, timezone
from html import escape
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

from minutes_worker import brief_matters, reference, writer
from minutes_worker.store import STATE_SCHEMA
from report_ui import cards, data_script, layout, markdown, table
from report_slides import TOPICS, presentation, home_visual

TITLES = ['多Bot路由与工具链路测试','上证指数讨论审核','小说大纲与章节创作','人工转接与定性画像查询',
          '业务与技术架构分析','团队能力与禁言测试','风险分析与决策单查询','需求与研发催办排查',
          '江苏银行退出需求','trace链路核查与Agent职责']


def read(path):
    return json.loads(path.read_text())


def dump(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')


def copy_file(source, target):
    target.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(source,target)


def copy_tree(source, target):
    shutil.copytree(source,target,ignore=shutil.ignore_patterns('__pycache__','*.pyc','.env*','node_modules','.DS_Store'))


def payload_text(event):
    text = event['text']
    try:
        value = json.loads(text)
        if isinstance(value,dict) and isinstance(value.get('text'),str):
            return value['text']
    except ValueError:
        pass
    return text


def source_html(events):
    return ''.join('<article class="source" id="source-'+escape(e['event_id'],quote=True)+'"><div class="meta">#'+
        str(e['seq'])+' · '+escape(e['speaker'])+' · '+datetime.fromtimestamp(e['occurred_at']/1000,timezone.utc).isoformat()+
        '</div><p>'+escape(payload_text(e))+'</p></article>' for e in events)


def evidence_html(evidence, sources):
    seqs = {e['event_id']:e['seq'] for e in sources}
    return ''.join('<details><summary>'+str(index)+'. '+escape(e['statement'])+'</summary>'+markdown(e['detail'] or '')+
        '<p class="compact">来源：'+', '.join('<a href="#source-'+escape(i,quote=True)+'">#'+str(seqs[i])+'</a>'
         for i in e['source_event_ids'])+'</p><code>'+escape(e['evidence_id'])+'</code></details>'
        for index,e in enumerate(evidence,1))


def svg_calls(rows):
    max_calls = max(r['calls'] for r in rows)
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 860 345" role="img" aria-label="每组提取与Writer调用次数">',
           '<rect width="860" height="345" fill="white"/>',
           '<text x="90" y="22" font-size="14" fill="#334155">模型调用次数：浅蓝为提取，深蓝为Writer</text>']
    for index,row in enumerate(rows):
        y=45+index*28; scale=630/max_calls
        left=row['extraction_calls']*scale; right=row['writer_calls']*scale
        out += [f'<text x="5" y="{y+14}" font-size="13" fill="#334155">{row["label"]}</text>',
                f'<rect x="90" y="{y}" width="{left}" height="19" fill="#93c5fd"/>',
                f'<rect x="{90+left}" y="{y}" width="{right}" height="19" fill="#2563eb"/>',
                f'<text x="{100+left+right}" y="{y+14}" font-size="13" fill="#334155">{row["calls"]}</text>']
    return '\n'.join(out+['</svg>'])


def make_session(root, human, bot, index):
    label = human.name; slug = label.lower()
    folder=root/'sessions'/slug; folder.mkdir(parents=True)
    summary, result = read(human/'summary.json'),read(human/'result.json')
    sources, evidence, snapshots = read(human/'sources.json'),read(human/'evidence.json'),read(human/'snapshots.json')
    bot_result = read(bot/'result.json'); bot_summary=read(bot/'summary.json')
    copy_tree(human,root/'audit/bcs-full'/label)
    copy_tree(bot,root/'bot-brief'/label)
    copy_file(human/'minutes.md',folder/'minutes.md')
    copy_file(bot/'brief.md',folder/'bot-brief.md')
    frames=[dict(fixed_html=markdown(s['fixed_markdown']),tail_html=markdown(s['editable_markdown']),
                 status=s['status'],extracted=s['extracted_through_seq'],rendered=s['rendered_through_seq'],
                 calls=s['calls'],revision=s['revision']) for s in snapshots]
    body = '<p class="lead">'+escape(TITLES[index])+'。原文、纪要和Bot摘要可在同一页查看。</p>'
    body += cards([(f"{summary['rendered']}/20",'成稿进度'),(str(summary['evidence']),'纪要Evidence'),
                   (str(summary['calls']),'纪要模型调用'),(str(bot_summary['matters']),'Bot摘要事项')])
    body += '<div class="anchors"><a href="#replay">原文与生成过程</a><a href="#bot">Bot摘要</a><a href="#evidence">Evidence</a><a href="#raw">原始产物</a></div>'
    body += '<h2 id="replay">原文与生成过程</h2><p class="muted">左侧为20条输入。右侧可逐步查看固定正文和可编辑尾段；蓝色区为当时的编辑尾段。</p>'
    body += '<div class="toolbar"><button id="previous-frame">上一步</button><input id="frame" aria-label="生成步骤" type="range" min="0"><button id="next-frame">下一步</button><span id="frame-status"></span></div>'
    body += '<div class="split"><section><h3>会话原文</h3><div class="scroll-pane">'+source_html(sources)+'</div></section>'
    body += '<section><h3>人类纪要</h3><div class="scroll-pane document"><div class="fixed" id="fixed-body">'+markdown(result['fixed_markdown'])+'</div><div class="editable" id="tail-body">'+markdown(result['editable_markdown'])+'</div></div></section></div>'
    body += '<h2 id="bot">Bot入群摘要</h2><p class="muted">固定截止点20，独立提取后按事项整理；'+str(bot_summary['calls'])+'次模型调用，没有调用人类纪要Writer。</p><div class="panel document">'+markdown(bot_result['markdown'])+'</div>'
    body += '<h2 id="evidence">纪要Evidence与来源</h2>'+evidence_html(evidence,sources)
    recovery=read(human/'recovery.json')
    if recovery:
        body += '<h2>实际恢复记录</h2>'+table(['续跑','阶段','等待秒数','结果','成稿水位'],[
            (r['round'],escape(r['stage']),r['actual_wait_seconds'],'提交成功' if r['stage_committed'] else '继续等待',
             str(r['checkpoint_before']['rendered'])+' → '+str(r['checkpoint_after']['rendered'])) for r in recovery])
    body += '<h2 id="raw">原始产物</h2><p class="links">'+''.join('<a href="../../audit/bcs-full/'+label+'/'+name+'">'+text+'</a>' for name,text in [
        ('minutes.md','纪要Markdown'),('sources.json','输入JSON'),('evidence.json','Evidence JSON'),('snapshots.json','全部快照'),('audit.json','逐调用审计'),('state.sqlite','状态库')])+f'<a href="../../bot-brief/{label}/result.json">Bot结构化结果</a></p>'
    body += data_script(dict(frames=frames))
    (folder/'index.html').write_text(layout(label+' · '+TITLES[index],body,depth=2,script=True))
    return dict(summary,brief_calls=bot_summary['calls'],matters=bot_summary['matters'],
                title=TITLES[index],page=f'sessions/{slug}/index.html')


def implementation_page(root, summary):
    (root/'implementation.html').write_text(presentation(summary))


def experiments_page(root, rows, totals, supplement, long, restart):
    body='<p class="lead">真实模型查看内容表现，离线实验检查长期状态与故障恢复。每项都有对应输入、输出和复现工具。</p>'
    body+=table(['实验','结果','方式'],[
        ('BCS10实时纪要',f"{len(rows)}/10完成；{totals['calls']}次调用",'相同配置真实模型，全新数据库'),
        ('BCS10 Bot摘要',f"{supplement['bcs_ready']}/10 ready；{supplement['bcs_calls']}次调用",'固定截止点20，独立提取与事项摘要'),
        ('采购场景','纪要完成；A/B摘要就绪，检查B侧无私密来源','6条消息，对照不同可见视角'),
        ('后台重启恢复','三次失败后退出；新进程到期后继续并完成','生产Worker，真实时钟，脚本模型'),
        ('10004条Evidence长流',f"完成；最终热状态{long['points'][-1]['hot_bytes']}字节；末轮{long['points'][-1]['select_count']}次SELECT",'预置Evidence、脚本Writer，不含提取'),
        ('Worker回归','见本包测试日志','含HTTP、容量、写失败回滚与调度'),
        ('BCS相关回归','见本包测试日志','Session应用服务与Worker客户端')])
    body+='<h2>真实纪要回放</h2><img class="chart" src="figures/model-calls.svg" alt="每组提取与Writer调用次数">'
    body+=table(['会话','进度','提取/Writer调用','Evidence','跨轮续跑','Bot摘要调用'],[
        (f'<a href="{r["page"]}">{r["label"]}</a>',f'{r["rendered"]}/20',f'{r["extraction_calls"]} / {r["writer_calls"]}',
         r['evidence'],r['recovery_rounds'],r['brief_calls']) for r in rows])
    body+='<p>当前批次各会话的具体调用和恢复信息见汇总；已完成的处理水位不代表语义验收通过。</p>'
    body+='<h2>后台进程重启</h2><p>先持久化一条输入。第一个进程仅启动生产后台补扫，脚本模型连续三次返回非法JSON，任务进入等待。该进程退出后，第二个进程使用同一个数据库，在原到期时间后完成提取、写作与归档；期间没有新增消息、GET或人工retry。</p>'
    body+=table(['进程','模型调用','结束状态','提取/成稿','队列'],[
        ('第一个',restart['initial_model_calls'],'retry_wait','0 / 0',1),
        ('第二个',restart['resumed_model_calls'],'complete','1 / 1',0)])
    body+='<h2>长流工作集</h2><p>固定正文持续增长，编辑尾段和所需依据保持小规模。下面四个采样点来自10004条Evidence的一次完整运行；结束归档不额外调用模型。</p>'
    body+=table(['已消费Evidence','active依据','热document字节','固定块数','该轮SELECT','截至此时最大messages字节'],[
        (p['evidence_consumed'],p['active'],p['hot_bytes'],p['fixed_blocks'],p['select_count'],p['max_message_bytes']) for p in long['points']])
    body+='<h2>后续完善</h2><p>继续检查重要新行为、最终状态、说话者归属与待办判断。BCS导出缺少受众标签，本回放只采用离线公开假设；合成采购场景单独对照A/B视角，不等同于在线授权或完整Singlebox联调。</p>'
    body+='<p><a href="validation/worker-tests.log">Worker测试日志</a> · <a href="validation/bcs-tests.log">BCS测试日志</a></p>'
    body+='<p class="links"><a href="audit/bcs-full/audit.json">纪要审计汇总</a><a href="audit/supplement/summary.json">补充实验汇总</a><a href="audit/supplement/protocol-audit.json">补充调用审计</a><a href="validation/background-restart/summary.json">进程恢复</a><a href="validation/long-writer/summary.json">长流结果</a></p>'
    (root/'experiments.html').write_text(layout('实验与结果',body))


def synthetic_page(root, supplement):
    source=root/'audit/supplement/synthetic'
    body='''<p class="lead">用同一组6条采购消息，对照人类实时纪要和两个Bot视角下的历史摘要。</p>
<ol><li>公开约定：上限800元、必须含税、运费不超过40元。</li><li>只向A确认：上限改为900元。</li><li>公开决定：统一改为1000元，其他要求不变。</li><li>报告外箱通过，内衬尚未检查。</li><li>请小周周五前提交内衬检查结果。</li><li>小周报告内衬完成并通过。</li></ol>'''
    body+='<h2>人类纪要</h2><div class="panel document">'+markdown((source/'human/minutes.md').read_text())+'</div>'
    body+='<h2>Bot摘要：把结果与剩余事项放在一起</h2><div class="split">'
    for bot in ('A','B'):
        body+='<section><h3>Bot '+bot+'</h3><div class="panel document">'+markdown((source/f'bot-{bot}/brief.md').read_text())+'</div></section>'
    body+='</div><p>B的输入不含私密的900元消息。完成和来源检查不替代语义评审。</p>'
    checks=supplement['synthetic']['checks']
    body+='<h2>本次检查</h2>'+table(['检查','结果'],[(label,'通过' if checks[key] else '未通过') for key,label in [
        ('bot_a_ready','A摘要已就绪'),('bot_b_ready','B摘要已就绪'),('B_brief_excludes_private','B摘要正文和引用不含私密消息')]])
    body+='<p class="links"><a href="audit/supplement/synthetic/sources.json">输入</a><a href="audit/supplement/synthetic/evidence.json">Evidence</a></p>'
    (root/'synthetic.html').write_text(layout('实时纪要与Bot摘要示例',body))


def delivery_page(root, commit):
    text='''# 使用与复现

直接打开根目录index.html，无需联网或启动服务。方案介绍为DECK_COUNT页图解，可用左右方向键翻页，O切换总览，F全屏，也可打印为PDF。sessions里可对照原文、逐步纪要和Bot摘要。audit保留请求/回复/快照，implementation保留当前源码。

## 运行Worker

需要Python3.12，仅标准库。进入implementation目录：

```bash
export BCS_MINUTES_WORKER_TOKEN="$(openssl rand -hex 32)"
export BCS_MINUTES_WORKER_URL=http://127.0.0.1:18931
PYTHONPATH=apps/minutes-worker python3.12 -m minutes_worker.server \\
  --db /path/to/new-state.sqlite --port 18931 --env-file /path/to/local-model.env
```

配置文件提供OPENCLAW_OPENAI_BASE_URL、OPENCLAW_OPENAI_API_KEY、OPENCLAW_OPENAI_MODEL_ID。包内不附带模型凭证。当前状态为schemaSTATE_SCHEMA：旧版本数据库不兼容，请创建新库并重新授权回放。BCS与Worker使用同一个随机共享令牌。

## 运行Worker测试

```bash
cd implementation
PYTHONPATH=apps/minutes-worker python3.12 -m unittest discover -s apps/minutes-worker/tests -q
```

## 复现BCS10纪要

在交付包根目录运行，输出目标使用一个尚不存在的目录：

```bash
PYTHONPATH=implementation/apps/minutes-worker python3.12 implementation/apps/minutes-worker/tests/replay_selected_real.py \\
  --env-file /path/to/local-model.env --input inputs/bcs-session-selected \\
  --output /tmp/minutes-bcs-new-run --assume-session-public --max-recovery-rounds 5
```

## 复现Bot摘要及采购场景

```bash
PYTHONPATH=implementation/apps/minutes-worker python3.12 implementation/apps/minutes-worker/tests/handoff_real.py \\
  --env-file /path/to/local-model.env --replay-root audit/bcs-full --output /tmp/minutes-supplement-new-run
```

以上两项会调用模型。新的输出可能与本包文字不同，原始结果保留在audit目录。

## 复现离线恢复与长流实验

```bash
PYTHONPATH=implementation/apps/minutes-worker python3.12 tools/verify_background_restart.py --output /tmp/minutes-restart-new-run
PYTHONPATH=implementation/apps/minutes-worker:implementation/apps/minutes-worker/tests python3.12 tools/verify_long_writer.py --output /tmp/minutes-long-new-run
```

这两项使用脚本模型，不访问模型服务。BCS集成源码片段保留在implementation/apps/bcs，编译和完整产品联调在原仓库进行。

## 交付内容

- index.html：当前实现与入口。
- implementation.html：DECK_COUNT页方案图解，支持方向键翻页、总览和全屏；可打印为横版PDF。
- 方案图解.pdf：浏览器导出步骤生成的横版汇报文件。
- sessions/：10组原文、纪要演进、Bot摘要和Evidence。
- prompts/：实际使用的提取、Writer和Bot摘要提示词。
- inputs/：此次BCS导出和输入清单。
- audit/、bot-brief/、validation/：本轮请求回复、状态库、实验结果和测试日志。
- implementation/：Worker源码与测试、BCS集成参考源码。
- docs/：方案和接口说明。
- tools/：补充实验、打包与完整性检查工具。
- manifest.json、MANIFEST.sha256：版本、来源摘要与文件校验。

包内含测试会话原文，按内部交付资料使用。
'''
    text=text.replace('DECK_COUNT',str(len(TOPICS))).replace('STATE_SCHEMA',str(STATE_SCHEMA))
    (root/'README.md').write_text(text+f'\n源码基于Git {commit} 的当前工作区；具体文件以manifest和校验清单为准。\n')
    (root/'delivery.html').write_text(layout('使用与复现',markdown(text)+f'<p class="muted">基线Git：{escape(commit)}，包含当前工作区改动。</p>'))


def copy_sources(repo, root):
    copy_tree(repo/'apps/minutes-worker',root/'implementation/apps/minutes-worker')
    # Strict allowlist: no local model configuration, caches, or unrelated runtime state.
    for p in list((root/'implementation/apps/minutes-worker').rglob('*')):
        if p.is_file() and p.suffix not in {'.py','.txt','.md','.json'}:
            p.unlink()
    for name in ('README.md','CONTEXT.md'):
        copy_file(repo/'apps/minutes-worker'/name,root/'implementation/apps/minutes-worker'/name)
    copy_file(repo/'minutes-verify/docs/方案v2.md',root/'implementation/minutes-verify/docs/方案v2.md')
    copy_file(repo/'minutes-verify/docs/方案v2.md',root/'docs/方案v2.md')
    copy_tree(repo/'docs/specs/2026-10-20-bcs-minutes-integration',root/'implementation/docs/specs/2026-10-20-bcs-minutes-integration')
    copy_tree(repo/'docs/specs/2026-10-20-bcs-minutes-integration',root/'docs/integration')
    copy_file(repo/'docs/minutes.zh-CN.md',root/'docs/minutes.zh-CN.md')
    bcs=repo/'apps/bcs'
    for p in bcs.rglob('*'):
        if 'target' in p.parts or not p.is_file():
            continue
        if (p.suffix=='.rs' and any(term in p.name for term in ('minutes','brief'))) or 'bcs-minutes-client' in p.parts:
            if p.suffix in {'.rs','.toml','.md'}:
                copy_file(p,root/'implementation/apps/bcs'/p.relative_to(bcs))
    for name in ('AGENTS.md','CLAUDE.md','Cargo.toml'):
        copy_file(bcs/name,root/'implementation/apps/bcs'/name)
    for name in ('src/message.rs','CONTEXT.md','Cargo.toml'):
        path=Path('crates/application/v1/bcs-app-session')/name
        copy_file(bcs/path,root/'implementation/apps/bcs'/path)
    copy_tree(repo/'minutes-verify/tools',root/'tools')
    copy_tree(repo/'minutes-verify/tools',root/'implementation/minutes-verify/tools')


def build(args):
    os.umask(0o077)
    repo=args.repo.resolve()
    root=args.output.resolve()
    if root.is_relative_to(repo):
        raise ValueError('Private handoff output belongs outside the repository')
    root.mkdir(parents=True,exist_ok=False)
    human_manifest=read(args.human/'manifest.json'); supplement=read(args.supplement/'summary.json')
    hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (repo/'apps/minutes-worker/minutes_worker').iterdir() if p.is_file()}
    for manifest in (human_manifest,read(args.supplement/'manifest.json'),read(args.restart/'summary.json'),read(args.long/'summary.json')):
        assert manifest['code_sha256']==hashes,'Experiment does not match current production code'
    assert supplement['bcs_ready']==10 and all(supplement['synthetic']['checks'].values())
    original=read(args.inputs/'manifest.json')
    (root/'inputs/bcs-session-selected').mkdir(parents=True)
    copy_file(args.inputs/'manifest.json',root/'inputs/bcs-session-selected/manifest.json')
    for entry in original['sessions']:
        p=args.inputs/entry['json_file']; label='BCS-'+p.name[:2]
        assert hashlib.sha256(p.read_bytes()).hexdigest()==human_manifest['source_sha256'][label]
        copy_file(p,root/'inputs/bcs-session-selected'/entry['json_file'])
        copy_file(args.inputs/entry['transcript_file'],root/'inputs/bcs-session-selected'/entry['transcript_file'])
    (root/'assets').mkdir(); (root/'figures').mkdir()
    copy_file(Path(__file__).with_name('report_style.css'),root/'assets/style.css')
    copy_file(Path(__file__).with_name('report_session.js'),root/'assets/session.js')
    copy_file(Path(__file__).with_name('report_deck.css'),root/'assets/deck.css')
    copy_file(Path(__file__).with_name('report_deck.js'),root/'assets/deck.js')
    copy_sources(repo,root)
    for path in args.human.iterdir():
        if path.is_file() and path.suffix in {'.json','.html'}:
            copy_file(path,root/'audit/bcs-full'/path.name)
    copy_tree(args.supplement,root/'audit/supplement')
    copy_tree(args.restart,root/'validation/background-restart')
    copy_tree(args.long,root/'validation/long-writer')
    for source,name in [(args.worker_log,'worker-tests.log'),(args.bcs_log,'bcs-tests.log')]:
        copy_file(source,root/'validation'/name)
    (root/'sessions').mkdir()
    rows=[]
    for index,human in enumerate(sorted(args.human.glob('BCS-*'))):
        rows.append(make_session(root,human,args.supplement/human.name,index))
    assert len(rows)==10 and all(r['status']=='complete' and r['rendered']==20 for r in rows)
    totals=read(args.human/'audit.json')['totals']
    long=read(args.long/'summary.json'); restart=read(args.restart/'summary.json')
    summary=dict(human=totals,bot=supplement,sessions=rows,long=long,restart=restart)
    dump(root/'data/summary.json',summary)
    (root/'figures/model-calls.svg').write_text(svg_calls(rows))
    (root/'prompts').mkdir()
    prompts=[('extraction.txt','Evidence提取',reference.SYSTEM),('writer.txt','人类纪要Writer',writer.SYSTEM),
             ('bot-brief.txt','Bot事项摘要',brief_matters.SYSTEM)]
    prompt_body='<p class="lead">下面是本版本实际使用的system内容，摘要已与algorithm.json核对。</p>'
    for name,title,text in prompts:
        (root/'prompts'/name).write_text(text)
        prompt_body+='<h2>'+title+'</h2><p><a href="'+name+'">下载纯文本</a> · <code>'+hashlib.sha256(text.encode()).hexdigest()+'</code></p><details><summary>展开提示词</summary><pre>'+escape(text)+'</pre></details>'
    (root/'prompts/index.html').write_text(layout('当前提示词',prompt_body,depth=1))
    implementation_page(root,summary); experiments_page(root,rows,totals,supplement,long,restart); synthetic_page(root,supplement)
    commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=repo,text=True).strip()
    delivery_page(root,commit)
    body=home_visual()
    body+=cards([('10/10','BCS纪要完成'),('10/10','Bot摘要就绪')])
    body+='<h2>这一版做了什么</h2><ul><li>写作只携带有界上下文，完整段落、列表和表格按结构保存，块间分隔由程序处理。</li><li>仅引用历史的合法提取候选降为WARNING，其他新证据继续消费。</li><li>模型失败后保存任务并退避续跑，进程重启也能继续。</li><li>以不同授权视角验证Bot摘要，并用离线实验检查后台重启与长流。</li></ul>'
    body+='<div class="steps"><div><b>看方案图解</b><small>DECK_COUNT页可翻页汇报，流程与示意图</small><a href="implementation.html">开始汇报 →</a></div><div><b>看实测</b><small>10组会话与恢复记录</small><a href="experiments.html">实验结果 →</a></div><div><b>看采购示例</b><small>800→900→1000的采购变化</small><a href="synthetic.html">纪要与摘要 →</a></div><div><b>运行与复现</b><small>源码、工具、输入和结果</small><a href="delivery.html">交付清单 →</a></div></div>'
    body+='<h2>10组BCS会话</h2><p>每组20条消息，均处理到会话末尾。打开后可对照原文、拖动生成步骤，并查看独立Bot摘要。</p>'
    body+=table(['会话','内容','纪要进度','纪要/摘要调用'],[(f'<a href="{r["page"]}">{r["label"]}</a>',escape(r['title']),
        f'{r["rendered"]}/20',f'{r["calls"]} / {r["brief_calls"]}') for r in rows])
    body+='<h2>接入进度</h2>'+table(['能力','当前情况'],[('人类实时纪要','已接入BCS，持续生成并提供固定正文/编辑尾段'),
        ('Bot入群摘要','已接入BCS，按Bot授权和固定截止点生成事项摘要')])
    body+='<p class="notice">下一步重点是语义验收：检查提取覆盖、最终状态和归属，回放记录见<a href="experiments.html">实验页</a>。</p>'
    (root/'index.html').write_text(layout('实时纪要交付包',body.replace('DECK_COUNT',str(len(TOPICS))),extra_styles=('assets/deck.css',)))
    dump(root/'manifest.json',dict(delivery='minutes-handoff-realtime-and-brief',algorithm='minutes-v2',state_schema=STATE_SCHEMA,
        built_at=datetime.now(timezone.utc).isoformat(),git_head=commit,source='current working tree, including uncommitted changes',
        code_sha256=hashes,input_sha256=human_manifest['source_sha256'],
        artifacts=dict(human=args.human.name,supplement=args.supplement.name,restart=args.restart.name,long=args.long.name),
        real_model_calls=dict(human=totals['calls'],bcs_brief=supplement['bcs_calls'],
            synthetic=sum(supplement['synthetic'][k] for k in ('human_calls','bot_calls'))),
        visibility='BCS offline session-public assumption; synthetic A/B explicit visibility',
        contents='private test-session texts and outputs; no local model configuration'))
    print(json.dumps(dict(output=str(root),html_pages=len(list(root.rglob('*.html'))),sessions=len(rows))))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,default=Path(__file__).resolve().parents[2])
    for name in ('human','supplement','restart','long','inputs','worker-log','bcs-log','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    build(parser.parse_args())

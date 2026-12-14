"""Dependency-free, escaped local report rendering. Never loads remote page assets."""
from html import escape
import json
import re


def inline(text):
    text = escape(text)
    text = re.sub(r'`([^`]+)`',r'<code>\1</code>',text)
    text = re.sub(r'\*\*([^*]+)\*\*',r'<strong>\1</strong>',text)
    return text


def markdown(text):
    lines = text.splitlines(); result = []; index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1; continue
        if re.match(r'^\s*(```|~~~)',line):
            marker = line.strip()[:3]; index += 1; block = []
            while index < len(lines) and not lines[index].strip().startswith(marker):
                block.append(lines[index]); index += 1
            result.append('<pre>'+escape('\n'.join(block))+'</pre>'); index += 1; continue
        heading = re.match(r'^(#{1,6})\s+(.+)',line)
        if heading:
            level = len(heading[1]); result.append(f'<h{level}>'+inline(heading[2])+f'</h{level}>')
            index += 1; continue
        if index+1 < len(lines) and re.fullmatch(r'[| :\-]+',lines[index+1]) and '|' in line:
            cells = lambda row:[inline(c.strip()) for c in row.strip().strip('|').split('|')]
            result.append('<div class="table-scroll"><table><thead><tr>'+''.join('<th>'+c+'</th>' for c in cells(line))+'</tr></thead><tbody>')
            index += 2
            while index < len(lines) and '|' in lines[index] and lines[index].strip():
                result.append('<tr>'+''.join('<td>'+c+'</td>' for c in cells(lines[index]))+'</tr>'); index += 1
            result.append('</tbody></table></div>'); continue
        if re.fullmatch(r'\s*[-*_]{3,}\s*',line):
            result.append('<hr>'); index += 1; continue
        item = re.match(r'^\s*(?:[-*+] |\d+[.)] )(.+)',line)
        if item:
            result.append('<ul>')
            while index < len(lines):
                item = re.match(r'^\s*(?:[-*+] |\d+[.)] )(.+)',lines[index])
                if not item: break
                result.append('<li>'+inline(item[1])+'</li>'); index += 1
            result.append('</ul>'); continue
        if line.startswith('>'):
            block = []
            while index < len(lines) and lines[index].startswith('>'):
                block.append(lines[index].lstrip('> ')); index += 1
            result.append('<blockquote>'+inline('\n'.join(block))+'</blockquote>'); continue
        result.append('<p>'+inline(line)+'</p>'); index += 1
    return '\n'.join(result)


def data_script(value):
    # Escaping prevents source text from closing the inert data element.
    return '<script type="application/json" id="report-data">'+json.dumps(value,ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')+'</script>'


def layout(title, body, depth=0, script=False, extra_styles=()):
    prefix = '../'*depth
    styles = ''.join('<link rel="stylesheet" href="'+escape(path,quote=True)+'">' for path in extra_styles)
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self' data:; base-uri 'none'">
<title>{escape(title)} · 实时纪要</title><link rel="stylesheet" href="{prefix}assets/style.css">{styles}</head>
<body><header><a href="{prefix}index.html">实时纪要 · 当前版本</a><nav><a href="{prefix}implementation.html">方案图解</a><a href="{prefix}experiments.html">实验</a><a href="{prefix}synthetic.html">采购示例</a><a href="{prefix}delivery.html">交付</a></nav></header>
<main><h1>{escape(title)}</h1>{body}</main><footer>方案 v2 · 2026-10-29 · 本地静态交付包</footer>
{'<script src="'+prefix+'assets/session.js"></script>' if script else ''}</body></html>'''


def table(headers, rows):
    return '<div class="table-scroll"><table><thead><tr>'+''.join('<th>'+escape(h)+'</th>' for h in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+str(cell)+'</td>' for cell in row)+'</tr>' for row in rows)+'</tbody></table></div>'


def cards(items):
    return '<div class="cards">'+''.join('<section><strong>'+escape(value)+'</strong><span>'+escape(label)+'</span></section>' for value,label in items)+'</div>'

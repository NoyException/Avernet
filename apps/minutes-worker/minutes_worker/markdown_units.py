"""Conservative top-level Markdown units with exact character spans (stdlib only).

Supported subset: paragraphs, attached headings, pipe tables, loose/nested lists,
quotes, fenced and indented code. Unknown raw HTML keeps the remainder opaque.
This is not a full CommonMark AST and does not infer topics or Evidence ownership.
"""
import re


def _fence(line):
    return re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$',line)


def _item(line):
    return bool(re.match(r'^ {0,3}(?:[-+*]|\d+[.)])[ \t]+',line))


def _heading(line):
    return bool(re.match(r'^ {0,3}#{1,6}(?:[ \t]+|$)',line))


def _table_separator(line):
    cells=line.strip().strip('|').split('|')
    return len(cells)>=2 and all(re.fullmatch(r'\s*:?-{3,}:?\s*',c) for c in cells)


def markdown_units(text):
    raw=text.splitlines(keepends=True);lines=[x.rstrip('\r\n') for x in raw]
    starts=[];offset=0
    for line in raw:starts.append(offset);offset+=len(line)
    n=len(lines);i=0;units=[];heading_start=None
    def table_at(k):return k+1<n and '|' in lines[k] and _table_separator(lines[k+1])
    def interrupt(k):
        line=lines[k]
        return _heading(line) or _fence(line) or _item(line) or table_at(k) or line.startswith('>')
    while i<n:
        if not lines[i].strip():i+=1;continue
        start=i;complete=True
        setext=i+1<n and bool(re.fullmatch(r' {0,3}(?:=+|-+)\s*',lines[i+1]))
        if _heading(lines[i]) or setext:
            if heading_start is None:heading_start=i
            i+=2 if setext else 1
            continue
        if heading_start is not None:start=heading_start;heading_start=None
        token=_fence(lines[i])
        if token:
            char,size=token[1][0],len(token[1]);i+=1;complete=False
            while i<n:
                close=_fence(lines[i]);i+=1
                if close and close[1][0]==char and len(close[1])>=size and not close[2].strip():
                    complete=True;break
            kind='fence'
        elif table_at(i):
            i+=2
            while i<n and lines[i].strip() and '|' in lines[i]:i+=1
            kind='table'
        elif _item(lines[i]):
            i+=1;nested_fence=None
            while i<n:
                if nested_fence:
                    close=_fence(lines[i]);i+=1
                    if close and close[1][0]==nested_fence[0] and len(close[1])>=nested_fence[1] and not close[2].strip():nested_fence=None
                    continue
                if not lines[i].strip():
                    k=i
                    while k<n and not lines[k].strip():k+=1
                    if k<n and (_item(lines[k]) or lines[k].startswith((' ','\t'))):i=k;continue
                    break
                if lines[i].startswith((' ','\t')):
                    nested=_fence(lines[i])
                    if nested:nested_fence=(nested[1][0],len(nested[1]))
                    i+=1;continue
                if _heading(lines[i]) or _fence(lines[i]) or table_at(i):break
                # Nonblank unindented text is a possible lazy list continuation.
                i+=1
            complete=nested_fence is None
            kind='list'
        elif lines[i].startswith(('    ','\t')):
            i+=1
            while i<n:
                if lines[i].startswith(('    ','\t')):i+=1;continue
                if not lines[i].strip():
                    k=i
                    while k<n and not lines[k].strip():k+=1
                    if k<n and lines[k].startswith(('    ','\t')):i=k;continue
                break
            kind='indented_code'
        elif re.match(r'^ {0,3}>',lines[i]):
            i+=1
            while i<n:
                if re.match(r'^ {0,3}>',lines[i]):i+=1;continue
                if not lines[i].strip():
                    k=i
                    while k<n and not lines[k].strip():k+=1
                    if k<n and re.match(r'^ {0,3}>',lines[k]):i=k;continue
                if lines[i].strip() and not interrupt(i):i+=1;continue
                break
            kind='quote'
        elif lines[i].lstrip().startswith('<'):
            i=n;kind='opaque_html'
        else:
            i+=1
            while i<n and lines[i].strip() and not interrupt(i):i+=1
            kind='paragraph'
        last=i-1
        while last>start and not lines[last].strip():last-=1
        units.append(dict(start=starts[start],end=starts[last]+len(lines[last]),kind=kind,complete=complete))
    if heading_start is not None:
        last=n-1
        while last>heading_start and not lines[last].strip():last-=1
        units.append(dict(start=starts[heading_start],end=starts[last]+len(lines[last]),kind='heading_only'))
    return units


def structural_plan(text,*,lines):
    if not isinstance(lines,int) or isinstance(lines,bool) or lines<1:
        raise ValueError('positive source-line window required')
    total=len(text.splitlines());units=markdown_units(text)
    result=dict(prefix_end=0,suffix_start=0,total_lines=total,tail_lines=total,
                over_budget=max(0,total-lines),units=len(units),reason='within_budget')
    if total<=lines:return result
    candidates=[(a['end'],b['start']) for a,b in zip(units,units[1:]) if len(text[b['start']:].splitlines())>=lines]
    if not candidates:
        return dict(result,reason='structure_rounding_no_prefix')
    end,start=candidates[-1];tail=len(text[start:].splitlines())
    return dict(result,prefix_end=end,suffix_start=start,tail_lines=tail,
                over_budget=max(0,tail-lines),reason='structural_prefix')

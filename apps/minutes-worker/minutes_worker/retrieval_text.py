"""Deterministic lexical ranking and source-ordered rendering, no model judge."""
from collections import Counter
import math
import re
import unicodedata


def terms(text):
    text=unicodedata.normalize('NFKC',text).lower()
    result=re.findall(r'[a-z0-9_]+(?:[.:-][a-z0-9_]+)*',text)
    for run in re.findall(r'[\u3400-\u9fff]+',text):
        result.extend(run[i:i+2] for i in range(len(run)-1))
        if len(run)==1: result.append(run)
    return result


def rank(query, documents):
    """BM25 on authorized Evidence or current constraint text."""
    q=set(terms(query))
    if not q or not documents: return []
    docs=[(fid,Counter(terms(text))) for fid,text in documents]
    avg=sum(sum(t.values()) for _,t in docs)/len(docs) or 1
    df=Counter(term for _,t in docs for term in q if term in t)
    scores={}
    for fid,t in docs:
        length=sum(t.values())
        score=sum(math.log(1+(len(docs)-df[w]+0.5)/(df[w]+0.5))
                  *t[w]*2.2/(t[w]+1.2*(0.25+0.75*length/avg)) for w in q if t[w])
        if score>0: scores[fid]=max(scores.get(fid,0),score)
    return sorted(scores,key=lambda f:(-scores[f],f))

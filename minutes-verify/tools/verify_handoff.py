"""Verify local links, page data, source snapshots and checksums of the delivery."""
import argparse
import ast
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
from urllib.parse import unquote, urlsplit
import zipfile


class Page(HTMLParser):
    def __init__(self):
        super().__init__(); self.links=[]; self.ids=set(); self.in_data=False; self.data=''
    def handle_starttag(self, tag, attrs):
        attrs=dict(attrs)
        if 'id' in attrs:
            self.ids.add(attrs['id'])
        for key in ('href','src'):
            if key in attrs:
                self.links.append(attrs[key])
        if tag=='script' and attrs.get('id')=='report-data':
            self.in_data=True
    def handle_endtag(self,tag):
        if tag=='script':
            self.in_data=False
    def handle_data(self,text):
        if self.in_data:
            self.data+=text


def checksums(root):
    return {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob('*')) if p.is_file() and p.name!='MANIFEST.sha256'}


def verify(root, write=False):
    root=root.resolve()
    pages={}
    for p in root.rglob('*.html'):
        parsed=Page();parsed.feed(p.read_text());pages[p.resolve()]=parsed
        if parsed.data:
            value=json.loads(parsed.data)
            assert value['frames'] and all('fixed_html' in f for f in value['frames'])
    links=0
    for path,page in pages.items():
        for link in page.links:
            url=urlsplit(link)
            assert not url.scheme and not url.netloc, f'External link in {path.relative_to(root)}'
            target=(path.parent/unquote(url.path)).resolve() if url.path else path
            assert target.is_relative_to(root),f'Link escapes package: {link}'
            assert target.exists(),f'Missing link: {path.relative_to(root)}: {link}'
            if url.fragment and target in pages:
                assert unquote(url.fragment) in pages[target].ids,f'Missing anchor: {link}'
            links+=1
    source=root/'implementation/apps/minutes-worker/minutes_worker'
    manifest=json.loads((root/'manifest.json').read_text())
    for name,digest in manifest['code_sha256'].items():
        assert hashlib.sha256((source/name).read_bytes()).hexdigest()==digest
    sources=[]
    for p in root.rglob('*.py'):
        ast.parse(p.read_text(),filename=str(p.relative_to(root)))
        assert len(p.read_text().splitlines())<=1000,str(p)
        sources.append(p)
    for label in sorted((root/'sessions').iterdir()):
        assert (label/'index.html').is_file()
        assert (label/'minutes.md').is_file() and (label/'bot-brief.md').is_file()
    assert len(list((root/'sessions').iterdir()))==10
    forbidden=[p for p in root.rglob('*') if p.is_file() and (p.name.startswith('.env') or p.suffix in {'.pem','.key','.pyc'})]
    assert not forbidden,'Local environment or credential file included'
    # Scan credential syntax only; never load .env or print a matching value.
    import re
    patterns=(rb'sk-[A-Za-z0-9_-]{20,}',rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',
              rb'Authorization[\"\x27]?\s*[:=]\s*[\"\x27]Bearer [A-Za-z0-9._-]{20,}')
    for p in root.rglob('*'):
        if p.is_file() and p.suffix not in {'.sqlite','.png','.zip'}:
            raw=p.read_bytes()
            assert not any(re.search(pattern,raw) for pattern in patterns),f'Credential pattern in {p.relative_to(root)}'
    result=dict(status='passed',html_pages=len(pages),local_links=links,python_sources=len(sources),
                source_hashes=len(manifest['code_sha256']),no_external_page_assets=True,no_env_files=True)
    if write:
        (root/'validation/package-check.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        digests=checksums(root)
        (root/'MANIFEST.sha256').write_text(''.join(f'{digest}  {name}\n' for name,digest in digests.items()))
    else:
        listed={}
        for line in (root/'MANIFEST.sha256').read_text().splitlines():
            digest,name=line.split('  ',1);listed[name]=digest
        assert listed==checksums(root),'Checksum mismatch'
    return result


def archive(root):
    path=root.with_suffix('.zip')
    if path.exists():
        raise ValueError('Archive already exists')
    with zipfile.ZipFile(path,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as out:
        for p in sorted(root.rglob('*')):
            if p.is_file():
                out.write(p,Path(root.name)/p.relative_to(root))
    with zipfile.ZipFile(path) as zipped:
        assert zipped.testzip() is None
    path.chmod(0o600)
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    path.with_suffix('.zip.sha256').write_text(digest+'  '+path.name+'\n')
    return dict(path=str(path),bytes=path.stat().st_size,sha256=digest)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('--write',action='store_true')
    parser.add_argument('--zip',action='store_true')
    args=parser.parse_args()
    result=verify(args.root,args.write)
    if args.zip:
        result['archive']=archive(args.root.resolve())
    print(json.dumps(result,ensure_ascii=False))

/** Offline visual/report acceptance with local Chrome and Node 22, no dependencies. */
import {spawn} from 'node:child_process';
import {mkdtemp,readFile,writeFile,mkdir,rm} from 'node:fs/promises';
import {join,resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import assert from 'node:assert/strict';

const root=resolve(process.argv[2]||'.');
const binary=process.argv[3]||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const profile=await mkdtemp('/tmp/minutes-visual-browser-');
const chrome=spawn(binary,['--headless','--disable-gpu','--no-first-run','--no-default-browser-check',
  '--disable-background-networking','--disable-component-update','--disable-sync',
  `--user-data-dir=${profile}`,'--remote-debugging-port=0','about:blank'],{stdio:'ignore'});
const pause=ms=>new Promise(r=>setTimeout(r,ms));
const validation=join(root,'validation');
await mkdir(validation,{recursive:true});
let socket;
try {
  let target;
  for(let i=0;i<100;i++){
    try {
      const port=(await readFile(join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0];
      target=await(await fetch(`http://127.0.0.1:${port}/json/new?about:blank`,{method:'PUT'})).json();
      break;
    } catch {await pause(100);}
  }
  assert(target,'BrowserStartFailed');
  socket=new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r,j)=>{socket.onopen=r;socket.onerror=j;});
  const pending=new Map(),waiters=new Map(),errors=[],violations=[];
  let sequence=0;
  socket.onmessage=e=>{
    const item=JSON.parse(e.data);
    if(item.id){
      const p=pending.get(item.id);pending.delete(item.id);clearTimeout(p.timer);
      if(item.error)p.reject(new Error(item.error.message));else p.resolve(item.result);
    } else {
      if(item.method==='Runtime.exceptionThrown')errors.push('javascript_exception');
      if(item.method==='Log.entryAdded' && item.params.entry.level==='error')errors.push(item.params.entry.source);
      const list=waiters.get(item.method)||[];waiters.delete(item.method);
      for(const resolve of list)resolve(item.params);
    }
  };
  const send=(method,params={})=>new Promise((resolve,reject)=>{
    const id=++sequence;
    const timer=setTimeout(()=>{pending.delete(id);reject(new Error(`CDP timeout: ${method}`));},15000);
    pending.set(id,{resolve,reject,timer});socket.send(JSON.stringify({id,method,params}));
  });
  const wait=method=>new Promise(resolve=>waiters.set(method,[...(waiters.get(method)||[]),resolve]));
  const evaluate=async expression=>{
    const result=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
    assert(!result.exceptionDetails,'PageEvaluationFailed');return result.result.value;
  };
  const check=(condition,label)=>{if(!condition)violations.push(label);};
  const viewport=async(width,height,mobile=false)=>{
    await send('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile});
    await pause(70);
  };
  const navigate=async page=>{
    const loaded=wait('Page.loadEventFired');
    const [path,fragment]=page.split('#');
    const url=pathToFileURL(join(root,path));if(fragment)url.hash=fragment;
    const navigation=await send('Page.navigate',{url:url.href});
    assert(!navigation.errorText,'PageNavigationFailed');
    if(navigation.loaderId)await Promise.race([loaded,pause(10000).then(()=>{throw new Error('PageLoadTimeout');})]);
    await evaluate('document.fonts.ready.then(()=>true)');
    await pause(70);
  };
  const screenshot=async name=>{
    const data=await send('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});
    await writeFile(join(validation,name),Buffer.from(data.data,'base64'));
  };
  const key=async value=>{
    await send('Input.dispatchKeyEvent',{type:'keyDown',key:value});
    await send('Input.dispatchKeyEvent',{type:'keyUp',key:value});await pause(35);
  };
  const active=()=>evaluate(`Number(document.querySelector('.slide.active').id.slice(6))`);
  const geometry=()=>evaluate(`(()=>{
    const s=document.querySelector('.slide.active'),r=s.getBoundingClientRect();
    const v=s.querySelector('.slide-visual'),b=v.getBoundingClientRect();
    const overflow=[...s.querySelectorAll('*')].filter(e=>{
      if(e.closest('svg'))return false;
      const q=e.getBoundingClientRect();
      return q.width&&q.height&&(q.left<r.left-1||q.right>r.right+1||q.top<r.top-1||q.bottom>r.bottom+1);
    }).map(e=>e.className||e.tagName);
    const visualOverflow=[...v.children].filter(e=>{
      const q=e.getBoundingClientRect();return q.top<b.top-1||q.bottom>b.bottom+1;
    }).map(e=>e.className);
    return {slide:s.id,width:Math.round(r.width),height:Math.round(r.height),overflow,visualOverflow,
      pageOverflow:document.documentElement.scrollWidth>innerWidth,
      scroll:document.documentElement.scrollHeight>innerHeight+2,
      activeCount:document.querySelectorAll('.slide.active').length,
      hiddenCount:document.querySelectorAll('.slide[aria-hidden="true"]').length};
  })()`);
  await send('Page.enable');await send('Runtime.enable');await send('Log.enable');
  const deck=[];
  await navigate('implementation.html');
  const slideCount=await evaluate(`document.querySelectorAll('.slide').length`);
  check(slideCount===10,'Expected ten slides for live minutes and Bot briefs');
  for(const [width,height] of [[1440,900],[1366,768]]){
    await viewport(width,height);await navigate('implementation.html');
    for(let i=1;i<=slideCount;i++){
      await evaluate(`document.querySelector('[data-slide="${i-1}"]').click()`);await pause(35);
      const value=await geometry();deck.push({viewport:`${width}x${height}`,...value});
      check(!value.pageOverflow&&!value.scroll&&!value.overflow.length&&!value.visualOverflow.length,
        `DeckLayout ${width}x${height} slide-${i}: ${JSON.stringify(value)}`);
      check(value.activeCount===1&&value.hiddenCount===slideCount-1,`DeckVisibility ${i}`);
      await screenshot(`slide-${String(i).padStart(2,'0')}${width===1440?'':'-1366'}.png`);
    }
  }
  await key('Home');check(await active()===1,'Home');
  await key('ArrowRight');check(await active()===2,'ArrowRight');
  await key('PageDown');check(await active()===3,'PageDown');
  await key('ArrowLeft');check(await active()===2,'ArrowLeft');
  await key('End');check(await active()===slideCount,'End');
  await evaluate(`document.getElementById('deck-prev').click()`);check(await active()===slideCount-1,'PreviousButton');
  await evaluate(`document.getElementById('deck-next').click()`);check(await active()===slideCount,'NextButton');
  await key('o');
  check(await evaluate(`document.body.classList.contains('deck-overview') && [...document.querySelectorAll('.slide')].every(s=>!s.inert&&getComputedStyle(s).display!=='none')`),'Overview');
  await key('o');check(await evaluate(`scrollY===0 && !document.body.classList.contains('deck-overview')`),'SinglePageReturn');
  await navigate('implementation.html#slide-7');check(await active()===7,'DirectSlideLink');
  const fullButton=await evaluate(`(()=>{const r=document.getElementById('deck-fullscreen').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()`);
  await send('Input.dispatchMouseEvent',{type:'mousePressed',...fullButton,button:'left',clickCount:1});
  await send('Input.dispatchMouseEvent',{type:'mouseReleased',...fullButton,button:'left',clickCount:1});
  await pause(100);check(await evaluate('Boolean(document.fullscreenElement)'),'FullscreenButton');
  const fullGeometry=await geometry();check(!fullGeometry.pageOverflow&&!fullGeometry.scroll&&!fullGeometry.overflow.length&&!fullGeometry.visualOverflow.length,'FullscreenLayout');
  await screenshot('browser-fullscreen.png');
  await evaluate('document.exitFullscreen()');
  // Force desktop print layout and export exactly the same locally rendered diagrams.
  await viewport(1440,900);await send('Emulation.setEmulatedMedia',{media:'print'});
  const print=await evaluate(`(()=>{const s=[...document.querySelectorAll('.slide')];return {slides:s.length,visible:s.filter(e=>getComputedStyle(e).display!=='none').length,
    size:s.map(e=>{const r=e.getBoundingClientRect();return [Math.round(r.width),Math.round(r.height)]}),
    overflow:s.filter(e=>e.scrollHeight>e.clientHeight+2||e.scrollWidth>e.clientWidth+2).map(e=>e.id),
    visualOverflow:s.filter(e=>{const v=e.querySelector('.slide-visual'),r=v.getBoundingClientRect();
      return [...v.children].some(c=>{const q=c.getBoundingClientRect();return q.top<r.top-1||q.bottom>r.bottom+1;});}).map(e=>e.id)};})()`);
  check(print.visible===slideCount&&!print.overflow.length&&!print.visualOverflow.length,'PrintLayout '+JSON.stringify(print));
  const pdf=await send('Page.printToPDF',{preferCSSPageSize:true,printBackground:true,displayHeaderFooter:false,
    marginTop:0,marginBottom:0,marginLeft:0,marginRight:0});
  const pdfBytes=Buffer.from(pdf.data,'base64');
  const pdfPages=[...pdfBytes.toString('latin1').matchAll(/\/Type\s*\/Page(?!s)\b/g)].length;
  check(pdfPages===slideCount,`PDF pages: ${pdfPages}`);
  await writeFile(join(root,'方案图解.pdf'),pdfBytes);
  await send('Emulation.setEmulatedMedia',{media:''});
  const pages=['index.html','implementation.html','experiments.html','synthetic.html','delivery.html','prompts/index.html',
    ...Array.from({length:10},(_,i)=>`sessions/bcs-${String(i+1).padStart(2,'0')}/index.html`)];
  const results=[];
  for(const page of pages){
    await navigate(page);
    const value=await evaluate(`({title:document.title,body:document.body.innerText.length,
      overflow:document.documentElement.scrollWidth>innerWidth,
      brokenImages:[...document.images].filter(i=>!i.complete||!i.naturalWidth).length,
      status:document.getElementById('frame-status')?.textContent})`);
    check(value.body>100&&!value.overflow&&!value.brokenImages,`ReportLayout ${page}`);
    if(page.startsWith('sessions/')){
      check(value.status?.includes('complete'),`TimelineInitial ${page}`);
      const first=await evaluate(`(()=>{const s=document.getElementById('frame');s.value=0;s.dispatchEvent(new Event('input'));return document.getElementById('frame-status').textContent;})()`);
      check(first.startsWith('1/'),`TimelineFirst ${page}`);
      await evaluate(`(()=>{const s=document.getElementById('frame');s.value=s.max;s.dispatchEvent(new Event('input'));document.getElementById('previous-frame').click();document.getElementById('next-frame').click();})()`);
      check(await evaluate(`document.getElementById('frame-status').textContent`)===value.status,`TimelineButtons ${page}`);
    }
    results.push({page,...value});
    if(page==='index.html')await screenshot('browser-index.png');
  }
  await viewport(390,844,true);await navigate('implementation.html');
  const mobile=[];
  for(let i=1;i<=slideCount;i++){
    await evaluate(`document.querySelector('[data-slide="${i-1}"]').click()`);await pause(35);
    const value=await geometry();mobile.push(value);
    check(!value.pageOverflow&&!value.overflow.length&&!value.visualOverflow.length,`MobileSlide ${i}: ${JSON.stringify(value)}`);
    if(i===1)await screenshot('browser-mobile-deck.png');
    if(i===2)await screenshot('browser-mobile-lanes.png');
  }
  await navigate('index.html');
  check(await evaluate('document.documentElement.scrollWidth<=innerWidth'),'MobileHome');
  await screenshot('browser-mobile-index.png');
  check(errors.length===0,`BrowserErrors: ${JSON.stringify(errors)}`);
  const result={status:violations.length?'failed':'passed',browser:'local Chrome headless',deck_checks:deck.length,
    keyboard_buttons_hash_overview_fullscreen:true,pages:results.length,session_timelines:10,
    mobile_slide_checks:mobile.length,pdf:{file:'方案图解.pdf',pages:pdfPages,bytes:pdfBytes.length,print},
    javascript_errors:errors,violations,deck,mobile,results};
  await writeFile(join(validation,'browser-check.json'),JSON.stringify(result,null,2)+'\n');
  console.log(JSON.stringify({status:result.status,deck:deck.length,pages:results.length,timelines:10,mobile:mobile.length,pdfPages,violations}));
  if(violations.length)process.exitCode=1;
} finally {
  if(socket)socket.close();
  chrome.kill('SIGTERM');
  await new Promise(r=>{if(chrome.exitCode!==null)r();else {chrome.once('exit',r);setTimeout(r,3000);}});
  await rm(profile,{recursive:true,force:true,maxRetries:3,retryDelay:100});
}

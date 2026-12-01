// Render the deployed local UI in a private, disposable Edge profile.
import {spawn} from 'node:child_process';
import {mkdtemp, readFile, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
const origin=process.argv[2]||'http://127.0.0.1:18765';
const temp=await mkdtemp(join(tmpdir(),'workbench-browser-'));
const edge=spawn(join(process.env['ProgramFiles(x86)'],'Microsoft','Edge','Application','msedge.exe'),
  ['--headless=new','--no-first-run','--disable-gpu','--remote-debugging-port=0','--user-data-dir='+temp,'about:blank'],
  {windowsHide:true,stdio:'ignore'});
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let ws;
try{
  let port;
  for(let i=0;i<80&&!port;i++){try{port=(await readFile(join(temp,'DevToolsActivePort'),'utf8')).split('\n')[0];}catch{await delay(100);}}
  const targets=await (await fetch('http://127.0.0.1:'+port+'/json/list')).json();
  ws=new WebSocket(targets.find(t=>t.type==='page').webSocketDebuggerUrl);
  await new Promise((ok,fail)=>{ws.onopen=ok;ws.onerror=fail;});
  let seq=0;
  const waiting=new Map(),errors=[];
  ws.onmessage=({data})=>{const msg=JSON.parse(data);if(msg.id&&waiting.has(msg.id)){
    waiting.get(msg.id)(msg);waiting.delete(msg.id);}
    if(msg.method==='Runtime.exceptionThrown')errors.push(msg.params.exceptionDetails.text);};
  function call(method,params={}){const id=++seq;return new Promise(resolve=>{
    waiting.set(id,resolve);ws.send(JSON.stringify({id,method,params}));});}
  const evaluate=async expression=>(await call('Runtime.evaluate',{expression,returnByValue:true})).result.result.value;
  await call('Runtime.enable');await call('Page.enable');await call('Page.navigate',{url:origin});
  for(let i=0;i<80;i++){if(await evaluate("!!document.querySelector('#queue .card')"))break;await delay(100);}
  for(const [tab,selector] of [['tasks','#queue .card'],['assets','#assetRows .card'],['bench','#benchRows table'],['research','#paperList']]){
    await evaluate("document.querySelector('[data-tab="+tab+"]').click()");
    let ok=false;
    for(let i=0;i<40;i++){ok=await evaluate("!document.getElementById('"+tab+"').hidden && !!document.querySelector('"+selector+"')");if(ok)break;await delay(100);}
    if(!ok)throw Error('View did not render: '+tab);
    console.log(tab,'OK');
  }
  if(errors.length)throw Error(errors.join(', '));
}finally{
  ws?.close();edge.kill();
  await delay(500);await rm(temp,{recursive:true,force:true,maxRetries:5,retryDelay:200}).catch(()=>{});
}

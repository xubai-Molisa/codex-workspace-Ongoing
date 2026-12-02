'use strict';
const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name=workbench-token]').content;
const stateNames = {queued:'排队',running:'执行中',approval:'等待审批',completed:'完成',
  paused:'已暂停',cancelled:'已终止',failed:'失败',needs_user:'需核对',quota_wait:'等待额度',
  retry_wait:'等待重试',recovering:'恢复中',watching:'监听原聊天'};
const kinds = {project:'工程',research:'研究',improve:'后台改进',bench_baseline:'普通基线',
  bench_workbench:'工作台评测',acceptance:'续跑验收',desktop:'原聊天',replay:'项目复验',prepare:'领域准备'};
const requestedTask=new URLSearchParams(location.search).get('task')||'';
let state, tab = 'tasks', detailId = /^[a-f0-9]{16}$/.test(requestedTask)?requestedTask:'', busy = false, shownSuite = '';
function el(tag, text, cls) {
  const n = document.createElement(tag);
  if (text !== undefined) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
function date(ts) {return ts ? new Date(ts*1000).toLocaleString('zh-CN',{hour12:false}):'—';}
function fmt(n) {return n == null ? '未知':Number(n).toLocaleString('zh-CN',{maximumFractionDigits:2});}
function alertMsg(e) {$('notice').textContent = e?.message || String(e);}
async function api(path, data) {
  const opts = data === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json','X-Workbench-Token':token},body:JSON.stringify(data)};
  const response = await fetch('/api/'+path,opts);
  const body = await response.json();
  if (!response.ok) throw Error(body.error || response.statusText);
  return body;
}
function button(label, fn) {
  const b=el('button',label);
  b.onclick=async()=>{b.disabled=true;try{await fn();await refresh();}catch(e){alertMsg(e);}finally{b.disabled=false;}};
  return b;
}
function card(title, info) {
  const n=el('div',undefined,'card');
  n.append(el('div',title,'name')); if(info)n.append(el('div',info,'meta')); return n;
}
function table(headers, rows) {
  const wrap=el('div',undefined,'scroll'), t=el('table'), head=el('tr');
  headers.forEach(h=>head.append(el('th',h))); t.append(head);
  for(const row of rows){const tr=el('tr');row.forEach(c=>tr.append(el('td',c)));t.append(tr);}
  wrap.append(t);return wrap;
}
function form(id, cb) {
  $(id).onsubmit=async e=>{e.preventDefault();let b=e.currentTarget.querySelector('button');
    b.disabled=true;try{await cb(Object.fromEntries(new FormData(e.target)));await refresh();}
    catch(err){alertMsg(err);}finally{b.disabled=false;}};
}
async function refresh() {
  if(busy)return;busy=true;
  try{
    state=await api('state');
    $('health').textContent=state.pid?'监督程序运行中':'监督程序已停止';
    if(tab==='tasks')await tasks();
    if(tab==='assets')await assets();
    if(tab==='bench')await benchmark();
    if(tab==='research')research();
  }catch(e){alertMsg(e);}finally{busy=false;}
}
async function tasks() {
  const q=$('quota');q.replaceChildren();
  for(const w of state.quota.windows||[]){const remain=Math.max(0,100-w.usedPercent),bar=el('progress',undefined,'bar');
    bar.max=100;bar.value=remain;q.append(el('div',(w.windowDurationMins/60)+' 小时窗口 · 剩余 '+remain+'%'),bar,el('div','重置 '+date(w.resetsAt),'meta'));}
  q.append(el('div','上次查询 '+date(state.quota.at),'meta'));
  if(state.guardian_seen)q.append(el('div','后台巡检 '+date(Number(state.guardian_seen))+
    (state.awake==='active'?' · 已阻止系统空闲睡眠':''),'meta'));
  if(Number(state.wake_alarm))q.append(el('div','Windows 定时唤醒 '+date(Number(state.wake_alarm)),'meta'));
  if(state.alarm_error)q.append(el('div','定时唤醒登记失败：'+state.alarm_error,'meta'));
  $('toggleIdle').textContent=state.idle?'暂停空闲改进':'开启空闲改进';
  const prep=$('preparation');
  prep.replaceChildren(el('p',state.preparation.lanes.join(' · '),'meta'));
  const rounds=state.preparation.recent;
  if(rounds.length)prep.append(table(['领域','准备目标','状态','模型轮次','token','下次调度'],
    rounds.map(r=>[r.lane,r.topic,(stateNames[r.state]||r.state)+
      (r.outcome==='checked'?' · 来源已核对':r.outcome==='pending_review'?' · 待核对':''),
      r.turns,fmt(r.tokens),date(r.wake)])));
  else prep.append(el('p','等待第一轮领域准备。','meta'));
  $('approvals').replaceChildren();
  for(const a of state.pending){const c=card('待审批 · '+a.method,a.task);c.append(el('pre',a.request));
    for(const [d,label] of [['accept','仅批准本次'],['decline','拒绝']])c.append(button(label,()=>api('approval',{decision:d,id:a.task,request:a.request})));$('approvals').append(c);}
  const box=$('queue');box.replaceChildren();
  for(const t of state.tasks){const c=card(t.goal.slice(0,125),(kinds[t.kind]||t.kind)+' · '+(stateNames[t.state]||t.state)+' · '+date(t.updated));
    if(t.wake)c.append(el('div','下次调度 '+date(t.wake),'meta'));if(t.error)c.append(el('div',t.error,'meta'));
    const watcher=(state.watchers||[]).find(w=>w.task===t.id);
    if(watcher)c.append(el('div','会话 '+t.thread+' · 上次检查 '+date(watcher.checked)+(watcher.error?' · '+watcher.error:''),'meta'));
    const actions=el('div',undefined,'actions');actions.append(button('详情',async()=>{detailId=t.id;await detail();$('detail').scrollIntoView({block:'nearest'});}));
    if(!['completed','cancelled'].includes(t.state)){
      const verb=['paused','needs_user','failed','quota_wait','retry_wait'].includes(t.state)?'resume':'pause';
      actions.append(button(verb==='resume'?'恢复':'暂停',()=>api('action',{id:t.id,verb})),
        button('终止',()=>confirm('终止这个任务？')&&api('action',{id:t.id,verb:'cancel'})));}
    c.append(actions);box.append(c);}
  if(detailId)await detail();
}
async function detail() {
  const d=await api('task?id='+encodeURIComponent(detailId)),t=d.task;
  $('detail').hidden=false;$('detail').replaceChildren(el('h2','任务详情'),
    el('pre',[t.goal,'目录 '+t.cwd,'会话 '+(t.thread||'尚未创建'),'检查点 '+t.checkpoint,t.result,
    '用量 '+fmt(d.usage[0])+' token · 执行 '+fmt(d.usage[1])+' 秒'].join('\n')),
    table(['时间','事件','详情'],d.events.map(e=>[date(e.ts),
      ({workflow_selected:'工作流选择',research_audit:'研究原文与交付核对'})[e.name]||stateNames[e.name]||e.name,e.detail])),
    button('收起',()=>{detailId='';$('detail').hidden=true;}));
  const steps=(state.milestones||[]).filter(x=>x.task===t.id);
  if(steps.length)$('detail').append(table(['工程里程碑','完成时间'],steps.map(x=>[x.title,date(x.done)])));
  if(d.cycles?.length)$('detail').append(table(['进入额度等待','预计复查','确认可用','实际开工'],d.cycles.map(x=>[
    date(x.blocked),date(x.expected),date(x.available),date(x.started)])));
}
async function assets() {
  const entries=await api('assets?q='+encodeURIComponent($('search').elements.q.value));
  const box=$('assetRows');box.replaceChildren();
  for(const a of entries){const c=card(a.name,(a.active?'当前版本':'历史版本')+' · '+a.version+' · '+date(a.verified));
    c.append(el('p',a.description),el('div',a.source+' · '+a.license,'meta'));const info=el('details');
    info.append(el('summary','验证记录'),el('pre',a.evidence));c.append(info);
    if(!a.active)c.append(button('启用此版本',()=>api('version',a)));box.append(c);}
  $('roots').replaceChildren(...state.roots.map(r=>el('div',r.kind+' · '+r.path)));
}
async function benchmark() {
  $('ledger').replaceChildren(table(['用途','轮次','已测 token','用量未知','执行秒数'],state.ledger.by_kind.map(r=>[kinds[r.kind]||r.kind,r.turns,fmt(r.known_tokens),r.unknown_turns,fmt(r.active_seconds)])));
  if(state.ledger.reuses.length)$('ledger').append(table(['能力','版本','评测及项目调用','真实工程调用'],state.ledger.reuses.map(r=>[r.name,r.version,r.uses,r.project_uses])));
  if(state.ledger.net)$('ledger').append(el('p',state.ledger.net.message));
  const s=$('suite');s.replaceChildren(...state.suites.map(n=>{const o=el('option',n);o.value=n;return o;}));
  if(state.suites.includes(shownSuite))s.value=shownSuite;
  if(s.value){const r=await api('report?suite='+encodeURIComponent(s.value));
    $('benchRows').replaceChildren(table(['样本','组别','得分','token','执行秒','交付秒'],r.samples.map(x=>[x.case+' #'+x.rep,kinds['bench_'+x.arm],x.score+'/'+x.max_score,fmt(x.tokens),fmt(x.active_s),fmt(x.elapsed_s)])));}
  $('trials').replaceChildren(...state.ledger.trials.map(t=>{const c=card(t.hypothesis,t.status+' · '+t.source+' · '+fmt(t.tokens)+' token · 复用 '+fmt(t.uses)+' 次');
    c.append(el('pre',t.evidence));return c;}));
}
function research() {
  $('paperList').replaceChildren(...state.papers.map(p=>card(p.title,p.doi+' · '+p.year+' · '+p.venue)));
  const s=$('textIds'),prev=s.value;s.replaceChildren(...state.sources.map(x=>{const o=el('option',x.doi+' · '+x.level+' · '+x.locator);o.value=x.id;return o;}));if(prev)s.value=prev;
  $('claimList').replaceChildren(...state.claims.map(x=>{const c=card(x.claim,x.topic+' · '+x.status+' · '+x.doi+' · '+x.locator);c.append(el('pre',x.quote),el('div',x.reason,'meta'));
    if(x.status==='review')for(const [val,label] of [[true,'原文支持'],[false,'原文不支持']])c.append(button(label,async()=>{const reason=prompt('记录核对依据');if(reason)await api('review',{id:x.id,supported:val,reason});}));return c;}));
}
document.querySelectorAll('[data-tab]').forEach(b=>{b.onclick=()=>{tab=b.dataset.tab;
  document.querySelectorAll('main>section').forEach(s=>s.hidden=s.id!==tab);
  document.querySelectorAll('[data-tab]').forEach(n=>n.setAttribute('aria-current',String(n===b)));refresh();};});
form('submit',async d=>{if(d.watch&&!d.thread)throw Error('请填写要监听的聊天 ID');
  const id=await api(d.watch?'watch':d.thread?'attach':'submit',{...d,urgent:!!d.urgent});detailId=id;$('notice').textContent=(d.watch?'已登记监听 ':'已加入队列 ')+id;});
$('submit').elements.watch.onchange=e=>{
  $('submit').elements.goal.required=!e.target.checked;
  $('submit').elements.thread.required=e.target.checked;
};
form('reset',d=>api('reset',{wake:new Date(d.when).getTime()/1000}));
form('search',assets);form('permit',d=>api('permit',d));
form('discover',async d=>{const found=await api('discover',d);$('found').textContent=found.map(p=>p.title+'\n'+p.doi).join('\n\n');});
for(const id of ['paper','source','claim'])form(id,async d=>{$('notice').textContent=JSON.stringify(await api(id,d));});
$('refreshQuota').onclick=()=>api('quota',{}).then(refresh).catch(alertMsg);
$('toggleIdle').onclick=()=>api('idle',{on:!state.idle}).then(refresh).catch(alertMsg);
$('suite').onchange=()=>{shownSuite=$('suite').value;refresh();};
document.querySelector('[data-tab=tasks]').setAttribute('aria-current','true');
refresh();setInterval(refresh,6000);

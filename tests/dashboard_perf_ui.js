/* node tests/dashboard_perf_ui.js · 仅复用 DOM 桩，不启动服务或访问网络。 */
'use strict';
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const assert = require('node:assert/strict');
const read = name => fs.readFileSync(path.join(__dirname, name), 'utf8');
const stub = read('dom_smoke.js').split('const errors = [];')[0];
assert(!stub.includes('fetch('));
const {El, document, window, location, walkTree} = vm.runInNewContext(
  stub + '\n({El,document,window,location,walkTree})', {require});
const $ = s => document.querySelector(s);
let parses = 0, rects = 0, scroll = 0, clock = Date.now();
document.createElement = tag => {parses++; return new El(tag);};
El.prototype.getBoundingClientRect = function(){rects++;return {top:0};};
for(const k of ['scrollTop','scrollLeft']) Object.defineProperty(El.prototype,k,{
  get(){scroll++; return this['_'+k];}, set(value){this['_'+k]=value;}
});
const calls = [], timers = new Map(), periods = new Map();
const sandbox = vm.createContext({
  document,window,location,AbortController,URLSearchParams,
  Date: class extends Date {static now(){return clock;}},
  setInterval:(f,ms)=>periods.set(ms,f),
  setTimeout:(f,ms)=>{timers.set(f,ms);return f;},clearTimeout:f=>timers.delete(f),
  fetch:(url,opts)=>new Promise(resolve=>calls.push({url,opts,resolve}))
});
const src = read('../web/app.js');
vm.runInContext(src.slice(0,src.lastIndexOf('  applyRoute();'))+
  'window.test = {S,refresh,loadDetail,tickPoll,applyRoute,render,renderDetail};})();',sandbox);
const {S,refresh,loadDetail,tickPoll,applyRoute,render,renderDetail} = window.test;
const answer = async (call,data,status=200,sync=0,at=0)=>{
  const h = {'ETag':'"tag"', 'X-Arena-Sync':String(sync), 'X-Arena-At':String(at)};
  if (status!==503) h.Date=new Date(clock+6000).toUTCString();
  call.resolve({ok:status===200,status,headers:{get:k=>h[k]},json:async()=>data});
  await new Promise(resolve=>setImmediate(resolve));
};
const route = hash => {location.hash=hash; applyRoute();};
const now = Math.floor(clock/1000);
const seq = n => Array.from({length:n},(_,i)=>i);
const agents = seq(12).map(i=>({id:'a'+i,name:'个体'+i,avatar:'A',status:'正常',color:'#369',
  strategy_version:'v1',fill_seq:6,equity:30000000,cash:29990000,performance:{trades:1},
  day_pnl:0,positions:1,curve:seq(361).map(n=>[540+n,30000000+n])}));
const profiles = Object.fromEntries(agents.map(a=>[a.id,{id:a.id,fill_seq:6,strategy_version:'v1',
  positions_detail:[{code:'600001',name:'测试',qty:100,cost:1000,last:1000,value:10000,cost_value:10000}],
  positions_total:{value:10000,cost:10000},recent_heartbeat:[]}]));
const data = {agents,profiles,system:{now:now-18,version:'1.18',started:now-200},market:{},rankings:{day:agents},
  heartbeat:seq(60).map(i=>({ts:now-i,agent_id:'a0',thought:'测试'})),
  fills:seq(60).map(i=>({id:i,ts:now-i,code:'600001',side:'买入',qty:1,price:500,reason:'测试'}))};
const key = k => walkTree($('#agentContent'),el=>el.getAttribute('data-k')===k);
(async()=>{
  refresh();
  await answer(calls.at(-1),null,503,1);
  assert.match($('#opsAlert').textContent,/正在生成首份快照/);
  assert.equal(S.clockBase.now,Math.floor(clock/1000));
  assert.equal(S.nextAt-clock,1500);
  clock+=1500;tickPoll();
  await answer(calls.at(-1),data);
  assert.equal(S.failStreak,0);
  assert.equal(S.clockBase.now,Math.floor(clock/1000)+6,'不能用总览生成时间回拨时钟');
  assert.equal(S.nextAt-clock,4000);
  const cold = parses;
  parses=rects=scroll=0;
  render(structuredClone(data));
  assert.deepEqual([parses,rects,scroll],[0,0,0]);
  const changed=structuredClone(data);
  changed.fills[1].reason='更正';
  const node=$('#fillBody').children[0];
  render(changed);
  assert.equal(parses,1); assert.equal(rects,0); assert(scroll<10);
  assert.equal($('#fillBody').children[0],node);
  assert.match($('#fillBody').children[1].innerHTML,/更正/);
  console.log('DOM 模板解析次数 · 首屏 '+cold+'，相同内容 0，仅一笔变化 '+parses+'，滚动读取 '+scroll);
  clock+=1000; refresh();
  await answer(calls.at(-1),null,304,1,now-5);
  assert.equal(S.summaryAt,(now-5)*1000);
  assert.equal(S.clockBase.now,Math.floor(clock/1000)+6,'304 同样校时');
  assert.match($('#rankStamp').textContent,/正在同步/);
  assert.equal(S.nextAt-clock,1500);
  refresh(); await answer(calls.at(-1),null,304);
  assert(!S.summarySync && !$('#opsAlert').textContent);
  route('#/agent/a0/overview');
  assert(S.preview); assert(key('600001')); assert.equal(S.detail.curve,agents[0].curve);
  assert.match($('#detailStamp').textContent,/总览快照.*正在核对/);
  await answer(calls.at(-1),{agents,system:data.system});
  loadDetail(true);
  assert(!calls.at(-1).opts.headers['If-None-Match']);
  await answer(calls.at(-1),null,503,1);
  assert(S.preview && key('600001'));
  assert.match($('#detailStamp').textContent,/正在生成首份快照/);
  assert.equal(S.nextDetailAt-clock,1500);
  const d={...agents[0],...profiles.a0,tab:'overview',fill_seq:7};
  loadDetail(true);
  await answer(calls.at(-1),{...d,fill_seq:4},200,1,now-10);
  assert(S.preview && S.detail.fill_seq===6);
  assert.match($('#detailStamp').textContent,/正在同步/);
  loadDetail(true);
  await answer(calls.at(-1),d);
  assert(!S.preview && !S.detailSync);
  const timeline=key('timeline'), body=$('#dtBody').innerHTML;
  parses=rects=scroll=0;
  renderDetail();
  assert.equal(parses,0);
  S.detail=structuredClone(d);
  S.detail.curve[50][1]+=50000;
  S.detail.positions_detail[0].name='修正';
  renderDetail();
  assert.notEqual($('#dtBody').innerHTML,body);
  assert.match(key('600001').firstElementChild.innerHTML,/修正/);
  assert.equal(key('timeline'),timeline);
  loadDetail(true);
  await answer(calls.at(-1),null,304,1,now-5);
  assert.equal(S.detailAt,(now-5)*1000);
  assert.match($('#detailStamp').textContent,/正在同步/);
  loadDetail(true);
  await answer(calls.at(-1),null,304);
  assert.equal(S.detailAt,clock);
  assert(!S.detailSync);
  route('#/agent/a1/overview');
  assert.equal(S.detail.id,'a1');
  route('#/agent/a0/overview');
  assert.equal(S.detail.fill_seq,7,'不能回退到成交前的总览轻档');
  S.status={...S.status,system:{...data.system,started:now}};
  route('#/agent/a1/overview');
  assert.equal(S.detail,null,'跨服务重启不展示旧轻档');
  S.status={...S.status,system:data.system};
  profiles.a2.strategy_version='v0';
  route('#/agent/a2/overview');
  assert.equal(S.detail,null,'策略版本不符');
  profiles.a3.id='a4';
  route('#/agent/a3/overview');
  assert.equal(S.detail,null,'身份不符');
  route('#/agent/a6/overview');
  assert(S.preview);
  loadDetail(true);
  await answer(calls.at(-1),{...agents[6],...profiles.a6,tab:'overview',fill_seq:9},200,1,now-4);
  assert.equal(S.detail.fill_seq,9,'新成交优先于总览核验时间');
  route('#/agent/a7/overview');
  route('#/agent/a6/overview');
  assert.equal(S.detail,null,'不能回填旧成交序号');
  clock+=31000;
  route('#/agent/a5/overview');
  assert.equal(S.detail,null,'过期轻档');
  loadDetail(true);
  await answer(calls.at(-1),{...agents[5],...profiles.a5,tab:'overview'},200,1,now);
  assert(S.detailSync && S.detail.id==='a5' && S.detailAt===now*1000);
  assert(!periods.has(100));
  console.log('PASS · 增量刷新、轻档首帧、同步与 304、503 预热、校时、成交序号、策略与服务重启隔离');

  // 真实总览 → 详情 → 总览，即使返回时只得到 304，被取消的月 K 也要恢复。
  El.prototype.querySelector=function(sel){
    return walkTree(this,n=>sel[0]==='.' ? n._cls.includes(sel.slice(1)) : n.tagName===sel.toUpperCase());
  };
  El.prototype.querySelectorAll=function(){return [];};
  sandbox.getComputedStyle=()=>({fontSize:'16px'});
  vm.runInContext(read('../web/insights.js'),sandbox);
  route('#/');
  await answer(calls.at(-1),data);
  const slot=$('#fundMain');
  slot.onclick({target:{closest:()=>({dataset:{mode:'month'}})}});
  const old=calls.at(-1);
  assert(old.url.startsWith('/api/equity-month?'));
  render(data);assert.equal(old,calls.at(-1));
  route('#/agent/a1/overview');
  assert(old.opts.signal.aborted);
  route('#/');
  await answer(calls.at(-1),null,304);
  const resumed=calls.at(-1);
  assert.notEqual(resumed,old);assert.equal(resumed.url,old.url);
  await answer(resumed,{id:'a0',month:new URLSearchParams(resumed.url.split('?')[1]).get('month'),bars:[]});
  assert.match(slot.querySelector('.fund-plot').innerHTML,/没有交易日/);
  const meter=$('#perfBox');
  meter.open=true; meter._ev.toggle[0]();
  const timing=calls.at(-1);
  assert.equal(timing.url,'/api/timings');
  document.hidden=true; document.visibilityState='hidden';
  document._ev.visibilitychange.forEach(fn=>fn());
  assert(timing.opts.signal.aborted);
  console.log('PASS · 月 K 并发去重、切页取消、304 恢复、后台耗时请求关闭');
})().catch(e=>{console.error(e);process.exitCode=1;});

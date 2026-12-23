/* node tests/candidate_ui.js · 真实看板与候选图脚本，完全离线的 DOM、请求与计时器。 */
'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const assert=require('node:assert/strict');
const read=p=>fs.readFileSync(path.join(__dirname,p),'utf8');
const stub=read('dom_smoke.js').split('const errors = [];')[0];
assert(!stub.includes('fetch('));
const {document,window,location,El,walkTree}=vm.runInNewContext(stub+
  '\n({document,window,location,El,walkTree})',{require});
const calls=[], timers=new Map();
document.body=new El('body');
document.body.append=el=>document.body.insertBefore(el,null);
let dialog;
document.createElement=tag=>{
  const el=new El(tag);
  if(tag==='dialog'){
    dialog=el; el.clientWidth=920;
    el.showModal=()=>{el.open=true;};el.close=()=>{el.open=false;};
    el.querySelector=s=>walkTree(el,n=>n.getAttribute('id')===s.slice(1));
    el.querySelectorAll=s=>{
      assert.equal(s,'[data-days]');
      return ['20','60','0'].map(days=>{
        const button=walkTree(el,n=>n.getAttribute('data-days')===days);
        button.dataset.days=days;
        return button;
      });
    };
  }
  return el;
};
const sandbox=vm.createContext({document,window,location,AbortController,URLSearchParams,
  getComputedStyle:()=>({fontSize:'16px'}),setInterval:()=>{},
  setTimeout:(fn,ms)=>{timers.set(fn,ms);return fn;},clearTimeout:fn=>timers.delete(fn),
  fetch:(url,opts)=>new Promise(resolve=>calls.push({url,opts,resolve}))});
vm.runInContext(read('../web/candidate.js'),sandbox);
// 保留独立行情监听器。只触发它们，不模拟交易看板自己的轮询与路由请求。
const visibility=document._ev.visibilitychange[0], leave=window._ev.hashchange[0];
const app=read('../web/app.js');
const init=app.lastIndexOf('  applyRoute();');assert(init>0);
vm.runInContext(app.slice(0,init)+'window.ui={S,tabOverview,tabSelection,pointLink};})();',sandbox);
const {S,tabOverview,tabSelection,pointLink}=window.ui;
const $=id=>dialog.querySelector('#candidate'+id);
$('Plot').clientWidth=720; $('Plot').clientHeight=410;
const agent='gap', a='600467', b='513260', c='000001';
const d={id:agent,name:'某个体',positions:0,positions_detail:[],candidates:{
  day:'2026-11-25',count:2,focus:800,scan_universe:2800,frame:2500,bars_covered:900,
  top:[{code:a,name:'示例公司',strength:84,last_m:627,held:true,last:13000,chg_bp:300,hits:2},
    {code:b,name:'跨境ETF',strength:67,rank:0,last_m:575,hits:1}],
  market_top:[{code:c,name:'公共榜示例',holding:true,amount:4000}]}};
Object.assign(S,{agent,view:'agent',tab:'selection',detail:d});
const button=(code,group='top')=>({dataset:{candidate:code,group},closest(s){
  return s==='[data-candidate]'||s==='button'?this:null;
}});
function click(target){
  for(const fn of document.querySelector('#agentContent')._ev.click) fn({target});
}
const data=(code=b,volume=true)=>({id:agent,code,name:code===a?'示例公司':'跨境ETF',
  volume_unit:code===b?'份':'股',market:code===b?'etf':'stock',source:'本地日线库',bars_asof:1797817920,
  bars:Array.from({length:25},(_,i)=>({day:'2026-11-'+String(i+1).padStart(2,'0'),
    open:1000+i,high:1020+i,low:980+i,close:1010+i,volume:volume?2000+i:null,partial:i===24}))});
async function answer(call,payload,status=200){
  call.resolve({ok:status===200,status,json:async()=>payload});
  await new Promise(resolve=>setImmediate(resolve));
}
const send=(el,event,values={})=>el._ev[event].forEach(fn=>fn(values));
function retry(){
  const [fn]=[...timers].find(([,ms])=>ms===800);
  timers.delete(fn); fn();
}

(async()=>{
  const selection=tabSelection(d), brief=tabOverview(d);
  assert.match(selection,/data-candidate="600467" data-group="top"/);
  assert.match(selection,/候选明细[\s\S]*公共活跃榜[\s\S]*data-candidate="000001" data-group="market"/);
  assert.equal(selection.match(/data-candidate="600467"/g).length,1);
  assert.match(brief,/data-candidate="513260" data-group="brief"/);
  assert.match(brief,/扫描范围 800 只[\s\S]*#\/agent\/gap\/selection/);
  assert.doesNotMatch(brief,/公共榜示例|实际候选/);
  for(const html of [selection,brief]){
    for(const text of ['2026-11-25','本策略入选 2 只','84 分','入选价','10:27','2 次','已持仓','13.000','+3.00%','无卖一'])
      assert(html.includes(text),text);
  }
  const other={...d,id:'other',candidates:{...d.candidates,count:0,top:[]}};
  assert.match(tabSelection(other),/本策略当日暂无入选标的[\s\S]*公共榜示例/);
  assert.doesNotMatch(tabOverview(other),/示例公司|公共榜示例|data-candidate/);
  S.preview=true;
  assert.match(tabOverview(other),/正在读取本策略/);
  assert.doesNotMatch(tabOverview(other),/入选 0 只|暂无入选/);
  S.preview=false;
  other.candidates.partial=true;
  assert.match(tabOverview(other),/当日记录不完整[\s\S]*暂无可核实[\s\S]*#\/agent\/other\/records/);
  assert.doesNotMatch(tabSelection(other),/00:00|本策略当日暂无入选|入选 0 只/);
  const many={...d,candidates:{...d.candidates,count:102,partial:true,since_m:606,
    top:Array.from({length:102},(_,i)=>({code:String(610000+i),name:'合成标的'}))}};
  assert.match(tabOverview(many),/可核实入选 102 只 · 展示前 12 只[\s\S]*10:06/);
  assert.equal(tabOverview(many).match(/data-group="brief"/g).length,12);
  assert.match(tabSelection(many),/展示前 100 只/);
  assert.equal(tabSelection(many).match(/data-group="top"/g).length,100);
  assert(!selection.includes('data-point='));
  assert.equal(calls.length,0,'仅查看列表不应加载日线');
  window.tradePoints={active:()=>false,close(){}};
  assert.match(pointLink({code:a,id:22},agent,d.name),/data-point="600467".*data-ticket="22"/);
  click({closest:s=>s==='.cand-table tbody tr'?{querySelector:()=>button(a)}:null});
  assert.equal(calls.length,1);
  assert.equal(calls[0].url,'/api/candidate-bars?agent=gap&code=600467');
  assert(dialog.open && $('Prev').disabled);
  $('Next').onclick();assert(calls[0].opts.signal.aborted);
  await answer(calls[1],data());
  assert.match($('Title').textContent,/513260/);
  assert.match($('Quote').innerHTML,/2026-11-25.*盘中快照[\s\S]*1\.034[\s\S]*2,024 份/);
  assert.match($('MA').innerHTML,/MA5 1\.032[\s\S]*MA20 1\.025/);
  assert.match($('Plot').innerHTML,/<svg/);
  await answer(calls[0],data(a));
  assert.doesNotMatch($('Title').textContent,/600467/);
  let stopped=false;
  send(dialog,'keydown',{key:'ArrowLeft',stopPropagation(){stopped=true;},preventDefault(){}});
  assert(stopped);assert.match($('Quote').innerHTML,/2026-11-24/);
  $('Plot').getBoundingClientRect=()=>({left:0,width:720});
  $('Plot').onpointerdown({clientX:0});
  assert.match($('Quote').innerHTML,/2026-11-01/);
  dialog.querySelectorAll('[data-days]')[0].onclick();
  $('Plot').onpointermove({clientX:0});
  assert.match($('Quote').innerHTML,/2026-11-06/);
  assert.equal(calls.length,2);
  $('Prev').onclick();
  await answer(calls.at(-1),{...data(a,false),pending:true});
  assert(!$('Chart').hidden);
  assert.match($('Status').textContent,/正在补充/);
  assert.match($('Quote').innerHTML,/量 <b>—/);
  retry();const pending=calls.at(-1);
  document.hidden=true;visibility();
  assert(pending.opts.signal.aborted);
  await answer(pending,data(a));
  assert(![...timers.values()].includes(800));
  document.hidden=false;visibility();
  await answer(calls.at(-1),data(a));
  assert.match($('Quote').innerHTML,/2,024 股/);
  $('Close').onclick();assert(!dialog.open);
  click(button(c,'market')); assert.match(calls.at(-1).url,/code=000001/);
  assert.equal($('Index').textContent,'1 / 1');
  assert($('Prev').disabled && $('Next').disabled);
  for(let i=0;i<=6;i++){
    if(i)retry();
    await answer(calls.at(-1),{id:agent,code:c,bars:[],pending:true});
  }
  assert($('Chart').hidden);assert(![...timers.values()].includes(800));
  assert.match($('Status').textContent,/稍后点更新/);
  $('Reload').onclick();await answer(calls.at(-1),{id:agent,code:c,bars:[]});
  assert.match($('Status').textContent,/暂无可用日线/);
  $('Reload').onclick();await answer(calls.at(-1),{...data(c),id:'other'});
  assert($('Chart').hidden);assert.match($('Status').textContent,/重试/);
  $('Reload').onclick();await answer(calls.at(-1),null,404);
  assert.match($('Status').textContent,/重试/);
  send(dialog,'cancel',{preventDefault(){}});
  assert(!dialog.open);
  click(button(b,'brief'));assert(dialog.open);
  leave();
  assert(!dialog.open && calls.at(-1).opts.signal.aborted);
  await answer(calls.at(-1),data());
  assert(!dialog.open);assert.equal(timers.size,0);
  S.detail=many;
  for(const [group,last,n] of [['brief','610011',12],['top','610099',100]]){
    click(button(last,group));
    assert.equal($('Index').textContent,n+' / '+n);
    assert($('Next').disabled);
    $('Close').onclick();
    assert(calls.at(-1).opts.signal.aborted);
  }
  const previous={day:'2026-11-24',count:2,available:true,partial:true,since_m:615,
    top:[{code:b,name:'历史乙',strength:91,rank:2,first_m:622,last_m:810,hits:3,last:12450,
      chg_bp:150,reason:'样例 <入选依据>',held:true,budget:100000},
      {code:a,name:'历史甲',strength:65,rank:1}]};
  const archive={...d,sizing:{cap_bp:2000},candidates:{...d.candidates,previous}};
  const preopen={...d,candidates:{...archive.candidates,count:0,top:[]}};
  const switchDay=day=>click({dataset:{candidateDay:day},closest(s){return s==='[data-candidate-day]'?this:null;}});
  const originalRequests=calls.length;
  S.detail=preopen;
  assert.match(tabSelection(preopen),/上一交易日记录不完整[\s\S]*历史乙/);
  assert.doesNotMatch(tabOverview(preopen),/历史乙|data-candidate-day/);
  switchDay(d.candidates.day);
  assert.match(tabSelection(preopen),/本策略当日暂无入选标的/);
  S.detail=archive;
  assert.match(tabSelection(archive),/新仓预算[\s\S]*示例公司/);
  switchDay(previous.day);
  const past=tabSelection({...archive});
  for(const hint of ['上一交易日','2026-11-24','上一交易日记录不完整','10:15','历史乙',
    '91 分','第 2 顺位','13:30','3 次 · 首次 10:22','12.450','+1.50%','样例 &lt;入选依据&gt;','公共榜示例'])
    assert(past.includes(hint),hint);
  assert.match(past,/data-candidate="513260" data-group="previous"/);
  assert.doesNotMatch(past,/新仓预算|调整胜率|已持仓|单票上限|示例公司/);
  assert.doesNotMatch(tabSelection({...archive,id:'another'}),/历史乙/);
  assert.doesNotMatch(tabSelection({...archive,candidates:{...archive.candidates,day:'2026-11-26'}}),/历史乙/);
  const noRows=flags=>tabSelection({...archive,candidates:{...archive.candidates,
    previous:{...previous,count:0,top:[],partial:false,...flags}}});
  assert.match(noRows({}),/本策略上一交易日没有入选标的/);
  assert.match(noRows({available:false}),/上一交易日未留存候选明细/);
  assert.match(noRows({partial:true}),/上一交易日记录不完整[\s\S]*暂无可核实/);
  assert.equal(calls.length,originalRequests,'切换候选日期应直接复用已加载的记录');
  click(button(b,'previous'));
  assert.equal($('Index').textContent,'1 / 2');
  $('Next').onclick();
  assert.match(calls.at(-1).url,/code=600467/);
  $('Close').onclick();
  switchDay(d.candidates.day);
  assert.match(tabSelection(archive),/新仓预算[\s\S]*示例公司/);
  assert.doesNotMatch(tabSelection(archive),/历史乙/);
  S.detail=d;
  const before=calls.length;
  window.tradePoints.active=()=>true;
  click(button(b));assert.equal(calls.length,before);
  assert(calls.every(call=>call.url.startsWith('/api/candidate-bars?')));
  delete window.candidateChart;
  assert.doesNotMatch(tabSelection(d),/data-candidate=/);
  console.log('PASS · 当日和上一交易日候选切换、跨日隔离、空名单、记录缺失、公共榜隔离、日 K 范围、ETF、键鼠、后台暂停与成交图隔离');
})().catch(e=>{console.error(e);process.exitCode=1;});

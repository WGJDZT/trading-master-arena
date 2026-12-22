/* node tests/reviews_ui.js · 复用 DOM 桩，仅运行复盘页面脚本，不启动看板和网络。 */
'use strict';
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const assert = require('node:assert/strict');
const read = file => fs.readFileSync(path.join(__dirname,file),'utf8');
const stub = read('dom_smoke.js').split('const errors = [];')[0];
assert(!stub.includes('fetch('));
const {document,window,El} = vm.runInNewContext(stub + '\n({document,window,El})',{require});
const $ = sel => document.querySelector(sel);
const dialog = $('#rvDialog'), body = $('#rvBody'), aside = $('#rvAside'), days = $('#rvDay');
const calls = [], timers = new Map();
dialog.showModal = () => { dialog.open = true; };
dialog.close = () => { dialog.open = false; }; // 浏览器的 close 事件在后续任务中到达
El.prototype.replaceChildren = function(){this.innerHTML='';};
El.prototype.scrollIntoView = function(){};
function hydrate(el) {
  for (const a of el.attributes) {
    if (!a.name.startsWith('data-')) continue;
    const k = a.name.slice(5).replace(/-([a-z])/g,(_,x)=>x.toUpperCase());
    el.dataset[k] = a.value.replaceAll('&lt;','<').replaceAll('&gt;','>')
      .replaceAll('&quot;','"').replaceAll('&#39;',"'").replaceAll('&amp;','&');
  }
  return el;
}
El.prototype.closest = function(sel) {
  for (let n=this;n;n=n.parentNode) if(n.hasAttribute(sel.slice(1,-1))) return hydrate(n);
  return null;
};
aside.querySelectorAll = sel => aside.children.filter(n=>n.hasAttribute(sel.slice(1,-1))).map(hydrate);
const sandbox = vm.createContext({document,window,URLSearchParams,AbortController,
  setTimeout:(fn,ms)=>{timers.set(fn,ms); return fn;},clearTimeout:fn=>timers.delete(fn),
  fetch:(url,opts)=>new Promise((resolve,reject)=>calls.push({url,opts,resolve,reject}))});
vm.runInContext(read('../web/reviews.js'),sandbox,{filename:'web/reviews.js'});
const book=window.reviewBook;
const emit=(el,type,target=el)=>el._ev[type].forEach(fn=>fn({target}));
const agentButton=id=>aside.querySelectorAll('[data-rv-id]').find(n=>n.dataset.rvId===id);
const day=value=>{days.value=value;emit(days,'change');};
function clickCard(html) {
  const el = new El('div',html).firstElementChild;
  const n = calls.length;
  emit(document,'click',el.firstElementChild);
  const pair = calls.slice(n);
  assert.equal(pair.length,2,'点击卡片立即并行读取目录和详情');
  assert(book.active());
  return [pair.find(c=>c.url==='/api/review-index'),pair.find(c=>c.url.startsWith('/api/review-detail?'))];
}
function clickRetry(box,attr) {
  assert(box.innerHTML.includes(attr));
  const btn=new El('button');btn.setAttribute(attr,'');
  emit(box,'click',btn);
}
const settle = () => new Promise(resolve=>setImmediate(resolve));
async function answer(call,obj,status=200) {
  // 刻意让已经 abort 的请求仍能返回，验证迟到的结果不能覆盖新页面。
  call.resolve({ok:status===200,status,json:async()=>obj});
  await settle();
}
const today='2026-12-21', prior='2026-12-18', first='2026-12-17';
const base=30000000, trader='高频 <ETF> & "测试"';
const index={agents:[
  {id:'hft',name:trader,days:[[prior,-123],[today,327]]},
  {id:'trend',name:'趋势做T',days:[[today,450],[prior,12]]},
  {id:'qvol',name:'低波轮动',days:[[first,0]]},
  {id:'low',name:'低位挖掘',days:[],unavailable:true}
]};
const row={agent_id:'hft',agent_name:trader,day:today,day_pnl:327,day_closed:2,
  day_wins:1,day_fills:4,day_cost:120,pnl:-888,report:'不应预先加载的长文'};
const profitable={id:'hft',name:trader,day:today,verified:true,attribution:'flat',
  prev:base,end:base+327,pnl:327,cost:120,fee:90,stamp:0,impact:30,acc:-888,n:8,wn:3,
  positions:0,sell:2,buy:2,closed:{count:2,wins:1,net:327},rep:{count:1,net:-123},
  curve:[[539,1],[540,base],[541,base+500],[543,base-200],[900,base+327],[901,base*2]],
  dd:0.03,warnings:['行情 <提示>'],rule:'<规则>',report:'<script>alert("复盘")</script>\n第二行',
  reason_groups:[{reason:'<卖出原因>',wins:1,count:2,gross:447,net:327}],
  symbols:[{code:'513600',name:'<标的>',wins:1,count:2,gross:447,net:327}]};
const detailUrl=(id,date)=>'/api/review-detail?agent='+id+'&day='+date;

(async()=>{
  const card=book.card(row,{});
  assert.match(card,/data-review="hft" data-review-day="2026-12-21"/);
  assert.match(card,/高频 &lt;ETF&gt; &amp; &quot;测试&quot;/);
  assert.match(card,/当日 \+3\.27[\s\S]*1 胜 \/ 2 轮 · 50\.0%[\s\S]*累计 −8\.88/);
  assert(!card.includes(row.report));
  const own=book.card({...row,day_closed:0},{id:'trend',name:'趋势做T'});
  assert.match(own,/data-review="trend"[\s\S]*暂无完整平仓/);
  assert.equal(calls.length,0,'渲染卡片不应读取明细');
  const [directory,report]=clickCard(card);
  assert.equal(report.url,detailUrl('hft',today));
  assert(days.disabled);assert.match(body.innerHTML,/正在读取 高频 &lt;ETF&gt;/);
  await answer(report,profitable);
  assert.match(body.innerHTML,/扣除交易成本后，日内交易盈利/);
  assert.match(body.innerHTML,/买卖价差合计 \+4\.47 元，扣除 1\.20 元成本后净盈亏 \+3\.27 元/);
  assert.match(body.innerHTML,/当日平仓胜率[\s\S]*50\.0%[\s\S]*累计胜率 37\.5%/);
  assert.match(body.innerHTML,/path d="M0 [\d.]+ L2 [\d.]+ M6 [\d.]+ M720 [\d.]+"/);
  assert.match(body.innerHTML,/最高[\s\S]*\+5\.00[\s\S]*09:01[\s\S]*最低[\s\S]*−2\.00[\s\S]*09:03[\s\S]*4 个分钟点/);
  for(const value of ['提示','规则','script','卖出原因','标的','ETF']){
    assert(body.innerHTML.includes('&lt;'+value+'&gt;'));
    assert(!body.innerHTML.includes('<'+value+'>'));
  }
  const firstBody=body.innerHTML;
  await answer(directory,index);
  assert.equal(body.innerHTML,firstBody);
  assert.match(aside.innerHTML,/已核实 2 \/ 4 个体[\s\S]*\+7\.77 元[\s\S]*趋势做T[\s\S]*高频 &lt;ETF&gt;/);
  assert.match(aside.innerHTML,/data-rv-id="qvol" disabled[\s\S]*未复盘[\s\S]*读取失败/);
  assert.match(days.innerHTML,/2026-12-21.*2026-12-18.*2026-12-17/);
  assert(!days.disabled);
  assert.equal(agentButton('hft').getAttribute('aria-pressed'),'true');
  const disabled=agentButton('qvol');disabled.disabled=true;
  emit(aside,'click',disabled);emit(aside,'click',agentButton('hft'));
  assert.equal(calls.length,2);
  console.log('PASS · 点击后并行加载、目录排序、当日与累计胜率、盈亏标题、曲线断点和转义');

  body.scrollTop=123;
  emit(aside,'click',agentButton('trend').firstElementChild);
  const lateDay=calls.at(-1);
  assert.equal(lateDay.url,detailUrl('trend',today));
  assert.equal(body.scrollTop,0);assert(!body.innerHTML.includes('当日平仓胜率'));
  day(prior);
  const lateAgent=calls.at(-1);
  assert.equal(lateAgent.url,detailUrl('trend',prior));
  assert(lateDay.opts.signal.aborted);
  emit(aside,'click',agentButton('hft'));
  assert(lateAgent.opts.signal.aborted);
  assert.equal(calls.at(-1).url,detailUrl('hft',prior));
  await answer(calls.at(-1),{...profitable,day:prior,pnl:-123,cost:150,end:base-123});
  assert.match(body.innerHTML,/2026-12-18[\s\S]*价差收益被交易成本抵消/);
  const latest=body.innerHTML;
  await answer(lateAgent,{...profitable,id:'trend',day:prior});
  await answer(lateDay,null,500);
  assert.equal(body.innerHTML,latest);
  day(first);
  assert.equal(calls.at(-1).url,detailUrl('qvol',first),'原选手当天未复盘应切到可用选手');
  await answer(calls.at(-1),{id:'qvol',day:first,name:'低波轮动',verified:true,
    attribution:'quiet',positions:0,pnl:0,buy:0,sell:0,closed:{count:0,wins:0},
    heartbeats:{budget:2,messages:['买入意向 <不足一手>']}});
  assert.match(body.innerHTML,/全天空仓，暂无成交[\s\S]*2 条心跳[\s\S]*&lt;不足一手&gt;/);
  assert.match(body.innerHTML,/当日平仓胜率<\/small><strong>—/);
  assert.match(body.innerHTML,/缺少当日分钟数据/);
  assert.equal(calls.filter(c=>c.url==='/api/review-index').length,1);
  book.close();
  assert(!book.active()&&!body.innerHTML&&!aside.innerHTML);
  console.log('PASS · 切换日期和个体、取消旧请求、乱序防串、空仓和缺失行情');

  const [staleIndex,staleReport]=clickCard(card);
  emit($('#rvClose'),'click');
  assert(staleIndex.opts.signal.aborted && staleReport.opts.signal.aborted);
  const [nextIndex,nextReport]=clickCard(own);
  emit(dialog,'close'); // 前一次关闭的异步事件不应清空刚重开的报告
  assert(book.active() && !nextIndex.opts.signal.aborted && !nextReport.opts.signal.aborted);
  await answer(nextIndex,null,503);await answer(nextReport,null,404);
  assert.match(aside.innerHTML,/目录暂不可用/);
  assert.match(body.innerHTML,/这一天还没有复盘记录/);
  clickRetry(aside,'data-rv-index');const retriedIndex=calls.at(-1);
  assert.equal(retriedIndex.url,'/api/review-index');
  clickRetry(body,'data-rv-retry');
  assert.equal(calls.at(-1).url,detailUrl('trend',today));
  await answer(calls.at(-1),profitable); // 服务器错发另一位选手
  assert.match(body.innerHTML,/暂时无法读取/);
  clickRetry(body,'data-rv-retry');
  await answer(calls.at(-1),{...profitable,id:'trend',day:prior});
  assert.match(body.innerHTML,/暂时无法读取/);
  clickRetry(body,'data-rv-retry');
  await answer(calls.at(-1),{...profitable,id:'trend',name:'趋势做T',pnl:450,
    attribution:'rotation',positions:2,prior:-100,realized:-300,unreal:650,
    closed:{count:1,wins:0,net:-300},single_day:0});
  await answer(retriedIndex,index);
  assert.match(body.innerHTML,/当天盈利，唯一一轮完整平仓却亏了[\s\S]*换仓收益应与做 T 收益分开看/);
  const finalBody=body.innerHTML, finalIndex=aside.innerHTML;
  await answer(staleIndex,{agents:[]});await answer(staleReport,profitable);
  assert.equal(body.innerHTML,finalBody);assert.equal(aside.innerHTML,finalIndex);
  dialog.close();emit(dialog,'close');
  assert(!book.active()&&!body.innerHTML&&!aside.innerHTML);
  assert.equal(timers.size,0);
  assert(calls.every(c=>c.url.startsWith('/api/review-') && c.opts.cache==='no-store'));
  console.log('PASS · 关闭重开、目录与详情独立重试、响应身份校验、换仓收益与平仓亏损区分');
  const goal={title:'当日封板率',day:'2026-12-21',unit:'开仓',formula:'收盘封板次数 ÷ 总开仓次数',
    hits:7,total:11,eligible:11,pending:0,missing:0,
    today:{hits:7,total:10,eligible:10,pending:0,missing:0},samples:[
      {code:'600001',name:'<示例>',hit:true,note:'收盘价等于涨停价'}]};
  const a={id:'dragon',reviews:[{day:goal.day}]};
  document.querySelectorAll=()=>[];
  const before=calls.length;
  book.badge(a);book.badge(a,true);
  assert.equal(calls.length,before+1);
  assert.equal(calls.at(-1).url,'/api/strategy-goals');
  await answer(calls.at(-1),{goals:{dragon:goal}});
  assert.match(book.badge(a,true),/策略成功率 · 当日封板率[\s\S]*63\.6%（7\/11）[\s\S]*总开仓次数/);
  const [dates,detail]=clickCard(book.card(row,{id:'dragon',name:'龙头打板'}));
  await answer(dates,{agents:[{id:'dragon',name:'龙头打板',days:[[today,327]]}]});
  await answer(detail,{...profitable,id:'dragon',name:'龙头打板',goal});
  assert.match(body.innerHTML,/当日开仓[\s\S]*70\.0%（7\/10）[\s\S]*&lt;示例&gt;[\s\S]*命中/);
  book.close();
  assert.equal(timers.size,0);
  console.log('PASS · 成功率摘要去重、当日与累计口径、逐笔证据');
})().catch(err=>{console.error(err);process.exitCode=1;});

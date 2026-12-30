/* node tests/trend_cost_ui.js · 全部为构造成交，金额用分，价格用厘。 */
'use strict';
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const assert = require('node:assert/strict');
const read = p => fs.readFileSync(path.join(__dirname,p),'utf8');
const stub = read('dom_smoke.js').split('const errors = [];')[0];
const {document,window,location} = vm.runInNewContext(stub +
  '\n({document,window,location})', {require});
const sandbox = vm.createContext({document,window,location,AbortController,setTimeout,clearTimeout,setInterval(){}});
const app = read('../web/app.js'), init = app.lastIndexOf('  applyRoute();');
assert(init > 0);
vm.runInContext(app.slice(0,init) +
  'window.ui={S,trendRounds,trendRows,trendSource,trendResult,trendPanel,trendTicket,trendCost,trendPosition,trendUnit};})();',sandbox);
const {S,trendRounds,trendRows,trendSource,trendResult,trendPanel,trendTicket,trendCost,trendPosition,trendUnit} = window.ui;
const day = '2020-01-02', ts = Date.parse(day + 'T10:00:00+08:00') / 1000;
const fill = (id,side,qty,price,reason,extra={}) => ({id,side,qty,price,reason,day,ts:ts+id,
  code:'A',name:'测试甲',amount:price*qty/10,fee:500,stamp:0,impact:0,...extra});
const base = fill(1,'买入',2000,8000,'建仓',{fee:600});
const high = fill(2,'卖出',500,12500,'冲高做T卖出 25%',{fee:550,stamp:314,impact:11,pnl:123});
const other = fill(3,'买入',100,6800,'建仓',{code:'B',name:'测试乙'});
const part = fill(4,'买入',200,12000,'正T回落接回',{impact:25});
const final = fill(5,'买入',300,11800,'正T回落接回');
const filled = [base,high,other,part,final];
const result = trendRounds(filled), round = result.rounds[0];
assert.equal(result.rounds.length,1);
assert.equal(round.covers.length,2);
assert.equal(round.received,624125);
assert.equal(round.paid,595025);
assert.equal(round.fees,1900);
assert.equal(round.saved,29100);
assert.equal(round.beforeNet-round.afterNet,round.saved);
assert.equal(round.beforeAvg,8003);
assert.equal(round.afterAvg,8977);
assert.equal(round.held,2000);
assert.equal(result.pending.size,0);
assert.equal(result.positions.get('A').saved,29100);
assert.match(trendTicket(result,5),/降本 291.00 元/);
for (const id of [2,4]) assert.doesNotMatch(trendTicket(result,id),/291.00/);
assert.equal(trendTicket(result,3),'—');

const d = {id:'trend',strategy_key:'trend_t',strategy_version:'test',name:'测试',fill_seq:5};
S.tab = 'records';
S.clockBase = {now:ts+50,at:Date.now()};
S.status = {system:{started:1}};
window.tradePoints = {};
const load = rows => Object.assign(trendCost,{result:trendRounds(rows),seq:d.fill_seq,source:trendSource(d)});
load(filled);
const html = trendPanel(d);
for (const value of ['降本 291.00 元','降 0.5820 元','降 0.1455 元','8.0030 → 7.8575','8.003 → 8.977',
  '19.00 元','data-ticket="2"','data-ticket="4"','data-ticket="5"']) assert(html.includes(value),value);
assert.match(trendPosition(d,{code:'A',qty:2000,cost:8977}),/291.00/);
assert.equal(trendPanel({...d,id:'other'}),'');
assert.equal(trendPanel({...d,strategy_key:'other'}),'');
assert(!trendResult({...d,fill_seq:6}));
assert(!trendResult({...d,strategy_version:'next'}));
S.status.system.started++;
assert(!trendResult(d));
assert.match(trendUnit(1,20000),/不足/);
assert.match(trendUnit(7,1200),/0\.000058/);

const sell = fill(6,'卖出',100,11000,'冲高做T卖出');
const buy = fill(7,'买入',100,10990,'正T回落接回');
load([...filled,sell,buy]);
assert.match(trendPanel(d),/增本 9.00 元/);
assert.match(trendPanel(d),/降本 282.00 元/);
assert.equal(trendRounds([base,sell,{...buy,price:10900,amount:109000}]).rounds[0].saved,0);
const exit = fill(8,'卖出',2000,10000,'退出');
const fresh = trendRounds([...filled,exit,{...base,id:9}]).positions.get('A');
assert.equal(fresh.saved,0);
assert.equal(fresh.net,1600600);

const partial = filled.slice(0,-1);
load(partial);
trendCost.filter = 'open';
assert.match(trendPanel(d),/已补 200 股/);
assert.match(trendPanel(d),/待回补/);
S.clockBase.now = ts+5*3600;
assert.match(trendPanel(d),/按减仓处理/);
for (const last of [{...final,reason:'普通买入'},{...final,day:'2020-01-03'},
    {...final,qty:400,amount:472000},{...final,side:'卖出',reason:'底仓减仓'}]) {
  const x = trendRounds([...partial,last]);
  assert.equal(x.rounds[0].saved,null);
  assert.equal(x.pending.size,0);
}
assert.equal(trendRounds([base,high,sell,buy]).rounds[1].saved,null);
assert.equal(trendRounds([base,part,final]).rounds.length,0);
assert.throws(()=>trendRounds([high]),/底仓/);
assert.throws(()=>trendRounds([base,{...high,stamp:undefined}]),/费用/);

(async()=>{
  const requests = [], ctl = new AbortController();
  const reply = data => ({ok:true,headers:{get:()=>null},json:async()=>data});
  sandbox.fetch = async url => {
    const before = Number(url.split('before=')[1]);
    requests.push(before);
    return reply({id:'trend',fill_seq:6,fills:filled.filter(x=>x.id<before).reverse().slice(0,2)});
  };
  const seq = rows => Array.from(rows,x=>x.id);
  assert.deepEqual(seq(await trendRows(d,[],ctl)),[1,2,3,4,5]);
  assert.deepEqual(requests,[6,4,2]);
  requests.length = 0;
  const recent = {...d,fills:[final,part]};
  assert.deepEqual(seq(await trendRows(recent,[],ctl)),[1,2,3,4,5]);
  assert.deepEqual(requests,[4,2]);
  requests.length = 0;
  assert.deepEqual(seq(await trendRows(recent,partial,ctl)),[1,2,3,4,5]);
  assert.deepEqual(requests,[]);
  await trendRows(d,partial,ctl);
  assert.deepEqual(requests,[6]);
  await assert.rejects(trendRows({...d,fills:[final,other]},[],ctl),/不连续/);
  for (const page of [{id:'other',fill_seq:5},{id:'trend',fill_seq:4},{id:'trend',fill_seq:5,fills:[]}]) {
    sandbox.fetch = async()=>reply(page);
    await assert.rejects(trendRows(d,[],ctl));
  }
  console.log('趋势做 T 逐轮降本、账面均价、分批与跨日、缓存及分页核对通过');
})().catch(e=>{console.error(e);process.exitCode=1;});

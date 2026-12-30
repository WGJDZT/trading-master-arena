/* node tests/sizing_ui.js · 用构造数据验证仓位与候选明细。 */
'use strict';
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const assert = require('node:assert/strict');
const read = p => fs.readFileSync(path.join(__dirname, p), 'utf8');
const stub = read('dom_smoke.js').split('const errors = [];')[0];
assert(!stub.includes('fetch('));
const {document,window,location,El,walkTree} = vm.runInNewContext(stub +
  '\n({document,window,location,El,walkTree})', {require});
const sandbox = vm.createContext({document,window,location,setInterval(){}});
const app = read('../web/app.js'), init = app.lastIndexOf('  applyRoute();');
assert(init > 0);
vm.runInContext(app.slice(0,init) +
  'window.ui={sizingPanel,tabRules,tabSelection,heroKpis,positionsHtml,watchRow,patchDeep};})();', sandbox);
const {sizingPanel,tabRules,tabSelection,heroKpis,positionsHtml,watchRow,patchDeep} = window.ui;
const sizing = {held:3, limit:10, room:7, cash_floor:0, reserve_bp:0, cover:0, available:12000000,
  trades:8, wins:4, rate_bp:5000, cap_bp:3000, strength:50, rank:1, budget:4560000};
const d = {strategy_key:'dragon_board', equity:20000000, cash:12000000, positions:3, sizing};
const row = {code:'600001',name:'示例股',strength:70,rank:1,weight_bp:2592,budget:5184000,
  hits:2,first_m:603,last_m:630,adjusted_bp:5000,symbol_wins:1,symbol_trades:2,band_wins:3,band_trades:6,
  reason:'<信号>',last:10000,chg_bp:800};
const strong = sizingPanel(d,true);
for (const info of ['实际仓位','40.00%','不设固定现金预留','120,000.00','50.00%',
  '单票开仓上限','30%','60,000.00','首选预算示例','22.80%','同档其他标的','平方根']) {
  assert(strong.includes(info),info);
}
assert.match(heroKpis(d).flat().join(' '),/持仓总市值 · 40\.0%.*80,000\.00/);
const holding = {...d,positions:1,positions_detail:[
  {code:'600001',name:'示例股',value:2460000,qty:2000,cost:12000,last:12300,
    unrealized:60000,price_source:'last',buy_ts:1797817920}]};
assert.match(positionsHtml(holding),/占权益 12\.3%.*24,600\.00/);
assert.doesNotMatch(positionsHtml({...holding,equity:0}),/Infinity|NaN|占权益/);
assert(!strong.includes('每多持有一只'));
const trend = {...d,strategy_key:'trend_t',sizing:{...sizing,cap_bp:1800,cash_floor:8000000,
  reserve_bp:4000,cover:1250000,available:2750000,limit:6,room:3}};
const detail = sizingPanel(trend,true);
assert(!detail.includes('平方根'));
assert.match(detail,/92,500\.00.*40%.*待回补 ¥ 12,500\.00/);
assert(detail.includes('27,500.00'));
const full = {...d,sizing:{...sizing,room:0,held:10,budget:0}};
assert.match(sizingPanel({...d,id:'qvol',strategy_key:'quant'},true),/股票代码，不影响预算/);
assert.match(sizingPanel(full),/持仓数量已达上限/);
assert.match(watchRow(full,row),/没有空位/);
assert.match(watchRow(full,{...row,held:true}),/已持仓/);
assert.match(watchRow(d,{...row,rank:0}),/无卖一/);
assert.doesNotMatch(watchRow(d,{...row,rank:0}),/51,840|第 0 顺位/);
const tight = watchRow({...d,cash:500000},{...row,budget:500000,rank:2});
assert.match(tight,/5,000\.00.*占权益 2\.50%/);
assert.match(tight,/第 2 顺位[\s\S]*25\.92%/);
for (const [strength,band] of [[39,'弱'],[40,'中'],[69,'中'],[70,'强']]) {
  assert(watchRow(d,{...row,strength}).includes(strength+' 分 · '+band));
}
window.candidateChart = {};
const selection = tabSelection({...d,candidates:{count:1,top:[row]}});
for (const info of ['data-candidate="600001" data-group="top"', '¥ 51,840.00','70 分 · 强',
  '第 1 顺位','同档 3 胜 / 6 笔','同票 1 胜 / 2 笔', '首次 10:03','10:30','&lt;信号&gt;']) {
  assert(selection.includes(info), info);
}
const older = tabSelection({...d,sizing:{trades:0},candidates:{count:1,top:[{code:'000001',score:9}]}});
assert(!older.includes('9 分'));
assert.doesNotMatch(older+selection+sizingPanel({...d,equity:0}),/undefined|NaN|Infinity|<信号>/);
const single = {id:'qpair',strategy_key:'full_board',cash:12345678,equity:12345678,positions:0,
  params:{min_pct:750,max_pct:980,stop_bp:-500,max_hold_days:1},
  sizing:{...sizing,held:0,limit:1,room:1,cap_bp:10000,available:12345678,budget:12345678}};
const rules = tabRules(single);
for (const info of ['全仓打板','单票全仓','7.5% 至 9.8%','涨幅上限','首次强度复核日','-5%',
  '一次卖出全部可卖股数','全仓买入预算','123,456.78','100%','持有 0 / 1 只','每手 100 股']) {
  assert(rules.includes(info),info);
}
assert.doesNotMatch(rules,/980%|配对回归|逐只按信号|增配|胜率只影响金额|平方根|首选预算示例|回补|undefined|NaN/);
const allIn = {...row,weight_bp:10000,budget:single.cash};
assert.match(tabSelection({...single,candidates:{count:1,top:[allIn]}}),/单票全仓[\s\S]*123,456\.78[\s\S]*100\.00%/);
const occupied = {...single,cash:12345,positions:1,sizing:{...single.sizing,held:1,room:0,available:12345,budget:0}};
assert.match(sizingPanel(occupied),/清仓前不加仓[\s\S]*全仓买入预算[\s\S]*¥ 0\.00/);
for (const blocked of [watchRow(single,{...allIn,rank:2}),watchRow(occupied,allIn)]) {
  assert.match(blocked,/仅备案/);
  assert.doesNotMatch(blocked,/123,456\.78|watch-weight/);
}
assert.match(watchRow(occupied,{...allIn,held:true}),/已持仓/);
assert.match(watchRow(single,{...allIn,rank:0}),/无卖一/);
const sale = sellable => positionsHtml({...occupied,positions_detail:[{...holding.positions_detail[0],sellable}]});
assert.match(sale(false),/T\+1 锁定/);
assert.match(sale(true),/可整仓卖出/);
assert.match(tabRules({...d,params:{max_pct:1005}}),/龙头打板[\s\S]*10\.05%[\s\S]*平方根/);
const box = new El(), find = k => walkTree(box, n => n.getAttribute('data-k') === k);
patchDeep(box,selection);
const current = find(row.code);
assert(current);
patchDeep(box,tabSelection({...d,candidates:{count:1,top:[{...row,rank:0}]}}));
assert(find(row.code) === current);
assert.match(find(row.code).innerHTML,/无卖一/);
const market = {state:'live',kind:'stock',market_cap_bp:450,market_bp:-210,
  opening_count:3,opening_cap_bp:250,minute:575,level:-4700,count:50,up:15,down:34,mean_bp:-75,
  base_weight_bp:1320,base_budget:100000};
const effect = {...d,sizing:{...sizing,environment:market,weight_bp:1292}};
const live = sizingPanel(effect,true);
for (const term of ['主板等权涨跌','-0.75%','-2.10%','13.20% → 12.92%','竞价调整','10:10']) {
  assert(live.includes(term),term);
}
assert.match(sizingPanel({...d,sizing:{...sizing,environment:{...market,state:'thin'}}}),/有效行情不足/);
const lunch = sizingPanel({...d,sizing:{...sizing,environment:{...market,state:'rest',count:0,minute:740}}});
assert.match(lunch,/午间休市/);
assert.doesNotMatch(lunch,/等待有效报价/);
const modified = watchRow(d,{...row,base_weight_bp:1250,base_budget:5000000,market_bp:100,
  opening_price:11500,opening_amount:4000000,opening_used:true,opening_bp:-50});
for (const term of ['调整前','大盘 +1.00%','竞价 -0.50%','竞价 11.500 · 400.0 万元']) {
  assert(modified.includes(term),term);
}
console.log('PASS · 仓位占用、现金预留、同档胜负、信号强度、预算截断、单票全仓、无卖一与增量刷新');

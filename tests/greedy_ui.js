/* node tests/greedy_ui.js · 复用离线 DOM 桩，仅使用合成快照 */
'use strict';
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const assert = require('node:assert/strict');
const read = name => fs.readFileSync(path.join(__dirname, name), 'utf8');
const stub = read('dom_smoke.js').split('const errors = [];')[0];
assert(!stub.includes('fetch('));
const {document,window,location,walkTree} = vm.runInNewContext(
  stub + '\n({document,window,location,walkTree})', {require});
const $ = selector => document.querySelector(selector);
const html = read('../web/index.html');
const block = html.match(/<section [^>]*id="panel-greedy"[\s\S]*?<\/section>/)[0];
assert.match(block, /不计入竞赛[\s\S]*排除 ETF[\s\S]*T\+1[\s\S]*50 轮/);
assert.match(block, /0\.2 ×（入选强度 − 50）.*0\.8 ×（市场温度 − 50）.*取 −1.*取 0\.5.*逻辑回归.*1%～99%/s);
assert.match(block, /日均期望收益率.*整轮期望收益率 ÷ 预计持有天数.*校准胜率、综合分和推荐顺位.*不含买入日/s);
$('#fixture').innerHTML = block;
const sandbox = vm.createContext({document,window,location,setInterval(){}});
const app = read('../web/app.js');
vm.runInContext(app.slice(0, app.lastIndexOf('  applyRoute();')) +
  'window.ui={S,render,nav};})();', sandbox);
const {S,render,nav} = window.ui;
const ts = Date.UTC(2026, 0, 5, 2, 15) / 1000;
const refresh = greedy => {
  S.data = {agents:[],market:{},rankings:{day:[]},system:{now:ts},greedy};
  render(S.data);
};
const body = id => $('#' + id).children.map(node => node.innerHTML).join(' ');
const details = $('#greedyDetails'), trigger = $('#navGreedy'), panel = $('#panel-greedy');
const emit = (node, name) => node._ev[name].forEach(fn => fn({target:node}));
refresh();
assert(panel.hidden && trigger.hidden);
const first = {code:'600001',name:'甲样本',agent:'策略甲',strength:72,rank:2,last:11020,
  reason:'<入选>',score:68,adjusted_bp:5520,rate_bp:5880,wins:12,trades:21,last_m:606};
const second = {...first,code:'600002',name:'乙样本',agent:'策略乙',rank:1,trades:0,wins:0,
  score:80,adjusted_bp:5000,rate_bp:5600};
const fill = {id:1,ts,day:'2026-01-05',code:first.code,name:first.name,side:'买入',
  qty:900,price:11000,amount:990000,pnl:null,reason:'<买入信号>'};
const g = {initial:1000000,equity:1001250,cash:9450,value:991800,day_pnl:-150,pnl:1250,
  day:'2026-01-05',ts:ts+20,quote_ts:ts,status:'持仓',reason:'<等待信号>',temperature:52.5,
  advancers:105,decliners:92,eligible:3,ranked:[first,second],fills:[fill],closed:0,wins:0,
  position:{...first,qty:900,buy_ts:ts,buy_day:fill.day,cost:11006,value:991800,
    unrealized:1250,holding_days:1,temperature:50}};
refresh(g);
assert(!trigger.hidden && !panel.hidden);
assert.match(body('greedyMetrics'), /初始本金.*?10,000\.00.*?总权益.*?10,012\.50.*?94\.50.*?9,918\.00.*?-1\.50.*?\+12\.50/s);
assert.match(body('greedyHeat'), /52\.5%.*涨 105 · 跌 92.*2026-01-05 10:15:00/);
assert.match(body('greedyState'), /持仓.*甲样本.*&lt;等待信号&gt;/);
assert.equal(body('greedyRanked'), '', '折叠时跳过行情表格渲染');
assert.doesNotMatch(body('kpis'), /10,012\.50/);
assert.doesNotMatch(body('rankList') + body('fillBody'), /甲样本/);
let focused = false, scrolled = false;
$('#greedyToggle').focus = () => {focused = true;};
panel.scrollIntoView = () => {scrolled = true;};
emit(trigger,'click');
assert(details.open && focused && scrolled);
emit(details,'toggle');
assert.match(body('greedyHolding'), /甲样本.*900 股.*策略甲.*持仓第 1 个交易日.*11\.006.*11\.020.*浮动盈亏 \+12\.50.*买入时预估胜率 58\.80%.*市场温度 50%/s);
assert.match($('#greedyResults').textContent, /暂无完整平仓/);
assert.match($('#greedyCount').textContent, /可买 3 只.*展示 2 只.*仅供观察/);
assert.match(body('greedyRanked'), /甲样本.*58\.80%.*12 胜 \/ 21 轮.*55\.20%.*10:06 入选.*&lt;入选&gt;.*乙样本.*无样本 · 仅估计/s);
assert.match($('#greedyCount').textContent, /旧版快照/);
assert.doesNotMatch(body('greedyRanked') + body('greedyHolding'), /校准|NaN|undefined|日均期望/);
assert.match(body('greedyFills'), /买入.*2026-01-05 10:15:00.*11\.000.*9,900\.00.*—.*&lt;买入信号&gt;/s);
const method = walkTree(details, n => n.classList.contains('greedy-method'));
method.open = true;
const row = $('#greedyRanked').children[0];
refresh({...g,ts:ts+30,temperature:0,ranked:[{...first,last:11123},second]});
assert(details.open && method.open);
assert.equal($('#greedyRanked').children[0],row);
assert.match(row.innerHTML,/11\.123/);
assert.match(body('greedyHeat'),/>0%/);
// 首选的校准胜率较低，但日均期望更高。保持服务端顺序，不用胜率重新排名。
const fast = {...first, raw_rate_bp:5880, rate_bp:4000, upside_bp:600, downside_bp:300,
  expected_bp:60, expected_days:2.5, daily_bp:24};
const slow = {...second, raw_rate_bp:5600, rate_bp:5000, upside_bp:300, downside_bp:400,
  expected_bp:-50, expected_days:5, daily_bp:-10};
refresh({...g,ranked:[fast,slow],position:{...g.position,...slow}});
assert.match(body('greedyState'), /持有.*乙样本.*观察首位.*甲样本.*日均期望.*\+0\.240%.*2\.50 个交易日/s);
assert.match(body('greedyRanked'), /甲样本.*\+0\.240%.*整轮 \+0\.600%.*2\.50 个交易日.*校准 40\.00%.*原始 58\.80%.*盈 6\.00%.*亏 3\.00%.*乙样本.*-0\.100%.*校准 50\.00%/s);
assert.match(body('greedyHolding'), /买入时校准胜率 50\.00%.*原始 56\.00%.*买入时日均期望 -0\.100%.*整轮期望 -0\.500%.*5\.00 个交易日.*盈利幅度 3\.00%.*亏损幅度 4\.00%/s);
refresh({...g,position:null,status:'空仓',ranked:[{...fast,daily_bp:0,expected_bp:0}]});
assert.match(body('greedyState'), /本轮首选.*甲样本.*日均期望.*0\.000%/s);
assert.doesNotMatch($('#greedyCount').textContent, /旧版快照/);
refresh({...g,closed:2,wins:1,status:'已清仓',position:null,temperature:null,ranked:[],eligible:0,
  fills:[{...fill,id:2,side:'卖出',pnl:-235,reason:'卖出信号'},fill]});
assert.match(body('greedyHeat'),/>—/);
assert.match(body('greedyHolding'), /当前空仓/);
assert.match(body('greedyRanked'), /暂无入选股票/);
assert.match(body('greedyFills'), /卖出.*-2\.35.*卖出信号.*买入/s);
assert.match($('#greedyResults').textContent, /2 轮.*1 胜.*模拟成交胜率 50\.00%/);
S.view = 'agent'; nav(S.data);
assert(trigger.hidden);
S.view = 'main'; refresh(null);
assert(panel.hidden && trigger.hidden);
console.log('PASS · 贪心算法独立模拟、按日均期望排序、胜率校准、持仓与首选区分、成交、展开和增量刷新、旧版兼容');

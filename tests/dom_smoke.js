/* 前端冒烟测试（Node 22+，零依赖）：用最小 DOM 桩实跑 app.js，
   连本机 8788 服务走多轮真实巡检，验证：
   主体——无异常 / 节点复用 / 304 / 综合评分榜；
   详情——深层 keyed 复用 / 滚动保留 / 曲线骨架常驻 / 304 零重绘。
   用法：node tests/dom_smoke.js
   离线专项：node tests/dom_smoke.js --profile-only / --poll-only / --rank-only  */
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ATTR = /([:\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')/g;
function attrsOf(raw) {
  const out = [];
  let m;
  ATTR.lastIndex = 0;
  while ((m = ATTR.exec(raw))) out.push({name: m[1], value: m[2] !== undefined ? m[2] : m[3]});
  return out;
}
function topNodes(html) {
  /* 提取顶层元素：足够 patch/syncNode 使用（属性 + innerHTML + data-k）。 */
  const out = [], stack = [];
  const re = /<(\/?)([a-zA-Z][\w-]*)([^>]*)>/g;
  let m;
  while ((m = re.exec(html))) {
    const closing = m[1] === '/', tag = m[2];
    const selfClose = /\/\s*$/.test(m[3]) ||
      /^(br|hr|img|input|meta|link|circle|path|use)$/i.test(tag);
    if (closing) {
      const i = stack.map(s => s.tag).lastIndexOf(tag);
      if (i < 0) continue;
      const cur = stack[i];
      stack.length = i;
      cur.inner = html.slice(cur.openEnd, m.index);
      if (i === 0) out.push(cur);
    } else {
      const cur = {tag, attrs: attrsOf(m[3]), openEnd: re.lastIndex, inner: ''};
      if (selfClose) { if (!stack.length) out.push(cur); }
      else stack.push(cur);
    }
  }
  stack.forEach((cur, i) => {
    cur.inner = html.slice(cur.openEnd);
    if (i === 0) out.push(cur);
  });
  return out;
}

class El {
  constructor(tag = 'div', html = '', attrs = []) {
    this.tagName = (tag || 'div').toUpperCase();
    this._attrs = new Map(attrs.map(a => [a.name, a.value]));
    this.children = [];
    this.style = {};
    this.dataset = {};
    this.parentNode = null;
    this.classList = {
      add: (...cs) => { const s = new Set(this._cls); cs.forEach(c => s.add(c));
                        this.setAttribute('class', [...s].join(' ')); },
      remove: (...cs) => { const s = new Set(this._cls); cs.forEach(c => s.delete(c));
                           this.setAttribute('class', [...s].join(' ')); },
      toggle: (c, force) => { const on = force === undefined ? !this.classList.contains(c) : !!force;
                              if (on) this.classList.add(c); else this.classList.remove(c); return on; },
      contains: c => this._cls.includes(c),
    };
    this.scrollTop = 0; this.scrollLeft = 0;
    this.isConnected = true;
    this.nodeType = 1;
    this.hidden = false;
    this.textContent = '';
    this._html = '';
    if (html) this.innerHTML = html;
  }
  get _cls() { return (this.getAttribute('class') || '').split(/\s+/).filter(Boolean); }
  get attributes() { return [...this._attrs].map(([name, value]) => ({name, value})); }
  getAttribute(k) { return this._attrs.has(k) ? this._attrs.get(k) : null; }
  setAttribute(k, v) { this._attrs.set(k, String(v)); if (k.startsWith('data-')) this.dataset[k.slice(5)] = String(v); }
  removeAttribute(k) { this._attrs.delete(k); }
  hasAttribute(k) { return this._attrs.has(k); }
  get innerHTML() { return this._html; }
  set innerHTML(v) {
    this._html = String(v);
    this.children = topNodes(this._html).map(n => {
      const e = new El(n.tag, '', n.attrs);
      e.parentNode = this;
      if (n.inner) e.innerHTML = n.inner;   // 递归构造整棵树，供深层补丁复现
      return e;
    });
  }
  get childNodes() { return this.children; }
  get firstElementChild() { return this.children[0] || null; }
  get lastElementChild() { return this.children[this.children.length - 1] || null; }
  insertBefore(node, ref) {
    if (node === ref) return;
    if (node.parentNode) node.parentNode.removeChild(node);
    const i = ref ? this.children.indexOf(ref) : this.children.length;
    this.children.splice(i < 0 ? this.children.length : i, 0, node);
    node.parentNode = this;
  }
  removeChild(node) { const i = this.children.indexOf(node); if (i >= 0) this.children.splice(i, 1); }
  addEventListener(type, fn) { (this._ev ||= {})[type] = [...(this._ev?.[type] || []), fn]; }
  closest() { return null; }
  animate() {}
  getBoundingClientRect() { return {top: 0}; }
  matches() { return false; }
}

const nodes = new Map();
function walkTree(root, pred) {
  if (!root) return null;
  if (pred(root)) return root;
  for (const c of root.children || []) { const f = walkTree(c, pred); if (f) return f; }
  return null;
}
function lookupById(sel) {
  const id = sel.slice(1);
  for (const root of nodes.values()) {
    const f = walkTree(root, n => n.getAttribute('id') === id);
    if (f) return f;
  }
  return null;
}
const document = {
  visibilityState: 'visible',
  querySelector(sel) {
    if (/^#[A-Za-z][\w-]*$/.test(sel)) {
      const hit = lookupById(sel);
      if (hit) return hit;
      // 动态查找用的 id：找不到就返回 null，贴近真实 DOM
      if (/^#(dtSvg|dtBody|eqSvg|eqBody)$/.test(sel)) return null;
      if (!nodes.has(sel)) {
        const e = new El('div'); e.setAttribute('id', sel.slice(1)); nodes.set(sel, e);
      }
      return nodes.get(sel);
    }
    if (sel.indexOf('.timeline[data-k="timeline"]') >= 0)
      return walkTree(nodes.get('#agentContent'),
        n => n.getAttribute('data-k') === 'timeline' && n._cls.includes('timeline'));
    if (!nodes.has(sel)) nodes.set(sel, new El('div'));
    return nodes.get(sel);
  },
  createElement(tag) { return new El(tag); },
  addEventListener(type, fn) { (document._ev[type] ||= []).push(fn); },
  _ev: {},
  fullscreenElement: null,
  documentElement: new El('html'),
};
const location = {hash: '#/'};
const window = {
  addEventListener(type, fn) { (window._ev[type] ||= []).push(fn); },
  _ev: {}, scrollTo(){}, scrollY: 0,
};
const errors = [];
let conditional = 0, notModified = 0, ok200 = 0;
let detailMode = 'live', forceSeq = 0, detail200 = 0;
let fixedCandidates, liveHasCurve;
const hasDayPoints = d => (d.curve || []).some(([m, v]) => m >= 540 && m <= 900 && v > 0);
const fetchErrors = [];
let mainFetches = 0;

const sandbox = {
  document, window, location, console, AbortController,
  Date, Math, JSON, Set, Map, Array, Object, String, Number, Boolean, RegExp, Error,
  setTimeout, clearTimeout, setInterval, clearInterval,
  requestAnimationFrame: fn => fn(),
  fetch: async (url, opts = {}) => {
    const isDetail = url.startsWith('/api/agent/');
    if (url.startsWith('/api/overview')) mainFetches++;
    // force 模式：剥掉条件头并注入递增权益，制造「详情数据真的变了」的一轮刷新
    if (detailMode === 'force' && isDetail) {
      opts = {...opts, headers: {...(opts.headers || {})}};
      delete opts.headers['If-None-Match'];
    }
    if (opts.headers && opts.headers['If-None-Match']) conditional++;
    let r;
    try { r = await fetch('http://127.0.0.1:' + (Number(process.env.ARENA_TEST_PORT) || 8788) + url, opts); }
    catch (e) {
      if (url === '/api/overview' && e.name !== 'AbortError') fetchErrors.push(String(e));
      throw e;
    }
    if (r.status === 304) notModified++; else if (r.status === 200) ok200++;
    if (detailMode === 'force' && isDetail && r.status === 200) {
      detail200++;
      const d = await r.json();
      d.equity = (d.equity || 0) + (++forceSeq);
      // 仅对比相同候选的节点复用，避免实盘行情换帧造成候选顺序变化。
      fixedCandidates ??= d.candidates.top;
      d.candidates.top = fixedCandidates;
      // 盘前真实曲线为空。仅在两轮节点复用测试中补入合成点，恢复真实响应后再核对空图。
      if (!hasDayPoints(d)) d.curve = [[540, 10000000], [541, 10000100]];
      // 只在测试桩改写响应。首轮异常，第二轮恢复且清仓，检查历史展开保持和合计清零。
      const active = forceSeq === 1;
      const event = {message: '行情 <超时>', count: 2, started_at: 1797817920, last_at: 1797817925,
                     recovered_at: active ? null : 1797817930};
      const old = {message: '旧故障', count: 1, started_at: 1797817800, recovered_at: 1797817810};
      d.incidents = {current: active ? [event] : [], history: active ? [old] : [event, old],
        legacy: '历史 CN', legacy_evidence: {first_log_at: 1797817000, last_log_at: 1797817100,
          next_heartbeat_at: 1797817200}};
      d.positions_detail = active ? [
        {code: '600016', qty: 100, cost: 10000, last: 11000, value: 110000, cost_value: 100000,
          unrealized: 10000, price_source: 'last'},
        {code: '600900', qty: 100, cost: 12000, last: 12000, value: 120000, cost_value: 120000,
          unrealized: 0, price_source: 'cost'},
      ] : [];
      d.positions = d.positions_detail.length;
      d.positions_total = active ? {value: 230000, cost: 220000, unrealized: 10000}
        : {value: 0, cost: 0, unrealized: 0};
      d.position_value = d.positions_total.value;
      d.cash = d.equity - d.position_value;
      return {status: 200, ok: true, headers: {get: () => '"forced-' + forceSeq + '"'},
              json: async () => d};
    }
    if (isDetail && r.status === 200) {
      liveHasCurve = hasDayPoints(await r.clone().json());
      detail200++;
    }
    return r;
  },
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

const src = fs.readFileSync(path.join(__dirname, '..', 'web', 'app.js'), 'utf8');
// 每次只替换测试 VM 中的启动入口，实际渲染与点击事件沿用原前端。
if (process.argv.includes('--rank-only')) {
  const assert = require('node:assert/strict');
  sandbox.setInterval = () => {};
  const init = src.lastIndexOf('  applyRoute();');
  assert(init > 0);
  vm.runInContext(src.slice(0, init) +
    'window.board = {S, rank, rankVal, rankStamp, tabRecords, refresh};})();', sandbox);
  const {S, rank, rankVal, rankStamp, tabRecords, refresh} = window.board;
  const root = $('#rankList'), tabs = $('#rankTabs'), timestamp = $('#rankStamp');
  const switchTo = period => {
    const b = tabs.children.find(t => t.dataset.p === period);
    tabs._ev.click[0]({target: {closest: () => b}});
    assert.equal(b.getAttribute('aria-pressed'), 'true');
    assert.equal(tabs.children.filter(t => t.classList.contains('on')).length, 1);
    assert.equal(root.scrollTop, 0);
  };
  const periods = ['day','month','win','total','score'];
  for (const period of periods) {
    const button = new El('button');
    button.setAttribute('data-p', period);
    tabs.insertBefore(button, null);
  }
  const ts = Date.parse('2026-12-31T16:00:05Z') / 1000;
  const agent = (id, value, place) => ({
    id, name:'账户 ' + id, avatar:id, strategy:'策略', color:'#cde',
    equity:30000100, day_pnl:1000, months:{'2026-12':990000,'2027-01':9950},
    performance:{trades:3, wins:0, win_rate:0, max_dd_bp:156}, score:11.8,
    rank:place, period_value:value,
  });
  const day = [agent('a', 400, 1), agent('b', 400, 1), agent('c', -40, 3)];
  const noSample = {...agent('c', null, null), performance:{trades:0, win_rate:0}};
  const old = {...day[0]}; delete old.period_value;
  S.data = {system:{now:ts, initial_cents:30000000, quote_ts:ts}, phase:'上午交易',
    rankings:{day, month:[agent('b', 780000, 1)], win:[agent('a', 0, 1), noSample],
      total:[agent('a', -521004, 1)], score:[{...agent('c', 18.6, 1),
        score_detail:{ret_bp:387, confidence:0.55}}]}};
  rankStamp(); rank(day);
  assert.match(timestamp.textContent, /2027-01-01 00:00:05/);
  assert.equal(rankVal(old, 'month'), 9950, '旧版跨月使用北京时间');
  assert.equal(rankVal(old, 'total'), 100);
  assert.equal(rankVal(old, 'score'), 11.8);
  assert.equal(rankVal({performance:{trades:0}}, 'win'), null);
  const first = root.children[0];
  assert.match(first.innerHTML, /rk gold">1[\s\S]*¥ \+4\.00/);
  assert.match(root.children[1].innerHTML, /rk gold">1/);
  assert.match(root.children[2].innerHTML, /rk bronze">3[\s\S]*¥ -0\.40/);
  assert.equal(first.getAttribute('href'), '#/agent/a/overview');
  root.scrollTop = 62;
  const reordered = [agent('b',1100,1),agent('a',1000,2),agent('c',90,3)];
  rank(reordered);
  assert.equal(root.children[1], first);
  assert.equal(root.scrollTop,62);
  assert.match(first.innerHTML,/rk silver">2[\s\S]*¥ \+10\.00/);
  switchTo('month');
  assert.match(root.children[0].innerHTML, /¥ \+7,800\.00/);
  assert.match($('#rankHint').textContent,/2027-01/);
  switchTo('win');
  assert.match(root.children[0].innerHTML, /0 胜 \/ 3 笔已平仓[\s\S]*0\.0%/);
  assert.match(root.children[1].innerHTML, /rk ">—[\s\S]*暂无已平仓交易[\s\S]*>—</);
  switchTo('total');
  assert.match(root.children[0].innerHTML, /¥ -5,210\.04/);
  switchTo('score');
  assert.match(root.children[0].innerHTML,/收益率 3\.87% · 回撤 1\.56% · 置信系数 0\.55[\s\S]*18\.6 分/);
  switchTo('day');
  const trade = {code:'600016', buy:3000, sell:3400, qty:100, pnl:3650, reason:'清仓'};
  assert.match(tabRecords({round_trips:[{...trade,id:70},{...trade,id:80}]}),
    /从建仓至清仓算一笔 · 含双边费用[\s\S]*data-k="70"[\s\S]*data-k="80"/);
  assert.match(tabRecords({round_trips:[{...trade,entry:1,exit:3}]}), /data-k="600016\|1\|3\|100"/);
  (async () => {
    sandbox.fetch = async () => { throw new Error('offline'); };
    await refresh();
    assert.match(timestamp.textContent,/刷新失败，显示上次排名/);
    assert.equal(root.children.length,3);
    sandbox.fetch = async () => ({status:304});
    await refresh();
    assert(!timestamp.classList.contains('stale'));
    assert.match(timestamp.textContent,/2027-01-01 00:00:05/);
    S.data.system.now += 80;
    rankStamp();
    assert.match(timestamp.textContent,/行情滞后/);
    console.log('PASS · 排名五页、名次并列及重排、无样本、时区、过期与恢复、配对清仓标识');
  })().catch(error=>{console.error(error);process.exitCode=1;});
  return;
}
// --poll-only 用离线响应和手动定时器验证轮询，不访问实际服务。
if (process.argv.includes('--poll-only')) {
  const assert = require('node:assert/strict');
  const timers = new Map();
  sandbox.setTimeout = (fn, ms) => { timers.set(fn, ms); return fn; };
  sandbox.clearTimeout = fn => timers.delete(fn);
  sandbox.setInterval = () => {};
  const fire = ms => {
    const event = [...timers].find(([, delay]) => delay === ms);
    assert(event, '缺少定时器 ' + ms);
    timers.delete(event[0]); event[0]();
  };
  const calls = [];
  const brief = {agents: [{id:'low', name:'低位挖掘', status:'交易中'}], phase:'上午交易',
    market:{}, system: {version:'1.13', universe:{day:'2026-12-21'}, quotes:{count:2999},
      databank:{bars:202588}}};
  const fake = (data, status=200) => ({ok:status === 200, status, headers:{get:()=>'"mock"'},
    json:async () => data});
  sandbox.fetch = (url, opts) => new Promise((resolve, reject) => {
    calls.push({url, opts, resolve, reject});
  });
  const init = src.lastIndexOf('  applyRoute();');
  assert(init > 0);
  vm.runInContext(src.slice(0, init) +
    'window.poll = {S,applyRoute,refresh,loadDetail,tickPoll,tabSelection};})();', sandbox);
  const {S,applyRoute,refresh,loadDetail,tickPoll,tabSelection} = window.poll;
  const settle = () => new Promise(resolve => setImmediate(resolve));
  (async () => {
    const initial = refresh();
    tickPoll(); refresh(true);
    assert.deepEqual(calls.map(c=>c.url), ['/api/overview']);
    calls[0].resolve(fake({...brief, agents:[], rankings:{day:[]}}));
    await initial;
    assert.equal(S.failStreak,0);
    assert.equal(S.etag,'"mock"');
    assert.equal(calls.length,1,'已有覆盖数据，禁止重复拉取标的池');
    // 详情页仅拉取导航和当前个体。切页合并，过期响应不能覆盖新页。
    location.hash='#/agent/hft/overview'; applyRoute();
    location.hash='#/agent/trend/overview'; applyRoute();
    fire(16); loadDetail(true); refresh(true); tickPoll();
    assert.deepEqual(calls.slice(1).map(c=>c.url), ['/api/status','/api/agent/trend?tab=overview']);
    calls[1].resolve(fake(brief));
    await settle();
    assert.match(tabSelection({}), /2026-12-21[\s\S]*2999[\s\S]*202588/);
    location.hash='#/agent/low/overview'; applyRoute();
    assert(calls[2].opts.signal.aborted);
    fire(16);
    calls[3].resolve(fake({id:'low',tab:'overview',name:'低位挖掘',positions:0,
      positions_detail:[],equity:30000000,cash:30000000,curve:[]}));
    await settle();
    calls[2].resolve(fake({id:'trend',tab:'overview'}));
    await settle();
    assert.equal(S.detail.id,'low');
    assert.equal(S.detailFailStreak,0);
    location.hash='#/agent/trend/overview'; applyRoute();
    assert.equal(S.detail,null,'不能把低位挖掘账本带到其他个体');
    location.hash='#/agent/low/overview'; applyRoute();
    assert.equal(S.detail.id,'low');
    assert.match($('#detailStamp').textContent,/上次快照/);
    fire(16);
    assert.equal(calls.at(-1).opts.headers['If-None-Match'],'"mock"');
    calls.at(-1).resolve(fake(null,304));
    await settle();
    assert.equal(S.checking,false);
    assert.doesNotMatch($('#detailStamp').textContent,/上次快照/);
    // 超时覆盖响应体卡住的情形。详情独立退避，顶栏仍可轮询。
    const slow = loadDetail(true);
    const req = calls.at(-1);
    req.resolve({ok:true, status:200, json:()=>new Promise((_,reject) =>
      req.opts.signal.addEventListener('abort',()=>reject(Error('timeout'))))});
    await settle();
    fire(15000);
    await slow;
    assert.equal(S.detailRequest,null);
    assert.equal(S.detailFailStreak,1);
    assert.equal(S.failStreak,0);
    assert.match($('#detailStamp').textContent,/旧数据/);
    const oldServer = refresh();
    calls.at(-1).resolve(fake({},404));
    await settle();
    assert.equal(calls.at(-1).url,'/api/overview');
    calls.at(-1).resolve(fake(brief));
    await oldServer;
    assert.equal(S.statusEtag,'');
    assert.equal(S.data.agents.length,0,'详情页回退不得覆盖主体账本');
    const pending = refresh();
    const last = calls.at(-1);
    document.visibilityState='hidden';
    document._ev.visibilitychange.forEach(fn=>fn());
    assert(last.opts.signal.aborted);
    tickPoll(); loadDetail(true); refresh(true);
    assert.equal(calls.at(-1),last);
    last.reject(Error('abort')); await pending;
    assert.equal(S.failStreak,0);
    assert.equal(timers.size,0);
    document.visibilityState='visible';
    location.hash='#/'; S.data = S.status = null; S.etag = '';
    applyRoute();
    const slowOverview = calls.at(-1);
    assert.equal(slowOverview.url,'/api/overview');
    fire(200);
    assert.equal(calls.at(-1).url,'/api/status');
    calls.at(-1).resolve(fake(brief)); await settle();
    assert.equal(S.status.agents[0].id,'low');
    assert.equal(S.data,null);
    location.hash='#/agent/low/records'; applyRoute();
    assert(slowOverview.opts.signal.aborted);
    fire(16);
    assert.equal(calls.at(-1).url,'/api/agent/low?tab=records');
    slowOverview.resolve(fake({...brief,agents:[]})); await settle();
    assert.equal(S.data,null);
    assert.equal(S.status.agents[0].id,'low');
    console.log('PASS · 总览去重、轻量导航、切页合并、旧响应隔离、超时退避、旧版兼容和隐藏暂停');
  })().catch(error=>{console.error(error);process.exitCode=1;});
  return;
}
// 仅在测试 VM 中替换启动代码，直接用原页面渲染函数检查异常和持仓，零网络请求。
if (process.argv.includes('--profile-only')) {
  const assert = require('node:assert/strict');
  const init = src.lastIndexOf('  applyRoute();');
  assert(init > 0);
  vm.runInContext(src.slice(0, init) +
    'window.testView = {incidentsHtml,positionsHtml,patchDeep,heroKpis};})();', sandbox);
  const {incidentsHtml, positionsHtml, patchDeep, heroKpis} = window.testView;
  const box = new El();
  const find = key => walkTree(box, el => el.getAttribute('data-k') === key);
  const event = {message: '<fault>', count: 2, started_at: 1797817920, last_at: 1797817925};
  const old = {message: 'old', count: 1, started_at: 1797817800, recovered_at: 1797817810};
  const incidents = {current: [event], history: [old], legacy: 'CN',
    legacy_evidence: {first_log_at: 1797817000, last_log_at: 1797817100, next_heartbeat_at: 1797817200}};
  patchDeep(box, incidentsHtml({incidents}));
  assert.match(find('active-0').innerHTML, /当前异常[\s\S]*09:52:05[\s\S]*&lt;fault&gt;[\s\S]*09:52:00[\s\S]*尚未恢复/);
  assert.match(find('resolved-0').innerHTML, /已恢复[\s\S]*09:50:10/);
  assert.match(find('resolved-1').innerHTML, /旧版未记录[\s\S]*同类服务日志[\s\S]*其后首条心跳/);
  const older = find('older');
  older.setAttribute('open', '');
  incidents.current = [];
  incidents.history.unshift({...event, recovered_at: 1797817930});
  patchDeep(box, incidentsHtml({incidents}));
  assert(!find('active-0') && find('ok') && find('resolved-0').innerHTML.includes('09:52:10'));
  assert(find('older') === older && older.hasAttribute('open'));
  assert.match(incidentsHtml({last_error_meta:'old'}), /旧版未记录恢复状态/);
  assert.match(incidentsHtml({incidents:{}}), /历史异常 · 暂无/);
  const open = {positions: 2, position_value: 230000, cash: 15804, positions_detail: [
    {code:'600016',qty:100,cost:10000,last:11000,value:110000,cost_value:100000,unrealized:10000,price_source:'last',
      buy_day:'2026-12-21',buy_ts:1797817920,holding_days:1},
    {code:'600900',qty:100,cost:12000,last:12000,value:120000,cost_value:120000,unrealized:0,price_source:'cost',
      buy_day:'2026-12-18',holding_days:2},
  ]};
  patchDeep(box, positionsHtml(open));
  assert(find('600016').innerHTML.includes('最近有效价') && find('600900').innerHTML.includes('按成本价'));
  assert.match(find('totals').innerHTML, /2,300\.00[\s\S]*2,200\.00[\s\S]*\+100\.00/);
  assert.match(find('age-note').innerHTML, /建仓日计第 1 个交易日，休市日不增加/);
  const entry = find('entry');
  assert.match(entry.innerHTML, /建仓 2026-12-21 09:52[\s\S]*持仓第 1 个交易日/);
  assert.match(find('600900').innerHTML, /建仓 2026-12-18<\/span>[\s\S]*持仓第 2 个交易日/);
  open.positions_detail[0].holding_days = 2;
  patchDeep(box, positionsHtml(open));
  assert.equal(find('entry'), entry);
  assert.match(entry.innerHTML, /持仓第 2 个交易日/);
  for (const days of [null, undefined, 0, -1, 1.5]) {
    open.positions_detail[0].holding_days = days;
    patchDeep(box, positionsHtml(open));
    assert.match(entry.innerHTML, /持仓天数暂缺/);
    assert.doesNotMatch(entry.innerHTML, /持仓第/);
  }
  assert.match(positionsHtml({...open, positions:1}), /暂未同步/);
  assert.match(heroKpis(open).flat().join(' '), /持仓总市值.*2,300\.00.*158\.04/);
  patchDeep(box, positionsHtml({positions:0,positions_detail:[]}));
  assert(!find('pos-grid') && !find('estimate') && !find('age-note') && find('totals').innerHTML.includes('¥ 0.00'));
  console.log('PASS · 异常发生与恢复、历史展开、旧版记录、持仓汇总、持仓交易日及刷新、估值来源、空仓和现金展示');
  process.exit(0);
}
try { vm.runInContext(src, sandbox, {filename: 'app.js'}); }
catch (e) { errors.push('load: ' + e.stack); }

(async () => {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const waitFor = async (ready, label, timeout = 20000) => {
    const end = Date.now() + timeout;
    while (!ready() && Date.now() < end) await wait(100);
    if (!ready()) errors.push('等待超时 · ' + label);
  };
  await waitFor(() => $('#kpis').children.length > 0, '首轮总览');
  $('#rankList');
  const kpis = document.querySelector('#kpis');
  const rankList = document.querySelector('#rankList');
  const before = kpis.children.length;
  await waitFor(() => mainFetches >= 2, '第二轮巡检');
  const sameNode = document.querySelector('#kpis') === kpis &&
                   document.querySelector('#rankList') === rankList;
  // 点击「综合评分」榜，验证新增维度能正常渲染
  const tabs = document.querySelector('#rankTabs');
  (tabs._ev?.click || []).forEach(fn => fn({
    target: {closest: () => ({dataset: {p: 'score'}})}
  }));
  const scoreRow = rankList.children[0] ? rankList.children[0].innerHTML : '';
  const scoreShown = /分/.test(scoreRow);

  // ===== 个体详情页：数据变化时是否原地更新、不重建节点 =====
  detailMode = 'force';
  location.hash = '#/agent/hft/overview';
  (window._ev.hashchange || []).forEach(fn => { try { fn(); } catch (e) { errors.push('hashchange: ' + e.stack); } });
  const content = document.querySelector('#agentContent');
  const block = key => walkTree(content, el => el.getAttribute('data-k') === key);
  await waitFor(() => block('active-0'), '详情与当前异常');
  const snapshot = () => {
    const grid = walkTree(content, n => n.getAttribute('data-k') === 'grid');
    const panels = [];
    (function collect(n) {
      if (!n) return;
      if (n._cls.includes('dpanel')) panels.push(n);
      for (const c of n.children || []) collect(c);
    })(content);
    const timeline = walkTree(content, n => n.getAttribute('data-k') === 'timeline' && n._cls.includes('timeline'));
    const scroll = walkTree(content, n => n.getAttribute('data-k') === 'scroll');
    const tbody = walkTree(content, n => n.tagName === 'TBODY');
    const rows = tbody ? tbody.children.slice(0, 3) : [];
    const curve = walkTree(content, n => n.getAttribute('data-k') === 'dtCurve');
    return {grid, panels, timeline, scroll, tbody, rows, curve};
  };
  /* 布局体检：#agentContent 下只能有一层 .detail-grid，且它的直接子节点必须全是 .dpanel。
     否则外层 12 栏网格会把内层网格挤进第 1 栏，四个页签全部变成窄条。 */
  const structure = () => {
    const grids = [];
    (function collect(n) {
      if (!n) return;
      if (n._cls.includes('detail-grid')) grids.push(n);
      for (const c of n.children || []) collect(c);
    })(content);
    const grid = grids[0];
    const kids = grid ? grid.children : [];
    return {
      gridCount: grids.length,
      rootTags: content.children.map(n => n.tagName + '.' + n._cls.join('.')),
      panelCount: kids.filter(n => n._cls.includes('dpanel')).length,
      childCount: kids.length,
      spans: kids.map(n => n._cls.filter(c => /^d\d+$/.test(c))[0] || '-'),
    };
  };
  const layout = {overview: structure()};
  const s1 = snapshot();
  const seen = (key, ...words) => words.every(word => block(key)?.innerHTML.includes(word));
  const older = block('older');
  const incidentsShown = seen('active-0', '当前异常', '行情 &lt;超时&gt;', '09:52:00', '09:52:05', '尚未恢复')
    && seen('resolved-0', '已恢复', '旧故障', '09:50:10')
    && seen('resolved-1', '历史 CN', '旧版未记录', '同类服务日志', '其后首条心跳');
  const totalsShown = seen('totals', '持仓总市值', '2,300.00', '2,200.00', '+100.00')
    && seen('600016', '1,100.00', '1,000.00', '按最近有效价估值') && seen('600900', '按成本价估值');
  if (older) older.setAttribute('open', '');
  if (s1.timeline) s1.timeline.scrollTop = 42;
  if (s1.scroll) s1.scroll.scrollTop = 17;
  const curveHtml1 = s1.curve ? s1.curve.innerHTML : '';
  const detail200Before = detail200;
  await waitFor(() => forceSeq >= 2 && block('ok'), '详情更新与异常恢复');
  const s2 = snapshot();
  const recoveryShown = !block('active-0') && seen('ok', '当前异常', '无')
    && seen('resolved-0', '已恢复', '09:52:10') && block('older') === older && older?.hasAttribute('open');
  const totalsReset = seen('totals', '¥ 0.00') && !block('pos-grid') && !block('estimate');
  const sameDetail = s2.grid === s1.grid && s2.timeline === s1.timeline &&
    s2.scroll === s1.scroll && s2.tbody === s1.tbody && s2.curve === s1.curve &&
    s1.panels.length > 0 && s2.panels.length === s1.panels.length &&
    s1.panels.every((n, i) => s2.panels[i] === n) &&
    s1.rows.length === s2.rows.length && s1.rows.every((n, i) => s2.rows[i] === n);
  const scrollKept = (!s1.timeline || s2.timeline.scrollTop === 42) &&
                     (!s1.scroll || s2.scroll.scrollTop === 17);
  const curveKept = s1.curve && s2.curve.innerHTML === curveHtml1 &&
                    walkTree(content, n => n.getAttribute('id') === 'dtSvg');
  const stamp = document.querySelector('#detailStamp').textContent;

  // 回到正常协商，验证详情 304 不再重绘（必须在切页签之前，切页签本就会换面板）
  detailMode = 'live';
  const notModifiedBefore = notModified;
  await waitFor(() => notModified > notModifiedBefore && detail200 > detail200Before + 1, '条件请求', 30000);
  const s3 = snapshot();
  const liveCurveOk = liveHasCurve === true ? !!walkTree(content, n => n.getAttribute('id') === 'dtSvg')
    : liveHasCurve === false && seen('dtCurve', '当日权益曲线将在交易时段按分钟生成');
  const frozen = s3.grid === s2.grid && s3.timeline === s2.timeline &&
                 s3.curve === s2.curve && s2.timeline.scrollTop === s3.timeline.scrollTop;

  // 逐个页签体检布局结构
  for (const tab of ['rules', 'selection', 'records']) {
    location.hash = '#/agent/hft/' + tab;
    (window._ev.hashchange || []).forEach(fn => { try { fn(); } catch (e) { errors.push('tab ' + tab + ': ' + e.stack); } });
    await waitFor(() => block({rules:'策略说明书', selection:'选股链路', records:'成交流水'}[tab]), tab);
    layout[tab] = structure();
  }
  location.hash = '#/agent/hft/overview';
  (window._ev.hashchange || []).forEach(fn => { try { fn(); } catch (e) { errors.push('back: ' + e.stack); } });
  await waitFor(() => block('当前持仓'), '返回总览');
  const layoutOk = Object.values(layout).every(s =>
    s.gridCount === 1 && s.panelCount === s.childCount && s.childCount > 0 &&
    s.spans.every(x => x !== '-'));

  const result = {
    errors, kpiCount: before, kpiCountAfter: kpis.children.length,
    incidentsShown, recoveryShown, totalsShown, totalsReset,
    nodesStable: sameNode, rankRows: rankList.children.length, scoreBoardRendered: scoreShown,
    detailPanels: s1.panels.length, detailSameNodes: sameDetail, detailScrollKept: scrollKept,
    detailCurveSkeleton: !!curveKept, liveCurveOk, detailStamp: stamp,
    detailChangedRounds: detail200 - detail200Before, detail304: notModified - notModifiedBefore,
    detailFrozen: frozen, detailLayoutOk: layoutOk, detailLayout: layout,
    http200: ok200, conditional, http304: notModified,
    mainFetches, statusLights: document.querySelector('#lights').children.length,
    brandVersion: document.querySelector('#brandVer').textContent,
  };
  console.log(JSON.stringify(result, null, 2));
  const ok = !errors.length && sameNode && before && notModified >= 1 && scoreShown &&
             incidentsShown && recoveryShown && totalsShown && totalsReset &&
             sameDetail && scrollKept && curveKept && liveCurveOk && frozen && layoutOk &&
             !fetchErrors.length && detail200 > detail200Before;
  process.exit(ok ? 0 : 1);
})();

function $(s) { return document.querySelector(s); }

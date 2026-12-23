// node tests/trade_points_ui.js · 无网络、无监听端口，使用真实页面脚本和可控的异步响应。
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const script = new vm.Script(fs.readFileSync(path.join(__dirname, '..', 'web', 'trade-points.js'), 'utf8'),
  {filename:'trade-points.js'});
const today = '2026-12-21', prior = '2026-12-18', code = '513260', other = '513600';
const tick = () => new Promise(resolve => setImmediate(resolve));

function page(id='a', symbol=code, ticket=3, seq=3) {
  const fills = [1,2,3].map(n => {
    const day = n === 1 ? prior : today;
    return {id:n, code:symbol, day, ts:Date.parse(day+'T09:3'+n+':00+08:00')/1000,
      side:n === 3 ? '卖出' : '买入', price:1010+n, qty:100, fee:500, impact:1, stamp:0,
      amount:10100+n*10, pnl:n === 3 ? -10 : null, reason:[id,symbol,n,seq].join('/')};
  });
  const day = fills.find(f => f.id === ticket).day;
  const intraday = {id, code:symbol, day, fill_seq:seq, prev:1000, source:id+'-'+day,
    points:[[570,1000],[571,1010],[572,1012],[573,1013]], fills:fills.filter(f => f.day === day)};
  return {id, code:symbol, fills, fill_seq:seq, intraday,
    symbols:[code, other].map(code => ({code, name:'示例', count:3})),
    bars:[prior,today].map(day => ({day, open:1000, high:1040, low:980, close:1013}))};
}

function element(dataset={}) {
  const listeners = new Map();
  return {
    dataset, isConnected:true, clientWidth:820, clientHeight:430, offsetHeight:32, offsetTop:0,
    innerHTML:'', attrs:{},
    set textContent(v) { this.innerHTML = String(v); },
    get textContent() { return this.innerHTML; },
    getBoundingClientRect() { return {left:0, top:0}; },
    setPointerCapture(id) { this.captured = id; },
    addEventListener(type, callback) { listeners.set(type, callback); },
    fire(type, target, extra={}) { listeners.get(type)({target, ...extra}); },
    setAttribute(name, value) { this.attrs[name] = value; },
    closest(sel) {
      const attr = /^\[data-(\w+)\]$/.exec(sel);
      return sel === 'button' || (attr && Object.hasOwn(this.dataset,attr[1])) ? this : null;
    }
  };
}

function mount(start=0) {
  const document = element(), window = element(), dialog = element(), body = element();
  const fixed = {'#ptBody':body, '#ptAgent':element(), '#ptClose':element()};
  const children = new Map(), timers = new Map(), calls = [];
  let html = '', now = start, timer = 0;
  const $ = s => fixed[s] || children.get(s);
  document.querySelector = s => s === '#tradeDialog' ? dialog : null;
  dialog.querySelector = $;
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; };
  Object.defineProperty(body, 'innerHTML', {
    get: () => html,
    set(value) {
      html = value;
      children.clear();
      for (const [,id] of html.matchAll(/id="(pt\w+)"/g)) children.set('#'+id, element());
      if (!$('#ptRows')) return;
      children.set('.pt-key', element());
      children.set('#ptKCursor',element());
      const rows = new Map([...html.matchAll(/data-fill="(\d+)"/g)].map(([s,id]) =>
        ['['+s+']', element({fill:id})]));
      $('#ptRows').querySelector = sel => rows.get(sel) ||
        (sel === '[aria-pressed="true"]' && [...rows.values()].find(r => r.attrs['aria-pressed']==='true'));
    }
  });
  body.querySelectorAll = () => [...html.matchAll(/data-view="(\w+)"/g)].map(([,view]) => element({view}));
  function advance(ms) {
    now += ms;
    for (const [id,t] of timers) if (t.at <= now) {
      timers.delete(id);
      t.run();
    }
  }
  function fetch(url, {signal,headers={}}) {
    const [uri,query] = url.split('?');
    return new Promise(resolve => {
      // 即使已取消仍允许迟到的响应返回，以测试乱序保护。
      calls.push({uri, signal, headers, query:Object.fromEntries(new URLSearchParams(query)),
        async reply(result, status=200, etag=null) {
          resolve({ok:status===200, status, json:async () => result,
                   headers:{get:key => key.toLowerCase()==='etag' ? etag : null}});
          await tick();
        }});
    });
  }
  script.runInNewContext({document, window, URLSearchParams, AbortController, fetch,
    getComputedStyle:() => ({fontSize:'18px'}), Date:class extends Date { static now() { return now; } },
    setTimeout(run, ms) { timers.set(++timer, {run,at:now+ms}); return timer; },
    clearTimeout(id) { timers.delete(id); }
  });
  const trigger = (type, id='a', ticket=3, symbol=code, pointerType='mouse') =>
    document.fire(type, element({agent:id, point:symbol, ticket:String(ticket)}), {pointerType});
  const selected = (id='a', ticket=3, symbol=code, seq=3) => {
    assert(window.tradePoints.active());
    assert.ok($('#ptInfo')?.innerHTML.includes([id,symbol,ticket,seq].join('/')), html.slice(0,240));
    assert.equal($('#ptRows').querySelector('[aria-pressed="true"]').dataset.fill, String(ticket));
  };
  return {$, body, calls, advance, selected, trigger, dialog, window, api:window.tradePoints,
    holding:(type='click') => document.fire(type,element({agent:'a',point:code,today:'1',ticket:''}),
                                           {pointerType:'mouse'}),
    hidden(value) { document.hidden = value; document.fire('visibilitychange',document); },
    click:(...args) => trigger('click', ...args),
    action:dataset => body.fire('click',element(dataset)),
    plot:() => $('#ptPlot').innerHTML, hint:() => $('#ptHint').textContent};
}

async function combined() {
  const ui = mount(), {calls} = ui;
  ui.click('a',2);
  assert.equal(calls.length,1);
  assert.equal(calls[0].uri, '/api/trade-points');
  assert.deepEqual(calls[0].query, {agent:'a',code,ticket:'2',before:'0',include:'intraday'});
  await calls[0].reply(page('a',code,2));
  ui.selected('a',2);
  assert.match(ui.hint(),/4 个分钟点/);
  assert.match(ui.plot(),/data-fill="2"/);
  ui.action({view:'day'});
  assert.match(ui.plot(),/开 1.000/);
  ui.action({view:'fills'});
  assert.match(ui.hint(),/成交先后/);
  ui.action({view:'minute'});
  ui.action({fill:'3'});
  ui.selected();
  assert.equal(calls.length,1);
  ui.action({fill:'1'});
  assert.equal(calls[1].uri,'/api/intraday');
  assert.deepEqual(calls[1].query,{agent:'a',code,day:prior});
  await calls[1].reply(page('a',code,1).intraday);
  ui.selected('a',1);
  assert.ok(ui.hint().includes(prior));
  assert.doesNotMatch(ui.plot(),/data-fill="3"/);
}

async function missingMinutes() {
  for (const mode of ['legacy','wrong-day','wrong-agent','wrong-seq']) {
    const ui = mount(), result = page();
    if (mode === 'legacy') delete result.intraday;
    if (mode === 'wrong-day') result.intraday = page('a',code,1).intraday;
    if (mode === 'wrong-agent') result.intraday.id = 'b';
    if (mode === 'wrong-seq') result.intraday.fill_seq--;
    ui.click();
    await ui.calls[0].reply(result);
    assert.equal(ui.calls.length,2,mode);
    assert.equal(ui.calls[1].uri,'/api/intraday');
    await ui.calls[1].reply(page().intraday);
    ui.selected();
    assert.ok(ui.hint().includes(today));
  }
  const ui = mount(), result = page();
  result.intraday.points = [];
  ui.click();
  await ui.calls[0].reply(result);
  assert.equal(ui.calls.length,1);
  assert.match(ui.plot(),/暂无可核验/);
  ui.selected();
  ui.action({retry:''});
  await ui.calls[1].reply({},503);
  assert.match(ui.plot(),/分时读取失败/);
  ui.action({retry:''});
  await ui.calls[2].reply(page().intraday);
  assert.match(ui.plot(),/<svg/);
}

async function cacheAndRefresh() {
  const ui = mount(), {api,calls} = ui;
  api.check({id:'a', fill_seq:3});
  ui.click();
  await calls[0].reply(page());
  api.close();
  ui.advance(5999);
  ui.click();
  ui.selected();
  assert.equal(calls.length,1);
  api.close();
  ui.advance(1);
  ui.click();
  assert.equal(calls.length,2);
  await calls[1].reply(page());
  ui.$('#ptRefresh').onclick();
  assert.equal(calls.length,3);
  await calls[2].reply(page());
  api.check({id:'a',fill_seq:4});
  assert.match(ui.$('#ptRefresh').textContent,/有新成交/);
  api.close();
  ui.click();
  assert.equal(calls.length,4);
  await calls[3].reply(page('a',code,3,4));
  ui.selected('a',3,code,4);
  api.close();
  api.check({id:'a',fill_seq:4});
  api.check({id:'b',fill_seq:9});
  ui.click();
  ui.selected('a',3,code,4);
  assert.equal(calls.length,4);
  api.close();
  api.check({id:'a',fill_seq:5});
  ui.click();
  assert.equal(calls.length,5);
  await calls[4].reply(page('a',code,3,5));
  ui.selected('a',3,code,5);
}

async function isolate() {
  const ui = mount(), {calls,api} = ui;
  for (const [id,ticket,symbol] of [['a',1,code],['b',1,code],['b',2,code],['b',1,other]]) {
    const i = calls.length;
    ui.click(id,ticket,symbol);
    assert.equal(calls.length,i+1);
    await calls[i].reply(page(id,symbol,ticket));
    ui.selected(id,ticket,symbol);
    api.close();
  }
  ui.click('a',1);
  ui.selected('a',1);
  assert.equal(calls.length,4);
  ui.$('#ptCode').onchange({target:{value:other}});
  assert.equal(calls[4].query.code,other);
  await calls[4].reply(page('a',other));
  ui.selected('a',3,other);
}

async function hover() {
  const ui = mount(), {calls,advance,trigger} = ui;
  trigger('pointerover','a',3,code,'touch');
  advance(500);
  trigger('pointerover');
  advance(179);
  trigger('pointerout');
  advance(1);
  assert.equal(calls.length,0);
  trigger('pointerover');
  advance(180);
  assert.equal(calls.length,1);
  ui.click();
  assert.equal(calls.length,1);
  assert.equal(calls[0].signal.aborted,false);
  await calls[0].reply(page());
  ui.selected();
  ui.api.close();
  trigger('pointerover','b');
  advance(180);
  await calls[1].reply(page('b'));
  ui.click('b');
  assert.equal(calls.length,2);
  ui.selected('b');
  ui.api.close();
  trigger('pointerover','a',1);
  advance(180);
  ui.click('b',2);
  assert(calls[2].signal.aborted);
  await calls[3].reply(page('b',code,2));
  await calls[2].reply(page('a',code,1));
  ui.selected('b',2);
}

async function race() {
  const ui = mount(), {calls} = ui;
  ui.click('a');
  ui.click('b');
  assert(calls[0].signal.aborted);
  await calls[1].reply(page('b'));
  await calls[0].reply(page('a'));
  ui.selected('b');
  ui.action({fill:'1'});
  ui.action({fill:'3'});
  assert(calls[2].signal.aborted);
  await calls[3].reply(page('b').intraday);
  await calls[2].reply(page('b',code,1).intraday);
  ui.selected('b');
  assert.ok(ui.hint().includes(today));
  ui.click('a',1);
  ui.api.close();
  assert(calls.at(-1).signal.aborted);
  await calls.at(-1).reply(page('a',code,1));
  assert.equal(ui.api.active(),false);
}

async function playback() {
  const ui = mount(), {$,advance} = ui;
  const seen = [];
  ui.window.tradeStudy = {mark(node,fill,points) {
    seen.push([fill.id,points.length]);
    node.innerHTML += '<p>未来评价</p>';
  }};
  const p = page();
  // 09:32:20 的买入在进度达到 09:33 前不可见。分时点及成交均按交易分钟推进。
  p.fills[1].ts += 20;
  p.fills[2].ts += 60;
  p.intraday.points.push([574,1014],[690,1015],[780,1016],[900,1017]);
  ui.click();
  await ui.calls[0].reply(p);
  const play = $('#ptPlay'), seek = $('#ptSeek');
  const row = n => $('#ptRows').querySelector('[data-fill="'+n+'"]');
  assert.equal($('#ptPlayback').hidden,false);
  assert.deepEqual(seen,[[3,8]]);
  assert.match($('#ptInfo').innerHTML,/未来评价/);
  play.onclick();
  assert.equal(play.textContent,'暂停');
  assert.equal($('#ptClock').textContent,'09:30');
  assert.doesNotMatch(ui.plot(),/data-fill=|NaN|Infinity/);
  assert.match($('#ptInfo').innerHTML,/暂无成交/);
  assert(row(2).hidden && row(3).hidden);
  advance(250);
  assert.equal($('#ptClock').textContent,'09:31');
  play.onclick();
  advance(2000);
  assert.equal($('#ptClock').textContent,'09:31');
  $('#ptSpeed').onchange({target:{value:'2'}});
  play.onclick();
  advance(125);
  assert.equal($('#ptClock').textContent,'09:32');
  assert.doesNotMatch(ui.plot(),/data-fill=/);
  advance(125);
  ui.selected('a',2);
  assert.match(ui.plot(),/data-fill="2"/);
  assert.doesNotMatch(ui.plot(),/data-fill="3"/);
  ui.action({fill:'2'});
  assert.equal(play.textContent,'播放');
  seek.oninput({target:{value:'4'}});
  ui.selected();
  seek.oninput({target:{value:'120'}});
  assert.equal($('#ptClock').textContent,'11:30');
  play.onclick();
  advance(125);
  assert.equal($('#ptClock').textContent,'13:00');
  seek.oninput({target:{value:'240'}});
  play.onclick();
  advance(125);
  assert.equal(play.textContent,'重播');
  assert.deepEqual(seen,[[3,8]]);
  assert.doesNotMatch($('#ptInfo').innerHTML,/未来评价/);
  assert.equal($('#ptClock').textContent,'15:00');
  $('#ptFull').onclick();
  assert.match($('#ptInfo').innerHTML,/未来评价/);
  seek.oninput({target:{value:'240'}});
  assert.doesNotMatch($('#ptInfo').innerHTML,/未来评价/);
  $('#ptFull').onclick();
  assert(!row(1).hidden && !row(3).hidden);
  play.onclick();
  ui.action({view:'day'});
  const chart = ui.plot();
  assert($('#ptPlayback').hidden);
  advance(500);
  assert.equal(ui.plot(),chart);
  ui.action({view:'minute'});
  play.onclick();
  ui.api.close();
  advance(500);
  assert.equal(ui.api.active(),false);
  assert.equal(ui.calls.length,1);
}

// 构造两个成交日，前后各有一天仅有报价。持仓图默认定位到最后一个无成交日。
const beforeTrades = '2026-12-17', afterTrades = '2026-12-22';
const marketTime = Date.parse(afterTrades+'T09:33:56+08:00');
function contextDay(day, live=false) {
  const sample = page();
  return {...sample.intraday, day, source:'示例分时',
    fills:sample.fills.filter(f => f.day === day), live, quote_ts:live ? marketTime/1000 : 0};
}
function contextPage(day=afterTrades, live=false) {
  return {...page(), today:afterTrades, days:[beforeTrades,prior,today,afterTrades],
    trade_days:[prior,today], intraday:contextDay(day,live)};
}
function checkContext(call, day) {
  assert.equal(call.uri,'/api/intraday');
  assert.deepEqual(call.query,{agent:'a',code,day,context:'1'});
}
function noTrades(ui, day) {
  assert.equal(ui.$('#ptDate').value,day);
  assert.match(ui.plot(),/<svg/);
  assert.doesNotMatch(ui.plot(),/data-fill=|NaN|Infinity/);
  assert.match(ui.$('#ptInfo').textContent,/无成交/);
  assert(!ui.$('#ptRows').querySelector('[aria-pressed="true"]'));
}

async function holdingDays() {
  const ui = mount(marketTime), {$,calls,advance} = ui;
  const studied = [];
  ui.window.tradeStudy = {mark(node,fill) { studied.push(fill.id); }};
  ui.holding('pointerover');
  advance(180);
  ui.holding();
  assert.equal(calls.length,1);
  assert.equal(calls[0].uri,'/api/trade-points');
  assert.equal(calls[0].query.today,'1');
  await calls[0].reply(contextPage());
  assert.equal(calls.length,1,'无成交的今日分时也应复用合并响应');
  noTrades(ui,afterTrades);
  assert($('#ptDayNext').disabled);
  assert.deepEqual(studied,[]);
  $('#ptDayPrev').onclick();
  checkContext(calls[1],today);
  await calls[1].reply(contextDay(today));
  ui.selected();
  assert.match(ui.plot(),/data-fill="2"/);
  assert.doesNotMatch(ui.plot(),/data-fill="1"/);
  $('#ptDayNext').onclick();
  checkContext(calls[2],afterTrades);
  await calls[2].reply(contextDay(afterTrades));
  noTrades(ui,afterTrades);
  const count = studied.length;
  $('#ptDate').onchange({target:{value:beforeTrades}});
  checkContext(calls[3],beforeTrades);
  await calls[3].reply(contextDay(beforeTrades));
  noTrades(ui,beforeTrades);
  assert($('#ptDayPrev').disabled);
  assert.equal(studied.length,count);
  $('#ptFillDay').onclick();
  await calls[4].reply(contextDay(today));
  ui.selected();
  $('#ptToday').onclick();
  await calls[5].reply(contextDay(afterTrades));
  noTrades(ui,afterTrades);
  ui.action({fill:'1'});
  await calls[6].reply(contextDay(prior));
  ui.selected('a',1);
  assert.equal($('#ptDate').value,prior);
  ui.api.close();
  ui.click('a',2);
  assert.equal(calls[7].query.today,undefined);
  await calls[7].reply(contextPage(today));
  ui.selected('a',2);
  $('#ptToday').onclick();
  await calls[8].reply(contextDay(afterTrades));
  noTrades(ui,afterTrades);
  $('#ptFillDay').onclick();
  await calls[9].reply(contextDay(today));
  ui.selected('a',2);
  $('#ptToday').onclick();
  await calls[10].reply(contextDay(afterTrades));
  assert(!$('#ptPrev').disabled && $('#ptNext').disabled);
  $('#ptPrev').onclick();
  await calls[11].reply(contextDay(today));
  ui.selected('a',3);
  $('#ptDate').onchange({target:{value:beforeTrades}});
  await calls[12].reply(contextDay(beforeTrades));
  assert($('#ptPrev').disabled && !$('#ptNext').disabled);
  $('#ptNext').onclick();
  await calls[13].reply(contextDay(prior));
  ui.selected('a',1);
}

async function liveDays() {
  const ui = mount(marketTime), {$,calls,advance} = ui;
  ui.holding();
  await calls[0].reply(contextPage(afterTrades,true));
  const original = ui.plot();
  advance(4999);
  assert.equal(calls.length,1);
  advance(1);
  checkContext(calls[1],afterTrades);
  const next = contextDay(afterTrades,true);
  next.points.push([574,1040]);
  next.quote_ts += 5;
  await calls[1].reply(next);
  assert.notEqual(ui.plot(),original,'盘中新报价应更新图形');
  assert.match($('.pt-key').innerHTML,/09:34:01[\s\S]*1\.040/);
  noTrades(ui,afterTrades);
  $('#ptSeek').oninput({target:{value:'1'}});
  advance(10000);
  assert.equal(calls.length,2,'回放期间不轮询');
  assert.doesNotMatch(ui.plot(),/data-fill=/);
  assert.doesNotMatch($('.pt-key').innerHTML,/09:34:01|1\.040/);
  $('#ptFull').onclick();
  advance(5000);
  checkContext(calls[2],afterTrades);
  $('#ptDayPrev').onclick();
  assert(calls[2].signal.aborted);
  await calls[3].reply(contextDay(today));
  await calls[2].reply(next);
  ui.selected();
  advance(10000);
  assert.equal(calls.length,4,'迟到的报价不能覆盖历史日或恢复轮询');
  $('#ptToday').onclick();
  await calls[4].reply(next);
  ui.hidden(true);
  advance(10000);
  assert.equal(calls.length,5,'后台不轮询');
  ui.hidden(false);
  advance(5000);
  checkContext(calls[5],afterTrades);
  await calls[5].reply({...next,live:false});
  advance(10000);
  assert.equal(calls.length,6,'休市后停止轮询');
  ui.api.close();
  ui.holding();
  await calls[6].reply(contextPage(afterTrades,true));
  ui.api.close();
  advance(10000);
  assert.equal(calls.length,7,'关闭弹窗后不轮询');
}

async function liveRecovery() {
  const ui = mount(marketTime), {$,calls,advance} = ui;
  ui.holding();
  await calls[0].reply(contextPage(afterTrades,true));
  advance(5000);
  await calls[1].reply(contextDay(afterTrades,true),200,'"test-frame"');
  const chart = ui.plot();
  advance(5000);
  assert.equal(calls[2].headers['If-None-Match'],'"test-frame"');
  await calls[2].reply(null,304);
  assert.equal(ui.plot(),chart);
  advance(5000);
  await calls[3].reply(contextDay(prior));
  assert.equal(ui.plot(),chart,'错日响应不得替换已展示的分时');
  assert.match($('.pt-key').innerHTML,/更新失败/);
  advance(5000);
  await calls[4].reply(null,304);
  assert.doesNotMatch($('.pt-key').innerHTML,/更新失败/);
  noTrades(ui,afterTrades);
  advance(5000);
  ui.action({view:'day'});
  assert(calls[5].signal.aborted);
  const daily = ui.plot();
  await calls[5].reply(contextDay(afterTrades,true));
  advance(10000);
  assert.equal(ui.plot(),daily);
  assert.equal(calls.length,6);
}

async function candles() {
  const ui = mount(), {$} = ui;
  const p = page();
  p.bars = Array.from({length:60},(_,i) => ({...p.bars[0],
    day:new Date(Date.parse(today)-(59-i)*86400000).toISOString().slice(0,10)}));
  ui.click();
  await ui.calls[0].reply(p);
  ui.action({view:'day'});
  const plot = $('#ptPlot'), zone = () => $('#ptRange').textContent;
  const candles = () => (ui.plot().match(/<g opacity=/g) || []).length;
  const n = candles();
  assert(n>3 && !$('#ptZoom').hidden);
  let prevented = false;
  plot.onwheel({clientX:415,deltaY:-1,preventDefault:() => { prevented = true; }});
  assert(prevented && candles()<n);
  const zoomed = zone();
  plot.onpointermove({clientX:540,clientY:200,pointerId:1});
  assert.match(ui.hint(),/开 .*高 .*低 .*收 .*光标/);
  assert.match($('#ptKCursor').attrs.d,/V.*H/);
  plot.onpointerleave();
  assert.equal($('#ptKCursor').attrs.d,'');
  plot.onpointerdown({button:0, pointerId:1, clientX:145, target:element()});
  plot.onpointermove({pointerId:1, clientX:695, clientY:130});
  plot.onpointerup();
  assert.notEqual(zone(),zoomed);
  assert.doesNotMatch(ui.plot(),/NaN|Infinity/);
  $('#ptCenter').onclick();
  assert.equal(candles(),n);
  assert.match(ui.plot(),/data-fill="3"/);
  $('#ptPrev').onclick();
  ui.selected('a',2);
  $('#ptNext').onclick();
  ui.selected();
  assert($('#ptNext').disabled);
  plot.clientWidth = 254;
  $('#ptCenter').onclick();
  assert(candles()>=3 && candles()<n);
  ui.action({view:'minute'});
  assert.equal(plot.onwheel,null);
  assert.equal(ui.calls.length,1);
}

(async () => {
  for (const test of [combined, missingMinutes, cacheAndRefresh, isolate, hover, race, playback, candles,
                      holdingDays, liveDays, liveRecovery]) {
    await test();
    console.log('ok', test.name);
  }
})().catch(error => { console.error(error); process.exitCode = 1; });

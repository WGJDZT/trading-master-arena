/* node tests/launch_ui.js · 使用模拟页面和启动状态，不连接交易服务。 */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const read = name => fs.readFileSync(path.join(__dirname, name), 'utf8');
const stub = read('dom_smoke.js').split('const errors = [];')[0];
const app = read('../web/app.js');
const endpoint = '/api/launch-state', active = endpoint + '?page=1';
assert.match(read('../web/index.html'), /<html [^>]*data-launch=""/);
assert(!app.split('  // 倒计时环与本地时钟')[0].includes(endpoint), '预览不参与应答');

function page(mark, visible = true) {
  const {document, window, location} = vm.runInNewContext(
    stub + '\n({document,window,location})', {require});
  const calls = [], reloads = [], timers = new Map(), intervals = new Map();
  location.hash = '#/agent/sample/selection';
  location.reload = () => reloads.push(location.hash);
  document.documentElement.dataset.launch = mark;
  document.visibilityState = visible ? 'visible' : 'hidden';
  vm.runInNewContext(app, {
    document, window, location, AbortController,
    setInterval(fn, ms) { const id = {}; intervals.set(id, {fn, ms}); return id; },
    clearInterval: id => intervals.delete(id),
    setTimeout(fn, ms) { timers.set(fn, ms); return fn; },
    clearTimeout: fn => timers.delete(fn),
    fetch: (url, opts) => new Promise((resolve, reject) => {
      if (url.startsWith(endpoint)) calls.push({url, opts, resolve, reject});
    })
  });
  return {calls, reloads,
    tick() { for (const {ms, fn} of intervals.values()) if (ms === 3000) fn(); },
    timeout() { for (const [fn, ms] of timers) if (ms === 2500) fn(); },
    show(value) {
      document.visibilityState = value ? 'visible' : 'hidden';
      document._ev.visibilitychange.forEach(fn => fn());
    },
  };
}

async function answer(call, revision, refresh) {
  call.resolve({ok:true, json:async () => ({revision, refresh})});
  await new Promise(resolve => setImmediate(resolve));
}
(async () => {
  const a = page('v1:start');
  assert.equal(a.calls[0].url, active);
  assert.equal(a.calls[0].opts.cache, 'no-store');
  a.tick();
  assert.equal(a.calls.length, 1);
  a.calls[0].reject(new Error('服务切换'));
  await new Promise(resolve => setImmediate(resolve));
  a.tick();
  await answer(a.calls.at(-1), 'v2', 'start');
  a.tick();
  assert.deepEqual(a.reloads, ['#/agent/sample/selection']);
  assert.equal(a.calls.length, 2);

  const b = page('v2:start');
  await answer(b.calls.at(-1), 'v2', 'start');
  b.tick();
  await answer(b.calls.at(-1), null, 'bad');
  b.tick();
  const old = b.calls.at(-1);
  b.show(false);
  assert(old.opts.signal.aborted);
  b.tick();
  assert.equal(b.calls.at(-1), old);
  b.show(true);
  assert.notEqual(b.calls.at(-1), old);
  await answer(old, 'old', 'late');
  assert.deepEqual(b.reloads, []);
  await answer(b.calls.at(-1), 'v2', 'next');
  assert.equal(b.reloads.length, 1);

  const c = page('', false);
  assert.equal(c.calls[0].url, endpoint);
  await answer(c.calls[0], 'v2', 'next');
  c.tick();
  assert.equal(c.calls.length, 1);
  c.show(true);
  assert.equal(c.calls.at(-1).url, active);
  c.timeout();
  assert(c.calls.at(-1).opts.signal.aborted);
  await answer(c.calls.at(-1), 'v1', 'start');
  c.tick();
  await answer(c.calls.at(-1), 'v2', 'next');
  assert.deepEqual(c.reloads, []);

  const d = page('');
  d.calls[0].resolve({ok:false, status:404});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(d.reloads.length, 0);
  d.tick();
  await answer(d.calls.at(-1), 'v2', 'next');
  assert.equal(d.reloads.length, 1);
  console.log('PASS · 启动应答、跨版本及同版刷新、路由保留、可见性、超时与迟到响应');
})().catch(error => { console.error(error); process.exitCode = 1; });

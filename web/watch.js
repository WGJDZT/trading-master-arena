(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const dialog = byId('watchDialog'), agent = byId('watchAgent');
  const start = byId('watchStart'), message = byId('watchPreview');
  let serial = 0;

  async function request(path, options) {
    const r = await fetch('/api/watch/' + path, options);
    if (!r.ok) throw Error('not available');
    return r.json();
  }
  async function preview() {
    const token = ++serial;
    message.textContent = '正在读取策略首选…';
    try {
      const response = await fetch('/api/watch?agent=' + encodeURIComponent(agent.value));
      if (!response.ok) throw Error();
      const data = await response.json();
      if (token !== serial) return;
      const q = data.entry?.quote;
      const title = q ? [data.entry.stage, q.name, q.code, (q.pct > 0 ? '+' : '') + q.pct.toFixed(2) + '%'].join('  ') : data.reason;
      message.textContent = title + '\n' + data.phase + '  ·  开仓 ' + data.window;
    } catch {
      if (token === serial) message.textContent = '策略预览暂时不可用，浮窗会自动重试。';
    }
  }
  byId('watchOpen').addEventListener('click', async () => {
    const token = ++serial;
    agent.replaceChildren();
    agent.disabled = start.disabled = true;
    message.textContent = '正在读取个体…';
    dialog.showModal();
    try {
      const data = await request('settings');
      if (token !== serial || !data.agents.length) return;
      const current = location.hash.split('/')[2];
      for (const a of data.agents) agent.add(new Option(a.name, a.id));
      const selected = [current, data.agent].find(id => data.agents.some(a => a.id === id));
      if (selected) agent.value = selected;
      start.disabled = agent.disabled = false;
      preview();
    } catch {
      if (token === serial) message.textContent = '未连接正式版，请检查股市基咪斗是否在线。';
    }
  });
  agent.addEventListener('change', preview);
  byId('watchClose').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => { serial++; });
  start.addEventListener('click', async () => {
    const token = ++serial;
    agent.disabled = start.disabled = true;
    try {
      await request('open', {method:'POST', headers:{'Content-Type':'application/json','X-Desktop-Watch':'open'},
                            body:JSON.stringify({agent:agent.value})});
      if (token === serial) dialog.close();
    } catch {
      if (token !== serial) return;
      message.textContent = '未能唤起桌面窗口。请在本机正式版重试，或双击项目中的 watch_window.pyw。';
      start.disabled = agent.disabled = false;
    }
  });
})();

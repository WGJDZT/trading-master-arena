/* 选股视野 · 只读行情。独立于成交图，未成交标的同样可看日线。 */
(() => {
  'use strict';
  const dialog = document.createElement('dialog');
  if (!dialog.showModal) return;
  dialog.id = 'candidateDialog';
  dialog.setAttribute('aria-labelledby', 'candidateTitle');
  dialog.innerHTML = `
    <header><div><small id="candidateAgent"></small><h2 id="candidateTitle"></h2></div>
      <button id="candidateClose" type="button" autofocus>返回列表 ×</button></header>
    <div class="cand-tools">
      <div class="cand-group" aria-label="浏览同一列表">
        <button id="candidatePrev" type="button">‹ 上一只</button>
        <span id="candidateIndex"></span><button id="candidateNext" type="button">下一只 ›</button>
      </div>
      <div class="cand-group" aria-label="日 K 范围">
        <button type="button" data-days="20">近 20 日</button>
        <button type="button" data-days="60">近 60 日</button>
        <button type="button" data-days="0">全部</button>
      </div>
      <button type="button" id="candidateReload">更新</button>
    </div>
    <section id="candidateChart" hidden>
      <div id="candidateQuote" aria-live="polite"></div>
      <div id="candidateMA"></div>
      <div id="candidatePlot" tabindex="0" role="group" aria-label="日 K 线与成交量，可用左右键选择交易日"></div>
      <div class="cand-help">移动指针、轻触图表或按 ← → 查看单日数据</div>
    </section>
    <div id="candidateStatus" role="status"></div>
    <footer>仅展示候选行情，实际成交请查看交易流水。</footer>`;
  document.body.append(dialog);
  const $ = id => dialog.querySelector('#candidate' + id);
  const chart = $('Chart'), plot = $('Plot'), status = $('Status');
  const periods = [...dialog.querySelectorAll('[data-days]')];
  const price = v => (Math.round(v) / 1000).toFixed(3);
  const integer = new Intl.NumberFormat('zh-CN');
  const hidden = () => document.hidden || document.visibilityState === 'hidden';
  const clamp = (i, lo, hi) => Math.max(lo, Math.min(hi, i));
  const ma = [[5,'#ffc661'], [10,'#7dd8ff'], [20,'#c59aff']];
  const color = r => r.close === r.open ? '#b4c4d8' : r.close > r.open ? '#ff687b' : '#34d29a';
  let list = [], index = 0, agent, response, request, retry, resize, cursor, selected;
  let days = 60;

  function cancel() {
    clearTimeout(retry);
    request?.abort();
    request = null;
  }
  function close() {
    cancel(); clearTimeout(resize);
    if (dialog.open) dialog.close();
    list = []; response = cursor = null;
  }
  function open(id, name, rows, code) {
    const entries = rows.filter(r => /^\d{6}$/.test(r.code))
      .map(r => ({code: String(r.code), name: r.name}));
    const i = entries.findIndex(r => r.code === code);
    if (i < 0 || !id || window.tradePoints?.active?.()) return;
    agent = id; list = entries;
    $('Agent').textContent = (name || id) + ' · 选股视野 / 日 K 线';
    if (!dialog.open) dialog.showModal();
    setPeriod(dialog.clientWidth < 520 ? 20 : 60);
    choose(i);
  }
  function choose(i) {
    if (!dialog.open || !list[i]) return;
    cancel(); clearTimeout(resize);
    index = i; response = cursor = selected = null;
    chart.hidden = true;
    dialog.scrollTop = 0;
    plot.textContent = $('Quote').textContent = $('MA').textContent = '';
    $('Title').textContent = [list[i].name, list[i].code].filter(Boolean).join('  ');
    $('Index').textContent = (i + 1) + ' / ' + list.length;
    $('Prev').disabled = i === 0; $('Next').disabled = i === list.length - 1;
    status.textContent = '正在读取日线…';
    load();
  }

  function valid(data, code) {
    return data?.id === agent && data.code === code && Array.isArray(data.bars) &&
      data.bars.every((r, i, rows) => /^\d{4}-\d\d-\d\d$/.test(r.day) &&
        Number.isFinite(Date.parse(r.day)) && new Date(r.day).toISOString().slice(0,10) === r.day &&
        (!i || r.day > rows[i-1].day) &&
        [r.open,r.close,r.high,r.low].every(v => Number.isFinite(v) && v > 0) &&
        r.high >= Math.max(r.open,r.close) && r.low <= Math.min(r.open,r.close) &&
        (r.volume == null || (Number.isFinite(r.volume) && r.volume >= 0)));
  }
  async function load(attempt = 0) {
    if (!dialog.open || hidden() || !list[index]) return;
    cancel();
    const req = request = new AbortController(), {code, name} = list[index];
    const timer = setTimeout(() => req.abort(), 12000);
    $('Reload').disabled = true;
    try {
      const query = new URLSearchParams({agent, code});
      const r = await fetch('/api/candidate-bars?' + query, {signal:req.signal, cache:'no-store'});
      if (!r.ok) throw Error();
      const data = await r.json();
      if (request !== req || !dialog.open || hidden()) return;
      if (!valid(data, code)) throw Error();
      const changed = !response || JSON.stringify(response.bars) !== JSON.stringify(data.bars) ||
        response.volume_unit !== data.volume_unit;
      response = data;
      const label = data.name || name;
      $('Title').textContent = [label, code, data.market === 'etf' && !/ETF/i.test(label) ? 'ETF' : ''].filter(Boolean).join('  ');
      const hasBars = !!data.bars.length;
      chart.hidden = !hasBars;
      if (!hasBars) cursor = null;
      else if (changed) draw();
      const asOf = Number(data.bars_asof);
      const stamp = asOf > 0 && asOf < 1e11 ? new Date((asOf + 28800)*1000)
        .toISOString().slice(0,19).replace('T',' ') + ' 北京时间' : '';
      const waiting = data.pending && attempt < 6;
      const hint = waiting ? '正在补充日线…' : data.pending ? '补充尚未完成，可稍后点更新'
        : !hasBars ? '暂无可用日线' : '';
      status.textContent = [data.source, stamp, data.note, hint].filter(Boolean).join(' · ');
      if (waiting) retry = setTimeout(() => load(attempt + 1), 800);
    } catch {
      if (request !== req) return;
      status.textContent = response?.bars.length ? '更新失败，保留上次读取的日线。点击更新可重试。'
        : '暂时无法读取日线，请点击更新重试。';
    } finally {
      clearTimeout(timer);
      if (request === req) {
        request = null;
        $('Reload').disabled = false;
      }
    }
  }

  // 均线以所有可用日线计算，缩短可视区间不会影响左边界上的均线。
  function draw() {
    if (!dialog.open || hidden() || !response?.bars.length) return;
    const all = response.bars;
    const rows = days ? all.slice(-days) : all;
    const n = rows.length, start = all.length - n;
    const averages = ma.map(([period]) => rows.map((_, i) => {
      const end = start + i + 1;
      return end < period ? null : all.slice(end-period,end).reduce((v,b)=>v+b.close,0)/period;
    }));
    const W = Math.max(225,plot.clientWidth), H = Math.max(230,plot.clientHeight);
    const font = Math.max(13, Math.round(parseFloat(getComputedStyle(dialog).fontSize)*.85));
    const nums = averages.flat().filter(Number.isFinite);
    const lo = Math.min(...rows.map(b=>b.low), ...nums), hi = Math.max(...rows.map(b=>b.high), ...nums);
    const left = Math.max(font * 5.05,price(hi).length*font*.62+10), right = W - 9, top = 14, bottom = H - font * 2;
    const split = Math.round(bottom * .76), step = (right-left) / n;
    const width = clamp(step*.65, 1, 26);
    const pad = Math.max(1,(hi-lo)*.05);
    const x = i => left+(i+.5)*step;
    const y = v => top + (hi+pad-v)/(hi-lo+2*pad)*(split-top);
    const maxVol = Math.max(1, ...rows.map(b=>b.volume || 0));
    let svg = '';
    const ticks = Math.min(4, Math.floor(hi-lo));
    for (let i=0; i<=ticks; i++) {
      const v = ticks ? hi - i*(hi-lo)/ticks : hi, Y = y(v);
      svg += `<path d="M${left} ${Y}H${right}" stroke="#24374e" stroke-dasharray="4 4"/>
        <text x="${left-7}" y="${Y+4}" text-anchor="end">${price(v)}</text>`;
    }
    svg += `<path d="M${left} ${split+6}H${right}M${left} ${bottom}H${right}" stroke="#304460"/>
      <text x="${left-7}" y="${split+font+9}" text-anchor="end">成交量</text>`;
    const labels = Math.max(1,Math.min(n,Math.floor((right-left)/(font*5))));
    for (let i=0; i<labels; i++) {
      const pos = labels === 1 ? n-1 : Math.round((n-1)*i/(labels-1));
      svg += `<text x="${clamp(x(pos),left+font*1.5,right-font*1.5)}" y="${H-6}"
        text-anchor="middle">${rows[pos].day.slice(5)}</text>`;
    }
    rows.forEach((r,i)=>{
      const X = x(i), c = color(r), open = y(r.open), end = y(r.close);
      const h = (r.volume || 0)/maxVol*(bottom-split-12);
      svg += `<g stroke="${c}" fill="${c}"${r.partial?' stroke-dasharray="3 2"':''}>
        <path d="M${X} ${y(r.high)}V${y(r.low)}"/>
        <rect x="${X-width/2}" y="${Math.min(open,end)}" width="${width}" height="${Math.max(1,Math.abs(end-open))}"
          fill="${r.close>r.open?'#0b1525':c}"/>
        ${h?`<rect x="${X-width/2}" y="${bottom-h}" width="${width}" height="${h}" opacity=".65" stroke="none"/>`:''}</g>`;
    });
    averages.forEach((values,i)=>{
      const d = values.map((v,j)=>v==null?'':(j && values[j-1]!=null?'L':'M')+x(j)+' '+y(v)).join('');
      if (d) svg += `<path d="${d}" stroke="${ma[i][1]}" fill="none" stroke-width="1.4"/>`;
    });
    plot.innerHTML = `<svg viewBox="0 0 ${W} ${H}" aria-hidden="true" font-size="${font}">
      ${svg}<line id="candidateLine" y1="${top}" y2="${bottom}" stroke="#9db8dc" stroke-dasharray="3 3"/></svg>`;
    let previous;
    function select(i) {
      i = clamp(i,0,n-1);
      if (i === previous) return;
      previous = i;
      const r = rows[i], prev = all[start+i-1]?.close;
      selected = i === n-1 ? null : r.day;
      $('Line').setAttribute('x1',x(i)); $('Line').setAttribute('x2',x(i));
      const move = prev ? ((r.close/prev-1)*100).toFixed(2)+'%' : '';
      const volume = r.volume == null ? '—' : integer.format(r.volume) +
        (['股','份'].includes(response.volume_unit) ? ' '+response.volume_unit : '');
      $('Quote').innerHTML = `<strong>${r.day}</strong>${r.partial?'<b class="cand-partial">盘中快照</b>':''}
        ${[['开',r.open],['高',r.high],['低',r.low],['收',r.close]].map(([k,v])=>`<span>${k} <b>${price(v)}</b></span>`).join('')}
        ${prev?`<b style="color:${color({open:prev,close:r.close})}">${r.close>prev?'+':''}${move}</b>`:''}
        <span>量 <b>${volume}</b></span>`;
      $('MA').innerHTML = ma.map(([period,c],j)=>`<span style="color:${c}">MA${period} ${
        averages[j][i] == null ? '—' : price(averages[j][i])}</span>`).join('');
    }
    const match = rows.findIndex(r => r.day === selected);
    select(match < 0 ? n-1 : match);
    cursor = {
      move: delta => select(previous+delta),
      pick(e) {
        const rect = plot.getBoundingClientRect();
        if (!rect.width) return;
        select(Math.floor(((e.clientX-rect.left)*W/rect.width-left)/step));
      }
    };
  }
  function setPeriod(n) {
    days = n;
    for (const b of periods) b.setAttribute('aria-pressed', String(+b.dataset.days === days));
  }
  for (const b of periods) b.onclick = () => {setPeriod(+b.dataset.days);draw();};
  plot.onpointermove = plot.onpointerdown = e => cursor?.pick(e);
  $('Close').onclick = close;
  $('Prev').onclick = () => choose(index-1);
  $('Next').onclick = () => choose(index+1);
  $('Reload').onclick = () => load();
  dialog.addEventListener('cancel', e => {e.preventDefault();close();});
  dialog.addEventListener('keydown', e => {
    e.stopPropagation();
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault(); cursor?.move(e.key === 'ArrowRight' ? 1 : -1);
    }
  });
  dialog.addEventListener('click', e => {
    if (e.target !== dialog) return;
    const r = dialog.getBoundingClientRect();
    if (e.clientX<r.left || e.clientX>r.right || e.clientY<r.top || e.clientY>r.bottom) close();
  });
  window.addEventListener('resize', () => {
    clearTimeout(resize);
    if (dialog.open && !hidden()) resize = setTimeout(draw,120);
  });
  document.addEventListener('visibilitychange', () => {
    if (!dialog.open) return;
    if (hidden()) {cancel(); clearTimeout(resize);}
    else {draw(); load();}
  });
  window.addEventListener('hashchange', close);
  window.addEventListener('pagehide', close);
  window.candidateChart = {open, close, active:()=>dialog.open};
})();

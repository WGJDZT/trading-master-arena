/* 只读成交图。合并读取成交、日线和所选分时。只在当前页面短暂复用。 */
(() => {
  'use strict';
  const dialog = document.querySelector('#tradeDialog');
  if (!dialog?.showModal) return;
  const $ = selector => dialog.querySelector(selector);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c =>
    ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const price = v => (v / 1000).toFixed(3);
  const money = v => (v / 100).toLocaleString('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:2});
  const time = ts => new Date((ts + 28800) * 1000).toISOString().slice(11, 19);
  const buy = f => f.side === '买入';
  const letter = f => buy(f) ? 'B' : 'S';
  const token = f => `<b class="pt-side pt-${letter(f)}">${letter(f)}</b>`;
  const note = f => `${f.day} ${time(f.ts)}  ${f.side}  ${price(f.price)} × ${f.qty}`;
  const body = $('#ptBody');
  let agent, data, focus, view, req, page = [], resizeTimer;
  // 查看日期与所选流水分开。翻到未成交日仍能回到原先选中的那一笔。
  let chartDay, minuteData, minuteReq, liveTimer, polling;
  let playAt = null, playTimer = null, playStart = 0, playEnd = 241, speed = 1, pinned;
  let kStart, kCount, drag, shown, studied, rows = [], railLimited, countText;
  const charts = new Map(), latest = new Map();
  let warm, hoverTimer;

  function pointButton(target) {
    return target.closest('[data-point]') || target.closest('tr')?.querySelector('[data-point]');
  }
  function keyOf(id, code, ticket, before, today) {
    const params = new URLSearchParams({agent:id, code, ticket:String(ticket || 0),
      before:String(before || 0), include:'intraday'});
    if (today && !ticket) params.set('today', '1');
    return params.toString();
  }
  function validDay(s, id, code, day, f) {
    return s?.id === id && s.code === code && s.day === day && Array.isArray(s.points) &&
      Array.isArray(s.fills) && (day !== f.day || s.fills.some(x => x.id === f.id)) &&
      s.fills.every(x => x.day === day && x.code === code);
  }
  function invalidate(id) {
    for (const [key, entry] of charts) if (entry.value.id === id) charts.delete(key);
  }
  function recent(key) {
    const item = charts.get(key);
    if (item && Date.now() - item.time < 6000) return item.value;
    charts.delete(key);
  }
  function request(id, code, ticket, key) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    const promise = fetch('/api/trade-points?' + key, {cache:'no-store', signal:controller.signal})
      .then(r => { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
      .then(result => {
        if (controller.signal.aborted || result.id !== id || (code && result.code !== code) ||
            result.fills.some(f => f.code !== result.code) ||
            (ticket && !result.fills.some(f => f.id === ticket))) throw Error('wrong ledger');
        const f = result.fills.find(f => f.id === ticket) || result.fills.at(-1);
        const s = result.intraday;
        const day = key.includes('today=1') && result.today || f?.day;
        if (f && validDay(s, id, result.code, day, f) && s.fill_seq === result.fill_seq &&
            s.points.length && result.fill_seq >= (latest.get(id) || 0)) {
          charts.set(key, {time:Date.now(), value:result});
          if (charts.size > 20) charts.delete(charts.keys().next().value);
        }
        return result;
      }).finally(() => clearTimeout(timer));
    return {id, key, controller, promise};
  }
  // 只为停留在成交入口的鼠标预读一张。点击沿用同一请求，快速扫过不查库。
  document.addEventListener('pointerover', e => {
    if (dialog.open || e.pointerType !== 'mouse' || warm) return;
    const b = pointButton(e.target);
    if (!b) return;
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(() => {
      if (!b.isConnected || dialog.open || warm) return;
      const {agent:id, point:code, ticket} = b.dataset;
      const key = keyOf(id, code, +ticket, 0, b.dataset.today);
      if (recent(key)) return;
      const task = warm = request(id, code, +ticket, key);
      task.promise.catch(() => {}).finally(() => { if (warm === task) warm = null; });
    }, 180);
  });
  document.addEventListener('pointerout', () => clearTimeout(hoverTimer));
  function clearDay() {
    resetView();
    stopLive();
    minuteReq?.abort(); minuteReq = minuteData = null;
  }
  const close = () => {
    clearTimeout(hoverTimer);
    warm?.controller.abort(); warm = null;
    clearDay();
    req?.abort();
    req = data = shown = null;
    rows = [];
    clearTimeout(resizeTimer);
    if (dialog.open) dialog.close();
  };
  window.tradePoints = {
    close, active: () => dialog.open,
    check(a) {
      if (Number.isFinite(a.fill_seq) && latest.get(a.id) !== a.fill_seq) {
        latest.set(a.id, a.fill_seq);
        for (const [key, entry] of charts)
          if (entry.value.id === a.id && entry.value.fill_seq !== a.fill_seq) charts.delete(key);
        if (warm?.id === a.id) { warm.controller.abort(); warm = null; }
      }
      if (dialog.open && !req && data && agent === a.id && a.fill_seq > data.fill_seq)
        $('#ptRefresh').textContent = '有新成交 · 更新';
    }
  };
  document.addEventListener('click', e => {
    const button = pointButton(e.target);
    if (!button) return;
    if (!e.target.closest('button') && window.getSelection()?.toString()) return;
    agent = button.dataset.agent;
    $('#ptAgent').textContent = button.dataset.trader || agent;
    if (!dialog.open) dialog.showModal();
    load(button.dataset.point, [], Number(button.dataset.ticket), false, button.dataset.today === '1');
  });
  $('#ptClose').onclick = close;
  dialog.addEventListener('cancel', e => { e.preventDefault(); close(); });
  dialog.addEventListener('click', e => {
    if (e.target === dialog) {
      const b = dialog.getBoundingClientRect();
      if (e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom) close();
    }
  });
  async function load(code, cursors = [], ticket = 0, first = false, today = false, restoreDay = '') {
    clearDay();
    req?.abort();
    clearTimeout(hoverTimer);
    const id = agent, key = keyOf(id, code, ticket, cursors.at(-1), today);
    let result = recent(key);
    if (warm && warm.key !== key) { warm.controller.abort(); warm = null; }
    const task = result ? null : warm || request(id, code, ticket, key);
    warm = null;
    const controller = req = task?.controller;
    data = shown = null;
    rows = [];
    try {
      if (!result) {
        body.innerHTML = '<div class="pt-message" role="status">正在读取成交图…</div>';
        result = await task.promise;
      }
      if (req !== controller || !dialog.open) return;
      page = cursors; data = result;
      if (!data.fills.length) {
        body.innerHTML = '<div class="pt-message">该个体还没有实际成交，首次成交后会在这里显示买卖点。<br><button id="ptRefresh">刷新</button></div>';
        $('#ptRefresh').onclick = () => load('');
        return;
      }
      focus = first ? data.fills[0] : data.fills.find(f => f.id === ticket) || data.fills.at(-1);
      chartDay = (today && !ticket && data.today) || restoreDay || focus.day;
      const s = result.intraday;
      if (validDay(s, id, result.code, chartDay, focus) && s.fill_seq === result.fill_seq) minuteData = s;
      view = 'minute';
      render();
      if (latest.get(id) > data.fill_seq) $('#ptRefresh').textContent = '有新成交 · 更新';
    } catch (error) {
      if (req !== controller) return;
      data = null;
      body.innerHTML = '<div class="pt-message" role="alert">读取成交失败，请重试。<br><button id="ptRetry">重新读取</button></div>';
      $('#ptRetry').onclick = () => load(code, cursors, ticket, first, today, restoreDay);
    } finally {
      if (req === controller) req = null;
    }
  }

  function render() {
    const fs = data.fills, sym = data.symbols.find(s => s.code === data.code);
    countText = fs.length === sym?.count ? fs.length + ' 笔' : '第 ' + (page.length + 1) + ' 页 · 本页 ' + fs.length + ' 笔';
    body.innerHTML = `<div class="pt-tools">
      <select id="ptCode" aria-label="选择成交标的">${data.symbols.map(s => `<option value="${esc(s.code)}"
        ${s.code === data.code ? 'selected' : ''}>${esc(s.name)}　${esc(s.code)} · ${s.count} 笔</option>`).join('')}</select>
      <div class="pt-jump"><button id="ptPrev" title="上一笔成交，方向键左">‹ 上一笔</button><button id="ptNext" title="下一笔成交，方向键右">下一笔 ›</button></div>
      <div class="pt-switch"><button data-view="minute">分时</button><button data-view="day" ${data.bars.length ? '' : 'disabled'}>日 K</button><button data-view="fills">逐笔成交</button></div>
      <button id="ptRefresh">刷新</button></div>
      <div class="pt-grid">
        <div class="pt-main">
          <div id="ptDates" role="group" aria-label="切换分时日期">
            <button id="ptDayPrev" title="上一个可查看日期">‹ 上一日</button>
            <select id="ptDate" aria-label="分时日期"></select>
            <button id="ptDayNext" title="下一个可查看日期">下一日 ›</button>
            <button id="ptFillDay">成交日</button>
            <button id="ptToday">今日</button>
          </div>
          <div class="pt-key"></div>
          <div id="ptPlot" tabindex="0" aria-label="成交价格图，可用左右方向键选择成交"></div>
          <div id="ptPlayback" hidden>
            <button id="ptPlay">播放</button>
            <output id="ptClock" for="ptSeek"></output>
            <input id="ptSeek" type="range" step="1" aria-label="分时回放进度">
            <select id="ptSpeed" aria-label="回放倍速" title="正常速度每秒回放 4 个交易分钟">
              <option value="0.5">0.5×</option><option value="1">1×</option>
              <option value="2">2×</option><option value="4">4×</option>
            </select>
            <button id="ptFull">全日</button>
          </div>
          <div id="ptZoom" hidden>
            <span id="ptRange"></span>
            <button id="ptLess" aria-label="缩小日 K">−</button><button id="ptMore" aria-label="放大日 K">＋</button>
            <button id="ptCenter">定位成交</button>
          </div>
          <p id="ptHint"></p>
          <div id="ptInfo" aria-live="polite"></div>
        </div>
        <aside class="pt-rail">
          <div class="pt-rail-top"><b>跨日成交</b><span id="ptCount">${countText}</span></div>
          <div id="ptRows">${fs.slice().reverse().map(f => `<button data-fill="${f.id}" aria-label="${esc(note(f))}">
            ${token(f)}<span>${esc(f.day.slice(5))}　${time(f.ts)}<strong>${price(f.price)} <small>× ${f.qty.toLocaleString('zh-CN')}</small></strong></span>
          </button>`).join('')}</div>
          ${data.has_more || page.length ? `<div class="pt-pages" id="ptPages">
            <button id="ptNew" ${page.length ? '' : 'disabled'}>较新</button>
            <button id="ptOld" ${data.has_more ? '' : 'disabled'}>更早</button></div>` : ''}
        </aside>
      </div>`;
    $('#ptCode').onchange = e => load(e.target.value, [], 0, false, chartDay === data.today);
    $('#ptRefresh').onclick = () => {
      invalidate(agent);
      const current = view === 'minute' && chartDay === data.today;
      const newer = latest.get(agent) > data.fill_seq;
      load(data.code, [], newer || (current && focus.day !== chartDay) ? 0 : focus.id, false, current,
        view === 'minute' && chartDay !== focus.day ? chartDay : '');
    };
    if ($('#ptOld')) {
      $('#ptOld').onclick = () => load(data.code, page.concat(fs[0].id));
      $('#ptNew').onclick = () => load(data.code, page.slice(0,-1));
    }
    rows = fs.map(f => [f, $('#ptRows').querySelector(`[data-fill="${f.id}"]`)]);
    railLimited = false;
    setControls();
    setupDates();
    draw();
  }

  body.addEventListener('click', e => {
    if (!data) return;
    if (e.target.closest('[data-retry]')) { invalidate(agent); clearDay(); draw(); return; }
    const mode = e.target.closest('[data-view]');
    if (mode) { resetView(); view = mode.dataset.view; draw(); return; }
    const item = e.target.closest('[data-fill]');
    if (!item) return;
    const f = data.fills.find(f => f.id === +item.dataset.fill);
    if (f) select(f, !!item.closest('#ptPlot'));
    else if (item.closest('#ptPlot')) {
      if (playAt === null) load(data.code, [], +item.dataset.fill);
      else {
        pause();
        pinned = minuteData.fills.find(f => f.id === +item.dataset.fill);
        draw();
      }
    }
  });
  dialog.addEventListener('keydown', e => {
    if (!data?.fills.length || ['SELECT','INPUT'].includes(e.target.tagName) || !['ArrowLeft','ArrowRight'].includes(e.key)) return;
    e.preventDefault();
    move(e.key === 'ArrowRight' ? 1 : -1);
  });
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    if (dialog.open) resizeTimer = setTimeout(() => { if (data?.fills.length) draw(); }, 100);
  });

  function select(f, reveal) {
    if (!f || (playAt !== null && (f.day !== chartDay || minuteIndex(minuteOf(f)) > playAt))) return;
    if (playAt !== null) {
      pause();
      pinned = f;
    }
    focus = f;
    chartDay = f.day;
    drag = kStart = null;
    showInfo(f, reveal);
    draw();
  }

  function showInfo(f, reveal) {
    studied = null;
    shown = f;
    const rail = $('#ptRows');
    rail.querySelector('[aria-pressed="true"]')?.setAttribute('aria-pressed','false');
    if (!f) {
      $('#ptInfo').textContent = playAt !== null ? '截至当前回放时间暂无成交'
        : minuteData?.loading ? '正在读取分时…' : minuteData?.error ? '暂时无法确认当日成交'
        : chartDay + '  本个体当日无成交，可选择其他日期或返回成交日查看买卖点。';
      return;
    }
    const row = rail.querySelector(`[data-fill="${f.id}"]`);
    row?.setAttribute('aria-pressed','true');
    if (reveal && row) rail.scrollTop = Math.max(0, row.offsetTop - (rail.clientHeight - row.offsetHeight)/2);
    const pnl = f.pnl == null ? '' : `<span>已实现 <b class="${f.pnl < 0 ? 'down' : 'up'}">${f.pnl>0?'+':''}${money(f.pnl)} 元</b></span>`;
    $('#ptInfo').innerHTML = `<div>${token(f)}<strong>${esc(f.side)}　${price(f.price)} × ${f.qty.toLocaleString('zh-CN')}</strong>
      <time>${esc(f.day)} ${time(f.ts)}</time></div>
      <div><span>金额 <b>${money(f.amount)} 元</b></span><span>费用 <b>${money(f.fee+f.impact+f.stamp)} 元</b></span>${pnl}</div>
      <p>${esc(f.reason || '未记录成交原因')}</p>`;
  }

  const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));
  const minuteIndex = m => clamp(m < 780 ? Math.min(120, m - 570) : m - 780 + 121, 0, 241);
  const tradingMinute = i => i <= 120 ? 570 + i : 780 + i - 121;
  const stamp = m => String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0');

  function pause() {
    clearTimeout(playTimer);
    playTimer = null;
  }

  function resetView() {
    pause();
    playAt = pinned = drag = kStart = kCount = null;
  }

  function advanceReplay() {
    pause();
    if (playAt === null || playAt >= playEnd) return;
    playTimer = setTimeout(() => {
      if (!dialog.open || view !== 'minute' || !data || playAt === null) return;
      playAt++;
      pinned = null;
      advanceReplay();
      draw();
    }, 250 / speed);
  }

  function setControls() {
    $('#ptPlay').onclick = () => {
      if (playTimer !== null) pause();
      else {
        if (playAt === null || playAt >= playEnd) playAt = playStart;
        pinned = null;
        advanceReplay();
      }
      draw();
    };
    $('#ptSeek').oninput = e => {
      pause();
      pinned = null;
      playAt = clamp(+e.target.value, playStart, playEnd);
      draw();
    };
    $('#ptSpeed').value = String(speed);
    $('#ptSpeed').onchange = e => {
      speed = +e.target.value;
      if (playTimer !== null) advanceReplay();
    };
    $('#ptFull').onclick = () => { resetView(); draw(); };
    $('#ptPrev').onclick = () => move(-1);
    $('#ptNext').onclick = () => move(1);
    $('#ptCenter').onclick = () => { kStart = kCount = null; draw(); };
  }

  function nextIndex(delta) {
    const fs = data.fills;
    if (view === 'minute' && chartDay !== focus.day) {
      const at = shown ? fs.findIndex(f => f.id === shown.id) : -1;
      if (at >= 0) return at + delta;
      if (delta < 0) return fs.findLastIndex(f => f.day < chartDay);
      const next = fs.findIndex(f => f.day > chartDay);
      return next === -1 ? fs.length : next;
    }
    return fs.indexOf(focus) + delta;
  }

  function move(delta) {
    if (playAt !== null) return;
    const fs = data.fills, i = nextIndex(delta);
    if (fs[i]) select(fs[i], true);
    else if (i < 0 && data.has_more) load(data.code, page.concat(fs[0].id));
    else if (i >= fs.length && page.length) load(data.code, page.slice(0,-1), 0, true);
  }

  function setupDates() {
    const traded = new Set(data.trade_days || data.fills.map(f => f.day));
    const days = [...new Set([...(data.days || []), ...traded, chartDay, data.today].filter(Boolean))].sort();
    data.days = days;
    $('#ptDate').innerHTML = days.map(d =>
      `<option value="${esc(d)}">${esc(d)}${traded.has(d) ? ' · 成交' : ''}</option>`).join('');
    function browse(day) {
      if (!day || !days.includes(day)) return;
      clearDay();
      chartDay = day;
      draw();
    }
    $('#ptDate').onchange = e => browse(e.target.value);
    $('#ptDayPrev').onclick = () => browse(days[days.indexOf(chartDay)-1]);
    $('#ptDayNext').onclick = () => browse(days[days.indexOf(chartDay)+1]);
    $('#ptToday').onclick = () => {
      if (beijingDate() !== data.today) load(data.code, [], 0, false, true);
      else browse(data.today);
    };
    $('#ptFillDay').onclick = () => browse(focus.day);
    $('#ptToday').hidden = !data.today;
  }

  function syncDates() {
    $('#ptDate').value = chartDay;
    $('#ptDayPrev').disabled = data.days[0] === chartDay;
    $('#ptDayNext').disabled = data.days.at(-1) === chartDay;
    $('#ptToday').setAttribute('aria-pressed', String(chartDay === data.today));
    $('#ptFillDay').setAttribute('aria-pressed', String(chartDay === focus.day));
    $('#ptFillDay').title = '返回所选成交 ' + focus.day + ' ' + time(focus.ts);
  }

  function syncReplay(s) {
    const controls = $('#ptPlayback');
    controls.hidden = !s?.points?.length;
    if (controls.hidden) return;
    // 沿真实交易分钟推进。已有报价中间的缺口保留，午间从 11:30 跳至 13:00。
    const times = s.fills.map(minuteOf);
    playStart = minuteIndex(Math.floor(Math.min(s.points[0][0], ...times)));
    playEnd = Math.ceil(Math.max(minuteIndex(s.points.at(-1)[0]), ...times.map(minuteIndex)));
    const pos = playAt ?? playEnd;
    const slider = $('#ptSeek');
    slider.min = playStart;
    slider.max = playEnd;
    slider.value = pos;
    slider.setAttribute('aria-valuetext', stamp(tradingMinute(pos)));
    $('#ptClock').textContent = stamp(tradingMinute(pos));
    $('#ptFull').disabled = playAt === null;
    $('#ptPlay').disabled = playStart === playEnd;
    $('#ptPlay').textContent = playTimer !== null ? '暂停' : playAt === playEnd ? '重播' : '播放';
  }

  function updateRail(selected) {
    const review = playAt !== null;
    if (review || railLimited) {
      let count = 0;
      for (const [f, row] of rows) {
        const hide = review && (f.day !== chartDay || minuteIndex(minuteOf(f)) > playAt);
        if (row.hidden !== hide) row.hidden = hide;
        if (!hide) count++;
      }
      const text = review ? '已出现 ' + count + ' 笔' : countText;
      if ($('#ptCount').textContent !== text) $('#ptCount').textContent = text;
      if ($('#ptPages')) $('#ptPages').hidden = review;
      railLimited = review;
    }
    if (!selected || selected !== shown || (studied && (review || view !== 'minute'))) showInfo(selected, true);
    $('#ptPrev').disabled = review || (nextIndex(-1) < 0 && !data.has_more);
    $('#ptNext').disabled = review || (nextIndex(1) >= data.fills.length && !page.length);
  }

  function minuteOf(f) {
    const local = new Date((f.ts + 28800) * 1000);
    return local.getUTCHours()*60 + local.getUTCMinutes() + local.getUTCSeconds()/60;
  }

  function stopLive() {
    clearTimeout(liveTimer);
    liveTimer = null;
    if (polling) {
      minuteReq?.abort();
      minuteReq = null;
      polling = false;
    }
  }

  function canFollow() {
    return dialog.open && !document.hidden && data?.today && chartDay === data.today &&
      view === 'minute' && playAt === null;
  }

  const beijingDate = () => new Date(Date.now() + 28800000).toISOString().slice(0,10);
  function refreshToday() {
    if (!canFollow() || minuteReq) return;
    if (beijingDate() !== data.today) load(data.code, [], 0, false, true);
    else requestDay(true);
  }

  function follow() {
    if (!canFollow()) { stopLive(); return; }
    if (minuteReq || liveTimer != null) return;
    let delay = 5000;
    if (!minuteData?.live && !minuteData?.error) {
      // 盘前和午休仅设本地闹钟，开盘后由服务端判断当天是否需要继续。
      const bj = new Date(Date.now() + 28800000);
      if (bj.toISOString().slice(0,10) !== chartDay) return;
      const m = bj.getUTCHours()*60 + bj.getUTCMinutes();
      const next = m < 570 ? 570 : m < 780 ? 780 : 1440 + 570;
      delay = (next * 60 - m * 60 - bj.getUTCSeconds() + 1) * 1000;
    }
    liveTimer = setTimeout(() => {
      liveTimer = null;
      refreshToday();
    }, delay);
  }
  document.addEventListener('visibilitychange', () => {
    stopLive();
    refreshToday();
  });

  // 当日只轮询正在看的这一张分时，不重新加载整页账本。保留上次成功的图到新帧到达。
  function requestDay(refresh = false) {
    const code = data.code, day = chartDay;
    if (!refresh && minuteData?.day === day && minuteData.code === code) return;
    stopLive();
    minuteReq?.abort();
    const controller = minuteReq = new AbortController();
    polling = refresh;
    if (!refresh) minuteData = {day,code,loading:true};
    const timer = setTimeout(() => controller.abort(), 12000);
    const query = new URLSearchParams({agent,code,day});
    if (data.today) query.set('context','1');
    const headers = {};
    if (refresh && minuteData.etag) headers['If-None-Match'] = minuteData.etag;
    let changed = true;
    fetch('/api/intraday?' + query,{signal:controller.signal,cache:'no-store',headers})
      .then(async r => {
        if (r.status === 304 && minuteData?.etag) {
          if (minuteReq === controller) {
            changed = !!minuteData.stale;
            minuteData.stale = false;
          }
          return;
        }
        if (!r.ok) throw Error();
        const s = await r.json();
        if (minuteReq !== controller) return;
        if (!validDay(s, agent, code, day, focus) || s.fill_seq < data.fill_seq) throw Error();
        minuteData = {...s,etag:r.headers?.get('ETag')};
        if (s.fill_seq > data.fill_seq) window.tradePoints.check(s);
      })
      .catch(() => {
        if (minuteReq !== controller) return;
        if (refresh && minuteData.points?.length) minuteData = {...minuteData,stale:true};
        else minuteData = {day,code,error:true};
      })
      .finally(() => {
        clearTimeout(timer);
        if (minuteReq !== controller) return;
        minuteReq = null;
        polling = false;
        if (dialog.open && data && chartDay === day && view === 'minute') {
          if (changed) draw();
          else follow();
        }
      });
  }

  function drawDay(plot) {
    syncDates();
    requestDay();
    follow();
    const s = minuteData;
    const hint = $('#ptHint'), key = $('.pt-key');
    syncReplay(s);
    const through = playAt === null ? Infinity : tradingMinute(playAt);
    const allFills = s.fills || data.fills.filter(f => f.day === chartDay);
    const fills = playAt === null ? allFills : allFills.filter(f => minuteIndex(minuteOf(f)) <= playAt);
    const current = playAt === null && focus.day === chartDay
      ? focus : fills.find(f => f.id === pinned?.id) || fills.at(-1);
    updateRail(current);
    const buys = fills.filter(buy).length;
    key.innerHTML = `<span><b class="pt-side pt-B">B</b>买入 ${buys} 笔</span>
      <span><b class="pt-side pt-S">S</b>卖出 ${fills.length-buys} 笔</span><span>${esc(chartDay)}　分时</span>`;
    if (s.loading || s.error || !s.points?.length) {
      plot.innerHTML = `<div class="pt-message" role="status">${s.loading ? '正在读取当日分时…' :
        s.error ? '分时读取失败' : '此日暂无可核验的分钟行情'}${s.loading ? '' :
        '<br><button data-retry>重试</button>　<button data-view="fills">查看成交点</button>'}</div>`;
      hint.textContent = current ? '下方显示所选成交的实际价格和时间' :
        s.loading ? '' : s.error ? '未能取得此日行情，可重试或选择其他日期' : '可切换到其他日期查看分时';
      return;
    }
    // 查看完整分时才展示事后点评。播放、暂停和拖动进度时清除原来的点评。
    if (current && playAt === null && studied !== current && window.tradeStudy?.mark) {
      window.tradeStudy.mark($('#ptInfo'), current, s.points);
      studied = current;
    }
    const W = Math.max(230, plot.clientWidth), H = Math.max(245, plot.clientHeight);
    const font = Math.max(12,Math.round(parseFloat(getComputedStyle(dialog).fontSize)*.84));
    const small = W < 510, L = font*4.7, R = W - (small ? 23 : font*5), T = 49, B = H-76;
    const prev = s.prev;
    const points = playAt === null ? s.points : s.points.filter(([m]) => m <= through);
    const prices = points.map(p=>p[1]).concat(fills.map(f=>f.price));
    const center = prev || (Math.max(...prices) + Math.min(...prices))/2;
    const range = Math.max(2, ...prices.map(p => Math.abs(p-center))) * 1.06;
    const x = m => L+(R-L)*minuteIndex(m)/241;
    const y = p => (B+T)/2 - (p-center)*(B-T)/(2*range);
    const pct = p => ((p>prev?'+':'')+((p/prev-1)*100).toFixed(2)+'%');
    if (points.length) {
      const [m,p] = points.at(-1);
      const at = playAt === null && s.quote_ts ? time(s.quote_ts) : stamp(m);
      const state = playAt !== null ? '回放' : s.stale ? '更新失败' : s.live && s.quote_ts ? '盘中' : '截至';
      key.innerHTML += `<span class="pt-quote">${state} ${at}
        <strong class="${!prev || p===prev ? '' : p>prev ? 'up' : 'down'}">${price(p)} ${prev ? pct(p) : ''}</strong></span>`;
    }
    let grid='', line='', markers='', selected='', last=-100;
    for (let i=-2; i<=2; ++i) {
      const p = center + i*range/2;
      const color = !prev || !i ? '#b7c7df' : i>0 ? '#f48592' : '#4edcb2';
      grid += `<path d="M${L} ${y(p)}H${R}" stroke="${!i && prev ? '#77899f':'#24354f'}" stroke-dasharray="4 4"/>
        <text fill="${color}" text-anchor="end" x="${L-8}" y="${y(p)+font*.34}">${price(p)}</text>`;
      if (prev && !small) grid += `<text x="${R+7}" y="${y(p)+font*.34}" fill="${color}">${pct(p)}</text>`;
    }
    for (const m of small ? [570,690,900] : [570,630,690,840,900]) {
      grid += `<path d="M${x(m)} ${T}V${B}" stroke="#1d3048"/>
        <text x="${x(m)}" y="${H-17}" text-anchor="${m===900&&small?'end':'middle'}">${m===690?(small?'午休':'11:30/13:00'):stamp(m)}</text>`;
    }
    // 不跨午间休市和缺报分钟连线。无行情的时段不画模拟走势。
    let singles = '';
    points.forEach(([m,p],i) => {
      const gap = m!==last+1;
      line += (gap?'M':'L') + x(m).toFixed(2)+' '+y(p).toFixed(2);
      if (gap && points[i+1]?.[0]!==m+1)
        singles += `<circle cx="${x(m)}" cy="${y(p)}" r="2" fill="#67dffb"/>`;
      last=m;
    });
    // 先安排选中成交的标记。密集时保留所有成交价锚点，完整逐笔仍可从明细定位。
    const used = [], order = current ? [current,...fills.filter(f=>f.id!==current.id)] : [];
    for (const f of order) {
      const active = f.id===current.id;
      const cx = x(minuteOf(f)), cy = y(f.price), color = buy(f)?'#ff7385':'#38d7a1';
      const my = cy + (buy(f)?30:-30);
      let mx = null;
      for (const dx of [0, -25, 25, -50, 50]) {
        const test = cx+dx;
        if (test < L-4 || test>R+3 || used.some(([a,b])=>Math.hypot(a-test,b-my)<26)) continue;
        mx = test; used.push([mx,my]); break;
      }
      let tag = `<g class="pt-marker" data-fill="${f.id}"><title>${esc(note(f))}</title>`;
      if (mx!==null) tag += `<path stroke="${color}" stroke-width="1.55" d="M${cx} ${cy}L${mx} ${my}"/>
        <circle cx="${mx}" cy="${my}" r="12" fill="${color}" stroke="${active?'white':'#0b1828'}" stroke-width="2"/>
        <text x="${mx}" y="${my+5}" fill="#061526" text-anchor="middle" font-size="15" font-weight="bold">${letter(f)}</text>`;
      tag += `<circle cx="${cx}" cy="${cy}" r="${active?5:3.3}" stroke="#091324" stroke-width="1.25" fill="${color}"/></g>`;
      if (active) selected = tag; else markers += tag;
    }
    const fx = current ? x(minuteOf(current)) : 0, fy = current ? y(current.price) : 0;
    plot.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" fill="#a1b5ce" style="font:${font}px var(--mono)">
      ${grid}<path fill="none" stroke="#62d9fc" d="${line}" stroke-width="1.9" stroke-linejoin="round"/>${singles}
      ${playAt === null ? '' : `<path d="M${x(through)} ${T}V${B}" stroke="#67dffb" stroke-dasharray="3 3"/>`}
      ${current ? `<path d="M${fx} ${T-14}V${B+16} M${L} ${fy}H${R}" fill="none" stroke="#bdcfec" stroke-dasharray="3 4" opacity=".7"/>
      <rect x="0" y="${fy-font*.77}" width="${L-1}" height="${font*1.54}" rx="4" fill="${buy(current)?'#ff7385':'#38d7a1'}"/>
      <text x="${L-8}" y="${fy+font*.34}" text-anchor="end" fill="#061526" font-weight="bold">${price(current.price)}</text>` : ''}
      ${markers}${selected}
      <path id="ptCursor" d="" stroke="#aac8e5" stroke-dasharray="3 3" pointer-events="none"/>
      <circle id="ptDot" opacity="0" r="4" fill="#91eaff" stroke="#061526" pointer-events="none"/>
      </svg>`;
    const status = [s.source, prev ? '前收 '+price(prev) : '', points.length+' 个分钟点',
      playAt !== null ? '回放至 '+stamp(through) : s.live ? '自动更新' : s.points.length<242?'未覆盖全天':'',
      fills.length ? '标记取实际成交价' : ''].filter(Boolean).join(' · ');
    hint.textContent = status;
    const map = new Map(points);
    plot.onpointermove = e => {
      const px = e.clientX-plot.getBoundingClientRect().left;
      const t = Math.round((px-L)*241/(R-L));
      const m = t<121 ? 570+t : 780+t-121;
      const p = map.get(m);
      const cursor = $('#ptCursor'), dot = $('#ptDot');
      if (!cursor) return;
      cursor.setAttribute('d',p ? `M${x(m)} ${T}V${B}` : '');
      dot.setAttribute('opacity',p?'1':'0');
      if (p) { dot.setAttribute('cx',x(m)); dot.setAttribute('cy',y(p)); }
      hint.textContent = p ? `${chartDay}　${stamp(m)}　${price(p)} 元　${prev?pct(p):''}` : status;
    };
    plot.onpointerleave = () => {
      $('#ptCursor')?.setAttribute('d',''); $('#ptDot')?.setAttribute('opacity','0');
      hint.textContent=status;
    };
  }

  function kInteractions(plot, {L,R,T,B,first,count,cols,all,bars,x,step,high,low}) {
    const hint = $('#ptHint'), summary = hint.textContent;
    const max = Math.min(all.length, Math.max(3, Math.floor((R-L)/8)));
    const min = Math.min(3,max);
    $('#ptLess').disabled = count >= max;
    $('#ptMore').disabled = count <= min;
    $('#ptRange').textContent = cols[0].slice(5) + ' – ' + cols.at(-1).slice(5);
    function zoom(dir, ratio) {
      const size = clamp(count + dir * Math.max(1, Math.round(count/5)), min, max);
      if (size === count) return;
      kStart = Math.round(first + ratio*(count-size));
      kCount = size;
      drag = null;
      draw();
    }
    $('#ptLess').onclick = () => zoom(1,.5);
    $('#ptMore').onclick = () => zoom(-1,.5);
    plot.onwheel = e => {
      if (!e.deltaY || e.ctrlKey) return;
      e.preventDefault();
      zoom(Math.sign(e.deltaY), clamp((e.clientX - plot.getBoundingClientRect().left - L)/(R-L),0,1));
    };
    plot.onpointerdown = e => {
      if (e.button !== 0 || e.target.closest('[data-fill]')) return;
      drag = {id:e.pointerId, x:e.clientX, first};
      plot.setPointerCapture(e.pointerId);
    };
    plot.onlostpointercapture = plot.onpointerup = plot.onpointercancel = () => { drag = null; };
    plot.onpointermove = e => {
      if (drag && drag.id === e.pointerId) {
        const start = clamp(drag.first - Math.round((e.clientX - drag.x)/step), 0, all.length-count);
        if (start !== first) { kStart = start; draw(); }
        return;
      }
      const box = plot.getBoundingClientRect();
      const i = clamp(Math.floor((e.clientX-box.left-L)/step), 0, count-1);
      const day = cols[i], b = bars.get(day);
      const py = clamp(e.clientY-box.top,T,B);
      $('#ptKCursor')?.setAttribute('d', 'M'+x(i)+' '+T+'V'+B+' M'+L+' '+py+'H'+R);
      hint.textContent = day + '　' + (b ? '开 '+price(b.open)+'　高 '+price(b.high)+'　低 '+price(b.low)+
        (b.partial?'　快照 ':'　收 ')+price(b.close) : '暂无日线') +
        '　光标 '+price(high-(py-T)*(high-low)/(B-T));
    };
    plot.onpointerleave = () => {
      $('#ptKCursor')?.setAttribute('d','');
      hint.textContent = summary;
    };
  }

  // 纵轴始终是实际价格。横轴分为交易日或逐笔序号，两种视图都不插值行情。
  function draw() {
    const plot = $('#ptPlot'), fs = data.fills;
    body.querySelectorAll('[data-view]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.view === view)));
    plot.onwheel = plot.onpointerdown = plot.onpointerup = plot.onpointermove = null;
    plot.onpointercancel = plot.onlostpointercapture = plot.onpointerleave = null;
    plot.dataset.mode = view;
    $('#ptZoom').hidden = view !== 'day';
    $('#ptDates').hidden = view !== 'minute';
    if (view === 'minute') return drawDay(plot);
    stopLive();
    $('#ptPlayback').hidden = true;
    updateRail(focus);
    const daily = view === 'day', bars = new Map(data.bars.map(b => [b.day, b]));
    const index = fs.indexOf(focus);
    const buys = fs.filter(buy).length;
    $('.pt-key').innerHTML = `<span><b class="pt-side pt-B">B</b>买入 ${buys} 笔</span>
      <span><b class="pt-side pt-S">S</b>卖出 ${fs.length-buys} 笔</span>
      <span>${esc(fs[0].day)}${fs[0].day===fs.at(-1).day?'':' — '+esc(fs.at(-1).day)}</span>`;
    const W = Math.max(230, plot.clientWidth), H = Math.max(245, plot.clientHeight);
    const font = Math.max(12, Math.round(parseFloat(getComputedStyle(dialog).fontSize)*.82));
    const L = Math.round(4.5*font+9), R = W - 22, T = 51, B = H-77;
    const groups = new Map();
    for (const f of fs) {
      if (!groups.has(f.day)) groups.set(f.day, []);
      groups.get(f.day).push(f);
    }
    const all = daily ? [...new Set([...bars.keys(), ...groups.keys()])].sort() : fs;
    const at = daily ? all.indexOf(focus.day) : index;
    const size = (daily && kCount) || Math.floor((R-L)/(daily ? 28 : 45));
    const count = Math.min(all.length, Math.max(3, Math.min(size, Math.floor((R-L)/8))));
    const centered = at - Math.floor(count*(daily ? .7 : .5));
    const first = clamp(daily ? (kStart ?? centered) : centered, 0, all.length-count);
    const inRange = at >= first && at < first+count;
    const cols = all.slice(first,first+count);
    const step = (R-L) / count, x = i => L + (i+.5)*step;
    let low = Infinity, high = -Infinity;
    let partial = false, missing = false;
    for (const v of cols) {
      const bar = daily && bars.get(v);
      if (bar) {
        low = Math.min(low, bar.low); high = Math.max(high, bar.high);
        if (bar.partial) partial = true;
      } else if (daily) missing = true;
      for (const f of daily ? (groups.get(v) || []) : [v]) {
        high = Math.max(high, f.price); low = Math.min(low, f.price);
      }
    }
    const pad = Math.max(2, (high-low)*.06, high===low ? high*.008 : 0);
    low -= pad; high += pad;
    const y = value => T + (B-T)*(high-value)/(high-low);
    const bw = Math.min(14, step*.64);
    let grid = '', candles = '', dots = '', selectedPoint = '';
    const fy = y(focus.price), fx = x(at-first);
    for (let j=0;j<=4;j++) {
      const p = high - (high-low)*j/4;
      grid += `<path d="M${L} ${y(p)}H${W-5}" stroke="#213049" stroke-dasharray="3 4"/>
        <text x="${L-8}" y="${y(p)+font*.32}" text-anchor="end">${price(p)}</text>`;
    }
    const gap = Math.max(1, Math.ceil(font * (daily ? 4.2 : 5.7) / step));
    cols.forEach((v, i) => {
      const cx = x(i), bar = daily && bars.get(v), trades = daily ? (groups.get(v) || []) : [v];
      if (bar) {
        const color = bar.close > bar.open ? 'var(--up)' : bar.close < bar.open ? 'var(--down)' : '#aec2df';
        const title = `${bar.day}　开 ${price(bar.open)}　高 ${price(bar.high)}　低 ${price(bar.low)}　${bar.partial?'快照':'收'} ${price(bar.close)}`;
        candles += `<g opacity="${bar.partial ? .55 : .95}"><title>${esc(title)}</title>
          <path d="M${cx} ${y(bar.high)}V${y(bar.low)}" stroke="${color}" stroke-width="1.4"/>
          <rect x="${cx-bw/2}" y="${y(Math.max(bar.open,bar.close))}" width="${bw}"
            height="${Math.max(1.6,Math.abs(y(bar.open)-y(bar.close)))}" rx="1" fill="${color}"/></g>`;
      }
      if ((count-1-i)%gap===0) {
        const label = daily ? v.slice(5) : time(v.ts);
        const anchor = count>1 && cx > W-font*3 ? 'end' : 'middle';
        grid += `<text x="${cx}" y="${H-20}" text-anchor="${anchor}">${esc(label)}</text>`;
      }
      for (const side of ['B','S']) {
        const set = trades.filter(f => letter(f) === side);
        if (!set.length) continue;
        const current = set.includes(focus), f = current ? focus : set.at(-1);
        const color = buy(f) ? '#ff7181' : '#33d7a0';
        const cy = y(f.price), sign = buy(f) ? 1 : -1;
        const my = cy + 29*sign;
        const mx = cx;
        const svg = `<g data-fill="${f.id}" class="pt-marker">
          <title>${esc(note(f))}${set.length>1 ? ' · 同日同向 '+set.length+' 笔，逐笔视图可查看全部' : ''}</title>
          <path d="M${cx} ${cy}L${mx} ${my}" stroke="${color}" stroke-width="1.6"/>
          <circle cx="${cx}" cy="${cy}" r="4" fill="${color}" stroke="#0a1324" stroke-width="1.2"/>
          <circle cx="${mx}" cy="${my}" r="12" fill="${color}" stroke="${current?'white':'#0c1626'}" stroke-width="2"/>
          <text x="${mx}" y="${my+5}" fill="#101526" text-anchor="middle" font-weight="800" font-size="15">${side}</text>
          ${set.length>1 ? `<text x="${mx+10}" y="${my-9}" fill="#fff" font-size="12">${set.length}</text>` : ''}
        </g>`;
        if (current) selectedPoint = svg; else dots += svg;
      }
    });
    const refColor = buy(focus) ? '#ff7181' : '#33d7a0';
    plot.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" fill="#9fb2cd" style="font:${font}px var(--mono)">
      ${inRange ? `<rect x="${fx-Math.min(18,step/2)}" y="6" width="${Math.min(36,step)}" height="${H-43}" fill="#799edf" opacity=".08"/>` : ''}
      ${grid}${candles}
      ${inRange ? `<path d="M${L} ${fy}H${W-5}" stroke="${refColor}" stroke-dasharray="6 4" opacity=".8"/>
      <rect x="0" y="${fy-font*.8}" width="${L-2}" height="${font*1.6}" rx="4" fill="${refColor}"/>
      <text x="${L-8}" y="${fy+font*.34}" fill="#0a1324" text-anchor="end" font-weight="bold">${price(focus.price)}</text>
      ` : ''}${dots}${selectedPoint}<path id="ptKCursor" stroke="#9fc4d9" fill="none" stroke-dasharray="3 3" pointer-events="none"/></svg>`;
    $('#ptHint').textContent = daily
      ? ['前复权日线 · 买卖点按原成交价', '滚轮缩放，拖动平移', partial ? '淡色 K 线为盘中快照' : '', missing ? '缺日线时仅标成交' : '',
          fs.length > groups.size ? '同日同向合并显示，切换逐笔可拆开' : ''].filter(Boolean).join('　')
      : [data.bars.length ? '' : '本地暂无日线', '按成交先后等距排列', `第 ${first+1}–${first+count} 笔 / 本页 ${fs.length} 笔`].filter(Boolean).join(' · ');
    if (daily) kInteractions(plot, {L,R,T,B,first,count,cols,all,bars,x,step,high,low});
  }
})();

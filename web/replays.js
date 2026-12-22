(() => {
  'use strict';
  const box = document.getElementById('replays');
  const list = document.getElementById('replayList');
  if (!box || !list) return;
  box.hidden = false;
  let controller;
  let closeRace = () => {};
  function cutoff(m) {
    if (!Number.isInteger(m) || m < 540 || m > 900) return '未知';
    return String(Math.floor(m / 60)).padStart(2,'0') + ':' + String(m % 60).padStart(2,'0');
  }
  function timing(row) {
    if (row.wide_end && row.wide_end !== (row.video ? row.end : row.table_end)) {
      const sizes = [];
      if (row.table) sizes.push('分钟表至 ' + cutoff(row.table_end));
      if (row.video) sizes.push('竖屏至 ' + cutoff(row.end));
      sizes.push('横屏至 ' + cutoff(row.wide_end));
      return sizes.join(' · ');
    }
    if (row.table && row.video && row.table_end !== row.end) {
      return '分钟表至 ' + cutoff(row.table_end) + ' · 视频至 ' + cutoff(row.end);
    }
    const end = row.video ? row.end : row.table_end;
    return end === 900 ? '截至 15:00（收盘）' : '截至 ' + cutoff(end);
  }
  function sampling(row) {
    const minutes = row.missing_minutes;
    const cells = row.missing_cells;
    const incomplete = Number.isInteger(minutes) && minutes > 0;
    const missing = Number.isInteger(cells) && cells > 0;
    if (!incomplete && !missing) return '';
    const source = row.table ? '分钟表' : '曲线';
    return source + (incomplete ? '有 ' + minutes + ' 分钟采样不全' : '采样不全')
      + (missing ? '，缺 ' + cells + ' 个数据点' : '');
  }
  function link(day, type, name) {
    const a = document.createElement('a');
    a.href = '/api/replays/' + day + '.' + type;
    a.className = 'btn';
    a.download = '资金曲线_' + day + (type === 'wide.mp4' ? '_横屏.mp4' : '.' + type);
    a.textContent = name;
    a.setAttribute('aria-label', '下载 ' + day + ' ' + name);
    return a;
  }
  function element(tag, cls, text) {
    const node = document.createElement(tag);
    node.className = cls;
    if (text != null) node.textContent = text;
    if (tag === 'button') node.type = 'button';
    return node;
  }
  const amount = new Intl.NumberFormat('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:2, signDisplay:'exceptZero'});
  function mount(panel, data) {
    const {series, end, script} = data;
    const chart = element('canvas', 'race-chart');
    chart.width = 940;
    chart.height = 304;
    chart.setAttribute('aria-label', '各个体账户权益走势，单位万元，缺失分钟留空');
    const controls = element('div', 'race-controls');
    const time = element('strong', '', cutoff(end));
    const play = element('button', 'btn', '播放竞速');
    const slider = element('input', 'race-seek');
    slider.type = 'range';
    slider.setAttribute('aria-label', '选择回放时间');
    slider.min = '540'; slider.max = String(end); slider.value = String(end);
    controls.append(play, slider, time);
    const title = element('div', 'race-caption');
    const rankings = element('ol', 'race-board');
    const controls2 = element('div', 'race-actions');
    const copy = element('button', 'btn', '复制解说');
    const note = element('textarea', 'race-script');
    note.readOnly = true;
    note.value = script;
    note.rows = 5;
    note.setAttribute('aria-label', '当日模拟赛解说稿');
    controls2.append(element('strong', '', '每日复盘解说'), copy);
    panel.replaceChildren(controls, chart, title, rankings, controls2, note);
    copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(script);
        copy.textContent = '已复制';
      } catch {
        note.focus();
        note.select();
        copy.textContent = '已选中，请手动复制';
      }
    };
    const ctx = chart.getContext('2d');
    const values = series.flatMap(s => Object.values(s.points)).filter(Number.isFinite);
    const lo = Math.min(...values), hi = Math.max(...values);
    const pad = Math.max(10000, (hi-lo) * .08);
    const x = m => 100 + (m-540) * 804 / 360;
    const y = v => 260 - 230 * (v-lo+pad) / (hi-lo+2*pad);
    const previous = new Map(data.ranking.filter(r => r.change != null).map(r => [r.id, r.rank+r.change]));
    const priorKnown = previous.size === series.length;
    const cards = series.map(s => {
      const row = element('li', '');
      const rank = element('b', '');
      const name = element('span', '', s.name);
      const money = element('b', '');
      const shift = element('em', '');
      row.style.setProperty('--race-color', s.color);
      row.append(rank, name, money, shift);
      return {s, row, rank, money, shift};
    });
    // 全部曲线只画一次。按分钟裁切，缺失采样不跨段连线。
    const layer = document.createElement('canvas');
    layer.width = chart.width; layer.height = chart.height;
    const pen = layer.getContext('2d');
    for (const s of series) {
      pen.strokeStyle = s.color; pen.lineWidth = 3;
      pen.beginPath();
      for (let m=540; m<=end; m++) {
        if (!Number.isFinite(s.points[m])) continue;
        const op = Number.isFinite(s.points[m-1]) ? 'lineTo' : 'moveTo';
        pen[op](x(m), y(s.points[m]));
      }
      pen.stroke();
    }
    function order(m) {
      const sorted = cards.map(card => {
        const v = card.s.points[m];
        return {card, v, pnl: Number.isFinite(v) ? v-card.s.base : null};
      }).sort((a,b) => (b.pnl ?? -Infinity) - (a.pnl ?? -Infinity));
      sorted.forEach((r,i) => {
        r.place = r.pnl == null ? null : (i && r.pnl === sorted[i-1].pnl ? sorted[i-1].place : i+1);
      });
      return sorted;
    }
    function paint(m) {
      time.textContent = cutoff(m); slider.value = String(m);
      slider.setAttribute('aria-valuetext', cutoff(m));
      ctx.clearRect(0,0,940,304);
      ctx.fillStyle = '#1c2b40';
      ctx.fillRect(x(690),20,x(780)-x(690),240);
      ctx.font = '22px sans-serif';
      ctx.fillStyle = '#b2c3d9'; ctx.textAlign = 'right';
      for (let i=0; i<=4; i++) {
        const value = lo-pad+(hi-lo+2*pad)*i/4;
        ctx.fillText((value/1e6).toFixed(2),88,y(value)+7);
        ctx.fillStyle = '#2b3c53';
        ctx.fillRect(100,y(value),804,1);
        ctx.fillStyle = '#b2c3d9';
      }
      ctx.textAlign = 'center';
      for (let t=540; t<=900; t+=60) ctx.fillText(cutoff(t),x(t),294);
      ctx.fillText('午休',x(735),19);
      ctx.drawImage(layer,0,0,x(m),304,0,0,x(m),304);
      ctx.fillRect(x(m),24,1.5,238);
      const sorted = order(m);
      const complete = sorted.every(r => r.place != null);
      const prior = priorKnown ? previous : new Map(order(m-1).filter(r => r.place).map(r => [r.card.s.id,r.place]));
      const titleText = complete ? '当日盈亏排名 · 元' : '当日盈亏 · 采样不全';
      title.textContent = titleText + (priorKnown ? ' · 较上个交易日' : ' · 较上一分钟') + '　曲线单位为万元';
      for (const {card, v, pnl, place} of sorted) {
        if (place) {
          ctx.fillStyle = card.s.color;
          ctx.beginPath(); ctx.arc(x(m),y(v),5,0,Math.PI*2); ctx.fill();
        }
        card.rank.textContent = place ?? '—';
        card.money.textContent = pnl == null ? '—' : amount.format(pnl/100);
        card.money.className = pnl > 0 ? 'race-up' : pnl < 0 ? 'race-down' : '';
        const change = complete && prior.size === series.length ? prior.get(card.s.id)-place : null;
        card.shift.textContent = change > 0 ? '↑'+change : change < 0 ? '↓'+(-change) : change === 0 ? '·' : '—';
        card.row.classList.toggle('race-first',complete && place === 1);
        rankings.append(card.row);
      }
    }
    let timer = 0;
    function pause() {
      clearInterval(timer); timer = 0;
      play.textContent = Number(slider.value) === end ? '播放竞速' : '继续播放';
    }
    slider.oninput = () => {paint(Number(slider.value)); pause();};
    play.onclick = () => {
      if (timer) return pause();
      if (Number(slider.value) >= end) paint(540);
      play.textContent = '暂停';
      timer = setInterval(() => {
        if (!panel.isConnected || !box.open || !panel.getClientRects().length) return pause();
        const m = Math.min(end,Number(slider.value)+1);
        paint(m);
        if (m >= end) pause();
      }, 85);
    };
    paint(end);
    return pause;
  }
  function raceButton(line, day) {
    const btn = element('button', 'btn', '竞速与解说');
    btn.setAttribute('aria-expanded', 'false');
    btn.onclick = async () => {
      const wasOpen = btn.getAttribute('aria-expanded') === 'true';
      closeRace();
      if (wasOpen) return;
      const req = new AbortController();
      const panel = element('section', 'race-panel', '正在读取分钟曲线…');
      panel.setAttribute('aria-live', 'off');
      line.append(panel);
      btn.setAttribute('aria-expanded', 'true');
      const timer = setTimeout(() => req.abort(), 10000);
      let stop;
      closeRace = () => {
        clearTimeout(timer); req.abort(); stop?.(); panel.remove();
        btn.setAttribute('aria-expanded', 'false');
        closeRace = () => {};
      };
      try {
        const r = await fetch('/api/replays/' + day + '.race', {cache:'no-store',signal:req.signal});
        if (!r.ok) throw Error();
        const data = await r.json();
        if (panel.isConnected) stop = mount(panel, data);
      } catch {
        if (panel.isConnected) panel.textContent = '未能读取回放，请收起后重试。';
      } finally { clearTimeout(timer); }
    };
    return btn;
  }
  box.addEventListener('toggle', async () => {
    closeRace();
    controller?.abort();
    if (!box.open) return;
    const req = controller = new AbortController();
    const timeout = setTimeout(() => req.abort(), 10000);
    list.textContent = '正在读取存档…';
    try {
      const r = await fetch('/api/replays', {cache:'no-store', signal:req.signal});
      if (!r.ok) throw Error(String(r.status));
      const rows = await r.json();
      if (controller !== req || !box.open) return;
      list.textContent = rows.length ? '' : '暂无可用曲线，收盘后会自动保存。';
      for (const row of rows) {
        const line = document.createElement('div');
        const label = document.createElement('span');
        const day = document.createElement('strong');
        day.textContent = row.day;
        const count = Number.isInteger(row.agent_count) && row.agent_count > 0
          ? ' · 个体数 ' + row.agent_count : '';
        label.append(day, count, ' · ' + timing(row));
        const warning = sampling(row);
        if (warning) {
          const note = document.createElement('small');
          note.textContent = warning;
          label.append(note);
        }
        line.className = 'replay-day';
        line.append(label);
        if (row.table) line.append(raceButton(line, row.day));
        if (row.table) line.append(link(row.day, 'csv', '分钟表 CSV'));
        if (row.video) line.append(link(row.day, 'mp4', '竖屏 9:16'));
        if (row.wide_end) line.append(link(row.day, 'wide.mp4', '横屏 16:9'));
        list.append(line);
      }
    } catch (error) {
      if (controller === req && box.open) list.textContent = error.message === '404'
        ? '当前服务版本尚未启用归档下载。' : '读取未完成，请收起后重试。';
    } finally { clearTimeout(timeout); }
  });
})();

/* 周复盘只在进入时读取已结算数据。切换个体和排序均在本地完成。 */
(() => {
  'use strict';
  const box = document.getElementById('viewWeekly');
  if (!box) return;
  const tab = document.getElementById('navWeekly');
  const esc = s => String(s ?? '').replace(/[&<>"']/g, k => ({
    '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
  })[k]);
  const sign = n => n > 0 ? '+' : n < 0 ? '−' : '';
  const tone = n => n > 0 ? 'up' : n < 0 ? 'down' : 'flat';
  const fmt = new Intl.NumberFormat('zh-CN', {minimumFractionDigits:2,maximumFractionDigits:2});
  const cash = n => fmt.format(n/100);
  const amount = n => sign(n) + cash(Math.abs(n));
  const pct = n => n == null ? '—' : (100*n).toFixed(2)+'%';
  const rate = n => n == null ? '—' : sign(n)+pct(Math.abs(n));
  const md = day => day.slice(5).replace('-', '/');
  const dow = d => '周'+'日一二三四五六'[new Date(d+'T00:00:00Z').getUTCDay()];
  const sum = (rows, key) => rows.reduce((n,r) => n+r[key],0);
  const path = w => '#/weekly/'+encodeURIComponent(w)+(chosen ? '/'+encodeURIComponent(chosen) : '');
  const dayLabel = d => md(d)+' '+dow(d);
  let query, request, report, rows, total, chosen, sort = 'ret';

  function summary(a) {
    const start = a.days[0].base, end = a.days.at(-1).equity;
    let peak = start, dd = 0, streak = 0;
    for (const d of a.days) {
      peak = Math.max(peak,d.equity);
      if (peak > 0) dd = Math.max(dd,1-d.equity/peak);
      streak = d.pnl < 0 ? streak+1 : 0;
    }
    return {...a, start, end, dd, streak, pnl:end-start, ret:start>0 ? end/start-1 : null,
      fees:sum(a.days,'fees'), trades:sum(a.days,'trades'), hit:a.closed ? a.wins/a.closed : null};
  }

  function prepare(data) {
    report = data;
    const complete = a => !a.unavailable && data.days.length && a.days.length===data.days.length &&
      a.days.every((d,i) => d.day===data.days[i] && (!i || d.base===a.days[i-1].equity));
    rows = data.agents.filter(complete).map(summary);
    total = rows.length ? summary({
      id:'', name:'参赛合计', closed:sum(rows,'closed'), wins:sum(rows,'wins'), realized:sum(rows,'realized'),
      days:data.days.map((day,i) => {
        const parts = rows.map(a=>a.days[i]);
        return {day, base:sum(parts,'base'), equity:sum(parts,'equity'), pnl:sum(parts,'pnl'),
          fees:sum(parts,'fees'), trades:sum(parts,'trades')};
      })
    }) : null;
    if (!rows.some(a=>a.id===chosen)) chosen = '';
  }

  function header() {
    const {weeks, current, days} = report;
    const older = weeks.find(w=>w<current), newer = weeks.filter(w=>w>current).at(-1);
    const step = (w,dir,label) => `<button type="button" data-w-step="${esc(w)}" aria-label="${label}"
      ${w?'':'disabled'}>${dir}</button>`;
    const opts = (weeks.includes(current) ? weeks : [current,...weeks]).map(w =>
      `<option value="${esc(w)}" ${w===current?'selected':''}>${w ? esc(w)+' 当周' : '暂无结算'}</option>`).join('');
    const notes = report.agents.reduce((n,a)=>n+a.days.filter(d=>d.note).length,0);
    return `<div class="wk-top"><div class="wk-heading"><h1>周复盘</h1>
      ${days.length?`<span>${days[0].slice(0,4)} / ${md(days[0])} – ${md(days.at(-1))}　·　${days.length} 个结算日　·　${notes} 份笔记</span>`:''}</div>
      <div class="wk-tools"><div class="wk-stepper">${step(older,'‹','上一周')}
        <select aria-label="选择复盘周" id="wkWeek">${opts}</select>${step(newer,'›','下一周')}</div>
        <button type="button" data-w-print>打印周报</button></div></div>`;
  }

  function note(a,d,label) {
    const tip = esc(`${d.name || a.name} · ${dayLabel(d.day)} · ${amount(d.pnl)} 元 · ${d.trades} 笔成交`);
    return d.note ? `<button type="button" data-review="${esc(a.id)}" data-review-day="${d.day}"
      data-review-name="${esc(d.name||a.name)}" title="${tip} · 打开日复盘" aria-label="${tip}，查看笔记">${label}</button>`
      : `<span title="${tip} · 暂无笔记">${label}</span>`;
  }

  function plot(a) {
    const values = [0,...a.days.map(d=>d.equity-a.start)];
    const hi = Math.max(...values), lo = Math.min(...values);
    const y = v => hi===lo ? 50 : 9+82*(hi-v)/(hi-lo);
    const n = values.length;
    const x = i => 100*(i+.5)/n;
    const line = values.map((v,i)=>`${x(i)},${y(v)}`).join(' ');
    const points = values.map((v,i)=>`<i class="${tone(v)}" title="累计 ${amount(v)} 元"
      style="left:${x(i)}%;top:${y(v)}%"><em style="${y(v)<32?'top:11px':'bottom:11px'}">${amount(v)}</em></i>`).join('');
    const days = a.days.map(d=>`<div><span><span class="wk-md">${md(d.day)} </span>${dow(d.day)}</span>
      <b class="${tone(d.pnl)}">${amount(d.pnl)}</b><small class="${tone(d.pnl)}">${d.base>0?rate(d.pnl/d.base):'—'}</small></div>`).join('');
    return `<div class="wk-track" style="--count:${n}"><div class="wk-plot" role="img"
      aria-label="累计盈亏（元） ${values.map(amount).join('，')}">
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        <defs><linearGradient id="wkFade" x2="0" y2="1"><stop stop-color="#35d4ef" stop-opacity=".26"/>
        <stop offset="1" stop-color="#35d4ef" stop-opacity=".01"/></linearGradient></defs>
        <polygon points="${x(0)},100 ${line} ${x(n-1)},100" fill="url(#wkFade)"/>
        <path d="M0 ${y(0)}H100" stroke="#9eb6da" stroke-opacity=".52" stroke-dasharray="4 5" vector-effect="non-scaling-stroke"/>
        <polyline points="${line}" fill="none" stroke="#41d9f8" stroke-width="2.6" vector-effect="non-scaling-stroke" stroke-linejoin="round"/>
      </svg>${points}</div>
      <div class="wk-dates"><div><span>期初</span><b>0.00</b></div>${days}</div></div>`;
  }
  const choose = (a,html) => `<button type="button" data-w-id="${esc(a.id)}">${html}</button>`;
  const money = n => `<b class="${tone(n)}">${amount(n)}</b>`;
  const ranked = (arr,key) => [...arr].sort((a,b)=>(b[key]??-Infinity)-(a[key]??-Infinity));
  function focus(a) {
    if (a.id) {
      const round = (r,label) => {
        if (!r) return `<div>${label}<span>暂无</span></div>`;
        const stamp = new Date((r.exit+28800)*1000).toISOString().slice(0,10);
        const d = a.days.find(d=>d.day===stamp);
        const item = `${esc(r.name||r.code)} ${money(r.pnl)}`;
        return `<div>${label} <span>${d ? note(a,d,item) : item}</span></div>`;
      };
      const names = [...new Set(a.days.map(d=>d.name||a.name))];
      return `<h2>${esc(a.name)} <a href="#/agent/${encodeURIComponent(a.id)}/records">成交流水 ↗</a></h2>
        <div>清仓 ${a.closed} 轮 <span>${a.wins} 胜 · ${a.flat} 平 · ${a.closed-a.wins-a.flat} 负</span></div>
        ${round(a.best,'最大盈利')}${round(a.worst,'最大亏损')}
        <p>${names.length>1 ? '周内名称变更　'+esc(names.join(' → '))+'。' : ''}
        ${!a.trades ? '本周没有成交，账户盈亏来自原有持仓的市值变化。'
          : a.closed ? `本周清仓的整轮净盈亏 ${money(a.realized)} 元。跨周持仓从首次买入开始核算。`
          : '本周没有完整清仓，暂不计算胜率。'}</p>`;
    }
    const list = ranked(rows,'pnl');
    const first = list[0], last = list.at(-1);
    const spotlight = (label,r) => `<div>${label} ${choose(r,esc(r.name)+' '+money(r.pnl)+'　›')}</div>`;
    const worst = ranked(a.days,'pnl').at(-1);
    const streaks = rows.filter(r=>r.streak>=3).sort((a,b)=>b.streak-a.streak);
    const busiest = ranked(rows,'closed')[0];
    return `<h2>复查重点 <small>按净额</small></h2>
      ${spotlight('贡献最高',first)}${first===last?'':spotlight('贡献最低',last)}
      <div>${worst.pnl<0?'单日亏损最大':'单日收益最低'}<span>${dayLabel(worst.day)}　${money(worst.pnl)}</span></div>
      <p>${streaks.length ? `连续亏损至少 3 日　${streaks.map(r=>choose(r,esc(r.name)+' '+r.streak+' 日')).join('　')}`
          : !a.closed ? '本周暂无完整平仓。' :
          `${esc(busiest.name)} 占全部清仓轮次的 ${pct(busiest.closed/a.closed)}，合计胜率按轮次统计。`}</p>`;
  }

  function overview() {
    const a = rows.find(r=>r.id===chosen) || total;
    const pos = rows.filter(r=>r.pnl>0).length, neg = rows.filter(r=>r.pnl<0).length;
    const stat = (label,value,sub) => `<div><span>${label}</span><strong>${value}</strong><small>${sub}</small></div>`;
    const links = rows.map(r=>`<option value="${esc(r.id)}" ${a===r?'selected':''}>${esc(r.name)}</option>`).join('');
    const selector = `<select id="wkAgent" aria-label="切换收益轨迹"><option value="">参赛合计</option>${links}</select>`;
    return `<div class="wk-summary"><section class="wk-performance">
      <div class="wk-mast"><div>${selector}<span>周净盈亏 · 元</span></div>
        <div class="wk-equity">期初 ${cash(a.start)}　→　期末 ${cash(a.end)}</div></div>
      <div class="wk-return ${tone(a.pnl)}"><strong>${amount(a.pnl)}</strong><b>${rate(a.ret)}</b>
        <span>曲线为累计盈亏，图下为每日盈亏</span><small>累计盈亏 · 每日涨跌幅</small></div>
      ${plot(a)}</section>
      <section class="wk-focus">${focus(a)}</section></div>
      <section class="wk-stats">
      ${a.id ? stat('盈利天数',a.days.filter(d=>d.pnl>0).length+' / '+a.days.length,'按收盘权益变化')
          :stat('参赛个体',`<b class="up">${pos} 盈</b>　<b class="down">${neg} 亏</b>`,rows.length+' 个纳入合计 · '+(rows.length-pos-neg)+' 持平')}
      ${stat('最大回撤',pct(a.dd),'仅按日末权益计算')}
      ${stat('平仓胜率',pct(a.hit),a.closed ? `盈利 ${a.wins} / 清仓 ${a.closed} 轮`:'无平仓样本')}
      ${stat('成交成本 · 元',cash(a.fees),`${a.trades.toLocaleString('zh-CN')} 笔成交 · 已扣除`)}
      </section>`;
  }

  function board() {
    const heat = Math.max(1,...rows.flatMap(a=>a.days.map(d=>Math.abs(d.pnl))));
    const cells = a=>a.days.map(d=>{
      const alpha = .05+.25*Math.sqrt(Math.abs(d.pnl)/heat);
      const rgb = d.pnl>0 ? '255,91,110' : d.pnl<0 ? '34,197,139' : '148,163,184';
      return `<td class="wk-heat ${tone(d.pnl)}" style="--heat:rgba(${rgb},${alpha})">${note(a,d,amount(d.pnl))}</td>`;
    }).join('');
    const list = ranked(rows,sort).map((a,i)=>{
      const changed = a.days.some(d=>d.name && d.name!==a.name);
      return `<tr class="${a.id===chosen?'wk-current':''}">
        <th scope="row"><span>${String(i+1).padStart(2,'0')}</span>
          ${choose(a,esc(a.name))}${changed?'<sup title="本周个体名称发生变化"> *</sup>':''}</th>
        <td class="${tone(a.pnl)}"><b>${rate(a.ret)}</b></td><td>${money(a.pnl)}</td>
        ${cells(a)}<td>${pct(a.dd)}</td><td title="${a.wins} 胜 / ${a.closed} 轮">${pct(a.hit)}</td>
        <td>${a.closed}</td><td>${cash(a.fees)}</td></tr>`;
    }).join('');
    const options = [['ret','收益率'],['dd','最大回撤'],['hit','平仓胜率'],['fees','成交成本']];
    return `<div class="wk-board-top"><h2>个体周表现</h2><span>点击名称对比轨迹，点击每日盈亏查看笔记</span>
      <label>从高到低 <select id="wkSort">${options.map(([k,name])=>`<option value="${k}" ${sort===k?'selected':''}>${name}</option>`).join('')}</select></label></div>
      <div class="wk-table" tabindex="0" aria-label="各个体每日盈亏（元），可横向滚动"><table>
        <thead><tr><th scope="col">个体</th><th>周收益率</th><th>周净盈亏</th>
        ${report.days.map(d=>`<th>${dayLabel(d)}</th>`).join('')}
        <th>最大回撤</th><th>平仓胜率</th><th>轮次</th><th>成本</th></tr></thead>
        <tbody>${list}</tbody></table></div>
      <p>金额单位为元。颜色深浅表示当日盈亏绝对值。* 代表周内更名，按期末名称展示。胜率按本周清仓的完整轮次扣费后计算，— 表示暂无样本。</p>`;
  }
  function render() {
    const missing = report.agents.filter(a=>!rows.some(r=>r.id===a.id)).map(a=>esc(a.name));
    const warn = missing.length && (report.days.length || report.unavailable.length) ?
      `<div class="wk-warn">以下个体的日结尚未齐全，未计入本周合计和排名　${missing.join('、')} <button data-w-retry>重新读取</button></div>`:'';
    box.innerHTML = header()+warn+(total ?
      `<div id="wkOverview">${overview()}</div><section id="wkBoard">${board()}</section>` :
      '<p class="wk-empty">该周暂无完整日结，可切换其他周。</p>')+
      '<div class="wk-foot">贪心算法使用独立模拟账户，未计入上方统计。<a href="#/greedy">查看贪心算法累计收益与逐轮复盘 ↗</a></div>';
  }

  function show(id) {
    chosen = id;
    box.querySelector('#wkOverview').innerHTML = overview();
    box.querySelectorAll('tbody tr').forEach(tr =>
      tr.classList.toggle('wk-current',tr.querySelector('[data-w-id]')?.dataset.wId===id));
    box.querySelector('#wkAgent').focus({preventScroll:true});
    window.scrollTo({top:0,behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
  }

  async function reload() {
    if (box.hidden) return;
    request?.abort();
    const job = request = new AbortController();
    const timeout = setTimeout(()=>job.abort(),15000);
    box.innerHTML = '<p class="wk-empty" role="status">正在核对收盘权益和完整平仓记录…</p>';
    try {
      const res = await fetch('/api/weekly?week='+encodeURIComponent(query), {signal:job.signal,cache:'no-store'});
      if (!res.ok) throw Error();
      const data = await res.json();
      if (request!==job) return;
      prepare(data);
      render();
    } catch {
      if (request===job) box.innerHTML = '<div class="wk-empty" role="alert">未能读取周复盘。<button data-w-retry>重试</button> <a href="#/weekly">最近结算周</a></div>';
    } finally {
      clearTimeout(timeout);
      if (request===job) request = null;
    }
  }

  function route(active, week, agent) {
    request?.abort();
    request = null;
    box.hidden = !active;
    tab.classList.toggle('on',active);
    document.body.classList.toggle('wk-open',active);
    if (active) {
      chosen = agent || '';
      query = week==='latest' ? '' : week;
      reload();
    }
  }
  box.addEventListener('change',e=>{
    const {id,value} = e.target;
    if (id==='wkWeek') location.hash = path(value);
    if (id==='wkAgent') show(value);
    if (id==='wkSort') {
      sort = value;
      box.querySelector('#wkBoard').innerHTML = board();
      box.querySelector('#wkSort').focus({preventScroll:true});
    }
  });
  box.addEventListener('click',e=>{
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.wId!==undefined) show(b.dataset.wId);
    if (b.dataset.wStep) location.hash = path(b.dataset.wStep);
    if (b.hasAttribute('data-w-retry')) reload();
    if (b.hasAttribute('data-w-print')) window.print();
  });
  window.weeklyBook = {route,reload};
})();

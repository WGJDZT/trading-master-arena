/* 收盘复盘为按日期固定的只读视图。图表和流水归因不在轮询时展开。 */
(() => {
  'use strict';
  const $ = sel => document.querySelector(sel);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const format = new Intl.NumberFormat('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:2});
  const known = Number.isFinite;
  const pos = x => x > 0 ? 'up' : x < 0 ? 'down' : '';
  const money = (x, signed = false) => !known(x) ? '—' :
    (x < 0 ? '−' : signed && x > 0 ? '+' : '') + format.format(Math.abs(x) / 100);
  const delta = x => money(x, true);
  const rate = (x, total) => known(x) && total > 0 ? (100*x/total).toFixed(1) + '%' : '—';
  const diff = (a, b) => known(a) && known(b) ? a-b : null;
  const clean = v => String(v || '').replace(/　/g,' ').trim();
  const when = m => String(Math.floor(m/60)).padStart(2,'0') + ':' + String(m%60).padStart(2,'0');
  function card(r, a) {
    const name = a.name || r.agent_name, id = a.id || r.agent_id;
    const win = r.day_closed ? `完整平仓 ${r.day_wins} 胜 / ${r.day_closed} 轮 · ${rate(r.day_wins, r.day_closed)}` :
      r.day_closed === 0 ? '当日暂无完整平仓' : '暂无已核实的当日统计';
    const activity = known(r.day_fills) ? `成交 ${r.day_fills} 笔 · 成本 ${money(r.day_cost)} 元` : '';
    return `<button type="button" class="rv-card" data-k="review-${esc(id)}-${esc(r.day)}"
      data-review="${esc(id)}" data-review-day="${esc(r.day)}" data-review-name="${esc(name)}"
      aria-haspopup="dialog" aria-label="查看${esc(name)} ${esc(r.day)} 复盘报告">
      <span class="rv-line"><span><b>${esc(name)}</b> <time>${esc(r.day)}</time></span>
        <strong class="${pos(r.day_pnl)}">当日 ${delta(r.day_pnl)}</strong></span>
      <span class="rv-line"><span>${win}</span><span>${activity}</span></span>
      <span class="rv-line rv-secondary"><span>累计 ${delta(r.pnl)} 元</span><b>查看复盘报告 →</b></span>
    </button>`;
  }

  function story(r) {
    const c = r.closed || {}, h = r.heartbeats || {}, n = c.count;
    if (!r.verified || r.attribution === 'unknown')
      return ['记录不足，部分结果无法核实', '下方仅展示能从该复盘日核实的数据。', ''];
    if (r.attribution === 'quiet') {
      const held = r.positions > 0;
      let text = held ? `收盘持有 ${r.positions} 只标的，现金 ${money(r.cash)} 元。今日没有买卖，权益变化来自原有持仓。` :
        '全天没有买卖，收盘空仓。';
      if (h.budget) text += ` 盘中有 ${h.budget} 条心跳记录了预算不足一手。`;
      else if (h.waiting) text += ` 盘中 ${h.count} 条心跳中，${h.waiting} 条记录了没有多头信号。`;
      else if (h.count) text += ` 盘中共有 ${h.count} 条心跳，其中 ${h.observing} 条为观望。`;
      return [held ? '持仓过夜，今日没有新增成交' : '全天空仓，暂无成交',
        text, h.budget ? '同一信号可能在多条心跳中出现。买入意向不计作成交，胜率只统计已清仓的交易。' :
          '当天没有完整平仓样本，胜率留空。'];
    }
    if (r.attribution === 'flat') {
      const gross = r.pnl + r.cost, count = r.rep?.count;
      const title = gross > 0 && r.pnl <= 0 ? '价差收益被交易成本抵消' :
        gross < 0 ? '价差亏损与交易成本共同拖累收益' :
        r.pnl > 0 ? '扣除交易成本后，日内交易盈利' : '当日交易全部结束，收盘空仓';
      const lead = `${n} 轮完整交易中有 ${c.wins} 轮净盈利。买卖价差合计 ${delta(gross)} 元，扣除 ${money(r.cost)} 元成本后净盈亏 ${delta(r.pnl)} 元。`;
      const hint = count ? `其中 ${count} 轮是在同一标的当天清仓后再次开仓，净盈亏 ${delta(r.rep.net)} 元，已计入当日结果。` : '';
      return [title, lead, hint];
    }
    if (r.attribution === 'rotation') {
      const sold = r.realized-r.prior;
      const symbol = n === 1 ? clean(r.symbols?.[0]?.name) || '原持仓' : '原持仓';
      const title = r.pnl > 0 && n === 1 && c.net < 0 ? '当天盈利，唯一一轮完整平仓却亏了' :
        sold < 0 && r.unreal > 0 ? (r.pnl >= 0 ? '新仓浮盈覆盖了旧仓当日损失' : '新仓浮盈抵消了部分旧仓损失') :
        sold > 0 && r.unreal < 0 ? '旧仓卖出带来收益，新仓收盘浮亏' :
        sold < 0 && r.unreal < 0 ? '旧仓和新仓均出现亏损' :
        sold > 0 && r.unreal > 0 ? '旧仓卖出和新仓浮盈共同贡献收益' : '原持仓已全部卖出';
      const lead = `${symbol}上个交易日收盘浮动盈亏为 ${delta(r.prior)} 元。从买入到清仓净盈亏 ${delta(c.net)} 元，按上次收盘计算，今天贡献 ${delta(sold)} 元。` +
        (r.positions ? ` 今日新开并持有的 ${r.positions} 只标的净浮盈亏为 ${delta(r.unreal)} 元。` : '');
      const note = r.id === 'trend' && r.single_day === 0 ?
        '今天没有同一标的的日内完整买卖往返，换仓收益应与做 T 收益分开看。' :
        r.reason ? '卖出依据为“' + clean(r.reason) + '”。完整平仓盈亏包含此前交易日的价格变化。' :
        '整轮盈亏从建仓算起，和原持仓今日贡献的起点不同。';
      return [title,lead,note];
    }
    const hint = r.rep?.count ? `当天清仓后重新开仓并再次平仓 ${r.rep.count} 轮，整轮净盈亏 ${delta(r.rep.net)} 元。` :
      '有分批卖出或跨日仓位时，完整平仓金额和当日卖出实现的金额可能不同。';
    return ['卖出与在仓盈亏分别计算',
      `按原建仓成本计算，当日卖出实现 ${delta(r.realized)} 元。持仓浮动盈亏从 ${delta(r.prior)} 元变为 ${delta(r.unreal)} 元，变化 ${delta(r.change)} 元。`, hint];
  }
  const pair = (k, v, cls = '') => `<div class="rv-pair"><span>${esc(k)}</span><b class="${cls}">${esc(v)}</b></div>`;
  const amount = (k,v) => pair(k,delta(v),pos(v));
  const kpi = (k,v) => `<div><small>${esc(k)}</small><strong>${esc(v)}</strong></div>`;
  function attribution(r) {
    if (!r.verified) return pair('归因','暂无法核实');
    switch (r.attribution) {
      case 'rotation': return amount('原持仓今日贡献',r.realized-r.prior)+amount('新仓净浮盈亏',r.unreal);
      case 'quiet': return pair('当天成交','0 笔')+amount('原持仓市值变化',r.pnl);
      case 'flat': return amount('买卖价差',r.pnl+r.cost)+amount('扣除当日成本',-r.cost);
      case 'mixed': return amount('卖出实现盈亏',r.realized)+amount('浮动盈亏变化',r.change);
      default: return pair('归因','暂无法拆分');
    }
  }

  function chart(r) {
    const pts = (r.curve || []).filter(([m,x]) => m>=540 && m<=900 && known(x));
    if (!pts.length || !known(r.prev)) return '<p class="rv-muted">缺少当日分钟数据或上日收盘权益，无法绘制曲线。</p>';
    const vs = pts.map(p => p[1]-r.prev);
    const high = Math.max(...vs), low = Math.min(...vs);
    const top = Math.max(high,0), bottom = Math.min(low,0);
    const y = v => top === bottom ? 64 : +(118 - (v-bottom)/(top-bottom)*108).toFixed(1);
    const x = m => (m-540)*2;
    const line = pts.map(([m],i) => (i && pts[i-1][0]===m-1 ? 'L' : 'M') + x(m)+' '+y(vs[i])).join(' ');
    const dots = pts.map(([m],i)=> (!i || pts[i-1][0]!==m-1) && pts[i+1]?.[0]!==m+1
      ? `<circle cx="${x(m)}" cy="${y(vs[i])}" r="3" fill="currentColor"/>` : '').join('');
    const point = (label, v) => `${label} <b class="${pos(v)}">${delta(v)}</b>　${when(pts[vs.indexOf(v)][0])}`;
    return `<div class="rv-plot">
      <svg aria-label="当日分钟权益相对上日收盘的盈亏走势" role="img" viewBox="0 0 720 128" preserveAspectRatio="none" class="${pos(r.pnl)}">
        <rect x="300" width="180" height="128" fill="#94a3b8" opacity=".06"/>
        <path d="M0 ${y(0)}H720" stroke="#8298b3" stroke-dasharray="4 5" fill="none"/>
        <path d="${line}" stroke="currentColor" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke" fill="none"/>${dots}
      </svg></div>
      <div class="rv-axis"><span>09:00</span><span>11:00</span><span>13:00</span><span>15:00</span></div>
      <div class="rv-extrema"><span>${point('最高',high)}</span><span>${point('最低',low)}</span></div>
      <p class="rv-muted">${pts.length} 个分钟点，缺失处断开。虚线为上日收盘权益，阴影为午休。日内回撤以上日收盘及当日分钟权益的历史高点计算。</p>`;
  }

  function breakdown(title, rows, reasons = false) {
    if (!rows?.length) return '';
    const total = rows.reduce((sum,r) => sum+r.net,0);
    return `<details class="rv-box" ${reasons || rows.length<=5 ? 'open' : ''}>
      <summary>${esc(title)} <span>${rows.length} ${reasons?'类':'个标的'} · 合计 ${delta(total)} 元</span></summary>
      <div class="rv-scroll"><table>
      <thead><tr><th>${reasons?'出场原因':'标的'}</th><th>胜 / 轮</th><th>毛盈亏</th><th>双边成本</th><th>净盈亏</th></tr></thead>
      <tbody>${[...rows].sort((a,b) => a.net-b.net).map(t => `<tr>
        <td>${esc(reasons ? t.reason : t.name)} ${reasons ? '' : `<small>${esc(t.code)}</small>`}</td>
        <td>${t.wins} / ${t.count}</td><td>${delta(t.gross)}</td><td>${money(diff(t.gross,t.net))}</td>
        <td class="${pos(t.net)}">${delta(t.net)}</td></tr>`).join('')}</tbody></table></div>
      <p class="rv-muted">以清仓日归组，按净盈亏从低到高排列。整轮金额含跨日交易的双边成本。</p>
    </details>`;
  }


  // 目标命中以收盘复盘为准。总览只请求一份摘要，按日更新，不阻塞账本首屏。
  let goals = {}, expires = 0, loading = false, retryAfter = 0;
  function fraction(g) {
    return g.eligible ? `${rate(g.hits,g.eligible)}（${g.hits}/${g.eligible}）` :
      !g.total ? '暂无样本' : g.pending ? '待观察' : '待核实';
  }
  function counts(g, unit) {
    const words = [`${unit} ${g.total} 次`,`已核实 ${g.eligible} 次`];
    if (g.pending) words.push(`待观察 ${g.pending} 次`);
    if (g.missing) words.push(`缺数据 ${g.missing} 次`);
    return words.join(' · ');
  }
  function summary(g, full, reviewed) {
    if (!g) return reviewed ? (loading ? '正在核实策略成功率…' : '策略成功率暂不可用') : '策略成功率 · 待首次复盘';
    const label = `截至 ${esc(g.day)} · ${esc(counts(g,g.unit))}`;
    const tip = label + ' · ' + esc(g.formula);
    return `<div class="rv-line" title="${tip}"><span>策略成功率 · ${esc(g.title)}</span>
        <b>${fraction(g)}</b></div>` +
      (full ? `<div>${label}</div><div>${esc(g.formula)}</div>` :
        `<small>截至 ${esc(g.day.slice(5))}${g.pending?' · 待观察 '+g.pending:''}${g.missing?' · 缺数据 '+g.missing:''}</small>`);
  }
  async function refreshGoals() {
    if (loading || retryAfter > Date.now() || document.hidden) return;
    loading = true;
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(),12000);
    try {
      const res = await fetch('/api/strategy-goals',{signal:ctrl.signal,cache:'no-store'});
      if (!res.ok) throw Error();
      const data = await res.json();
      goals = data.goals || {};
      expires = Date.now() + (Object.values(goals).some(g=>g.missing) ? 60000 : 900000);
    } catch {
      expires = 0;
    } finally {
      clearTimeout(timer);
      loading = false;
      retryAfter = Date.now()+15000;
      for (const el of document.querySelectorAll('[data-goal-agent]')) {
        const {goalAgent, goalDay, goalFull} = el.dataset;
        el.innerHTML = summary(goals[goalAgent],goalFull==='1',goalDay);
      }
    }
  }
  function badge(a, full = false) {
    const date = a.reviews?.[0]?.day || a.reviews_full?.[0]?.day || '';
    const g = goals[a.id];
    if (date && (expires < Date.now() || !g || g.day < date)) refreshGoals();
    return `<div class="rv-goal${full?' rv-goal-full':''}" data-goal-agent="${esc(a.id)}" data-goal-day="${esc(date)}"
       data-goal-full="${full?'1':'0'}">${summary(g,full,date)}</div>`;
  }
  function goalReport(g) {
    if (!g) return '';
    const day = g.today;
    const group = g.unit === '高抛' ? '高抛' : '开仓';
    return `<article class="rv-box rv-target">
      <div class="rv-line"><h3>策略成功率 · ${esc(g.title)}</h3><strong>累计 ${fraction(g)}</strong></div>
      <p>${esc(g.formula)}</p>
      <div class="rv-line"><b>当日${group}　${fraction(day)}</b><span>${esc(counts(day,g.unit))}</span></div>
      <p class="rv-muted">截至 ${esc(g.day)} 累计${esc(counts(g,g.unit))}。只统计已到期且可核实的样本。${group==='开仓'?'空仓转为持有算一次开仓，同一轮加仓不重复计数。':''}</p>
      ${g.samples?.length ? `<details class="rv-evidence"><summary>逐笔核对当日${group}（${g.samples.length}）</summary>
        <div class="rv-scroll"><table><thead><tr><th>标的</th><th>结果</th><th>判定依据</th></tr></thead>
        <tbody>${g.samples.map(s=>`<tr><td>${esc(s.name)} <small>${esc(s.code)}</small></td>
          <td>${s.hit===true?'命中':s.hit===false?'未命中':s.pending?'待观察':'缺数据'}</td><td>${esc(s.note)}</td></tr>`).join('')}</tbody></table></div></details>` : ''}
      </article>`;
  }

  const holdPct = v => known(v) ? (v>0?'+':'') + v.toFixed(2)+'%' : '—';
  function holdTable(label, columns, rows) {
    return `<div class="rv-scroll rv-hold-scroll" role="region" aria-label="${esc(label)}" tabindex="0">
      <table><thead><tr>${columns.map(s=>`<th scope="col">${esc(s)}</th>`).join('')}</tr></thead>
      <tbody>${rows.join('')}</tbody></table></div>`;
  }
  function holdGroups(title, groups) {
    return holdTable(title, [title,'胜 / 轮','胜率','净盈亏（元）','平均净收益率'], groups.map(g=>
      `<tr><td>${esc(g.label)}</td><td>${g.wins} / ${g.count}</td><td>${rate(g.wins,g.count)}</td>
        <td class="${pos(g.net)}">${delta(g.net)}</td><td class="${pos(g.mean_pct)}">${holdPct(g.mean_pct)}</td></tr>`));
  }
  function holdPaths(items, open, h) {
    if (!items.length) return '';
    const title = open ? '收盘持仓与股龄' : '当日清仓轮次';
    const coverage = items.filter(p=>p.points>0).length;
    const labels = ['标的',open?'开仓日':'开仓 → 清仓','持有时长','最大浮盈','最大浮亏','分钟点'];
    const rows = items.map(p=>{
      const start = known(p.start_minute) ? ' '+when(p.start_minute) : '';
      const end = known(p.end_minute) ? ' → '+when(p.end_minute) : '';
      const period = open ? esc(p.entry) : esc(p.entry.slice(5))+start+end;
      const age = h.intraday && known(p.minutes) ? p.minutes+' 分钟' : p.days+' 日';
      const info = !known(p.expected) ? '缺时刻' : !p.expected ? '无完整分钟' :
        !p.points ? '缺数据' : p.points+' / '+p.expected;
      return `<tr><td>${esc(p.name)} <small>${esc(p.code)}</small></td>
        <td>${period}</td><td>${age}</td>
        <td class="${pos(p.high)}">${delta(p.high)}</td><td class="${pos(p.low)}">${delta(p.low)}</td>
        <td>${info}</td></tr>`;
    });
    return `<details class="rv-hold-more" ${open ? 'open' : ''}><summary>${title}
      <span>有分时记录 ${coverage} / ${items.length} ${open?'只':'轮'}</span></summary>
      ${holdTable(title, labels, rows)}
      ${!open && h.today_count>items.length?`<p>当日共 ${h.today_count} 轮，列出最近 ${items.length} 轮。</p>`:''}
      <p class="rv-muted">浮盈亏按当时剩余股数和含买费的剩余成本计算，单位为元。跳过发生成交的分钟，点数为实测 / 可观察。仅显示已采样范围内的极值，缺价不补。</p>
    </details>`;
  }
  function holdFollow(h) {
    if (!h.follow_count) return '';
    const hasTimed = h.after_timed.some(t=>t.count+t.pending+t.missing>0);
    const stats = (rows, label) => rows.map(t=>`<tr>
      <td>${label} · 后 ${t.offset} 日</td><td class="${pos(t.mean_pct)}">${holdPct(t.mean_pct)}</td>
      <td>${t.count?t.up+' / '+t.count:'—'}</td><td>${t.pending}</td><td>${t.missing}</td></tr>`);
    const lines = stats(h.after, '全部').concat(hasTimed ? stats(h.after_timed,'时间退出') : []);
    return `<details class="rv-hold-more" open><summary>卖出后的价格走势
      <span>近 ${h.follow_days} 个交易日清仓 ${h.follow_total} 轮</span></summary>
      ${holdTable('卖出后涨跌幅',['清仓样本','平均涨跌幅','上涨 / 有效','待观察','缺数据'],lines)}
      <p class="rv-muted">按最后一笔卖价对比第 1、3、5 个交易日的 15:00 分时价，等权计算。只看到本篇复盘日，未到期的列为待观察。价格变化不计入实际盈亏。${h.follow_total>h.follow_count?'仅取最近 '+h.follow_count+' 轮。':''}</p>
    </details>`;
  }
  function holding(h, day) {
    if (!h) return '';
    const age = known(h.avg_days) ? h.avg_days+' 个交易日' : '暂无完整平仓';
    const minutes = h.intraday && known(h.avg_minutes) ? ` · ${h.avg_minutes} 交易分钟` : '';
    const b = h.best;
    const narrow = h.groups.some(g=>g.count<5);
    const lead = b ? `按每轮净收益率比较，样本中「${esc(b.label)}」最高，平均 ${holdPct(b.mean_pct)}，共 ${b.count} 轮。` :
      h.groups.length<2 ? '尚无两个可比较的持仓区间。' : '目前尚无单独领先的持仓区间。';
    return `<article class="rv-box rv-holding">
      <div class="rv-line"><h3>持仓周期</h3><span class="rv-caption">截至 ${esc(day)} · 已清仓 ${h.count} 轮</span></div>
      <p>${h.count?'平均持有 ':''}<strong>${age}${minutes}</strong>。首日计 0 日，按实际日结日累计。${h.intraday?'交易分钟扣除午休和休市时间。':''}${h.intraday && h.measured<h.count?'有 '+(h.count-h.measured)+' 轮缺成交时刻，未计入平均分钟数。':''}</p>
      ${h.groups.length ? holdGroups('持有时长',h.groups)+`
        <p class="rv-muted">净盈亏已扣双边费用。每轮净收益率按净盈亏除以该轮买入成交额计算，再对各轮取平均。</p>
        <div class="rv-call">${lead}${narrow?'部分区间不足 5 轮，样本较少。':''}不同区间的标的和退出原因不同，无法据此判定延长持有就能改善收益。</div>` : ''}
      ${holdPaths(h.open,true,h)}${holdPaths(h.closed,false,h)}
      ${h.timed.length?`<details class="rv-hold-more" open><summary>时间退出表现 <span>累计完整平仓中的一部分</span></summary>
        ${holdGroups('退出原因',h.timed)}</details>`:''}
      ${h.ambiguous?`<p class="rv-muted">旧版打板有 ${h.ambiguous} 轮未区分到期与止损，未计入时间退出。</p>`:''}
      ${holdFollow(h)}
      ${h.limited?'<p class="rv-muted">本次分时读取已达上限，未覆盖的价格按缺数据处理。</p>':''}
    </article>`;
  }

  function report(r) {
    const c = r.closed || {};
    const [title,lead,hint] = story(r);
    const dayRate = r.prev>0 && known(r.pnl) ? (r.pnl>0?'+':'')+(100*r.pnl/r.prev).toFixed(2)+'%' : '';
    const activity = known(r.buy) && known(r.sell) ? `${r.buy} 买 / ${r.sell} 卖` : '未核实';
    const result = !known(c.count) ? '未核实' : c.count ? `${c.wins} 胜 / ${c.count} 轮` : '暂无样本';
    const cost = known(r.cost) ? `当日成本 ${money(r.cost)} 元已计入。佣金 ${money(r.fee)} 元，印花税 ${money(r.stamp)} 元，模拟冲击 ${money(r.impact)} 元。` : '本日费用未能核实。';
    const hold = known(r.positions) ? r.positions+' 只' : '—';
    const messages = r.heartbeats?.messages || [];
    const dayWin = rate(c.wins,c.count);
    return `<article class="rv-box rv-hero">
        <div class="rv-line"><h2>${esc(r.name)}</h2><span class="rv-caption">${esc(r.day)}　收盘复盘 · 元</span></div>
        <div class="rv-result ${pos(r.pnl)}">${delta(r.pnl)} <span>${dayRate}</span><small>当日权益变动</small></div>
        <div class="rv-metrics">${kpi('上日收盘',money(r.prev))}${kpi('今日收盘',money(r.end))}${kpi('当日平仓胜率',dayWin)}${kpi('收盘持仓',hold)}</div>
      </article>
      ${r.warnings?.length ? `<p class="rv-warn">${r.warnings.map(esc).join('　')}</p>` : ''}
      <article class="rv-box"><h2>${esc(title)}</h2><p>${esc(lead)}</p>
        ${hint ? `<div class="rv-call">${esc(hint)}</div>` : ''}
        ${messages.length && !r.buy && !r.sell ? `<details class="rv-evidence"><summary>查看盘中心跳记录</summary>${messages.map(x => `<p>${esc(x)}</p>`).join('')}</details>` : ''}
      </article>
      ${r.verified ? goalReport(r.goal) : ''}
      <div class="rv-columns">
        <article class="rv-box"><h3>今天的盈亏从哪里来</h3>
          ${attribution(r)}${amount('权益净变动',r.pnl)}<p class="rv-muted">${cost}</p>
        </article>
        <article class="rv-box"><h3>交易结果</h3>${pair('成交流水',activity)}${pair('完整平仓',result)}
          ${amount('整轮净盈亏',c.count?c.net:null)}
          <p class="rv-muted">累计盈亏 ${delta(r.acc)} 元。${r.n ? `累计胜率 ${rate(r.wn,r.n)}（${r.wn} / ${r.n}）。` : known(r.n) ? '累计暂无完整平仓。' : '累计胜率未核实。'}</p>
        </article>
      </div>
      <article class="rv-box"><div class="rv-line"><h3>当日盈亏走势</h3>
        <span>日内最大回撤 ${known(r.dd)?r.dd.toFixed(2)+'%':'—'}</span></div>${chart(r)}</article>
      ${r.verified ? holding(r.holding,r.day) : ''}
      ${r.verified && c.count>1 ? breakdown('按出场原因复盘',r.reason_groups,true) : ''}
      ${r.verified ? breakdown('完整平仓明细',r.symbols) : ''}
      <details class="rv-box"><summary>收盘持仓与当日调参记录</summary>
        <p>持仓市值 ${money(r.mark)} 元，现金 ${money(r.cash)} 元。</p>
        <p>${esc(r.held?.join('、') || (r.positions===0 ? '收盘空仓' : '持仓明细未核实'))}</p>
        <p>调参记录　${esc(r.rule || '未记录')}</p>
      </details>
      ${r.report ? `<details class="rv-box"><summary>查看复盘全文</summary><pre>${esc(r.report)}</pre></details>` : ''}
      <p class="rv-muted rv-foot">胜率以从建仓到清仓的完整交易为样本，扣除双边费用后为正计一胜。历史报告取自当日结算记录，未调用策略或重新调参。</p>`;
  }

  const dialog = $('#rvDialog'), body = $('#rvBody'), aside = $('#rvAside'), days = $('#rvDay');
  let index = [], id = '', day = '', name = '';
  const requests = {};
  const active = () => !!dialog?.open;
  function cancel(key) {
    requests[key]?.abort();
    delete requests[key];
  }
  async function read(key, url, show, fail) {
    cancel(key);
    const ctrl = requests[key] = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 12000);
    try {
      const res = await fetch(url, {signal:ctrl.signal, cache:'no-store'});
      if (!res.ok) throw Error(res.status);
      const data = await res.json();
      if (active() && requests[key] === ctrl) show(data);
    } catch (error) {
      if (active() && requests[key] === ctrl) fail(error.message);
    } finally {
      clearTimeout(timer);
      if (requests[key] === ctrl) delete requests[key];
    }
  }
  function focusAgent() {
    for (const btn of aside.querySelectorAll('[data-rv-id]')) {
      const selected = id === btn.dataset.rvId;
      btn.setAttribute('aria-pressed',String(selected));
      if (selected) btn.scrollIntoView({block:'nearest', inline:'nearest'});
    }
  }
  function list() {
    const rows = index.map(a => {
      const entry = a.days.find(d => d[0] === day);
      return {...a, name:a.names?.[day] || a.name, available:!!entry, value:entry?.[1]};
    }).sort((a,b) => (b.value ?? -Infinity) - (a.value ?? -Infinity));
    const settled = rows.filter(a => known(a.value));
    const sum = settled.reduce((s,a) => s+a.value,0);
    const count = settled.length;
    const partial = count !== rows.length;
    aside.innerHTML = `<div class="rv-overall"><small>${partial?'已核实 ':'全部 '}${count} / ${rows.length} 个体 · 当日合计</small>
      <strong class="${pos(sum)}">${count?delta(sum):'—'} 元</strong></div>` +
      rows.map(a => `<button type="button" data-rv-id="${esc(a.id)}" ${a.available?'':'disabled'}>
      <span>${esc(a.name)}</span><b class="${pos(a.value)}">${a.unavailable?'读取失败':a.available?delta(a.value):'未复盘'}</b></button>`).join('') +
      (rows.some(a=>a.unavailable) ? '<button type="button" data-rv-index>重试读取目录</button>' : '');
    focusAgent();
  }
  function loadIndex() {
    aside.innerHTML = '<div class="rv-muted">正在读取复盘目录…</div>';
    days.disabled = true;
    days.innerHTML = `<option>${esc(day)}</option>`;
    read('index','/api/review-index', data => {
      index = data.agents;
      const allDays = [...new Set([day,...index.flatMap(a => a.days.map(d => d[0]))])].sort().reverse();
      days.innerHTML = allDays.map(d => `<option ${d===day?'selected':''}>${esc(d)}</option>`).join('');
      days.disabled = allDays.length < 2;
      list();
    }, () => { aside.innerHTML = '<button type="button" data-rv-index>目录暂不可用，点击重试</button>'; });
  }
  function detail() {
    const url = '/api/review-detail?' + new URLSearchParams({agent:id,day});
    body.scrollTop = 0;
    body.innerHTML = `<p class="rv-muted">正在读取 ${esc(name)} · ${esc(day)} 的复盘…</p>`;
    read('detail', url, data => {
      if (data.id !== id || data.day !== day) throw Error('mismatch');
      body.innerHTML = report(data);
    }, status => {
      body.innerHTML = `<article class="rv-box"><h3>${esc(name)}　${esc(day)}</h3>
        <p>${status==='404'?'这一天还没有复盘记录。':'暂时无法读取本篇复盘。'}</p>
        <button type="button" data-rv-retry>重新读取</button></article>`;
    });
  }
  function open(agent, date, agentName) {
    id = agent; day = date; name = agentName; index = [];
    if (!active()) dialog.showModal();
    loadIndex();
    detail();
  }
  function clear() {
    if (active()) return;
    cancel('index');
    cancel('detail');
    index = [];
    body.replaceChildren();
    aside.replaceChildren();
  }
  function close() {
    if (active()) { dialog.close(); clear(); }
  }
  window.reviewBook = {card,close,active,badge};
  if (!dialog) return;
  document.addEventListener('click', e => {
    const item = e.target.closest?.('[data-review]');
    if (item) open(item.dataset.review,item.dataset.reviewDay,item.dataset.reviewName);
  });
  $('#rvClose').addEventListener('click', close);
  dialog.addEventListener('close', clear);
  body.addEventListener('click', e => { if (e.target.closest?.('[data-rv-retry]')) detail(); });
  days.addEventListener('change', () => {
    const matches = index.filter(a => a.days.some(d => d[0]===days.value));
    const a = matches.find(a=>a.id===id) || matches[0];
    if (!a) return;
    day = days.value; id = a.id; name = a.name;
    list();
    detail();
  });
  aside.addEventListener('click', e => {
    if (e.target.closest?.('[data-rv-index]')) { loadIndex(); return; }
    const item = e.target.closest?.('[data-rv-id]');
    if (!item || item.disabled || item.dataset.rvId===id) return;
    const a = index.find(row=>row.id===item.dataset.rvId);
    if (!a) return;
    id = a.id; name = a.name;
    focusAgent();
    detail();
  });
})();

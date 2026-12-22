/* 只读资金图和成交分析。没有交易操作、信号过滤或调参接口。 */
(() => {
  'use strict';
  const $ = sel => document.querySelector(sel);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const currency = new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
  const cash = n => currency.format(n/100);
  const pct = x => (x>0?'+':'') + x.toFixed(2) + '%';
  const hh = m => [Math.floor(m/60),m%60].map(x=>String(x).padStart(2,'0')).join(':');
  const cn = () => new Date(Date.now()+28800000).toISOString();
  const isoMonth = () => cn().slice(0,7);
  const state = () => ({mode:'day', id:'', month:'', key:'', active:-1});
  const main = state(), detail = state();
  function cancel() {
    for (const s of [main, detail]) {
      s.req?.abort(); s.req = null; s.key = '';
    }
  }
  function resume(overview) {
    const s = overview ? main : detail;
    if (s.mode === 'month' && !s.req && (!s.key || (s.auto && s.month !== isoMonth())) &&
        s.el?.isConnected && !document.hidden) s.redraw();
  }
  function monthPlot(plot, rows, selected) {
    if (!rows.length) {
      plot.innerHTML = '<p class="fund-empty">所选月份没有交易日资金记录</p>';
      return;
    }
    const font = Math.max(13, Math.round(parseFloat(getComputedStyle(plot).fontSize)*.88));
    const W = Math.max(plot.clientWidth,230), H = Math.round(Math.min(340,Math.max(200,W*.37)));
    const L = 4.9*font, R = W-12, T = 13, B = H-2.1*font;
    let lo = Math.min(...rows.map(r=>r.low)), hi = Math.max(...rows.map(r=>r.high));
    const pad = Math.max(20000,(hi-lo)*.11);
    lo -= pad; hi += pad;
    const step = (R-L)/rows.length, w = Math.max(2,Math.min(35,step*.57));
    const x = i=>L+(i+.5)*step, y = v=>T+(hi-v)*(B-T)/(hi-lo);
    let grid='', candles='', prev=-Infinity;
    const labelStep = Math.max(1, Math.ceil(3.8*font/step));
    for(let j=0;j<=4;j++) {
      const price = hi-(hi-lo)*j/4, Y = y(price);
      grid += `<path d="M${L} ${Y}H${R}" stroke="#30405a" stroke-dasharray="4 5"/>
        <text x="${L-6}" y="${Y+4}" text-anchor="end">${(price/1e6).toFixed(3)}万</text>`;
    }
    rows.forEach((r,i)=>{
      const X=x(i), color=r.open===r.close?'#adc2de':r.close>r.open?'#ff6375':'#32d69a';
      const partial=r.count<361;
      if (i%labelStep===0 && X-prev>3*font) {
        grid+=`<text x="${Math.min(X,R-font*1.15)}" y="${H-7}" text-anchor="middle">${r.day.slice(5)}</text>`;
        prev=X;
      }
      candles += r.count===1 ? `<circle cx="${X}" cy="${y(r.close)}" r="3.5" fill="#a3b6cf"/>` :
        `<g stroke="${color}" stroke-width="1.5">
          <path d="M${X} ${y(r.high)}V${y(r.low)}"/>
          <rect x="${X-w/2}" width="${w}" y="${Math.min(y(r.open),y(r.close))}" height="${Math.max(1.5,Math.abs(y(r.open)-y(r.close)))}"
          fill="${r.close>r.open?'#161d31':color}" rx="1.5"/></g>`;
      if(partial) candles+=`<circle cx="${X}" cy="${B+6}" r="2.3" fill="#f9bf58"/>`;
    });
    plot.innerHTML = `<div class="fund-ohlc" aria-live="polite"></div>
      <svg viewBox="0 0 ${W} ${H}" role="img" tabindex="0" aria-label="月度日 K，左右键选择交易日"
        style="display:block;width:100%;font:${font}px var(--mono);fill:#afc2dc">
        ${grid}<rect class="fund-focus" y="${T}" height="${B-T}" width="${w+5}" fill="#61cbff" opacity=".09"/>
        ${candles}</svg><div class="fund-foot">每日取首末采样作开收，区间极值作高低。红涨绿跌${rows.some(r=>r.count<361)?' · <i>●</i> 采样未满 361 分钟':''}</div>`;
    const svg=plot.querySelector('svg'), info=plot.querySelector('.fund-ohlc');
    let shown;
    function choose(index) {
      const i=selected.active=Math.max(0,Math.min(rows.length-1,index)), r=rows[i];
      if (i === shown) return;
      shown = i;
      svg.querySelector('rect.fund-focus').setAttribute('x',x(i)-(w+5)/2);
      info.innerHTML = `<strong>${r.day}</strong>` + (r.count===1? `<span>仅 ${hh(r.last)} 一条记录 · ¥ ${cash(r.close)}</span>` :
        [['开',r.open],['高',r.high],['低',r.low],['收',r.close]].map(([k,v])=>`<span>${k} <b>${cash(v)}</b></span>`).join('')
        +`<span>${hh(r.first)}–${hh(r.last)} · ${r.count} 点</span>`);
    }
    function pick(e) {
      const rect=svg.getBoundingClientRect();
      choose(Math.floor(((e.clientX-rect.left)*W/rect.width-L)/step));
    }
    svg.onpointermove=pick; svg.onpointerdown=pick;
    svg.onkeydown=e=>{
      if(!['ArrowLeft','ArrowRight'].includes(e.key)) return;
      e.preventDefault(); e.stopPropagation(); choose(selected.active+(e.key==='ArrowLeft'?-1:1));
    };
    choose(selected.active<0?rows.length-1:selected.active);
  }
  function funds(el, dayPlot, agents, overview, redraw) {
    if (!el || !dayPlot || !agents.length) return false;
    const s=overview?main:detail;
    s.redraw=redraw;
    if (!s.month || s.auto) {s.month=isoMonth(); s.auto=true;}
    if (!agents.some(a=>a.id===s.id)) {s.id=agents[0].id; s.active=-1;}
    const identities=JSON.stringify(agents.map(a=>[a.id,a.name]));
    if (s.el!==el || identities!==s.identities) {
      s.el=el; s.identities=identities; s.key=''; s.visibleMode='';
      el.innerHTML=`<div class="fund-nav" data-fund>
        <div class="tabs"><button data-mode="day">当日资金线</button><button data-mode="month">月度日 K</button></div>
        <div class="fund-options">${overview?`<select aria-label="月度资金个体">${agents.map(a=>`<option value="${esc(a.id)}">${esc(a.name)}</option>`).join('')}</select>`:''}
        <input aria-label="资金月份" type="month"></div></div><div class="fund-plot" data-fund></div>`;
      el.onclick=e=>{
        const mode=e.target.closest('[data-mode]')?.dataset.mode;
        if (!mode && !e.target.closest('[data-reload]')) return;
        if(mode) s.mode=mode;
        s.key=''; s.active=-1;
        refreshFund();
        if(mode==='day')s.redraw();
      };
      el.onchange=e=>{
        if(e.target.tagName==='SELECT') s.id=e.target.value;
        if(e.target.type==='month') {s.month=e.target.value||isoMonth(); s.auto=false;}
        s.key=''; s.active=-1; refreshFund();
      };
    }
    s.agents=agents;
    function refreshFund() {
      const monthly=s.mode==='month', controls=el.querySelector('.fund-options');
      const plot=el.querySelector('.fund-plot');
      if(s.visibleMode!==s.mode) {
        dayPlot.hidden=monthly; controls.hidden=!monthly; plot.hidden=!monthly;
        if(overview) $('#legend').hidden=monthly;
        for (const b of el.querySelectorAll('[data-mode]')) {
          const on=b.dataset.mode===s.mode;
          b.classList.toggle('on',on); b.setAttribute('aria-pressed',String(on));
        }
        s.visibleMode=s.mode;
      }
      if(!monthly) {
        s.req?.abort(); s.req=null; s.key='';
        return;
      }
      const inp=controls.querySelector('input');
      inp.max=isoMonth(); if(inp.value!==s.month) inp.value=s.month;
      if(overview) controls.querySelector('select').value=s.id;
      const a=s.agents.find(v=>v.id===s.id);
      if(document.hidden) {s.key='';return;}
      const key=JSON.stringify([s.id,s.month,s.month===isoMonth()?[cn().slice(0,10),a?.curve]:null]);
      const layout=plot.clientWidth+'|'+getComputedStyle(plot).fontSize;
      if(key===s.key) {
        if(s.rows && s.layout!==layout) {s.layout=layout;monthPlot(plot,s.rows,s);}
        return;
      }
      const changed=s.context!==s.id+s.month || s.plot!==plot || !s.rows;
      if(changed) {s.rows=null; s.active=-1; plot.innerHTML='<p class="fund-empty">正在读取当月资金记录…</p>';}
      s.key=key; s.plot=plot; s.context=s.id+s.month;
      s.req?.abort();
      const req=s.req=new AbortController(), timer=setTimeout(()=>req.abort(),15000);
      fetch('/api/equity-month?'+new URLSearchParams({agent:s.id,month:s.month}), {signal:req.signal,cache:'no-store'})
        .then(r=>{if(!r.ok)throw Error();return r.json();})
        .then(r=>{
          if(req!==s.req || !plot.isConnected) return;
          if(r.id!==s.id||r.month!==s.month||!Array.isArray(r.bars)) throw Error();
          const size=plot.clientWidth+'|'+getComputedStyle(plot).fontSize;
          if (s.layout===size && JSON.stringify(s.rows)===JSON.stringify(r.bars)) return;
          s.layout=size; s.rows=r.bars; monthPlot(plot,r.bars,s);
        }).catch(()=>{
          if(req===s.req) {s.rows=null; plot.innerHTML='<p class="fund-empty">读取失败 <button class="btn" data-reload>重新读取</button></p>';}
        }).finally(()=>{clearTimeout(timer);if(s.req===req)s.req=null;});
    }
    refreshFund();
    return s.mode==='month';
  }

  function plan(p) {
    if(!p.plan) return '';
    const {target,stop,label,reason}=p.plan;
    const line=(text,price)=>{
      if(!price) return '';
      return `<span>${text} <b>${(price/1000).toFixed(3)}</b> ${p.last?'距现价 '+pct((price/p.last-1)*100):''}</span>`;
    };
    return `<div class="pos-plan" data-k="plan"><span>开仓 · ${esc(reason||'未记录理由')}</span>
      ${line(label,target)}${line(p.t0?'买一止损':'止损参考',stop)}
      <small>按当前参数计算，实际卖出还需满足策略条件</small></div>`;
  }

  function overlap(agents) {
    const el=$('#exposures');
    if (!el) return;
    const held=new Map();
    for (const a of agents) for (const [code,name] of Object.entries(a.holdings||{})) {
      if(!held.has(code)) held.set(code,{code,name,names:[]});
      held.get(code).names.push(a.name);
    }
    const rows=[...held.values()].filter(t=>t.names.length>1).sort((a,b)=>b.names.length-a.names.length);
    const list=rows.map(t=>`<div><b>${esc(t.name)} · ${esc(t.code)}</b> ${t.names.length} 个个体　${t.names.map(esc).join('、')}</div>`).join('');
    const open=el.querySelector('details')?.open;
    const content=`<summary>共同持仓 · ${rows.length} 只 <span>全部个体去重后共 ${held.size} 只标的</span></summary>${list||'<p>当前没有重复持仓。</p>'}`;
    if (el.dataset.sig!==content) {
      el.innerHTML=`<details class="study-details" ${open?'open':''}>${content}</details>`;
      el.dataset.sig=content;
    }
  }

  // 分钟行情只有每分钟的末价，不用成交所在分钟，避免纳入成交前报价。
  function mark(box,f,points) {
    box.querySelector('.trade-score')?.remove();
    const t=new Date((f.ts+28800)*1000), at=t.getUTCHours()*60+t.getUTCMinutes();
    const after=points.filter(([m])=>m>at);
    const trading=m=>m<=690?m:m-89;
    const ahead=after.filter(([m])=>trading(m)-trading(at)<=30).map(p=>p[1]);
    const buy=f.side==='买入';
    const caption=document.createElement('section');
    caption.className='trade-score';
    if(!after.length) caption.textContent='成交后当日暂无分钟行情，暂不评分';
    else {
      const xs=after.map(p=>p[1]), hi=Math.max(...xs), lo=Math.min(...xs);
      const score=ahead.length?Math.round(100*ahead.reduce((s,x)=>s+(x===f.price ? 0.5 : (buy?x>f.price:x<f.price)?1:0),0)/ahead.length):null;
      caption.innerHTML=`<b>${buy?'买':'卖'}点 ${score==null?'—':score+' 分'}</b>
        <span>${buy?'买':'卖'}后当日最高 ${pct((hi/f.price-1)*100)} · 最低 ${pct((lo/f.price-1)*100)} · 末笔 ${pct((xs.at(-1)/f.price-1)*100)}</span>
        <small>后 30 分钟有效样本 ${ahead.length} 个，${buy?'高于买价':'低于卖价'}的占比计分，平价计半分。仅供回看。</small>`;
    }
    box.append(caption);
  }

  function quality(d,{panel,pointLink,signed,yuan,cls,empty}) {
    const q=d.quality;
    if (!q) return panel('交易分析','REVIEW','',empty('等待交易统计'),'d12');
    const wr=s=>s.win==null?'—':s.win.toFixed(1)+'%';
    const net=v=>`<b class="${cls(v)}">${signed(v)}</b>`;
    const fees=s=>s.fee+s.impact+s.stamp;
    const unit=(k,v,h)=>`<div><small>${k}</small><strong>${v}</strong><span>${h}</span></div>`;
    const table=(keys,body)=>`<div class="table-scroll study-scroll" data-k="scroll"><table class="cand-table"><thead><tr>${keys.map(k=>`<th>${k}</th>`).join('')}</tr></thead><tbody data-k="rows">${body}</tbody></table></div>`;
    const all=q.windows.at(-1), n=all.actual;
    const summary=`最近 ${n} 个交易日 · 按清仓日归属，扣除双边费用 · 未平仓不计入胜率`;
    const alert=[];
    if(q.day_streak>=2)alert.push(`连续 ${q.day_streak} 个交易日权益下降`);
    if(q.streak>=2)alert.push(`连续 ${q.streak} 轮净亏`);
    if(q.rapid.count)alert.push(`${q.rapid.count} 轮在同日清仓后 120 秒内重开`);
    if(d.performance?.max_dd_bp>=500)alert.push(`累计最大回撤 ${(d.performance.max_dd_bp/100).toFixed(2)}%`);
    const tips=alert.length?`<div class="study-flags" data-k="tips">${alert.map(t=>`<span>${t}</span>`).join('')}<small>仅提示，不改变交易</small></div>`:'';
    const overview=panel('策略表现','PERFORMANCE',summary,
      `<div class="study-tiles" data-k="tiles">${unit('完整平仓净盈亏',all.count?net(all.net):'—',`${all.count} 轮 · ${all.wins} 轮获利`)}
      ${unit('胜率',wr(all),'盈利轮数 ÷ 完整平仓轮数')}
      ${unit('盈亏比',all.ratio==null?'—':all.ratio.toFixed(2),'平均盈利 ÷ 平均亏损绝对值')}
      ${unit('同日重开贡献',q.repeated.count?net(q.repeated.net):'—',`共 ${q.repeated.count} 轮 · 费用 ${yuan(fees(q.repeated))} 元`)}
      </div>${tips}`+table(['统计窗口','可用天数','平仓','胜率','盈亏比','费用（元）','净盈亏（元）'],
        q.windows.map(s=>`<tr data-k="w${s.window}"><td>近 ${s.window} 日</td><td>${s.actual} 天</td><td>${s.count} 轮</td><td>${wr(s)}</td><td>${s.ratio??'—'}</td><td>${yuan(fees(s))}</td><td>${s.count?net(s.net):'—'}</td></tr>`).join('')), 'd12');
    const costs=panel('亏损与费用','COSTS','仅统计上述窗口内完整平仓，金额为元',
      `<div class="study-cost" data-k="fees">${[
        ['成交价差毛盈亏',net(all.gross)],['佣金',yuan(all.fee)],['印花税',yuan(all.stamp)],['模拟滑点',yuan(all.impact)],
        ['合计费用',yuan(fees(all))],['费用占毛盈亏绝对值',all.gross?(100*fees(all)/Math.abs(all.gross)).toFixed(1)+'%':'—']
      ].map(([k,v])=>`<div><span>${k}</span><b>${v}</b></div>`).join('')}</div>
       <p class="study-note" data-k="loss">${q.losses?`净亏 ${q.losses} 轮，共 ${net(q.loss_net)} 元。其中 ${q.adverse} 轮成交价差已亏损，${q.friction} 轮毛盈亏非负，扣费后转亏。`:'暂无净亏损的完整平仓。'}</p>
       <p class="study-note" data-k="quick">${q.rapid.count?`120 秒内重开净贡献 ${net(q.rapid.net)} 元，已扣费用 ${yuan(fees(q.rapid))} 元。`:'未发现 120 秒内重开的完整交易。'}</p>`,'d5');
    const months=[...new Set(q.calendar.map(r=>r.day.slice(0,7)))].reverse();
    const calendar=panel('盈亏日历','CALENDAR','最近 90 个有记录的交易日 · 含持仓浮盈亏，盘中为最新权益快照',
      months.map((month,i)=>{
        const days=q.calendar.filter(r=>r.day.startsWith(month));
        const cells=days.map(r=>{
          const weekday=(new Date(r.day+'T00:00:00Z').getUTCDay()+6)%7;
          return `<div style="grid-column:${weekday+1}" class="${cls(r.pnl)}" title="权益 ${cash(r.equity)} 元">
            <small>${r.day.slice(8)} 日</small><b>${signed(r.pnl)}</b></div>`;
        }).join('');
        const content=`<div class="study-calendar">${[...'一二三四五六日'].map(w=>`<span>${w}</span>`).join('')}${cells}</div>`;
        return i?`<details class="study-details" data-k="${month}"><summary>${month}</summary>${content}</details>`:
          `<div data-k="${month}"><b>${month}</b>${content}</div>`;
      }).join('')||empty('尚无日结记录'),'d7');
    const symbols=panel('标的贡献','BY SYMBOL','按完整平仓净盈亏从低到高排列 · 同日重开只计再次买入并清仓的交易',
      !q.symbols.length?empty('等待首笔完整平仓'):table(['标的','平仓轮数','胜率','成交价差','费用','净盈亏','同日重开','重开净贡献'],
        q.symbols.map(t=>`<tr data-k="${esc(t.code)}"><td>${pointLink(t,d.id,d.name)}</td><td>${t.count}</td><td>${wr(t)}</td><td>${net(t.gross)}</td><td>${yuan(fees(t))}</td><td>${net(t.net)}</td><td>${t.repeat}</td><td>${t.repeat?net(t.repeat_net):'—'}</td></tr>`).join('')),'d12');
    const last=panel('逐笔复盘','TRADE REVIEW','最近 40 轮 · 点击买点或卖点查看当日分时、决策理由与事后评分',
      !q.recent.length?empty('尚无配对交易'):table(['标的','建仓日','首笔买点','清仓日','最终卖点','净盈亏','结果','重开间隔'],
        q.recent.map(t=>`<tr data-k="t${t.id}"><td>${esc(t.name)} ${esc(t.code)}</td><td>${t.bought}</td><td>${pointLink({...t,id:t.buy_id},d.id,d.name,'B 买点')}</td><td>${t.day}</td><td>${pointLink(t,d.id,d.name,'S 卖点')}</td><td>${net(t.pnl)}</td><td>${t.pnl<0?(t.gross>=0?'费用转亏':'价差亏损'):t.pnl?'盈利':'持平'}</td><td>${t.gap==null?'—':t.gap+' 秒'}</td></tr>`).join('')),'d12');
    const span=s=>s.n?`${s.n} 天 · ${net(s.pnl)} 元 · ${s.count} 轮 · 胜率 ${wr(s)}`:'等待新交易日';
    const changes=panel('版本与调参对比','PARAMETERS','盘后记录日前后三个交易日的权益变化 · 当日计入调整前，仅供对照',
      q.changes.map(r=>`<div class="study-change" data-k="${r.day}"><div><strong>${r.day} ${r.version?'· v'+esc(r.version):''}</strong><p>${esc(r.action)}</p></div>
      <div><small>调整前</small>${span(r.before)}</div><div><small>调整后</small>${span(r.after)}</div></div>`).join('')||empty('版本快照从首次盘后备份开始记录'),'d12');
    return overview+costs+calendar+symbols+last+changes;
  }

  const meter=$('#perfBox');
  let timer, pending;
  async function refresh() {
    clearTimeout(timer);
    if (!meter?.open || pending || document.hidden || $('#viewMain')?.hidden) return;
    const req=pending=new AbortController();
    const timeout=setTimeout(()=>req.abort(),13000);
    const ms=v=>v==null?'—':v+' ms';
    try {
      const r=await fetch('/api/timings',{signal:req.signal,cache:'no-store'});
      if(!r.ok)throw Error();
      const data=await r.json();
      if(!meter.open || req!==pending || document.hidden || $('#viewMain')?.hidden)return;
      $('#perfBody').innerHTML=`<p>最近 256 次接口请求 · 慢请求 ≥ 2 秒 · 最近一批行情获取 ${ms(data.quote_ms)}</p>
        <div class="study-split"><div class="table-scroll"><table class="cand-table"><thead><tr><th>接口</th><th>次数</th><th>95% 耗时以内</th><th>最慢</th><th>慢请求</th></tr></thead>
        <tbody>${data.routes.map(v=>`<tr><td>${esc(v.path)}</td><td>${v.count}</td><td>${ms(v.p95)}</td><td>${ms(v.worst)}</td><td>${v.slow}</td></tr>`).join('')}</tbody></table></div>
        <div class="table-scroll"><table class="cand-table"><thead><tr><th>个体</th><th>最近决策</th><th>最近成交批次撮合及落账</th></tr></thead>
        <tbody>${data.agents.map(a=>`<tr><td>${esc(a.name)}</td><td>${ms(a.decision_ms)}</td><td>${ms(a.fill_ms)}</td></tr>`).join('')}</tbody></table></div></div>
        <p>进程重启后重新统计，无新决策或成交时显示横线。</p>`;
    }catch{if(pending===req)$('#perfBody').textContent='暂时无法读取耗时，稍后自动重试';}
    finally{clearTimeout(timeout); if(pending===req){pending=null;if(meter.open)timer=setTimeout(refresh,15000);}}
  }
  function stopMeter(){
    clearTimeout(timer);pending?.abort();pending=null;
  }
  meter?.addEventListener('toggle',()=>meter.open?refresh():stopMeter());
  document.addEventListener('visibilitychange',()=>{
    if(document.hidden) {stopMeter();cancel();}
    else if(meter?.open) refresh();
  });
  window.addEventListener('hashchange',()=>{
    stopMeter();
    if(meter?.open && !document.hidden) timer=setTimeout(refresh,300);
  });
  window.tradeStudy={quality,plan,mark,overlap,funds,cancel,resume};
})();
